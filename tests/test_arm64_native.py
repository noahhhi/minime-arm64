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

    def test_unified_proportional_policy_disables_memory_high_and_fixed_quotas(self):
        service_cfg, _ = deploy.config(Path("abcdef0123456789abcd"))
        service_text = service_cfg.decode()
        self.assertIn("MemoryLow=0%\nMemoryMax=5%\nMemorySwapMax=3%\n", service_text)
        self.assertNotIn("MemoryHigh", service_text)

        scope_cmd = deploy.DEFAULT_POLICY.transient_scope_cmd("/bin/true")
        self.assertEqual(
            scope_cmd,
            [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "-p",
                "MemoryLow=0%",
                "-p",
                "MemoryMax=5%",
                "-p",
                "MemorySwapMax=2%",
                "/bin/true",
            ],
        )
        self.assertFalse(any("MemoryHigh" in arg for arg in scope_cmd))

        custom_env = {
            "MINIME_ARM64_LOW_PERCENT": "1%",
            "MINIME_ARM64_SERVICE_MAX_PERCENT": "7%",
            "MINIME_ARM64_SERVICE_SWAP_PERCENT": "4%",
            "MINIME_ARM64_TRANSIENT_SWAP_PERCENT": "3%",
        }
        _, policy = deploy.parse_cli(["probe", str(self.root)], environ=custom_env)
        self.assertEqual(policy.transient_max_percent, 7)
        self.assertEqual(policy.effective_min_available_percent, 10)
        self.assertEqual(
            policy.transient_scope_properties(),
            ["MemoryLow=1%", "MemoryMax=7%", "MemorySwapMax=3%"],
        )

        for bad_env in (
            {"MINIME_ARM64_SERVICE_MAX_PERCENT": "384M"},
            {"MINIME_ARM64_TRANSIENT_MAX_PERCENT": "352M"},
            {"MINIME_ARM64_TRANSIENT_SWAP_PERCENT": "96M"},
            {"MINIME_ARM64_MIN_AVAILABLE_PERCENT": "550000K"},
            {
                "MINIME_ARM64_LOW_PERCENT": "8%",
                "MINIME_ARM64_SERVICE_MAX_PERCENT": "5%",
            },
        ):
            with self.subTest(bad_env=bad_env), self.assertRaises(ValueError):
                deploy.MemoryPolicy.from_env(bad_env)

    def test_proportional_overrides_and_rollback(self):
        policy = deploy.MemoryPolicy(service_max_percent=9)
        self.assertEqual(policy.transient_max_percent, policy.service_max_percent)
        _, policy = deploy.parse_cli(
            ["probe", str(self.root), "--service-max-percent", "9%"],
            environ={"MINIME_ARM64_SERVICE_MAX_PERCENT": "7%"},
        )
        self.assertEqual(policy.transient_max_percent, 9)
        forwarded = dict(item.split("=", 1) for item in policy.to_env_assignments())
        self.assertEqual(deploy.MemoryPolicy.from_env(forwarded), policy)
        self.assertEqual(
            policy.effective_min_available_percent, 9 + policy.transient_swap_percent
        )
        _, recovered = deploy.parse_cli(
            ["rollback"], environ={"MINIME_ARM64_LOW_PERCENT": "not-a-percent"}
        )
        self.assertEqual(recovered, deploy.DEFAULT_POLICY)

    def test_pressure_guard_scales_proportionally_across_4k_and_16k(self):
        meminfo = self.root / "meminfo"
        psi = self.root / "pressure"
        psi.write_text(
            "some avg10=1.20 avg60=0.50 avg300=0.10 total=100\nfull avg10=1.00 avg60=0.20 avg300=0.00 total=50\n"
        )

        # 300,000 kB is 7.32% of a 4 GiB host (passes 7% default),
        # but only 1.83% of a 16 GiB host (rejected without any fixed KiB cutoff).
        meminfo.write_text("MemTotal: 4096000 kB\nMemAvailable: 300000 kB\n")
        with patch.object(os, "sysconf", return_value=16384):
            deploy.pressure_guard(meminfo=meminfo, psi=psi)

        meminfo.write_text("MemTotal: 16384000 kB\nMemAvailable: 300000 kB\n")
        with (
            patch.object(os, "sysconf", return_value=16384),
            self.assertRaisesRegex(RuntimeError, "Low available memory"),
        ):
            deploy.pressure_guard(meminfo=meminfo, psi=psi)

        # 4 KiB kernels bypass the 16 KiB precheck as designed.
        with patch.object(os, "sysconf", return_value=4096):
            deploy.pressure_guard(meminfo=meminfo, psi=psi)

        # High full PSI blocks 16 KiB deployment even when memory ratio is sufficient.
        meminfo.write_text("MemTotal: 8000000 kB\nMemAvailable: 2000000 kB\n")
        psi.write_text("full avg10=5.50 avg60=1.00 avg300=0.20 total=1000\n")
        with (
            patch.object(os, "sysconf", return_value=16384),
            self.assertRaisesRegex(RuntimeError, "Memory pressure is high"),
        ):
            deploy.pressure_guard(meminfo=meminfo, psi=psi)

    def test_probe_and_stage_reuse_transient_policy_without_touching_services_or_other_configs(
        self,
    ):
        bundle = self.root / "bundle"
        store = self.root / "store"
        units = self.root / "units"
        other_dropin = units / "minime-engined.service.d/85-user-custom.conf"
        other_dropin.parent.mkdir(parents=True)
        other_dropin.write_text("[Service]\nEnvironment=CUSTOM=1\n")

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
            path = bundle / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(elf())
        (bundle / "SHA256SUMS").write_text(
            "".join(f"{digest}  ./{name}\n" for name in items)
        )
        store.mkdir()

        policy = deploy.MemoryPolicy(
            low_percent=0,
            service_max_percent=6,
            service_swap_percent=4,
            transient_max_percent=4,
            transient_swap_percent=2,
        )
        recorded_runs = []
        exec_calls = []

        with (
            patch.object(deploy, "STORE", store),
            patch.object(deploy, "UNITS", units),
            patch.object(deploy, "pressure_guard"),
            patch.object(
                deploy,
                "ctl",
                side_effect=AssertionError("running service must not be touched"),
            ),
            patch.object(
                deploy.subprocess,
                "run",
                side_effect=lambda cmd, **kw: recorded_runs.append(cmd),
            ),
            patch.object(
                os,
                "execvp",
                side_effect=lambda file, argv: exec_calls.append((file, argv)),
            ),
        ):
            deploy.main(
                [
                    "--transient-max-percent",
                    "4%",
                    "--transient-swap-percent",
                    "2%",
                    "probe",
                    str(bundle),
                ]
            )
            staged = deploy.stage(bundle, policy)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MINIME_ARM64_INSTALL_SCOPE", None)
                try:
                    deploy.main(
                        [
                            "--service-max-percent",
                            "6%",
                            "--transient-max-percent",
                            "4%",
                            "install",
                            str(bundle),
                        ]
                    )
                except AssertionError:
                    pass

        expected_prefix = [
            "systemd-run",
            "--user",
            "--scope",
            "--quiet",
            "-p",
            "MemoryLow=0%",
            "-p",
            "MemoryMax=4%",
            "-p",
            "MemorySwapMax=2%",
        ]
        self.assertEqual(
            recorded_runs[0],
            [*expected_prefix, str(bundle.resolve() / "minime-arm64"), "probe"],
        )
        self.assertEqual(
            recorded_runs[1], [*expected_prefix, str(staged / "minime-arm64"), "probe"]
        )
        self.assertEqual(len(exec_calls), 1)
        self.assertEqual(exec_calls[0][1][:10], expected_prefix)
        self.assertEqual(other_dropin.read_text(), "[Service]\nEnvironment=CUSTOM=1\n")


if __name__ == "__main__":
    unittest.main()
