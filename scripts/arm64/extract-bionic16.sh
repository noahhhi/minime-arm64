#!/usr/bin/env bash
# Android 16 (API 36) ARM64 AOSP emulator image, revision 2.
# Requires python3, sha256sum, debugfs, and curl when downloading.
# TMPDIR should have at least 2 GiB free on disk. Does not mount anything.
set -euo pipefail
umask 077
if (( $# < 1 || $# > 2 )); then
    echo "Usage: $0 OUT_DIR [arm64-v8a-36_r02.zip]" >&2
    exit 2
fi
target=$(realpath -m -- "$1")
if [[ -e $1 || -L $1 ]]; then
    echo "Output already exists: $1" >&2
    exit 1
fi
export PATH="$PATH:/usr/sbin:/sbin"
command -v debugfs >/dev/null || { echo "Install e2fsprogs for debugfs" >&2; exit 1; }
work=$(mktemp -d "${TMPDIR:-/tmp}/minime-aosp.XXXXXXXX")
work=$(realpath "$work")
stage=
cleanup() {
    rm -rf -- "$work"
    if [[ -n $stage ]]; then rm -rf -- "$stage"; fi
}
trap cleanup EXIT
if (( $# == 2 )); then
    archive=$(realpath -e -- "$2")
else
    archive="$work/arm64-v8a-36_r02.zip"
    curl -fLSs --proto '=https' --retry 2 --output "$archive" \
        https://dl.google.com/android/repository/sys-img/android/arm64-v8a-36_r02.zip
fi
cd "$work"
mkdir -p result/system/bin result/system/lib64
python3 -I - "$archive" <<'PY'
import gzip
import hashlib
import shutil
import sys
import zipfile

# The offsets are specific to this pinned ZIP. Recheck them with sfdisk and
# lpdump whenever the revision changes. Stream just the system extent.
with open(sys.argv[1], "rb") as fp:
    digest = hashlib.sha256()
    for chunk in iter(lambda: fp.read(1048576), b""):
        digest.update(chunk)
    if digest.hexdigest() != "c6194eb8ace128b174ea86b5fbc0c78204147123b3b5ce6d0e3d615a06ad31d1":
        sys.exit("Unexpected Android SDK image SHA-256")
    with zipfile.ZipFile(fp) as z:
        with z.open("arm64-v8a/NOTICE.txt") as src, open("result/NOTICE.txt.gz", "wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as dst:
                shutil.copyfileobj(src, dst)
        with z.open("arm64-v8a/system.img") as src, open("system.img", "wb") as dst:
            # GPT super starts at 4096, system at 2048 in super (512-byte sectors).
            src.seek((4096 + 2048) * 512)
            remain = 1836728 * 512
            while remain:
                chunk = src.read(min(1048576, remain))
                if not chunk:
                    sys.exit("Truncated system image")
                dst.write(chunk)
                remain -= len(chunk)
PY
# debugfs may return success after a missing file. The per-file manifest
# below verifies the output and prevents publishing a partial runtime.
dump() {
    debugfs -R "dump $2 $3" "$1"
    test -s "$3"
}
dump system.img /system/apex/com.android.runtime.apex runtime.apex
python3 -I - <<'PY'
import shutil
import zipfile

with zipfile.ZipFile("runtime.apex") as z:
    with z.open("apex_payload.img") as src, open("runtime.img", "wb") as dst:
        shutil.copyfileobj(src, dst, length=1048576)
PY
dump runtime.img /bin/linker64 result/system/bin/linker64
chmod 755 result/system/bin/linker64
for f in libc.so libdl.so libdl_android.so libm.so; do
    dump runtime.img "/lib64/bionic/$f" "result/system/lib64/$f"
done
for f in libc++.so liblog.so libz.so ld-android.so; do
    dump system.img "/system/lib64/$f" "result/system/lib64/$f"
done
cat > result/manifest.sha256 <<'SHA'
30ed9bea070250e0b080c8a84d8398baab1b4eb95a90bfced82a94d5f235144b  system/bin/linker64
39f9d2d397dc43df40d6d52432c15946bb2797d5907dbd0605cee28e26a43502  system/lib64/ld-android.so
2267f93b8b3c9d1967f1833d5f71c7312213c43bb291250cf772800763037fb9  system/lib64/libc++.so
d3f8599b8b3f00101a31f94ac170ceb5875ee8446c201cb18382b2e02df84301  system/lib64/libc.so
739c5716653bcff6700501d98f576957fc299e4f2483c3ad2bd1c0f641e96422  system/lib64/libdl_android.so
9f6447d910742a57b398a6a3f31746e02302ee9547da6d02757f001058a69df3  system/lib64/libdl.so
efcce90970ed85d61b9c05791ad76ff5f573035b1c0f7d2a3839063c7db5d1a0  system/lib64/liblog.so
44433149f62eeb8f09f38ecd3566683fac01a0f89de6ea6d15f6e4deca1ba4bc  system/lib64/libm.so
45f9234190e46eac2484944def75893cadbed4f751deaed674ed0341c7a229b1  system/lib64/libz.so
SHA
(cd result && sha256sum -c manifest.sha256)
mkdir -p -- "$(dirname -- "$target")"
# Publish on the target filesystem even if TMPDIR is on a different mount.
stage=$(mktemp -d "$(dirname -- "$target")/.bionic.XXXXXXXX")
cp -a result/. "$stage/"
mv -nT -- "$stage" "$target"
if [[ -d $stage ]]; then
    echo "Output already exists: $target" >&2
    exit 1
fi
stage=
