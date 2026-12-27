#!/usr/bin/env bash
# Build a private runtime directory. Never publish the extracted vendor files.
set -euo pipefail
umask 077
[[ $# == 1 || $# == 3 ]] || { echo "usage: $0 OUT [WeType.apk Android-image.zip]" >&2; exit 2; }
out=$(realpath -m -- "$1")
[[ ! -e $out && ! -L $out ]] || { echo "Output already exists" >&2; exit 1; }
repo=$(cd -- "$(dirname "$0")/../.." && pwd)
cc="${ANDROID_NDK_HOME:?Set ANDROID_NDK_HOME to the NDK r27c directory}/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
test -x "$cc"
mkdir -p -- "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.minime-arm64.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
root=$work/bundle
python3 -I "$repo/scripts/arm64/fetch-android.py" "$root" ${2:+"$2"}
bash "$repo/scripts/arm64/extract-bionic16.sh" "$work/runtime" ${3:+"$3"}
mv "$work/runtime"/{system,NOTICE.txt.gz} "$root/"
cd "$repo"
flags=(--target=aarch64-linux-android28 -D__BIONIC_NO_PAGE_SIZE_MACRO -O2 -fstack-protector-strong
       -Wall -Wextra -Wno-unused-function -Wno-unused-parameter -Wl,--threads=1
       -Wl,-z,max-page-size=16384,-z,common-page-size=16384,-z,relro,-z,now,-z,noexecstack)
"$cc" "${flags[@]}" -shared -fPIC -Wl,-soname,libandroid.so src/android_looper.c -o "$root/lib/libandroid.so"
"$cc" "${flags[@]}" -fPIE -pie -L"$root/lib" tests/android_looper_test.c -landroid -o "$root/test-looper"
"$cc" "${flags[@]}" -fPIE -pie src/{engined,engine,netcompat}.c -ldl -lm \
    -Wl,--export-dynamic-symbol=create_net_api_context,--export-dynamic-symbol=destroy_net_api_context \
    -Wl,--export-dynamic-symbol=net_initialize,--export-dynamic-symbol=net_start_task_with_option \
    -o "$root/minime-engined"
install -m 755 scripts/arm64/minime-arm64 "$root/minime-arm64"
install -m 644 scripts/engined_test.py "$root/engined_test.py"
(cd "$root"; find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$work/SHA256SUMS"
mv "$work/SHA256SUMS" "$root/"
python3 -I "$root/minime-arm64" verify
mv -T -- "$root" "$out"
echo "Private build: $out"
