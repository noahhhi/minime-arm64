#!/usr/bin/env bash
# Install a native AArch64 frontend and tools, independently of the x86_64 VM.
set -euo pipefail
umask 077
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$repo"
config=${XDG_CONFIG_HOME:-$HOME/.config}
data=${XDG_DATA_HOME:-$HOME/.local/share}
bin="$HOME/.local/bin"
addons="$HOME/.local/lib/fcitx5"
apps="$data/applications"
if [[ $# == 1 ]]; then
    plugin=$1/libminime.so
    settings=$1/minime-settings
    netd=$1/minime-netd
elif [[ $# == 0 ]]; then
    plugin=fcitx5-minime/build/libminime.so
    settings=settings/target/release/minime-settings
    netd=netd/target/release/minime-netd
else
    echo "Usage: $0 [directory-with-ARM64-artifacts]" >&2
    exit 2
fi
python3 -I - "$plugin" "$settings" "$netd" <<'PY'
from pathlib import Path
import sys

for path in sys.argv[1:]:
    with Path(path).open('rb') as f:
        elf = f.read(20)
    if elf[:6] != b'\x7fELF\x02\x01' or elf[18:20] != b'\xb7\0':
        sys.exit(f"Expected an AArch64 ELF file: {path}")
PY
system_addons=${FCITX_SYSTEM_ADDONS:-/usr/lib64/fcitx5}
[[ -f "$system_addons/libdbus.so" ]] || {
    echo "Set FCITX_SYSTEM_ADDONS to the host fcitx5 plugin directory." >&2
    exit 2
}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
place() {
    local mode=$1 src=$2 dst=$3
    if ! cmp -s -- "$src" "$dst"; then
        install -D --backup=numbered -m "$mode" -- "$src" "$dst"
    fi
}
sed 's|^ExecStart=/usr/bin/minime-netd$|ExecStart=%h/.local/bin/minime-netd\nUMask=0077|' \
    packaging/systemd/minime-netd.service > "$stage/minime-netd.service"
python3 -I - "$stage" "$bin" "$addons" "$system_addons" <<'PYTHON'
from pathlib import Path
import sys
stage, binary, addons, system = map(Path, sys.argv[1:])
if ':' in str(addons) + str(system):
    sys.exit('FCITX_ADDON_DIRS cannot contain a colon in a directory name')

def quoted(value):
    # Two levels of escaping in a desktop Exec field, then field code expansion.
    if any(c in str(value) for c in ('\n', '\r')):
        sys.exit('Newlines are not valid in an executable path')
    value = ''.join(('\\' if c in '"`$\\' else '') + c for c in str(value))
    return '"' + value.replace('\\', '\\\\').replace('%', '%%') + '"'

for src in (Path('packaging/minime-settings.desktop'), Path('scripts/asahi/minime-pair.desktop')):
    text = src.read_text().replace('Exec=minime-settings', 'Exec=' + quoted(binary / 'minime-settings'))
    (stage / src.name).write_text(text.replace('Categories=Settings;Utility;', 'Categories=Settings;'))
entry = stage / 'org.fcitx.Fcitx5.Asahi.desktop'
env = quoted(f'FCITX_ADDON_DIRS={addons}:{system}')
entry.write_text(f"""[Desktop Entry]
Name=Fcitx 5 (MinIME)
Comment=Fcitx 5 with the local ARM64 MinIME frontend
Type=Application
NoDisplay=true
Icon=fcitx
Exec=/usr/bin/env -u GTK_IM_MODULE -u QT_IM_MODULE {env} /usr/bin/fcitx5
Terminal=false
StartupNotify=false
X-KDE-Wayland-VirtualKeyboard=true
X-KDE-Wayland-Interfaces=org_kde_plasma_window_management
""")
PYTHON
place 755 "$plugin" "$addons/libminime.so"
place 755 "$settings" "$bin/minime-settings"
place 755 "$netd" "$bin/minime-netd"
place 755 scripts/minime-fetch "$bin/minime-fetch"
place 755 scripts/asahi/minime-appearance "$bin/minime-appearance"
for unit in minime-appearance.service minime-appearance.path; do
    place 644 "scripts/asahi/$unit" "$config/systemd/user/$unit"
done
place 644 fcitx5-minime/minime-addon.conf "$data/fcitx5/addon/minime.conf"
place 644 fcitx5-minime/minime-inputmethod.conf "$data/fcitx5/inputmethod/minime.conf"
place 644 "$stage/minime-netd.service" "$config/systemd/user/minime-netd.service"
for entry in "$stage"/*.desktop; do
    place 644 "$entry" "$apps/${entry##*/}"
done
echo "Installed the ARM64 frontend. Select Fcitx 5 (MinIME) in KDE's virtual keyboard settings."
echo "See docs/asahi.md for the guest engine and optional pairing."
