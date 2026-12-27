#!/usr/bin/env python3
"""Extract the original ARM64 libraries and dictionaries from WeType 3.5.4."""

import argparse
import ctypes
import hashlib
import http.client
import os
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from pathlib import Path

APK_URL = "https://download.z.weixin.qq.com/app/android/3.5.4/wxkb_1308_32.apk"
APK_SHA256 = "7b57a5a9ab3aefd30413165f298213961bd201815ab48c6ad205c3b2950a90fb"
APK_BYTES = 224577494
CHUNK = 1024 * 1024
ASSETS = "assets/config/beta/"
ARM64 = "lib/arm64-v8a/"
LIBRARIES = {
    "libwxhld.so",
    "libwcwss.so",
    "libandromeda.so",
    "libcryptopp.so",
    "libtensorflowlite_c.so",
    "libime_net.so",
    "libowl.so",
    "libprotobuf-lite.so",
    "libc++_shared.so",
}


def download(path):
    with urllib.request.urlopen(APK_URL, timeout=60) as src, path.open("xb") as out:
        while chunk := src.read(CHUNK):
            if out.tell() + len(chunk) > APK_BYTES:
                raise ValueError("Download exceeds the size of the pinned WeType APK")
            out.write(chunk)


def extract(apk, stage):
    libs, data = stage / "lib", stage / "BuildIn"
    libs.mkdir()
    data.mkdir()
    with apk.open("rb") as fp:
        if hashlib.file_digest(fp, "sha256").hexdigest() != APK_SHA256:
            raise ValueError("WeType 3.5.4 APK SHA-256 mismatch")
        fp.seek(0)
        with zipfile.ZipFile(fp) as z:
            for member in z.infolist():
                name = member.filename
                if member.is_dir():
                    continue
                if name.startswith(ASSETS):
                    # This version has only flat, regular files in beta/.
                    leaf = name[len(ASSETS) :]
                    if leaf in ("", ".", "..") or "/" in leaf or "\\" in leaf:
                        raise ValueError(f"Invalid asset path: {name!r}")
                    dest = data / leaf
                elif name.startswith(ARM64) and name[len(ARM64) :] in LIBRARIES:
                    dest = libs / name[len(ARM64) :]
                else:
                    continue
                mode = stat.S_IFMT(member.external_attr >> 16)
                if member.orig_filename != name or mode not in (0, stat.S_IFREG):
                    raise ValueError(f"Invalid APK member: {name!r}")
                with z.open(member) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out, CHUNK)

    for path in [
        data / "index.json",
        data / "bwcn.bin",
        *(libs / n for n in LIBRARIES),
    ]:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty file: {path.name}")


def publish(stage, output):
    # Linux renameat2 also refuses an empty directory created while downloading.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    at_fdcwd, noreplace = -100, 1
    if (
        rename(at_fdcwd, os.fsencode(stage), at_fdcwd, os.fsencode(output), noreplace)
        != 0
    ):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), output)


def fetch(output, apk=None):
    if os.path.lexists(output):
        raise FileExistsError(f"Output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".wetype-", dir=output.parent) as tmp:
        if apk is None:
            apk = Path(tmp) / "WeType.apk"
            download(apk)
        stage = Path(tmp) / "engine"
        stage.mkdir(mode=0o700)
        extract(apk, stage)
        publish(stage, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, metavar="OUT_DIR")
    parser.add_argument("apk", type=Path, nargs="?", metavar="WeType.apk")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        fetch(args.output, args.apk)
    except (OSError, ValueError, zipfile.BadZipFile, http.client.HTTPException) as exc:
        raise SystemExit(f"fetch-android: {exc}") from exc
    print(f"Extracted WeType 3.5.4 ARM64 to {args.output}")
