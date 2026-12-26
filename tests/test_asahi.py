"""Offline tests for the Asahi launcher. No KVM, FEX, systemd or vendor files."""

import asyncio
import importlib.util
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ASAHI = Path(__file__).resolve().parents[1] / "scripts/asahi"
spec = importlib.util.spec_from_file_location("relay", ASAHI / "vsock-relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


def executable(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    path.chmod(0o755)
    return path


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / "test home"
        self.config = root / "test config"
        self.bundle = self.home / ".local/libexec/minime-asahi"
        self.unit = self.config / "systemd/user/minime-engined.service"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config), "PATH": os.defpath}
        # Only the ELF ident and machine fields are read. These cannot execute.
        header = b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\0"
        self.engine = executable(root / "engine file", header)
        self.rootfs = root / "x86 tree"
        self.loader = executable(self.rootfs / "usr/lib64/ld-linux-x86-64.so.2", header)
        (self.rootfs / "lib64").symlink_to("usr/lib64")

    def install(self, check=True):
        return subprocess.run(
            [ASAHI / "install.sh", "--engine", self.engine, "--rootfs", self.rootfs],
            env=self.env, capture_output=True, text=True, check=check, timeout=5,
        )

    def test_install_upgrade_and_preserve_user_unit(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("previous unit")
        self.install()
        self.assertEqual((self.unit.parent / "minime-engined.service.~1~").read_text(), "previous unit")
        self.assertIn("ExecStart=%h/.local/libexec/minime-asahi/run.sh", self.unit.read_text())
        self.assertFalse((self.home / ".config").exists())
        for name in ("engine-guest", "run.sh", "vsock-relay.py", "minime-engined"):
            self.assertTrue(os.access(self.bundle / name, os.X_OK))
        self.assertTrue((self.bundle / "x86_64/lib64").is_symlink())
        self.assertFalse(list(self.bundle.rglob("*.dll")))
        self.engine.write_bytes(self.engine.read_bytes() + b"update")
        self.install()
        self.assertEqual((self.bundle / "minime-engined").read_bytes(), self.engine.read_bytes())
        self.assertEqual(len(list(self.unit.parent.iterdir())), 2)

    def test_engine_rollback_and_uninstall(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("old unit")
        self.install()
        first = self.engine.read_bytes()
        self.engine.write_bytes(first + b"new")
        self.install()
        subprocess.run([ASAHI / "install.sh", "--rollback"], env=self.env, check=True, capture_output=True)
        self.assertEqual((self.bundle / "minime-engined").read_bytes(), first)
        subprocess.run([ASAHI / "install.sh", "--uninstall"], env=self.env, check=True, capture_output=True)
        self.assertFalse(self.bundle.exists())
        self.assertEqual(self.unit.read_text(), "old unit")

    def test_reject_wrong_architecture_and_missing_loader(self):
        self.install()
        original = (self.bundle / "minime-engined").read_bytes()
        self.engine.write_bytes(original[:-2] + b"\xb7\0")  # AArch64
        self.assertNotEqual(self.install(check=False).returncode, 0)
        self.engine.write_bytes(original)
        self.loader.unlink()
        self.assertNotEqual(self.install(check=False).returncode, 0)
        self.assertEqual((self.bundle / "minime-engined").read_bytes(), original)

    def test_host_install_is_separate_and_checks_architecture(self):
        artifacts = self.home.parent / 'arm64 binaries'
        plugins = self.home.parent / 'fcitx plugins'
        executable(plugins / 'libdbus.so', b'')
        env = dict(self.env, FCITX_SYSTEM_ADDONS=str(plugins))
        command = [ASAHI / 'install-host.sh', artifacts]
        header = self.engine.read_bytes()
        for name in ('libminime.so', 'minime-netd', 'minime-settings'):
            executable(artifacts / name, header[:-2] + b'\xb7\0')
        (artifacts / 'minime-settings').write_bytes(header)
        result = subprocess.run(command, env=env, capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.home.exists())
        (artifacts / 'minime-settings').write_bytes(header[:-2] + b'\xb7\0')
        for _ in range(2):
            subprocess.run(command, env=env, capture_output=True, check=True, timeout=5)
        data = self.home / '.local/share'
        self.assertTrue((data / 'fcitx5/inputmethod/minime.conf').is_file())
        self.assertTrue((self.home / '.local/lib/fcitx5/libminime.so').is_file())
        self.assertTrue((self.unit.parent / 'minime-netd.service').is_file())
        self.assertFalse(self.unit.exists())
        self.assertFalse((self.config / 'fcitx5/conf/minime.conf').exists())
        self.assertIn('minime-settings" --show-code', (data / 'applications/minime-pair.desktop').read_text())
        self.assertFalse(list(self.home.rglob('*.~1~')))

    def test_missing_bundle_stops_before_launch(self):
        env = dict(self.env, XDG_RUNTIME_DIR=str(self.home), MINIME_ASAHI_BUNDLE=str(self.bundle))
        result = subprocess.run([ASAHI / "run.sh"], env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"minime-engined", result.stderr)


async def exchange(path, data):
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            writer.write(data)
            await writer.drain()
            writer.write_eof()
            return await reader.read()
        finally:
            await relay.close(writer)


def echo(prefix):
    async def handle(reader, writer):
        try:
            data = await reader.read()
            if data:  # A competing launcher may only probe the live listener.
                writer.write(prefix + data)
                await writer.drain()
        finally:
            await relay.close(writer)
    return handle


class RelayTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        self.forwarding = self.runtime / "krun/socket"
        self.forwarding.mkdir(parents=True)
        self.public = self.runtime / "minime"
        self.guest = self.runtime / "guest"
        self.guest.mkdir()

        # Simulate muvm's VSOCK mapping. All other streams and sockets are real.
        async def open_vsock(port):
            return await asyncio.open_unix_connection(self.forwarding / f"port-{port}")

        self.enterContext(patch.object(relay, "open_vsock", open_vsock))

    async def test_parallel_engine_and_control_with_reuse(self):
        async with (relay.host_sockets(self.runtime, self.forwarding),
                    relay.listener(self.guest / "engine.sock", echo(b"engine:")),
                    relay.listener(self.guest / "ctl.sock", echo(b"ctl:")),
                    asyncio.TaskGroup() as group):
            self.assertEqual(self.public.stat().st_mode & 0o777, 0o700)
            workers = [group.create_task(relay.guest_worker(self.guest)) for _ in range(2)]
            try:
                data = bytes(range(256)) * 1024
                for _ in range(2):
                    replies = await asyncio.gather(exchange(self.public / "engine.sock", data),
                                                   exchange(self.public / "ctl.sock", b"test\n"))
                    self.assertEqual(replies, [b"engine:" + data, b"ctl:test\n"])
            finally:
                for worker in workers:
                    worker.cancel()
        self.assertFalse((self.public / "engine.sock").exists())
        self.assertFalse((self.public / "ctl.sock").exists())

    async def test_guest_to_host_netd_missing_then_restarted(self):
        path = self.guest / relay.NETD
        async with (relay.host_sockets(self.runtime, self.forwarding),
                    relay.listener(path, relay.guest_netd)):
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            finally:
                await relay.close(writer)
            for version in (b"one", b"two"):
                async with relay.listener(self.runtime / relay.NETD, echo(version)):
                    data = b"\0\xff" * 131072
                    self.assertEqual(await exchange(path, data), version + data)

    async def test_live_socket_is_preserved_and_stale_socket_replaced(self):
        self.public.mkdir()
        path = self.public / "engine.sock"
        async with relay.listener(path, echo(b"live")):
            with self.assertRaisesRegex(RuntimeError, "already in use"):
                async with relay.host_sockets(self.runtime, self.forwarding):
                    self.fail("replaced a live socket")
            self.assertEqual(await exchange(path, b"?"), b"live?")
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(path))
        async with relay.host_sockets(self.runtime, self.forwarding):
            self.assertTrue(path.is_socket())
        self.assertFalse(path.exists())

    async def test_shutdown_with_an_idle_client(self):
        async with asyncio.timeout(3):
            async with relay.host_sockets(self.runtime, self.forwarding):
                guest, guest_writer = await relay.open_vsock(relay.ENGINE_PORT)
                client, client_writer = await asyncio.open_unix_connection(self.public / "engine.sock")
                self.assertEqual(await guest.readexactly(1), b"E")
            try:
                self.assertEqual(await client.read(), b"")
                self.assertEqual(await guest.read(), b"")
            finally:
                await relay.close(client_writer)
                await relay.close(guest_writer)

    async def test_refuse_symlink_directory(self):
        self.public.symlink_to(self.guest)
        with self.assertRaisesRegex(RuntimeError, "private"):
            async with relay.host_sockets(self.runtime, self.forwarding):
                self.fail("followed a symlink")

    async def test_guest_startup_failure_cleans_runtime(self):
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime)):
            with self.assertRaisesRegex(RuntimeError, "exited during startup"):
                await asyncio.wait_for(relay.proxy_guest("/bin/false"), 3)
        self.assertFalse(list(self.runtime.glob("minime-guest-*")))

    async def test_host_uses_private_runtime_and_forwards_paths(self):
        stub = executable(self.runtime / "fake muvm", b'''#!/bin/sh
set -eu
test -S "$XDG_RUNTIME_DIR/krun/socket/port-50198"
test -S "$XDG_RUNTIME_DIR/krun/socket/port-50199"
test -z "${DISPLAY:-}"
printf '%s\\n' "$@" > "$HOME/args"
''')
        with patch.dict(os.environ, HOME=str(self.runtime), XDG_RUNTIME_DIR=str(self.runtime),
                        XDG_DATA_HOME="data path", MINIME_ENGINE_DIR="engine path",
                        MINIME_ASAHI_BUNDLE="bundle path", DISPLAY=":1"):
            await asyncio.wait_for(relay.proxy_host("guest launcher", str(stub), None), 3)
        args = (self.runtime / "args").read_text().splitlines()
        for value in ("MINIME_ENGINE_DIR", "MINIME_ASAHI_BUNDLE", "XDG_DATA_HOME", "MINIME_E2E_BACKEND=cpu"):
            self.assertIn(value, args)
        self.assertEqual(args[-2:], ["guest", "guest launcher"])
        self.assertFalse(list(self.runtime.glob("minime-vm-*")))


if __name__ == "__main__":
    unittest.main()
