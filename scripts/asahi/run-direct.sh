#!/bin/sh
# 4 KiB ARM64 hosts can run FEX without a second guest or vsock relay.
set -eu
umask 077
[ "$(getconf PAGESIZE)" = 4096 ] || exit 2
here=$(dirname -- "$0")
export MINIME_ASAHI_BUNDLE="$here"
export MINIME_E2E_BACKEND="${MINIME_E2E_BACKEND:-cpu}"
export MINIME_ENGINE_DIR="${MINIME_ENGINE_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/minime/official/win/3.0.1.35}"
[ -r "$MINIME_ENGINE_DIR/libwxhld.dll" ] && [ -d "$MINIME_ENGINE_DIR/BuildIn" ] || exit 2
mkdir -p "${XDG_RUNTIME_DIR:?}/minime" "${XDG_DATA_HOME:-$HOME/.local/share}/minime"
exec "$here/engine-guest" "$@"
