"""Local conversion and comparison workbench."""

import tempfile
import tkinter as tk
from pathlib import Path
from time import monotonic
from tkinter import filedialog, messagebox, ttk

from PIL import Image

from .model_bridge import METHODS, SIDES, TIMEOUT_SECONDS, app_dir, launch_worker, read_image
from .review import ReviewTab
from .viewer import ImagePane, Picture, choose_picture


class Workbench:
    def __init__(self, root, adapter=None, timeout=TIMEOUT_SECONDS):
        self.root = root
        self.adapter = Path(adapter) if adapter is not None else app_dir() / "pov_shift_model.py"
        self.timeout = timeout
        self.source = self.result = None
        self.process = self.temp = self.pending = None
        self.side = tk.StringVar(value=SIDES["right"])
        self.method = tk.StringVar(value=METHODS["guided"])
        self.status = tk.StringVar(value="打开一张本地图片开始。")
        self.adapter_status = tk.StringVar()
        root.title("pov-shift · 视角工作台")
        root.geometry("1080x690")
        root.minsize(800, 520)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10), background="#f3f5f4")
        style.configure("TLabel", foreground="#20383c")
        style.configure("Heading.TLabel", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("TButton", padding=(9, 4))
        style.configure("Action.TButton", background="#176b67", foreground="white")
        style.map("Action.TButton", background=[("disabled", "#d4dfdc"), ("active", "#105651")],
                  foreground=[("disabled", "#586966")])
        style.configure("TNotebook.Tab", padding=(18, 7))
        top = ttk.Frame(root, padding=(18, 10))
        top.pack(fill="x")
        ttk.Label(top, text="pov-shift", font=("Segoe UI", 21, "bold")).pack(side="left")
        ttk.Label(top, textvariable=self.adapter_status).pack(side="right")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        page = ttk.Frame(self.tabs, padding=14)
        self.review = ReviewTab(self.tabs)
        self.tabs.add(page, text="视角转换")
        self.tabs.add(self.review, text="效果评估")

        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 12))
        self.open_button = ttk.Button(bar, text="打开图片…", command=self.choose)
        self.open_button.pack(side="left")
        self.selectors = []
        for title, variable, options in (("目标机位", self.side, SIDES), ("方法", self.method, METHODS)):
            ttk.Label(bar, text=title).pack(side="left", padx=(14, 4))
            box = ttk.Combobox(bar, textvariable=variable, values=tuple(options.values()),
                               width=10, state="readonly")
            box.pack(side="left")
            box.bind("<<ComboboxSelected>>", self.settings_changed)
            self.selectors.append(box)
        self.cancel_button = ttk.Button(bar, text="取消", command=self.cancel)
        self.cancel_button.pack(side="right", padx=(6, 0))
        self.run_button = ttk.Button(bar, text="开始转换", command=self.start, style="Action.TButton")
        self.run_button.pack(side="right")

        images = ttk.Frame(page)
        images.pack(fill="both", expand=True)
        images.rowconfigure(1, weight=1)
        self.source_name = tk.StringVar(value="原图")
        self.output_name = tk.StringVar(value="转换结果")
        self.original = ImagePane(images, "打开本地场景图")
        self.output = ImagePane(images, "等待模型输出")
        for col, (pane, title) in enumerate(((self.original, self.source_name),
                                             (self.output, self.output_name))):
            images.columnconfigure(col, weight=1, uniform="picture")
            ttk.Label(images, textvariable=title, width=20, style="Heading.TLabel").grid(
                row=0, column=col, sticky="ew", padx=4, pady=5)
            pane.grid(row=1, column=col, sticky="nsew", padx=4)
        foot = ttk.Frame(page)
        foot.pack(fill="x", pady=(12, 0))
        self.export_button = ttk.Button(foot, text="导出 PNG…", command=self.export)
        self.export_button.pack(side="right")
        self.transfer = ttk.Button(foot, text="带入效果评估", command=self.to_review)
        self.transfer.pack(side="right", padx=6)
        ttk.Label(foot, textvariable=self.status, wraplength=520).pack(side="left", fill="x")
        self.refresh()

    def keys(self):
        return (next(k for k, v in SIDES.items() if v == self.side.get()),
                next(k for k, v in METHODS.items() if v == self.method.get()))

    def refresh(self):
        busy = self.process is not None
        available = self.adapter.is_file()
        self.adapter_status.set("已发现模型适配器" if available else "模型待接入")
        self.open_button.configure(state="disabled" if busy else "normal")
        for selector in self.selectors:
            selector.configure(state="disabled" if busy else "readonly")
        self.run_button.configure(state="normal" if self.source and available and not busy else "disabled")
        self.cancel_button.configure(state="normal" if busy else "disabled")
        for btn in (self.export_button, self.transfer):
            btn.configure(state="normal" if self.result and not busy else "disabled")

    def settings_changed(self, _event=None):
        self.result = None
        self.output.show(None)
        self.output_name.set("转换结果")
        if not self.adapter.is_file():
            self.status.set("模型待接入。效果评估页可以直接导入已有的真实输出。")
        elif self.source:
            self.status.set("就绪，点击开始转换。")
        else:
            self.status.set("打开一张本地图片开始。")
        self.refresh()

    def choose(self):
        picture = choose_picture(self.root)
        if picture:
            self.source = picture
            self.source_name.set("原图 · " + picture.name)
            self.original.show(picture)
            self.settings_changed()

    def start(self):
        if self.process or not self.source or not self.adapter.is_file():
            self.refresh()
            return
        self.started = monotonic()
        self.result = None
        self.output.show(None)
        self.output_name.set("转换结果")
        try:
            self.temp = tempfile.TemporaryDirectory(prefix="pov-shift-")
            directory = Path(self.temp.name)
            self.source.image.save(directory / "input.png")
            self.process = launch_worker(self.adapter.resolve(), directory, *self.keys())
        except (OSError, ValueError) as error:
            self.finish(f"启动失败，可重试。{error}")
            return
        self.refresh()
        self.poll()

    def poll(self):
        self.pending = None
        elapsed = monotonic() - self.started
        code = self.process.poll()
        if code is None:
            if elapsed >= self.timeout:
                self.stop_worker()
                self.finish("转换超时，可重试。")
                return
            self.status.set(f"正在转换 · {elapsed:.1f} 秒")
            self.pending = self.root.after(100, self.poll)
            return
        directory = Path(self.temp.name)
        try:
            if code:
                error = directory / "error.txt"
                raise ValueError(error.read_text(encoding="utf-8") if error.exists()
                                 else f"模型进程异常退出（{code}）")
            image = read_image(directory / "output.png")
            elapsed = monotonic() - self.started
            side, method = self.keys()
            name = f"{Path(self.source.name).stem}-{side}-{method}.png"
            self.result = Picture(image, name, round(elapsed, 3), "本次模型输出")
            self.output.show(self.result)
            self.output_name.set(self.side.get() + " · " + self.method.get())
            self.finish(f"完成 · {elapsed:.1f} 秒")
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            self.finish(f"转换失败，可重试。{error}")

    def stop_worker(self):
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()

    def finish(self, message):
        self.process = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None
        self.status.set(message)
        self.refresh()

    def cancel(self):
        self.stop_worker()
        self.finish("已取消本地任务，可以重新转换。")

    def to_review(self):
        side, method = self.keys()
        if self.review.receive(self.source, side, method, self.result):
            self.tabs.select(self.review)

    def export(self):
        filename = filedialog.asksaveasfilename(parent=self.root, initialfile=self.result.name,
                    defaultextension=".png", filetypes=[("PNG 图片", "*.png")])
        if filename:
            try:
                self.result.image.save(filename, format="PNG")
                self.status.set("已导出 " + filename)
            except OSError as error:
                messagebox.showerror("导出失败", str(error), parent=self.root)

    def close(self):
        self.stop_worker()
        if self.temp:
            self.temp.cleanup()
        self.root.destroy()


def main():
    root = tk.Tk()
    Workbench(root)
    root.mainloop()
