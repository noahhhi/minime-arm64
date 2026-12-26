#!/bin/sh
# Start a private muvm while keeping user data in the host's XDG directories.
set -eu
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd)
: "${XDG_RUNTIME_DIR:?Use a user session with XDG_RUNTIME_DIR}"
if [ -z "${MINIME_ASAHI_BUNDLE:-}" ]; then
    MINIME_ASAHI_BUNDLE="$HOME/.local/libexec/minime-asahi"
    if [ ! -x "$MINIME_ASAHI_BUNDLE/minime-engined" ]; then
        MINIME_ASAHI_BUNDLE=/usr/libexec/minime
    fi
fi
for file in "$MINIME_ASAHI_BUNDLE/minime-engined" \
            "$MINIME_ASAHI_BUNDLE/x86_64/usr/lib64/ld-linux-x86-64.so.2" \
            /usr/bin/muvm /usr/bin/FEXInterpreter; do
    if [ ! -f "$file" ] || [ ! -x "$file" ]; then
        echo "MinIME Asahi: missing executable $file" >&2
        exit 2
    fi
done
has_engine() {
    [ -r "$1/libwxhld.dll" ] && [ -d "$1/BuildIn" ] && [ -x "$1/BuildIn" ]
}
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
if [ -z "${MINIME_ENGINE_DIR:-}" ]; then
    MINIME_ENGINE_DIR="$data_home/minime/official/win/3.0.1.35"
    if ! has_engine "$MINIME_ENGINE_DIR" && has_engine /usr/share/minime/engine; then
        MINIME_ENGINE_DIR=/usr/share/minime/engine
    fi
fi
if ! has_engine "$MINIME_ENGINE_DIR"; then
    echo "MinIME Asahi: missing official engine in $MINIME_ENGINE_DIR. Run scripts/minime-fetch first." >&2
    exit 2
fi
mkdir -p -- "$data_home/minime"
export MINIME_ASAHI_BUNDLE MINIME_ENGINE_DIR
exec /usr/bin/python3 -I "$here/vsock-relay.py" host "$here/engine-guest" "$@"
