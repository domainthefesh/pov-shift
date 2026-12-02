import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from pov3d import fill_wanx, heuristic_near
from studio.geometry import MAX_EDGE, _interpolate_raster_gaps, merge, project


class StudioGeometryTests(unittest.TestCase):
    def test_depth_prior_treats_foreground_as_nearer(self):
        near = heuristic_near(5, 4)
        self.assertTrue(np.all(near[0] == 0))
        self.assertTrue(np.all(near[-1] == 1))
        self.assertTrue(np.all(np.diff(near, axis=0) > 0))

    def test_project_bounds_image_and_returns_binary_holes(self):
        source = Image.new("RGB", (2000, 1000), "orange")
        projected, mask = project(source, "right")
        self.assertEqual(projected.size, (MAX_EDGE, MAX_EDGE // 2))
        self.assertEqual(source.size, (2000, 1000))
        self.assertEqual(projected.mode, "RGB")
        self.assertEqual(mask.size, projected.size)
        self.assertEqual(mask.mode, "L")
        np.testing.assert_array_equal(np.unique(np.asarray(mask)), [0, 255])
        with self.assertRaisesRegex(ValueError, "机位"):
            project(source, "first")

    def test_shoulder_presets_move_one_foreground_feature_in_opposite_directions(self):
        pixels = np.zeros((320, 400, 3), dtype=np.uint8)
        pixels[271:301, 190:210] = (255, 0, 0)
        source = Image.fromarray(pixels)
        right, _ = project(source, "right")
        left, _ = project(source, "left")
        self.assertLess(np.nonzero(np.asarray(right)[:, :, 0])[1].mean(), 200)
        self.assertGreater(np.nonzero(np.asarray(left)[:, :, 0])[1].mean(), 200)

    def test_raster_gap_interpolation_preserves_wider_holes_and_sharp_edges(self):
        warped = np.full((9, 12, 3), 100, dtype=np.uint8)
        holes = np.zeros(warped.shape[:2], dtype=bool)
        holes[2:6, 1:5] = True
        holes[0, 11] = True
        holes[4, 8] = holes[7, 7] = holes[7, 10] = True
        warped[4, 7], warped[4, 9] = (100, 80, 60), (120, 100, 80)
        warped[3, 8], warped[5, 8] = 45, 105
        warped[7, 6], warped[7, 8] = 0, 255
        warped[6, 7], warped[8, 7] = 120, 130
        warped[7, 9], warped[7, 11] = 0, 255
        warped[6, 10], warped[8, 10] = 0, 255
        original_holes = holes.copy()
        warped[holes] = 0
        original = warped.copy()

        _interpolate_raster_gaps(warped, holes)

        np.testing.assert_array_equal(warped[4, 8], [110, 90, 70])
        np.testing.assert_array_equal(warped[7, 7], [125, 125, 125])
        original_holes[4, 8] = original_holes[7, 7] = False
        np.testing.assert_array_equal(holes, original_holes)
        unchanged = np.ones_like(holes)
        unchanged[4, 8] = unchanged[7, 7] = False
        np.testing.assert_array_equal(warped[unchanged], original[unchanged])

    def test_merge_copies_only_holes_even_if_filled_was_resized(self):
        projected = Image.new("RGB", (12, 8), "blue")
        mask = Image.new("L", projected.size, 0)
        mask.paste(255, (0, 0, 4, 8))
        result = merge(projected, mask, Image.new("RGB", (6, 4), "red"))
        holes = np.asarray(mask) == 255
        self.assertTrue(np.all(np.asarray(result)[holes] == (255, 0, 0)))
        np.testing.assert_array_equal(np.asarray(result)[~holes], np.asarray(projected)[~holes])

    def test_merge_rejects_misaligned_or_invalid_masks(self):
        projected = Image.new("RGB", (12, 8), "blue")
        with self.assertRaisesRegex(ValueError, "蒙版"):
            merge(projected, Image.new("L", (8, 8), 0), projected)
        with self.assertRaisesRegex(ValueError, "蒙版"):
            merge(projected, Image.new("L", projected.size, 128), projected)
        with self.assertRaisesRegex(ValueError, "画幅"):
            merge(projected, Image.new("L", projected.size, 0), Image.new("RGB", (6, 6)))

    def test_wanx_accepts_override_prompt_and_keeps_defaults(self):
        projection = np.zeros((4, 6, 3), dtype=np.uint8)
        holes = np.ones((4, 6), dtype=bool)
        result_image = Image.new("RGB", (6, 4), "red")
        with patch("outpaint.request_json", return_value={"output": {"task_id": "fixture"}}) as request:
            with patch("outpaint.poll_result", return_value="fixture"):
                with patch("outpaint.download", return_value=result_image):
                    fill_wanx(projection, holes, 42, True)
                    self.assertIn("草稿", request.call_args.args[2]["input"]["prompt"])
                    image = fill_wanx(projection, holes, prompt="延续走廊线条")
                    self.assertEqual(request.call_args.args[2]["input"]["prompt"], "延续走廊线条")
        np.testing.assert_array_equal(image, np.asarray(result_image))


if __name__ == "__main__":
    unittest.main()
