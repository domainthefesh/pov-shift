import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox

from PIL import Image, ImageTk

from .model_bridge import read_image


@dataclass
class Picture:
    image: Image.Image
    name: str
    elapsed: float | None = None
    origin: str = "本地导入"


def choose_picture(parent):
    path = filedialog.askopenfilename(parent=parent, title="选择图片", filetypes=[
        ("场景图片", "*.png *.jpg *.jpeg *.webp"), ("所有文件", "*.*")])
    if not path:
        return None
    try:
        return Picture(read_image(path), Path(path).name)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        messagebox.showerror("图片读取失败", str(error), parent=parent)
        return None


class ImagePane(tk.Canvas):
    """Fit the image in a canvas, and map clicks back to normalized source coordinates."""

    def __init__(self, parent, empty, on_point=None):
        super().__init__(parent, background="#202b32", highlightthickness=0,
                         width=160, height=180)
        self.empty = empty
        self.on_point = on_point
        self.picture = None
        self.zoom = 1
        self.focus = (0.5, 0.5)
        self.marks = {}
        self.bounds = None
        self.photo = None
        self.bind("<Configure>", self.draw)
        if on_point:
            self.configure(cursor="crosshair")
            self.bind("<Button-1>", self.click)

    def show(self, picture):
        self.picture = picture
        self.draw()

    def draw(self, _event=None):
        self.delete("all")
        self.bounds = None
        w, h = self.winfo_width(), self.winfo_height()
        if not self.picture:
            self.photo = None
            self.create_text(w/2, h/2, text=self.empty, fill="#b8c8cf", justify="center")
            return
        if min(w, h) < 3:
            return
        image = self.picture.image
        iw, ih = image.size
        cw, ch = max(1, round(iw/self.zoom)), max(1, round(ih/self.zoom))
        x = min(max(round(self.focus[0]*iw - cw/2), 0), iw-cw)
        y = min(max(round(self.focus[1]*ih - ch/2), 0), ih-ch)
        scale = min((w-2)/cw, (h-2)/ch)
        dw, dh = max(1, round(cw*scale)), max(1, round(ch*scale))
        rendered = image.resize((dw, dh), Image.Resampling.LANCZOS, box=(x, y, x+cw, y+ch))
        self.photo = ImageTk.PhotoImage(rendered)
        lx, ly = (w-dw)/2, (h-dh)/2
        self.create_image(lx, ly, image=self.photo, anchor="nw")
        self.bounds = (lx, ly, dw, dh, x, y, cw, ch)
        for key, (mx, my) in self.marks.items():
            px, py = lx + (mx*iw-x)*dw/cw, ly + (my*ih-y)*dh/ch
            if lx <= px <= lx+dw and ly <= py <= ly+dh:
                color = "#f4b34d" if key == "foreground" else "#70dfd2"
                self.create_oval(px-5, py-5, px+5, py+5, outline=color, width=3)
                self.create_text(px+9, py, text="近" if key == "foreground" else "远",
                                 fill=color, anchor="w")

    def click(self, event):
        if not self.bounds:
            return
        lx, ly, dw, dh, x, y, cw, ch = self.bounds
        if lx <= event.x < lx+dw and ly <= event.y < ly+dh:
            iw, ih = self.picture.image.size
            self.on_point(((x+(event.x-lx)*cw/dw)/iw, (y+(event.y-ly)*ch/dh)/ih))
