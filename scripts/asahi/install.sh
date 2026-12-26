#!/bin/bash
# Install only the user-level Asahi engine. No build, downloads or service changes.
set -euo pipefail
umask 077

usage() {
    echo "Rollback: $0 --rollback | --uninstall"
    echo "Usage: $0 [--platform auto|asahi|direct|kylin] --engine /path/to/minime-engined --rootfs /path/to/x86_64"
}

here=$(cd -- "$(dirname -- "$0")" && pwd)
parent="$HOME/.local/libexec"
bundle="$parent/minime-asahi"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit=minime-engined.service
history="$parent/.minime-engine-backups"
platform=auto
engine=
rootfs=
while (( $# )); do
    case "$1" in
        --platform) platform=${2:?missing platform}; shift 2 ;;
        --rollback|--uninstall)
            while [[ -e "$history/latest" ]]; do
                previous=$(readlink -f "$history/latest")
                [[ "$previous" == "$history"/version.* && -f "$bundle/.installed" && ! -L "$bundle" ]] || exit 1
                cmp -s "$unit_dir/$unit" "$previous/installed.service" || { echo "Service changed; preserve it and abort." >&2; exit 1; }
                mv -T "$bundle" "$previous/removed"
                if [[ -d "$previous/old" ]]; then mv -T "$previous/old" "$bundle"; fi
                if [[ -f "$previous/original.service" ]]; then
                    install -m644 "$previous/original.service" "$unit_dir/$unit"
                else
                    rm -- "$unit_dir/$unit"
                fi
                rm "$history/latest"
                if [[ -L "$previous/prior" ]]; then mv "$previous/prior" "$history/latest"; fi
                echo "Restored engine from $previous"
                [[ "$1" == --uninstall ]] || break
            done
            exit 0 ;;
        --engine) engine=${2:?--engine needs an x86_64 executable}; shift 2 ;;
        --rootfs) rootfs=${2:?--rootfs needs an x86_64 runtime directory}; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
if [[ -z "$engine" || -z "$rootfs" ]]; then
    usage >&2
    exit 2
fi

# Check the ELF headers without ever running a supplied executable on the host.
loader=usr/lib64/ld-linux-x86-64.so.2
python3 -I - "$engine" "$rootfs/$loader" <<'PY'
import os
from pathlib import Path
import sys

if sys.version_info < (3, 11):
    sys.exit("MinIME Asahi requires Python 3.11+")
for name in sys.argv[1:]:
    path = Path(name)
    if not path.is_file() or not os.access(path, os.R_OK | os.X_OK):
        sys.exit(f"Missing or non-executable file: {path}")
    with path.open("rb") as f:
        header = f.read(20)
    if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\0":
        sys.exit(f"Expected an x86_64 ELF file: {path}")
PY

rootfs=$(realpath -e -- "$rootfs")
platform=$("$here/minime-desktop" platform --platform "$platform")
if [[ -e "$unit_dir/minime-kylin.service" || -L "$unit_dir/$unit" ]]; then
    echo "Existing engine service detected. Use minime-desktop repair to reuse it." >&2
    exit 2
fi
if [[ "$platform" == unknown ]]; then echo "Specify --platform asahi or direct" >&2; exit 2; fi
if [[ "$platform" != asahi && $(getconf PAGESIZE) != 4096 ]]; then
    echo "Direct FEX requires a 4 KiB host" >&2; exit 2
fi
if [[ -L "$bundle" || ( -e "$bundle" && ! -f "$bundle/.installed" ) ]]; then
    echo "Refusing to overwrite an unmanaged directory: $bundle" >&2
    exit 1
fi
if [[ "$rootfs" == / || "$(realpath -m -- "$parent")/" == "$rootfs/"* ]]; then
    echo "Expected a standalone x86_64 runtime directory: $rootfs" >&2
    exit 1
fi
mkdir -p -- "$parent" "$unit_dir"
stage=$(mktemp -d "$parent/.minime-asahi.XXXXXXXX")
cleanup() {
    if [[ -d "$stage/old" && -e "$bundle" ]]; then
        mv -T "$bundle" "$stage/failed" || return 1
    fi
    if [[ -d "$stage/old" && ! -e "$bundle" ]]; then
        mv -T -- "$stage/old" "$bundle" || return 1
    fi
    rm -rf -- "$stage"
}
trap cleanup EXIT
mkdir -p "$history"
mkdir "$stage/new"
cp "$here/$unit" "$stage/installed.service"
if [[ "$platform" != asahi ]]; then
    sed -i -e 's/(Asahi muvm + FEX)/(native 4K FEX)/' -e 's@/run.sh@/run-direct.sh@' "$stage/installed.service"
fi
if [[ -f "$unit_dir/$unit" ]]; then cp "$unit_dir/$unit" "$stage/original.service"; fi
install -m 0755 -- "$here"/{run.sh,run-direct.sh,engine-guest,vsock-relay.py} "$stage/new/"
install -m 0755 -- "$engine" "$stage/new/minime-engined"
# Use the small, self-contained Fedora runtime tree, keeping library symlinks.
cp -a --reflink=auto -- "$rootfs/." "$stage/new/x86_64"
touch "$stage/new/.installed"
if [[ -d "$bundle" ]]; then
    mv -T -- "$bundle" "$stage/old"
fi
mv -T -- "$stage/new" "$bundle"
if ! cmp -s -- "$stage/installed.service" "$unit_dir/$unit"; then
    install --backup=numbered -m 0644 -- "$stage/installed.service" "$unit_dir/$unit"
fi
version=$(mktemp -d "$history/version.XXXXXXXX")
if [[ -d "$stage/old" ]]; then mv "$stage/old" "$version/"; fi
mv "$stage"/*.service "$version/"
if [[ -L "$history/latest" ]]; then mv "$history/latest" "$version/prior"; fi
ln -s "$version" "$history/latest"
echo "Installed $bundle and $unit_dir/$unit"
echo "To activate, run systemctl --user daemon-reload and systemctl --user enable --now $unit"
echo "If already running, use systemctl --user restart $unit"
