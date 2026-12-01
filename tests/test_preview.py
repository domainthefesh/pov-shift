import unittest

import numpy as np
from PIL import Image, ImageOps

from pov_shift.geometry import reproject
from pov_shift.pipeline import run_preview


class PreviewTests(unittest.TestCase):
    def test_zero_camera_motion_preserves_every_pixel(self):
        rgb = np.arange(12 * 18 * 3, dtype=np.uint8).reshape(12, 18, 3)
        image = Image.fromarray(rgb)
        warped, holes = reproject(image, np.ones((12, 18)), right=0, back=0)
        np.testing.assert_array_equal(np.asarray(warped)[:, :, :3], rgb)
        self.assertIsNone(holes.getbbox())

    def test_near_pixel_wins_when_two_depths_land_on_same_pixel(self):
        rgb = np.zeros((1, 10, 3), dtype=np.uint8)
        rgb[0, 7] = (255, 42, 0)
        depth = np.zeros((1, 10))
        depth[0, 7] = 1
        warped, _ = reproject(Image.fromarray(rgb), depth, right=0.18, back=0)
        self.assertEqual(warped.getpixel((5, 0)), (255, 42, 0, 255))

    def test_left_and_right_move_in_opposite_directions(self):
        image = Image.new("RGB", (129, 65))
        left = run_preview(image, "left").draft
        right = run_preview(image, "right").draft
        self.assertEqual(left.holes.tobytes(), ImageOps.mirror(right.holes).tobytes())
        self.assertNotEqual(left.holes.tobytes(), right.holes.tobytes())
        self.assertEqual(right.holes.tobytes(), ImageOps.invert(right.warped.getchannel("A")).tobytes())

    def test_model_adapters_get_aligned_images(self):
        image = Image.new("RGBA", (1200, 600), (50, 70, 90, 0))

        def estimate(source):
            self.assertEqual(source.size, (960, 480))
            self.assertEqual(source.getpixel((0, 0)), (255, 255, 255))
            return np.full((source.height, source.width), 0.5)

        def edit(draft):
            self.assertEqual(draft.holes.mode, "L")
            return draft.source.copy()

        preview = run_preview(image, estimate_depth=estimate, edit=edit)
        self.assertEqual(preview.edited.size, preview.draft.warped.size)
        self.assertEqual(image.size, (1200, 600))
        self.assertIsNone(run_preview(Image.new("RGB", (9, 7))).edited)

    def test_rejects_unaligned_provider_output(self):
        image = Image.new("RGB", (16, 12))
        with self.assertRaises(ValueError):
            run_preview(image, estimate_depth=lambda _: np.zeros((16, 12)))
        with self.assertRaises(ValueError):
            run_preview(image, edit=lambda _: Image.new("RGB", (1, 1)))


if __name__ == "__main__":
    unittest.main()
