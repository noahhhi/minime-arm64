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

    def call(self, action, check=True, args=()):
        return subprocess.run(
            [self.tool, action, *args],
            env=self.env,
            check=check,
            capture_output=True,
            text=True,
            timeout=8,
        )

    def simulate_login(self, desktop, session="wayland", running=False):
        # Never execute Fcitx or inspect the host's process list from a test.
        script = (self.home / ".local/libexec/fcitx5-session-start").read_text()
        script = script.replace(
            'exec /usr/bin/fcitx5 "$@"',
            'echo "${FCITX_ADDON_DIRS-unset} ${QT_IM_MODULE-unset} ${GTK_IM_MODULE-unset}"; exit 0',
        )
        pgrep = self.bin / "pgrep"
        pgrep.write_text("#!/bin/sh\nexit " + ("0" if running else "1") + "\n")
        pgrep.chmod(0o755)
        env = dict(
            self.env,
            XDG_CURRENT_DESKTOP=desktop,
            XDG_SESSION_TYPE=session,
            GTK_IM_MODULE="fcitx",
            QT_IM_MODULE="fcitx",
            PATH=f"{self.bin}:{os.defpath}",
        )
        return subprocess.check_output(["sh", "-c", script], env=env, text=True).strip()

    def test_niri_preserves_mixed_desktop_settings_and_loads_plugin(self):
        self.env["XDG_CURRENT_DESKTOP"] = "niri:GNOME"
        desktop = self.home / ".local/share/applications/org.fcitx.Fcitx5.Asahi.desktop"
        paths = f"{self.home}/.local/lib/fcitx5:/usr/lib/aarch64-linux-gnu/fcitx5"
        desktop.write_text(f'Exec=/usr/bin/env "FCITX_ADDON_DIRS={paths}" /usr/bin/fcitx5\n')
        profile = (
            "[Groups/0]\nDefault Layout=us\nDefaultIM=minime\n[Groups/0/Items/0]\nName=minime\n"
        )
        existing = {
            self.cfg / "kwinrc": "[Wayland]\nInputMethod=other.desktop\n",
            self.home / ".profile": "export MY_CONFIG=1\n",
            self.cfg / "niri/config.kdl": 'spawn-at-startup "fcitx5-config-qt"\n',
            self.units / "niri.service.d/20-local.conf": "[Service]\nEnvironment=KEEP=1\n",
            self.profile: profile,
        }
        for path, text in existing.items():
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(text)
        self.call("repair")
        for path, text in existing.items():
            self.assertEqual(path.read_text(), text)
        self.assertFalse((self.home / ".zprofile").exists())
        dropin = self.units / "niri.service.d/90-minime.conf"
        self.assertIn("%h/.local/lib/fcitx5:/usr/lib/aarch64-linux-gnu/fcitx5", dropin.read_text())
        self.assertIn("0 changed files", self.call("repair").stdout)
        self.assertEqual(self.simulate_login("niri:GNOME"), paths + " unset unset")
        self.assertEqual(self.simulate_login("Niri", running=True), "")
        self.assertEqual(self.simulate_login("KDE"), "")
        self.assertEqual(self.simulate_login("KDE", session="x11"), "unset fcitx fcitx")
        self.assertEqual(self.simulate_login("GNOME"), "unset fcitx fcitx")
        self.call("rollback")
        self.assertFalse(dropin.exists())
        self.assertFalse((self.cfg / "autostart/org.fcitx.Fcitx5.desktop").exists())
        for path, text in existing.items():
            self.assertEqual(path.read_text(), text)

    def test_niri_existing_startup_and_profile(self):
        self.env["XDG_CURRENT_DESKTOP"] = "niri"
        config = self.cfg / "niri/config.kdl"
        config.parent.mkdir()
        config.write_text('spawn-at-startup "/usr/bin/fcitx5" "-d"\n')
        self.call("repair")
        self.assertIn("DefaultIM=pinyin", self.profile.read_text())
        self.assertIn("Name=minime", self.profile.read_text())
        self.assertEqual(self.simulate_login("niri"), "")
        self.assertEqual(config.read_text(), 'spawn-at-startup "/usr/bin/fcitx5" "-d"\n')
        self.assertFalse((self.cfg / "kwinrc").exists())

    def test_niri_automatic_install_and_doctor(self):
        self.env["XDG_SESSION_DESKTOP"] = "niri"
        self.env.pop("XDG_CURRENT_DESKTOP")
        self.profile.unlink()
        manifest = self.home / "manifest"
        manifest.write_bytes(b"")
        self.call("apply", args=("--manifest", manifest, "--desktop"))
        self.assertIn("Default Layout=us", self.profile.read_text())
        self.assertIn("DefaultIM=minime", self.profile.read_text())
        self.assertEqual(self.profile.read_text().count("/Items/"), 1)
        self.assertNotIn("keyboard-us", self.profile.read_text())
        # A complete offline check, with only synthetic assets.
        (self.home / ".local/lib/fcitx5/libminime.so").write_bytes(
            b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0"
        )
        fc = self.home / ".local/share/fcitx5"
        (fc / "addon").mkdir(parents=True)
        (fc / "addon/minime.conf").write_text("Version=0.2.3\n")
        (self.units / "minime-engined.service").touch()
        ui = self.cfg / "fcitx5/conf/classicui.conf"
        ui.parent.mkdir(exist_ok=True)
        ui.write_text(
            "EnableFractionalScale=True\nTheme=minime-rose-pine-dawn\nDarkTheme=minime-rose-pine-moon\n"
        )
        for variant in ("dawn", "moon"):
            theme = fc / f"themes/minime-rose-pine-{variant}"
            theme.mkdir(parents=True)
            (theme / "theme.conf").write_text("[SupportedScale]\n")
            (theme / "panel@2x.png").touch()
            (theme / "selected@2x.png").touch()
        report = self.call("doctor").stdout
        self.assertIn("OK Niri session environment", report)
        self.assertNotIn("KWin", report)
        self.assertNotIn("Login hook", report)
        (self.home / ".local/libexec/fcitx5-session-start").write_text("# broken\n")
        self.assertIn("CHECK Autostart guard", self.call("doctor", False).stdout)
        self.call("repair", args=("--desktop", "niri"))
        self.call("doctor")

    def test_kde_and_niri_coexist(self):
        self.call("repair")
        kwin = (self.cfg / "kwinrc").read_bytes()
        self.call("repair", args=("--desktop", "niri"))
        self.assertIn("0 changed files", self.call("repair").stdout)
        self.assertEqual((self.cfg / "kwinrc").read_bytes(), kwin)
        self.assertIn("/.local/lib/fcitx5:", self.simulate_login("niri"))
        self.assertEqual(self.simulate_login("KDE"), "")
        self.call("uninstall")
        self.assertFalse((self.cfg / "kwinrc").exists())
        self.assertFalse((self.units / "niri.service.d/90-minime.conf").exists())

    def test_niri_wayland_autodetect_and_existing_environment(self):
        # Isolate the live-session detection path from systemctl and busctl.
        self.env.update(XDG_CURRENT_DESKTOP="niri", XDG_SESSION_TYPE="wayland", PATH=str(self.bin))
        (self.home / ".local/share/applications/org.fcitx.Fcitx5.Asahi.desktop").unlink()
        other = self.units / "niri.service.d/20-local.conf"
        other.parent.mkdir()
        setting = '"FCITX_ADDON_DIRS=%h/.local/lib/fcitx5:/usr/lib64/fcitx5"\n'
        original = (
            "[Service]\nEnvironment="
            + setting
            + "UnsetEnvironment=GTK_IM_MODULE QT_IM_MODULE\n"
            + "ExecStartPre=/usr/bin/systemctl --user set-environment "
            + setting
        )
        other.write_text(original)
        manifest = self.home / "manifest"
        manifest.write_bytes(b"")
        self.call("apply", args=("--manifest", manifest))
        self.assertEqual(other.read_text(), original)
        self.assertFalse((other.parent / "90-minime.conf").exists())
        self.assertFalse((self.cfg / "kwinrc").exists())
        self.assertIn("Name=minime", self.profile.read_text())
        self.assertIn("/.local/lib/fcitx5:", self.simulate_login("niri"))
        del self.env["XDG_CURRENT_DESKTOP"]
        del self.env["XDG_SESSION_TYPE"]
        self.assertIn("0 changed files", self.call("repair").stdout)
        self.assertIn("OK Niri session environment", self.call("doctor", False).stdout)

    def test_other_desktop_and_custom_autostart(self):
        self.env["XDG_CURRENT_DESKTOP"] = "GNOME"
        self.assertNotEqual(self.call("repair", False).returncode, 0)
        self.assertFalse((self.cfg / "kwinrc").exists())
        auto = self.cfg / "autostart/org.fcitx.Fcitx5.desktop"
        auto.parent.mkdir()
        original = "[Desktop Entry]\nExec=/opt/fcitx-wrapper\n"
        auto.write_text(original)
        self.call("repair", args=("--desktop", "niri"))
        self.assertEqual(auto.read_text(), original)
        self.assertFalse((self.home / ".local/libexec/fcitx5-session-start").exists())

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
