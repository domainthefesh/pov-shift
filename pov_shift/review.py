import json
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .model_bridge import METHODS, SIDES
from .viewer import ImagePane, choose_picture


TITLES = {"source": "原图", **METHODS}
ANCHORS = {"前景": "foreground", "背景": "background"}


class ReviewTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=14)
        self.pictures = {}
        self.panes = {}
        self.names = {}
        self.scores = {}
        self.shared_focus = (0.5, 0.5)
        self.side = tk.StringVar(value=SIDES["right"])
        self.anchor = tk.StringVar(value="前景")
        self.zoom = tk.StringVar(value="1×")
        self.note = tk.StringVar()
        self.status = tk.StringVar(value="导入同一场景的三张图片，分别点击图中的同一前景或背景进行标记。")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 10))
        ttk.Label(bar, text="目标机位").pack(side="left")
        self.side_box = self.choice(bar, self.side, SIDES.values(), 9)
        self.side_box.pack(side="left", padx=(5, 18))
        ttk.Label(bar, text="标记").pack(side="left")
        target = self.choice(bar, self.anchor, ANCHORS.keys(), 5)
        target.pack(side="left", padx=5)
        target.bind("<<ComboboxSelected>>", lambda _: self.redraw())
        ttk.Label(bar, text="同步放大").pack(side="left", padx=(10, 0))
        zoom = self.choice(bar, self.zoom, ("1×", "2×", "4×"), 5)
        zoom.pack(side="left", padx=5)
        zoom.bind("<<ComboboxSelected>>", lambda _: self.redraw())
        ttk.Button(bar, text="新建评估", command=self.new).pack(side="right")
        cols = ttk.Frame(self)
        cols.pack(fill="both", expand=True)
        cols.rowconfigure(1, weight=1)
        for index, (key, title) in enumerate(TITLES.items()):
            cols.columnconfigure(index, weight=1, uniform="pictures")
            head = ttk.Frame(cols)
            head.grid(row=0, column=index, sticky="ew", padx=4, pady=(0, 6))
            ttk.Label(head, text=title, style="Heading.TLabel").pack(side="left")
            ttk.Button(head, text="导入…", command=lambda k=key: self.pick(k)).pack(side="right")
            pane = ImagePane(cols, "等待" + title, lambda point, k=key: self.mark(k, point))
            pane.grid(row=1, column=index, sticky="nsew", padx=4)
            self.panes[key] = pane
            self.names[key] = tk.StringVar(value="—")
            ttk.Label(cols, textvariable=self.names[key], width=16).grid(
                row=2, column=index, sticky="ew", padx=4, pady=4)
            if key in METHODS:
                row = ttk.Frame(cols)
                row.grid(row=3, column=index, sticky="w", padx=4)
                for label, options in (("方向", ("未评", "符合", "不符", "无法判断")),
                                       ("景物", ("未评", "保留", "缺失", "无法判断"))):
                    variable = tk.StringVar(value="未评")
                    self.scores[key, label] = variable
                    ttk.Label(row, text=label).pack(side="left")
                    self.choice(row, variable, options, 8).pack(side="left", padx=(2, 5))
        foot = ttk.Frame(self)
        foot.pack(fill="x", pady=(14, 2))
        ttk.Label(foot, text="判断依据").pack(side="left")
        ttk.Entry(foot, textvariable=self.note).pack(side="left", fill="x", expand=True, padx=8)
        self.export_button = ttk.Button(foot, text="导出评估记录…", command=self.export)
        self.export_button.pack(side="right")
        ttk.Label(self, textvariable=self.status).pack(anchor="w", pady=(5, 0))
        self.refresh()

    @staticmethod
    def choice(parent, variable, values, width):
        return ttk.Combobox(parent, textvariable=variable, values=tuple(values),
                            width=width, state="readonly")

    def confirm_clear(self):
        return not self.pictures or messagebox.askyesno(
            "替换评估", "当前图片、标记和评语将被清空。继续吗？", parent=self)

    def reset(self):
        self.pictures.clear()
        for pane in self.panes.values():
            pane.marks.clear()
        for variable in self.scores.values():
            variable.set("未评")
        self.note.set("")
        self.shared_focus = (0.5, 0.5)
        self.zoom.set("1×")
        self.anchor.set("前景")

    def new(self):
        if self.confirm_clear():
            self.reset()
            self.refresh()
            self.status.set("请导入原图及两种方法的结果。")

    def pick(self, key):
        if key != "source" and "source" not in self.pictures:
            self.status.set("请先导入该组对照使用的原图。")
            return
        picture = choose_picture(self)
        if not picture:
            return
        if key == "source":
            if not self.confirm_clear():
                return
            self.reset()
        elif not self.confirm_replace(key):
            return
        self.assign(key, picture)
        self.status.set("已导入 " + picture.name)

    def confirm_replace(self, key):
        return key not in self.pictures or messagebox.askyesno(
            "替换结果", "替换此结果会清除它的标记、判断及本组评语。继续吗？", parent=self)

    def assign(self, key, picture):
        if key in self.pictures:
            self.note.set("")
        self.pictures[key] = picture
        self.panes[key].marks.clear()
        for (method, _), variable in self.scores.items():
            if method == key:
                variable.set("未评")
        self.refresh()

    def receive(self, source, side, method, result):
        if self.pictures.get("source") is not source or self.side.get() != SIDES[side]:
            if not self.confirm_clear():
                return False
            self.reset()
            self.side.set(SIDES[side])
            self.assign("source", source)
        if self.pictures.get(method) is result:
            return True
        if not self.confirm_replace(method):
            return False
        self.assign(method, result)
        self.status.set("已带入本次输出。另一种方法可从转换页带入，或从本地导入。")
        return True

    def refresh(self):
        for key, pane in self.panes.items():
            pic = self.pictures.get(key)
            pane.picture = pic
            timing = f" · {pic.elapsed:.1f} 秒" if pic and pic.elapsed is not None else ""
            self.names[key].set(pic.name + timing if pic else "—")
        self.redraw()
        generated = any(pic.elapsed is not None for pic in self.pictures.values())
        self.side_box.configure(state="disabled" if generated else "readonly")
        self.export_button.configure(state="normal" if len(self.pictures) == 3 else "disabled")

    def mark(self, key, point):
        self.panes[key].marks[ANCHORS[self.anchor.get()]] = point
        self.shared_focus = point
        self.redraw()

    def redraw(self):
        for pane in self.panes.values():
            pane.focus = pane.marks.get(ANCHORS[self.anchor.get()], self.shared_focus)
            pane.zoom = int(self.zoom.get()[0])
            pane.draw()

    def record(self):
        frames = {}
        for key, pic in self.pictures.items():
            frames[key] = {"filename": pic.name, "origin": pic.origin,
                           "size": list(pic.image.size), "seconds": pic.elapsed,
                           "points_xy_normalized": dict(self.panes[key].marks)}
            if key in METHODS:
                frames[key]["direction"] = self.scores[key, "方向"].get()
                frames[key]["scene_retention"] = self.scores[key, "景物"].get()
        return {"version": 1, "assessed_at": datetime.now().astimezone().isoformat(),
                "shoulder": next(k for k, v in SIDES.items() if v == self.side.get()),
                "images": frames, "notes": self.note.get()}

    def export(self):
        filename = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                    filetypes=[("JSON 评估记录", "*.json")],
                    initialfile=Path(self.pictures["source"].name).stem + "-评估.json")
        if filename:
            try:
                Path(filename).write_text(json.dumps(self.record(), ensure_ascii=False, indent=2),
                                          encoding="utf-8")
                self.status.set("评估记录已导出到 " + filename)
            except OSError as error:
                messagebox.showerror("导出失败", str(error), parent=self)
