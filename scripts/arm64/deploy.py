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
from dataclasses import dataclass, fields
from pathlib import Path

HOME = Path.home()
UNITS = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "systemd/user"
DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "minime"
STORE = HOME / ".local/libexec/minime-native"
MARK = "# Managed by MinIME ARM64 deployment\n"
NAME = "96-minime-arm64.conf"


def parse_percent(raw, name, *, minimum=0):
    text = str(raw).strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    if not text or not text.isascii() or not text.isdecimal():
        raise ValueError(f"{name} must be an integer percentage, got {raw!r}")
    value = int(text)
    if not minimum <= value <= 100:
        raise ValueError(f"{name} must be between {minimum}% and 100%, got {value}%")
    return value


def parse_psi(raw, name="max_full_psi"):
    text = str(raw).strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: {raw!r}") from exc
    if not 0.0 <= value <= 100.0:
        raise ValueError(f"{name} must be between 0 and 100, got {value}")
    return value


@dataclass(frozen=True)
class MemoryPolicy:
    """Unified proportional cgroup and precheck policy (MemoryHigh disabled)."""

    low_percent: int = 0
    service_max_percent: int = 5
    service_swap_percent: int = 3
    transient_max_percent: int | None = None
    transient_swap_percent: int = 2
    min_available_percent: int | None = None
    max_full_psi: float = 5.0

    def __post_init__(self):
        if self.transient_max_percent is None:
            object.__setattr__(self, "transient_max_percent", self.service_max_percent)
        for field_name, val, low in (
            ("low_percent", self.low_percent, 0),
            ("service_max_percent", self.service_max_percent, 1),
            ("service_swap_percent", self.service_swap_percent, 0),
            ("transient_max_percent", self.transient_max_percent, 1),
            ("transient_swap_percent", self.transient_swap_percent, 0),
        ):
            if (
                isinstance(val, bool)
                or not isinstance(val, int)
                or not low <= val <= 100
            ):
                raise ValueError(f"Invalid {field_name}: {val!r}")
        if (
            self.low_percent > self.service_max_percent
            or self.low_percent > self.transient_max_percent
        ):
            raise ValueError("MemoryLow percentage cannot exceed MemoryMax percentage")
        avail = self.effective_min_available_percent
        if (
            isinstance(avail, bool)
            or not isinstance(avail, int)
            or not 1 <= avail <= 100
        ):
            raise ValueError(f"Invalid min_available_percent: {avail!r}")
        if (
            isinstance(self.max_full_psi, bool)
            or not 0.0 <= float(self.max_full_psi) <= 100.0
        ):
            raise ValueError(f"Invalid max_full_psi: {self.max_full_psi!r}")

    @property
    def effective_min_available_percent(self) -> int:
        if self.min_available_percent is not None:
            return self.min_available_percent
        return min(100, self.transient_max_percent + self.transient_swap_percent)

    @classmethod
    def from_env(cls, environ=None, **overrides) -> "MemoryPolicy":
        env = os.environ if environ is None else environ

        values = {}
        for field in fields(cls):
            key = "MINIME_ARM64_" + field.name.upper()
            raw = overrides.get(field.name)
            if raw is None:
                raw = env.get(key, "").strip()
                if not raw:
                    continue  # defaults and inheritance are handled by the dataclass
            values[field.name] = (
                parse_psi(raw, key)
                if field.name == "max_full_psi"
                else parse_percent(raw, key)
            )
        return cls(**values)

    def transient_scope_properties(self) -> list[str]:
        return [
            f"MemoryLow={self.low_percent}%",
            f"MemoryMax={self.transient_max_percent}%",
            f"MemorySwapMax={self.transient_swap_percent}%",
        ]

    def transient_scope_cmd(self, *command: str | Path) -> list[str]:
        cmd = ["systemd-run", "--user", "--scope", "--quiet"]
        for prop in self.transient_scope_properties():
            cmd.extend(["-p", prop])
        cmd.extend(str(part) for part in command)
        return cmd

    def service_memory_block(self) -> str:
        return (
            f"MemoryLow={self.low_percent}%\n"
            f"MemoryMax={self.service_max_percent}%\n"
            f"MemorySwapMax={self.service_swap_percent}%"
        )

    def to_env_assignments(self) -> list[str]:
        assignments = []
        for field in fields(self):
            value = getattr(self, field.name)
            if value is not None:
                assignments.append(f"MINIME_ARM64_{field.name.upper()}={value}")
        return assignments


DEFAULT_POLICY = MemoryPolicy()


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


def pressure_guard(
    policy: MemoryPolicy = DEFAULT_POLICY,
    *,
    meminfo: Path = Path("/proc/meminfo"),
    psi: Path = Path("/proc/pressure/memory"),
):
    if os.sysconf("SC_PAGE_SIZE") != 16384:
        return
    readings = {}
    for line in meminfo.read_text().splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemTotal", "MemAvailable"):
            parts = rest.split()
            if (
                len(parts) != 2
                or parts[1] != "kB"
                or not parts[0].isascii()
                or not parts[0].isdecimal()
            ):
                raise ValueError(f"Invalid {key} in {meminfo}")
            readings[key] = int(parts[0])
    total = readings.get("MemTotal", 0)
    available = readings.get("MemAvailable")
    if total <= 0 or available is None or available > total:
        raise ValueError(f"Invalid or missing MemTotal or MemAvailable in {meminfo}")
    if available * 100 < total * policy.effective_min_available_percent:
        raise RuntimeError("Low available memory, keeping the previous engine")
    if psi.exists():
        for line in psi.read_text().splitlines():
            if line.startswith("full "):
                avg10 = next(
                    (
                        float(token.split("=", 1)[1])
                        for token in line.split()[1:]
                        if token.startswith("avg10=")
                    ),
                    0.0,
                )
                if avg10 > policy.max_full_psi:
                    raise RuntimeError(
                        "Memory pressure is high, keeping the previous engine"
                    )


