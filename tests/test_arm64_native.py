"""Offline tests for dual-page ELF validation and reversible native deployment."""

import hashlib
import importlib.util
import os
import runpy
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ARM = Path(__file__).resolve().parents[1] / "scripts/arm64"
runner = runpy.run_path(str(ARM / "minime-arm64"))
spec = importlib.util.spec_from_file_location("deploy_arm", ARM / "deploy.py")
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def elf(align=16384, offset=0, flags=5):
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", header, 18, 183)
    struct.pack_into("<Q", header, 32, 64)
    struct.pack_into("<HH", header, 54, 56, 1)
    return header + struct.pack("<IIQQQQQQ", 1, flags, offset, 0, 0, 64, 64, align)


class NativeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_elf_layout(self):
        f = self.root / "test"
        for alignment in (16384, 65536):
            f.write_bytes(elf(alignment))
            runner["check_elf"](f)
        for data in [b"", elf(4096), elf(offset=16), elf(flags=7), elf(16385)]:
            f.write_bytes(data)
            with self.assertRaises(ValueError):
                runner["check_elf"](f)

    def test_manifest(self):
        items = [
            "minime-engined",
            "test-looper",
            "minime-arm64",
            "engined_test.py",
            "lib/libandroid.so",
            "lib/libwxhld.so",
            "system/bin/linker64",
            "system/lib64/libc.so",
            "BuildIn/index.json",
        ]
        digest = hashlib.sha256(elf()).hexdigest()
        for rel in items:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(elf())
        (self.root / "SHA256SUMS").write_text(
            "".join(f"{digest}  ./{name}\n" for name in items)
        )
        runner["verify"](self.root)
        extra = self.root / "lib/extra.so"
        extra.symlink_to(self.root / "minime-engined")
        with self.assertRaises(ValueError):
            runner["verify"](self.root)
        extra.unlink()
        (self.root / "lib/libwxhld.so").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            runner["verify"](self.root)

    def test_netd_rebind(self):
        source = self.root / "minime-netd-net.sock"
        link = self.root / "minime/arm64-netd.sock"
        relink = runner["link_netd"]
        self.assertFalse(relink(self.root))
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(source))
            s.listen()
            self.assertTrue(relink(self.root))
            self.assertTrue(link.samefile(source))
        self.assertFalse(relink(self.root))
        source.unlink()
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(source))
            s.listen()
            self.assertFalse(link.samefile(source))
            self.assertTrue(relink(self.root))
            self.assertTrue(link.samefile(source))

    def test_private_namespace(self):
        with (
            patch.object(
                os, "uname", return_value=type("U", (), {"machine": "aarch64"})()
            ),
            patch.object(os, "sysconf", return_value=16384),
            patch("shutil.which", return_value="/usr/bin/bwrap"),
        ):
            cmd = runner["command"](
                self.root, self.root / "run", self.root / "data", self.root / "config"
            )
        self.assertIn("--unshare-all", cmd)
        net = self.root / "data/minime/net"
        self.assertEqual(cmd[cmd.index(net) - 1], "--ro-bind")
        self.assertEqual(cmd[cmd.index(net / "migration") - 1], "--bind")
        self.assertNotIn(Path.home(), cmd)
        self.assertNotIn(self.root / "data/minime/userdata", cmd)
        self.assertNotIn(
            self.root / "run", [cmd[i + 1] for i, x in enumerate(cmd) if x == "--bind"]
        )

    def test_failed_activation_restores_both_units(self):
        unit = "minime-kylin.service"
        old = deploy.config(Path("previous"))
        paths = [
            self.root / (u + ".d") / deploy.NAME for u in (unit, "minime-netd.service")
        ]
        for path, data in zip(paths, old, strict=True):
            deploy.replace(path, data)
        calls = []

        def fake_ctl(*args):
            calls.append(args)
            if args == ("start", unit) and calls.count(args) == 1:
                raise RuntimeError("simulated failed start")
            return "active"

        with (
            patch.object(deploy, "UNITS", self.root),
            patch.object(deploy, "ctl", fake_ctl),
            patch.object(deploy, "pressure_guard"),
            patch.object(deploy, "seed_dictionary"),
            patch.object(deploy.subprocess, "run"),
            self.assertRaises(RuntimeError),
        ):
            deploy.switch(unit, Path("new"))
        self.assertEqual(tuple(p.read_bytes() for p in paths), old)
        self.assertEqual(calls[-2:], [("daemon-reload",), ("start", unit)])

    def test_existing_dictionary_never_overwritten(self):
        work = self.root / "userdata-android"
        work.mkdir()
        (self.root / "userdata").mkdir()
        (work / "keep").write_bytes(b"old")
        with (
            patch.object(deploy, "DATA", self.root),
            patch.object(deploy, "transfer") as tx,
        ):
            deploy.seed_dictionary(Path("bundle"))
            tx.assert_not_called()
        self.assertEqual((work / "keep").read_bytes(), b"old")

    def test_user_override_is_not_managed(self):
        f = self.root / "foo.conf"
        f.write_text("[Service]\n")
        with self.assertRaises(ValueError):
            deploy.read_managed(f)


if __name__ == "__main__":
    unittest.main()
