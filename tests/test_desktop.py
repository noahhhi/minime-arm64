"""Offline deployment tests. No live display, service manager or engine."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/asahi"


class DesktopTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name) / "home with spaces"
        self.home.mkdir()
        self.cfg = self.home / ".config"
        self.units = self.cfg / "systemd/user"
        self.units.mkdir(parents=True)
        self.tool = SCRIPTS / "minime-desktop"
        self.env = {"HOME": str(self.home), "PATH": os.defpath, "XDG_CURRENT_DESKTOP": "KDE"}
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        (self.bin / "minime-appearance").write_text("#!/bin/sh\nexit 0\n")
        (self.bin / "minime-appearance").chmod(0o755)
        plugin = self.home / ".local/lib/fcitx5/libminime.so"
        plugin.parent.mkdir(parents=True)
        plugin.touch()
        desktop = self.home / ".local/share/applications/org.fcitx.Fcitx5.Asahi.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text("Exec=env FCITX_ADDON_DIRS=example fcitx5\n")
        self.profile = self.cfg / "fcitx5/profile"
        self.profile.parent.mkdir()
        self.profile.write_text(
            "[Groups/0]\nName=Default\nDefaultIM=pinyin\n[Groups/0/Items/0]\nName=pinyin\n"
        )

    def call(self, action, check=True):
        return subprocess.run(
            [self.tool, action], env=self.env, check=check, capture_output=True, text=True, timeout=8
        )

    def test_duplicate_repair_and_rollback(self):
        old = self.profile.read_bytes()
        self.call("repair")
        self.assertIn("Name=pinyin", self.profile.read_text())
        self.assertEqual(self.profile.read_text().count("Name=minime"), 1)
        self.assertIn("0 changed files", self.call("repair").stdout)
        for session, expected in [("wayland", "unset unset @im=fcitx"), ("x11", "fcitx fcitx old")]:
            env = dict(
                self.env,
                XDG_SESSION_TYPE=session,
                QT_IM_MODULE="fcitx",
                GTK_IM_MODULE="fcitx",
                XMODIFIERS="old",
            )
            result = subprocess.check_output(
                [
                    "sh",
                    "-c",
                    '. "$HOME/.zprofile"; echo "${QT_IM_MODULE-unset} ${GTK_IM_MODULE-unset} $XMODIFIERS"',
                ],
                env=env,
                text=True,
            )
            self.assertEqual(result.strip(), expected)
        self.call("rollback")
        self.assertEqual(self.profile.read_bytes(), old)
        self.assertFalse((self.home / ".zprofile").exists())
        self.assertFalse((self.cfg / "kwinrc").exists())

    def test_existing_kylin_engine(self):
        native = self.units / "minime-kylin.service"
        native.write_text("native")
        self.assertEqual(self.call("platform").stdout.strip(), "kylin")
        self.call("repair")
        self.assertEqual((self.units / "minime-engined.service").resolve(), native)
        self.call("uninstall")
        self.assertFalse((self.units / "minime-engined.service").is_symlink())
        self.assertEqual(native.read_text(), "native")

    def test_failure_restores_files(self):
        (self.cfg / "kwinrc").write_text("[Wayland]\nInputMethod=other.desktop\n")
        self.assertNotEqual(self.call("repair", False).returncode, 0)
        self.assertFalse((self.home / ".zprofile").exists())
        self.assertIn("other.desktop", (self.cfg / "kwinrc").read_text())

    def test_preserve_later_changes(self):
        self.call("repair")
        for p in [self.home / ".zprofile", self.cfg / "kwinrc"]:
            with p.open("a") as f:
                f.write("# later\n")
        self.call("rollback")
        self.assertEqual((self.home / ".zprofile").read_text().strip(), "# later")
        self.assertIn("# later", (self.cfg / "kwinrc").read_text())


if __name__ == "__main__":
    unittest.main()
