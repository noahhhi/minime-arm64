#!/usr/bin/python3 -I
"""Switch a user's existing MinIME service between the native and previous engine."""

import argparse
import fcntl
import hashlib
import os
import runpy
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path.home()
UNITS = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "systemd/user"
DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "minime"
STORE = HOME / ".local/libexec/minime-native"
MARK = "# Managed by MinIME ARM64 deployment\n"
NAME = "96-minime-arm64.conf"


def ctl(*args):
    return subprocess.check_output(["systemctl", "--user", *args], text=True).strip()


def replace(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        path.unlink(missing_ok=True)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            f.write(content)
        os.replace(f.name, path)


def read_managed(path):
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    if path.exists():
        content = path.read_bytes()
        if not content.startswith(MARK.encode()):
            raise ValueError(f"Unmanaged file: {path}")
        return content
    return None


def pressure_guard():
    if os.sysconf("SC_PAGE_SIZE") != 16384:
        return
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:") and int(line.split()[1]) < 550000:
            raise RuntimeError("Low available memory, keeping the previous engine")
    psi = Path("/proc/pressure/memory")
    if psi.exists():
        for line in psi.read_text().splitlines():
            if line.startswith("full ") and float(line.split()[1].split("=")[1]) > 5:
                raise RuntimeError(
                    "Memory pressure is high, keeping the previous engine"
                )


def stage(bundle):
    # Verify the local trusted build before giving it to the service.
    pressure_guard()
    source = bundle.resolve(strict=True)
    verifier = runpy.run_path(str(Path(__file__).with_name("minime-arm64")))["verify"]
    verifier(source)
    digest = hashlib.sha256((source / "SHA256SUMS").read_bytes()).hexdigest()
    version = STORE / digest[:20]
    if version.is_symlink():
        raise ValueError("Unexpected bundle symlink")
    if not version.exists():
        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            dest = Path(tmp) / "bundle"
            shutil.copytree(source, dest, symlinks=True)
            verifier(dest)
            dest.rename(version)
    else:
        verifier(version)
        if (source / "SHA256SUMS").read_bytes() != (
            version / "SHA256SUMS"
        ).read_bytes():
            raise ValueError("Installed bundle does not match the requested version")
    pressure_guard()
    subprocess.run(
        [
            "systemd-run",
            "--user",
            "--quiet",
            "--scope",
            "-p",
            "MemoryHigh=224M",
            "-p",
            "MemoryMax=352M",
            "-p",
            "MemorySwapMax=96M",
            version / "minime-arm64",
            "probe",
        ],
        check=True,
        timeout=45,
    )
    return version


def config(version):
    if version is None:
        return (None, None)
    exe = f"%h/.local/libexec/minime-native/{version.name}/minime-arm64"
    service = f"""[Unit]
Description=MinIME native ARM64 engine (Android Bionic)
After=minime-netd.service

[Service]
ExecStartPre=
ExecStart=
ExecStart={exe} run
ExecStartPost={exe} ready
UMask=0077
LimitCORE=0
MemoryHigh=256M
MemoryMax=384M
MemorySwapMax=192M
# Vendor diagnostics may contain typed text.
StandardOutput=null
StandardError=null
"""
    net = f"""[Service]
ExecStartPost=-{exe} link-netd
"""
    return (MARK + service).encode(), (MARK + net).encode()


def transfer(rt, verb, path, secret):
    # Use the engine's official data transfer API. Never share an on-disk DB
    # between different engines, or log the transfer secret.
    if "\n" in str(path) or len(os.fsencode(path)) > 1800:
        raise ValueError("Invalid transfer path")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(35)
        s.connect(str(rt / "minime/ctl.sock"))
        s.sendall(f"{verb} {path} {secret}\n".encode())
        with s.makefile("rb") as f:
            if f.readline(256).strip() != b"ok":
                raise RuntimeError(f"MinIME {verb} failed; previous profile unchanged")


def seed_dictionary(version):
    target = DATA / "userdata-android"
    if target.exists() or not (DATA / "userdata").is_dir():
        return
    rt = Path(os.environ["XDG_RUNTIME_DIR"])
    with (
        tempfile.TemporaryDirectory(dir=DATA, prefix=".migration-") as temp,
        tempfile.TemporaryDirectory(dir=rt, prefix="mna-") as run,
    ):
        work = Path(temp) / "minime/userdata-android"
        work.mkdir(mode=0o700, parents=True)
        archive = work / "transfer.bin"
        key = secrets.token_hex(16)
        transfer(rt, "export", archive, key)
        if not archive.is_file() or not archive.stat().st_size:
            raise RuntimeError("Empty migration archive")
        pressure_guard()
        env = dict(
            os.environ,
            XDG_DATA_HOME=temp,
            XDG_CONFIG_HOME=str(Path(temp) / "config"),
            XDG_RUNTIME_DIR=run,
        )
        with subprocess.Popen(
            [version / "minime-arm64", "run"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                subprocess.run(
                    [version / "minime-arm64", "ready"], env=env, check=True, timeout=15
                )
                transfer(Path(run), "import", archive, key)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        archive.unlink()
        work.rename(target)
        print("Migrated dictionary into a separate Android profile")


def switch(unit, version):
    paths = [UNITS / (u + ".d") / NAME for u in (unit, "minime-netd.service")]
    before = tuple(read_managed(p) for p in paths)
    target = config(version)
    if before == target:
        if version:
            if ctl("show", unit, "-p", "ActiveState", "--value") != "active":
                ctl("start", unit)
            subprocess.run([version / "minime-arm64", "ready"], check=True)
        print(f"{unit}: already configured")
        return
    if version is not None:
        pressure_guard()
    if (
        version
        and ctl("show", unit, "-p", "ActiveState", "--value") != "active"
        and before[0] is None
    ):
        raise RuntimeError("Start the original service first")
    if version:
        seed_dictionary(version)
        pressure_guard()
    ctl("stop", unit)
    try:
        for p, content in zip(paths, target, strict=True):
            replace(p, content)
        ctl("daemon-reload")
        ctl("start", unit)
        time.sleep(1)
        if ctl("is-active", unit) != "active":
            raise RuntimeError("Engine did not stay active")
        if version:
            subprocess.run([version / "minime-arm64", "ready"], check=True)
    except BaseException:
        subprocess.run(["systemctl", "--user", "stop", unit], check=False)
        for p, content in zip(paths, before, strict=True):
            replace(p, content)
        ctl("daemon-reload")
        ctl("start", unit)
        if before[0] is None:
            (Path(os.environ["XDG_RUNTIME_DIR"]) / "minime/arm64-netd.sock").unlink(
                missing_ok=True
            )
        raise
    if not version:
        (Path(os.environ["XDG_RUNTIME_DIR"]) / "minime/arm64-netd.sock").unlink(
            missing_ok=True
        )
    print(f"{unit}: {'native ARM64' if version else 'previous engine'} active")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["install", "rollback"])
    ap.add_argument("bundle", nargs="?", type=Path)
    args = ap.parse_args()
    if bool(args.bundle) != (args.action == "install"):
        ap.error("usage: deploy.py install BUNDLE | deploy.py rollback")
    os.umask(0o077)
    # Bound the installer, archive copy and offline migration as well as the probe.
    if args.bundle and not os.environ.pop("MINIME_ARM64_INSTALL_SCOPE", ""):
        os.execvp(
            "systemd-run",
            [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "-p",
                "MemoryHigh=256M",
                "-p",
                "MemoryMax=384M",
                "-p",
                "MemorySwapMax=96M",
                "/usr/bin/env",
                "MINIME_ARM64_INSTALL_SCOPE=1",
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                "install",
                str(args.bundle.resolve(strict=True)),
            ],
        )
    unit = ctl("show", "minime-engined.service", "-p", "Id", "--value")
    if (
        unit not in ("minime-engined.service", "minime-kylin.service")
        or ctl("show", unit, "-p", "LoadState", "--value") != "loaded"
    ):
        raise RuntimeError("Install the existing MinIME host and service first")
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        switch(unit, stage(args.bundle) if args.bundle else None)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"MinIME deployment failed: {exc}")
