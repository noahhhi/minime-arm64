"""No live user profile, input method or display is needed for these tests."""
import configparser
import importlib.util
import io
import math
import os
import runpy
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

UI = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/asahi/minime-appearance"))


class AppearanceTest(unittest.TestCase):
    def test_margins_and_colors(self):
        for name, colors in UI['COLORS'].items():
            with self.subTest(name=name):
                cfg = configparser.ConfigParser()
                cfg.read_string(UI["theme"](name, UI["concentric"](5, 10)))
                self.assertEqual(cfg["SupportedScale"]["Value"], "2")
                for panel in ("InputPanel", "Menu"):
                    self.assertEqual(cfg[panel]["HighlightCandidateColor"], colors[5])
                    self.assertEqual(cfg[panel + "/Background"]["Color"], colors[0])
                    self.assertEqual(cfg[panel + "/Highlight"]["Color"], colors[4])
                    for edge in ("Top", "Left", "Bottom", "Right"):
                        click = cfg.getint(panel + "/Highlight/HighlightClickMargin", edge, fallback=0)
                        self.assertEqual(click, 2 if panel == "InputPanel" else 0)
                        visible = cfg[panel + "/Highlight/Margin"].getint(edge) - click
                        self.assertEqual(visible, 1 if edge in ("Top", "Bottom") else 5)
                        inset = (cfg[panel + "/ContentMargin"].getint(edge)
                                 + cfg[panel + "/TextMargin"].getint(edge)
                                 - visible - UI["SHADOW"])
                        self.assertEqual(inset, 5)

    @unittest.skipUnless(importlib.util.find_spec("gi"), "requires PyGObject")
    def test_gtk_client_side_theme(self):
        from gi.repository import GLib
        for name, colors in UI["COLORS"].items():
            with self.subTest(name=name):
                raw = UI["theme"](name, UI["concentric"](5, 10))
                keyfile = GLib.KeyFile()
                keyfile.load_from_data(raw, len(raw.encode()), GLib.KeyFileFlags.NONE)
                self.assertEqual(keyfile.get_integer("SupportedScale", "Value"), 2)
                self.assertEqual(keyfile.get_string("InputPanel/Background", "Image"), "panel.png")
                self.assertEqual(keyfile.get_string("InputPanel/Highlight", "Color"), colors[4])
                self.assertEqual(keyfile.get_integer("InputPanel/Highlight/HighlightClickMargin", "Top"), 2)

    def test_fractional_highlight_slices(self):
        cfg = configparser.ConfigParser()
        cfg.read_string(UI["theme"]("dawn", UI["concentric"](5, 10)))
        margin = cfg["InputPanel/Highlight/Margin"]
        # Fcitx paintTile floors outer edges and ceils inner edges on
        # the leading side. Exercise all phases of the 7/4 pixel grid.
        for offset in range(4):
            for edge, pixels in (("Left", 13), ("Right", 13), ("Top", 6), ("Bottom", 6)):
                width = margin.getint(edge)
                start = offset if edge in ("Left", "Top") else -offset
                actual = math.ceil((start + width) * 1.75) - math.floor(start * 1.75)
                self.assertEqual(actual, pixels)
                if edge in ("Top", "Bottom"):
                    self.assertEqual(actual, width * 2)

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

    def test_niri_corners(self):
        read = UI['niri_corners']
        self.assertEqual(read("window-rule { geometry-corner-radius 0; }")[:2], (0, 0))
        self.assertEqual(read("window-rule { geometry-corner-radius 99; }"), (10, 5, 5))
        self.assertEqual(read("""
        window-rule {
            geometry-corner-radius 12
        }
        // window-rule { geometry-corner-radius 4; }
        /* window-rule { geometry-corner-radius 3; } */
        window-rule { match app-id=r#"^music$"#; geometry-corner-radius 0; }
        window-rule { exclude is-floating=true; geometry-corner-radius 2; }
        """), (12, 6, 6))

    def test_niri_without_kde(self):
        with TemporaryDirectory() as home:
            path = Path(home) / "niri/config.kdl"
            path.parent.mkdir()
            path.write_text("window-rule { geometry-corner-radius 8; }")
            with patch.dict(os.environ, XDG_CURRENT_DESKTOP="niri:GNOME", NIRI_CONFIG=""), \
                    patch.dict(UI["system_corners"].__globals__, CONFIG=Path(home)):
                self.assertEqual(UI["system_corners"](), (8, 4, 4))

    @patch.dict(os.environ, XDG_CURRENT_DESKTOP="KDE", XDG_SESSION_DESKTOP="KDE")
    def test_breeze_square_corners(self):
        with TemporaryDirectory() as home:
            (Path(home) / "breezerc").write_text("[Common]\nRoundedCorners=false\n")
            with patch.dict(UI['system_corners'].__globals__, CONFIG=Path(home)):
                self.assertEqual(UI["system_corners"]()[:2], (0, 0))

    def test_qml_runner_without_pyside(self):
        with patch("shutil.which", return_value="/usr/bin/qml-qt6"), patch("subprocess.run") as run:
            run.side_effect = [subprocess.CompletedProcess([], 1, "", "Breeze unavailable"),
                               subprocess.CompletedProcess([], 0, "", "MINIME_METRICS 5 9\n")]
            self.assertEqual(UI["command_corners"](), (9, 5, 4))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.kwargs["env"]["QT_QPA_PLATFORM"], "offscreen")

    def test_system_radii_and_fallback(self):
        corners = UI["concentric"]
        self.assertEqual(corners(5, 10), (10, 5, 5))
        self.assertEqual(corners(5, spacing=4), (9, 5, 4))
        self.assertEqual(corners(4.5, 8.5), (8.5, 4.5, 4))
        self.assertEqual(corners(0, 10), (0, 0, 4))
        for invalid in (math.nan, -1, math.inf, 55):
            with self.assertRaises(ValueError):
                corners(invalid)

    @unittest.skipUnless(importlib.util.find_spec("cairo"), "requires pycairo")
    def test_different_menu_height_and_idempotent_refresh(self):
        import cairo
        with TemporaryDirectory() as directory:
            root = Path(directory)
            state, themes = root / "state", root / "themes"
            with patch.dict(UI["refresh"].__globals__, APPEARANCE=state, THEMES=themes,
                            font_height=lambda _, key="Font": 24 if key == "Font" else 30):
                corners = UI["concentric"](5, 10)
                self.assertTrue(UI["refresh"](corners, ""))
                self.assertFalse(UI["refresh"](corners, ""))
                self.assertEqual(UI["cached_radius"](), 5)
                self.assertEqual(UI["cached_radius"]("panel-radius"), 10)
                for name in UI["COLORS"]:
                    path = themes / (UI["PREFIX"] + name)
                    cfg = configparser.ConfigParser()
                    cfg.read_string((path / "theme.conf").read_text())
                    for group, height in (("InputPanel", 30), ("Menu", 32)):
                        png = cfg[group + "/Highlight"]["Image"]
                        for suffix, scale in (("", 1), ("@2x", 2)):
                            image = path / png.replace(".png", suffix + ".png")
                            self.assertEqual(cairo.ImageSurface.create_from_png(str(image)).get_height(),
                                             height * scale)

    @unittest.skipUnless(importlib.util.find_spec("cairo"), "requires pycairo")
    def test_concentric_corner_masks(self):
        import cairo
        for small, large in ((0, 0), (5, 10), (4.5, 8.5), (7, 12)):
            corners = UI["concentric"](small, large)
            pad, x, y = UI["geometry"](corners)
            outer_slice = UI["panel_slice"](corners)
            self.assertGreater(outer_slice, UI["SHADOW"] + large)
            self.assertGreaterEqual(x, small)
            self.assertEqual(y, 1)
            for scale in (1, 2):
                for name, palette in UI["COLORS"].items():
                    with self.subTest(name=name, scale=scale, radius=small):
                        centre = (UI["SHADOW"] + large) * scale
                        for kind, inset, radius in (("panel", 0, large),
                                                    ("selected", pad + 2 - UI["HIGHLIGHT_PAD"], small),
                                                    ("menu-selected", pad + 2, small)):
                            png = UI["paint"](kind, scale, corners, palette, 24)
                            im = cairo.ImageSurface.create_from_png(io.BytesIO(png))
                            if kind == "panel":
                                self.assertGreater(im.get_width(), 2 * outer_slice * scale)
                            else:
                                rim = UI["HIGHLIGHT_PAD"] if kind == "selected" else 0
                                self.assertEqual(im.get_height(), (26 + 2 * rim) * scale)
                                xmid = im.get_width() // 2
                                opaque = [y for y in range(im.get_height())
                                          if im.get_data()[y * im.get_stride() + xmid * 4 + 3] >= 128]
                                self.assertEqual(opaque, list(range(rim * scale, (26 + rim) * scale)))
                            # Both arcs must lie on circles with the same centre.
                            # Ignore subpixel coverage and the translucent shadow.
                            data = im.get_data()
                            for yy in range(math.ceil(centre - inset * scale) + 1):
                                for xx in range(math.ceil(centre - inset * scale) + 1):
                                    offset = yy * im.get_stride() + xx * 4
                                    alpha = int.from_bytes(data[offset:offset + 4], "little") >> 24
                                    d = centre - inset * scale - .5
                                    delta = math.hypot(max(0, d - xx), max(0, d - yy)) - radius * scale
                                    if abs(delta) > .55:
                                        self.assertEqual(alpha >= 128, delta < 0)
                            if radius == 0:
                                a = (UI["SHADOW"] if kind == "panel" else rim) * scale
                                self.assertGreaterEqual(data[a * im.get_stride() + a * 4 + 3], 128)


if __name__ == "__main__":
    unittest.main()