def probe_bundle(target: Path, policy: MemoryPolicy = DEFAULT_POLICY):
    pressure_guard(policy)
    subprocess.run(
        policy.transient_scope_cmd(target / "minime-arm64", "probe"),
        check=True,
        timeout=45,
    )


def run_probe(bundle: Path, policy: MemoryPolicy = DEFAULT_POLICY):
    """Verify and probe a bundle in a transient proportional scope without altering services."""
    source = bundle.resolve(strict=True)
    verifier = runpy.run_path(str(Path(__file__).with_name("minime-arm64")))["verify"]
    verifier(source)
    probe_bundle(source, policy)


def stage(bundle, policy: MemoryPolicy = DEFAULT_POLICY):
    # Verify the local trusted build before giving it to the service.
    pressure_guard(policy)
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
    probe_bundle(version, policy)
    return version


def config(version, policy: MemoryPolicy = DEFAULT_POLICY):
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
{policy.service_memory_block()}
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


def seed_dictionary(version, policy: MemoryPolicy = DEFAULT_POLICY):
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
        pressure_guard(policy)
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


def switch(unit, version, policy: MemoryPolicy = DEFAULT_POLICY):
    paths = [UNITS / (u + ".d") / NAME for u in (unit, "minime-netd.service")]
    before = tuple(read_managed(p) for p in paths)
    target = config(version, policy)
    if before == target:
        if version:
            if ctl("show", unit, "-p", "ActiveState", "--value") != "active":
                ctl("start", unit)
            subprocess.run([version / "minime-arm64", "ready"], check=True)
        print(f"{unit}: already configured")
        return
    if version is not None:
        pressure_guard(policy)
    if (
        version
        and ctl("show", unit, "-p", "ActiveState", "--value") != "active"
        and before[0] is None
    ):
        raise RuntimeError("Start the original service first")
    if version:
        seed_dictionary(version, policy)
        pressure_guard(policy)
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


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["install", "probe", "rollback"])
    ap.add_argument("bundle", nargs="?", type=Path)
    ap.add_argument(
        "--low-percent",
        help=f"Proportional MemoryLow percentage (default: {DEFAULT_POLICY.low_percent}%%)",
    )
    ap.add_argument(
        "--service-max-percent",
        help=f"Service MemoryMax percentage (default: {DEFAULT_POLICY.service_max_percent}%%)",
    )
    ap.add_argument(
        "--service-swap-percent",
        help=f"Service MemorySwapMax percentage (default: {DEFAULT_POLICY.service_swap_percent}%%)",
    )
    ap.add_argument(
        "--transient-max-percent",
        help="Probe and installer transient scope MemoryMax percentage (default: service-max-percent)",
    )
    ap.add_argument(
        "--transient-swap-percent",
        help=f"Probe and installer transient scope MemorySwapMax percentage (default: {DEFAULT_POLICY.transient_swap_percent}%%)",
    )
    ap.add_argument(
        "--min-available-percent",
        help="16 KiB precheck minimum MemAvailable/MemTotal percentage (default: transient max + swap)",
    )
    ap.add_argument(
        "--max-full-psi",
        help=f"16 KiB precheck maximum memory full PSI avg10 (default: {DEFAULT_POLICY.max_full_psi})",
    )
    return ap


def parse_cli(argv=None, environ=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    needs_bundle = args.action in ("install", "probe")
    if bool(args.bundle) != needs_bundle:
        ap.error(
            "usage: deploy.py install BUNDLE | deploy.py probe BUNDLE | deploy.py rollback"
        )
    if args.action == "rollback":
        # A broken install policy must not prevent the user from reverting.
        return args, DEFAULT_POLICY
    overrides = {f.name: getattr(args, f.name) for f in fields(MemoryPolicy)}
    policy = MemoryPolicy.from_env(environ, **overrides)
    return args, policy


def main(argv=None):
    args, policy = parse_cli(argv)
    os.umask(0o077)
    if args.action == "probe":
        run_probe(args.bundle, policy)
        return
    # Bound the installer, archive copy and offline migration using the unified transient scope policy.
    if args.bundle and not os.environ.pop("MINIME_ARM64_INSTALL_SCOPE", ""):
        os.execvp(
            "systemd-run",
            policy.transient_scope_cmd(
                "/usr/bin/env",
                "MINIME_ARM64_INSTALL_SCOPE=1",
                *policy.to_env_assignments(),
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                "install",
                str(args.bundle.resolve(strict=True)),
            ),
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
        switch(unit, stage(args.bundle, policy) if args.bundle else None, policy)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"MinIME deployment failed: {exc}")
