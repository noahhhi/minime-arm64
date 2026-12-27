"""Offline tests of the ARM64 asset installers. No APK, SDK, or live profile."""

import hashlib
import importlib.util
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/arm64"
SPEC = importlib.util.spec_from_file_location(
    "fetch_android", SCRIPTS / "fetch-android.py"
)
fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetch)


class Arm64FetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "isolated home"
        self.home.mkdir()
        self.apk = self.home / "fixture.apk"
        self.out = self.home / "Android engine"
        self.env = {
            "HOME": str(self.home),
            "TMPDIR": str(self.home),
            "PATH": os.defpath,
        }

    def fixture(self, extra=None, omit=None):
        with zipfile.ZipFile(self.apk, "w", zipfile.ZIP_DEFLATED) as z:
            for lib in fetch.LIBRARIES - {omit}:
                z.writestr(fetch.ARM64 + lib, b"\x7fELF" + lib.encode())
            z.writestr(fetch.ASSETS + "index.json", b"{}")
            z.writestr(fetch.ASSETS + "bwcn.bin", b"words\x00")
            z.writestr("assets/other/private", b"skip")
            z.writestr(fetch.ARM64 + "libwxhld_jni.so", b"skip")
            z.writestr("lib/x86_64/libwxhld.so", b"skip")
            if extra is not None:
                z.writestr(extra, b"extra")
        return patch.object(
            fetch, "APK_SHA256", hashlib.sha256(self.apk.read_bytes()).hexdigest()
        )

    def test_original_files_only(self):
        with self.fixture():
            fetch.fetch(self.out, self.apk)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"BuildIn", "lib"})
        self.assertEqual(
            {p.name for p in (self.out / "lib").iterdir()}, fetch.LIBRARIES
        )
        for lib in fetch.LIBRARIES:
            self.assertEqual(
                (self.out / "lib" / lib).read_bytes(), b"\x7fELF" + lib.encode()
            )
        self.assertEqual((self.out / "BuildIn/bwcn.bin").read_bytes(), b"words\x00")

    def test_streamed_download(self):
        with self.fixture(), patch.object(fetch, "CHUNK", 23):
            payload = io.BytesIO(self.apk.read_bytes())
            with patch.object(
                fetch.urllib.request, "urlopen", return_value=payload
            ) as request:
                fetch.fetch(self.out)
            request.assert_called_once_with(fetch.APK_URL, timeout=60)
        self.assertEqual(set(self.home.iterdir()), {self.apk, self.out})

    def test_invalid_or_missing_members_never_published(self):
        link = zipfile.ZipInfo(fetch.ASSETS + "link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for bad in (
            "../escape",
            "/absolute",
            "x/../../escape",
            r"..\escape",
            link,
            None,
        ):
            with self.subTest(bad=bad):
                member = fetch.ASSETS + bad if isinstance(bad, str) else bad
                omit = "libwxhld.so" if bad is None else None
                with self.fixture(member, omit), self.assertRaises(ValueError):
                    fetch.fetch(self.out, self.apk)
                self.assertEqual(list(self.home.iterdir()), [self.apk])

    def test_no_replace_and_no_download_on_existing_path(self):
        self.out.symlink_to(self.home / "missing")
        with (
            patch.object(fetch, "download") as download,
            self.assertRaises(FileExistsError),
        ):
            fetch.fetch(self.out)
        download.assert_not_called()
        self.assertTrue(self.out.is_symlink())
        self.out.unlink()
        self.out.mkdir()
        stage = self.home / "ready"
        stage.mkdir()
        with self.assertRaises(FileExistsError):
            fetch.publish(stage, self.out)
        self.assertTrue(stage.is_dir())

    def test_cli_rejects_unverified_files(self):
        self.apk.write_bytes(b"untrusted")
        for cmd in (
            [sys.executable, "-I", SCRIPTS / "fetch-android.py"],
            ["bash", SCRIPTS / "extract-bionic16.sh"],
        ):
            with self.subTest(cmd=cmd):
                result = subprocess.run(
                    [*cmd, self.out, self.apk],
                    env=self.env,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SHA-256", result.stderr)
                self.assertEqual(list(self.home.iterdir()), [self.apk])


if __name__ == "__main__":
    unittest.main()
