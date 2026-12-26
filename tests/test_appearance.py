"""No live user profile, input method or display is needed for these tests."""
import configparser
import importlib.util
import io
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory

UI = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/asahi/minime-appearance"))


class AppearanceTest(unittest.TestCase):
    def test_margins_and_colors(self):
        for name, colors in UI['COLORS'].items():
            with self.subTest(name=name):
                cfg = configparser.ConfigParser()
                cfg.read_string("[General]\n" + UI["theme"](name, 5))
                self.assertEqual(cfg["General"]["SupportedScale"], "2")
                for panel in ("InputPanel", "Menu"):
                    self.assertEqual(cfg[panel]["HighlightCandidateColor"], colors[5])
                    self.assertEqual(cfg[panel + "/Background"]["Color"], colors[0])
                    self.assertEqual(cfg[panel + "/Highlight"]["Color"], colors[4])
                    for edge in ("Top", "Left", "Bottom", "Right"):
                        inset = (cfg[panel + "/ContentMargin"].getint(edge)
                                 + cfg[panel + "/TextMargin"].getint(edge)
                                 - cfg[panel + "/Highlight/Margin"].getint(edge)
                                 - UI["SHADOW"])
                        self.assertEqual(inset * 1.75, 7)
                    self.assertEqual(cfg[panel + "/Highlight/Margin"].getint('Top'), 1)

    def test_font_changes_preserve_user_options(self):
        start = '# keep\nFont="Noto Sans CJK SC 11"\nMenuFont=Sans 12\nTheme=local\n[Other]\nFont=Mono 8\n'
        result = UI["configure"](start, False, 14)
        self.assertIn("Theme=local", result)
        self.assertIn("Font=Noto Sans CJK SC 14", result)
        self.assertIn("MenuFont=Sans 14", result)
        self.assertIn("[Other]\nFont=Mono 8", result)
        self.assertEqual(result, UI["configure"](result, False, 14))
        fresh = UI["configure"]("", True, None)
        for setting in ["UseDarkTheme=True", "UseAccentColor=False", "EnableFractionalScale=True",
                        "ForceWaylandDPI=0", "Font=Noto Sans CJK SC 12"]:
            self.assertIn(setting, fresh)
        self.assertEqual(UI['configure'](fresh, True, None), fresh)

    def test_breeze_square_corners(self):
        with TemporaryDirectory() as home:
            (Path(home) / "breezerc").write_text("[Common]\nRoundedCorners=false\n")
            with patch.dict(UI['radius'].__globals__, CONFIG=Path(home)):
                self.assertEqual(UI["radius"](), 0)

    @unittest.skipUnless(importlib.util.find_spec('cairo'), "requires pycairo")
    def test_panel_and_selection_corner_masks(self):
        import cairo
        for name, palette in UI['COLORS'].items():
            for scale in (1, 2):
                for radius in (0, 5, 7):
                    with self.subTest(name=name, scale=scale, radius=radius):
                        def corner(kind):
                            data = UI["paint"](kind, scale, radius, palette, 24)
                            image = cairo.ImageSurface.create_from_png(io.BytesIO(data))
                            if kind == 'selected':
                                self.assertEqual(image.get_height(), 26 * scale)
                            offset = UI['SHADOW'] * scale if kind == 'panel' else 0
                            return [int.from_bytes(image.get_data()[i:i+4], 'little') >> 24 >= 128
                                    for y in range(offset, offset + 8 * scale)
                                    for x in range(offset, offset + 8 * scale)
                                    for i in [y * image.get_stride() + x * 4]]
                        a, b = corner("panel"), corner("selected")
                        self.assertEqual(a[0], radius == 0)
                        self.assertEqual(b[0], radius == 0)
                        # The outside stroke is composited over a soft shadow.
                        self.assertLessEqual(sum(x != y for x, y in zip(a, b)), 2 * scale)


if __name__ == "__main__":
    unittest.main()
