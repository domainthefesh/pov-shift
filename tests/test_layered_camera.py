import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from experiments.layered_camera import calibrate, complete_with_wanx, measurements, merge_fill, render


class LayeredCameraTests(unittest.TestCase):
    def test_identity_reassembles_all_layers_including_last_pixel(self):
        layout = {"source_size": [48, 32], "target_size": [48, 32],
                  "pitch_edge": [17, 14], "subject": [[32, 5], [44, 8], [45, 31], [32, 31]]}
        source = Image.fromarray(np.random.default_rng(4).integers(0, 256, (32, 48, 3), dtype=np.uint8))
        matrices = {name: np.eye(3) for name in ("stands", "ground", "subject")}
        frame = render(source, layout, matrices)
        self.assertEqual(frame.getchannel("A").getextrema(), (255, 255))
        np.testing.assert_array_equal(frame.convert("RGB"), source)

    def test_football_layout_calibrates_to_its_annotated_constraints(self):
        path = Path(__file__).resolve().parents[1] / "experiments" / "football.json"
        layout = json.loads(path.read_text(encoding="utf-8"))
        matrices, _ = calibrate(layout)
        _, report = measurements(layout, matrices)
        for name, angle in [("midfield", 36), ("touchline", 2)]:
            self.assertLess(abs(report[name]["degrees"] - angle), 3)
        for name, target in [("far", [.569,.506]), ("wrist", [.726,.183])]:
            np.testing.assert_allclose(report[name]["xy_fraction"], target, atol=.03)

    def test_cloud_option_preserves_all_valid_pixels(self):
        frame = Image.new("RGBA", (6, 3), (240, 70, 15, 255))
        mask = Image.new("L", frame.size, 0)
        mask.putpixel((0, 0), 255)
        fake = np.zeros((3, 6, 3), dtype=np.uint8)
        with patch.dict("os.environ", {"DASHSCOPE_API_KEY":"fixture"}), patch("pov3d.fill_wanx", return_value=fake) as edit:
            result = complete_with_wanx(frame, mask, 123)
        edit.assert_called_once()
        self.assertEqual(result.getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(result.getpixel((1, 0)), (240, 70, 15))
        with self.assertRaises(ValueError):
            merge_fill(frame, mask, Image.new("RGB", (3, 6)))
