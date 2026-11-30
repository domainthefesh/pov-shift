import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from pov_shift.desktop import Workbench
from pov_shift.viewer import Picture


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.root.attributes("-alpha", 0)
        self.files = tempfile.TemporaryDirectory()
        self.folder = Path(self.files.name)
        self.adapter = self.folder / "pov_shift_model.py"
        self.app = Workbench(self.root, adapter=self.adapter)
        self.root.update()
        self.addCleanup(self.files.cleanup)
        self.addCleanup(self.app.close)
        self.input = self.folder / "场景.jpg"
        Image.new("RGB", (120, 80), "navy").save(self.input)

    def choose(self):
        with patch("tkinter.filedialog.askopenfilename", return_value=str(self.input)):
            self.app.choose()

    def wait(self):
        end = time.monotonic() + 10
        while self.app.process:
            if time.monotonic() > end:
                self.fail("模型任务没有结束")
            self.root.update()
            time.sleep(.01)

    def test_disconnected_and_corrupt_input_do_not_produce_results(self):
        self.choose()
        self.assertEqual(self.app.source.image.size, (120, 80))
        self.assertEqual(str(self.app.run_button.cget("state")), "disabled")
        self.assertIsNone(self.app.result)
        self.input.write_bytes(b"broken")
        with patch("tkinter.messagebox.showerror") as notify:
            self.choose()
            notify.assert_called_once()
        self.assertEqual(self.app.source.image.size, (120, 80))

    def test_model_error_retry_png_export_and_switch_clear_result(self):
        self.adapter.write_text('def convert(image, shoulder, mode):\n'
                                '    if mode == "guided": raise ValueError("provider failure")\n'
                                '    return image.crop((0, 0, 11, 7))\n', encoding="utf-8")
        self.choose()
        self.app.start()
        self.wait()
        self.assertIn("provider failure", self.app.status.get())
        self.assertIsNone(self.app.result)
        self.app.selectors[1].current(0)
        self.app.settings_changed()
        self.app.start()
        self.wait()
        self.assertEqual(self.app.result.image.size, (11, 7))
        dest = self.folder / "输出.png"
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(dest)):
            self.app.export()
        with Image.open(dest) as result:
            self.assertEqual((result.format, result.size), ("PNG", (11, 7)))
        self.app.to_review()
        self.assertIn("direct", self.app.review.pictures)
        self.app.selectors[0].current(1)
        self.app.settings_changed()
        self.assertIsNone(self.app.result)
        self.assertEqual(str(self.app.transfer.cget("state")), "disabled")

    def test_cancel_timeout_and_retry(self):
        self.adapter.write_text("import time\ndef convert(*args): time.sleep(20)\n", encoding="utf-8")
        self.choose()
        self.app.start()
        first = self.app.process
        self.app.cancel()
        self.assertIsNotNone(first.poll())
        self.assertIsNone(self.app.pending)
        self.app.timeout = .05
        self.app.start()
        self.wait()
        self.assertIn("超时", self.app.status.get())
        self.assertEqual(str(self.app.run_button.cget("state")), "normal")

    def test_review_local_triplet_zoom_mark_and_export(self):
        w = self.app.review
        self.app.tabs.select(w)
        self.root.update()
        for key, dimensions in (("source", (120, 80)), ("direct", (100, 50)), ("guided", (90, 120))):
            path = self.folder / (key + ".png")
            Image.new("RGB", dimensions, "teal").save(path)
            with patch("tkinter.filedialog.askopenfilename", return_value=str(path)):
                w.pick(key)
        self.root.update()
        for key, pane in w.panes.items():
            lx, ly, dw, dh, *_ = pane.bounds
            pane.click(SimpleNamespace(x=lx+.35*dw, y=ly+.55*dh))
            self.assertAlmostEqual(pane.marks["foreground"][0], .35, places=5)
        w.zoom.set("4×")
        w.redraw()
        self.assertEqual(w.panes["direct"].bounds[-2], 25)
        w.anchor.set("背景")
        w.mark("guided", (.7, .3))
        w.note.set("检查前后景位置")
        w.scores["direct", "方向"].set("无法判断")
        dest = self.folder / "评估.json"
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(dest)):
            w.export()
        data = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual(data["images"]["direct"]["direction"], "无法判断")
        self.assertEqual(data["images"]["guided"]["points_xy_normalized"]["background"], [.7, .3])
        self.assertIsNone(data["images"]["direct"]["seconds"])
        # A live output from a different source must not overwrite the open evaluation silently.
        other = Picture(Image.new("RGB", (30, 30)), "new.png")
        with patch("tkinter.messagebox.askyesno", return_value=False):
            self.assertFalse(w.receive(other, "left", "guided", other))
        self.assertEqual(w.record()["notes"], "检查前后景位置")
