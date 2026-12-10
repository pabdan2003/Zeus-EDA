#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
HOST_ARCH="$(dpkg --print-architecture)"
ARCH="${1:-$HOST_ARCH}"

case "$ARCH" in
    amd64|arm64) ;;
    *)
        echo "Unsupported Debian architecture: $ARCH (use amd64 or arm64)." >&2
        exit 2
        ;;
esac

if [[ "$ARCH" != "$HOST_ARCH" ]]; then
    echo "Build the $ARCH package on a $ARCH host to include the correct Rust library." >&2
    exit 2
fi

VERSION="$(sed -nE 's/^[[:space:]]*version[[:space:]]*=[[:space:]]*"([^"]+)".*$/\1/p' "$ROOT/pyproject.toml" | head -n 1)"
if [[ -z "$VERSION" ]]; then
    echo "Could not determine the application version." >&2
    exit 1
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "dpkg-deb is required to build Debian packages." >&2
    exit 1
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
PACKAGE_ROOT="$WORK_DIR/nodalab_${VERSION}_${ARCH}"

install -d \
    "$PACKAGE_ROOT/DEBIAN" \
    "$PACKAGE_ROOT/opt/nodalab" \
    "$PACKAGE_ROOT/usr/bin" \
    "$PACKAGE_ROOT/usr/share/applications" \
    "$PACKAGE_ROOT/usr/share/mime/packages" \
    "$PACKAGE_ROOT/usr/share/icons/hicolor/256x256/mimetypes" \
    "$PACKAGE_ROOT/usr/share/doc/nodalab"

cp "$ROOT/main.py" "$PACKAGE_ROOT/opt/nodalab/"
cp -R "$ROOT/nodalab" "$PACKAGE_ROOT/opt/nodalab/"
python3 "$ROOT/scripts/build_native.py" \
    --output-dir "$PACKAGE_ROOT/opt/nodalab/nodalab/engine" >/dev/null
cp -R "$ROOT/themes" "$PACKAGE_ROOT/opt/nodalab/"
# Keep the native STEP converter independent of the target distro's Python ABI.
python3 -m venv "$WORK_DIR/cad"
"$WORK_DIR/cad/bin/python" -m pip install "pyinstaller>=6.0" "cascadio==0.1.1" "trimesh>=4.7,<5" >/dev/null
"$WORK_DIR/cad/bin/python" -m PyInstaller --noconfirm --onefile \
    --name nodalab-step --paths "$ROOT" --collect-all cascadio \
    --collect-submodules trimesh.exchange --distpath "$PACKAGE_ROOT/opt/nodalab" \
    --workpath "$WORK_DIR/pyinstaller" --specpath "$WORK_DIR" "$ROOT/scripts/step_model.py" >/dev/null
"$PACKAGE_ROOT/opt/nodalab/nodalab-step" --self-test

install -m 0644 "$ROOT/LICENSE" "$PACKAGE_ROOT/usr/share/doc/nodalab/copyright"

cat > "$PACKAGE_ROOT/DEBIAN/control" <<EOF
Package: nodalab
Version: $VERSION
Section: science
Priority: optional
Architecture: $ARCH
Maintainer: Pablo Alfaro <pabdan2003@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-pyqt6, python3-numpy, python3-scipy, python3-matplotlib, python3-serial, shared-mime-info
Description: NODALAB electronic circuit simulator
 Analog, digital, and mixed-signal circuit simulation.
EOF

cat > "$PACKAGE_ROOT/usr/bin/nodalab" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /opt/nodalab/main.py "$@"
EOF
chmod 0755 "$PACKAGE_ROOT/usr/bin/nodalab"

cat > "$PACKAGE_ROOT/usr/share/applications/nodalab.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=NODALAB
Icon=/opt/nodalab/nodalab/assets/nodalab.png
Comment=Electronic circuit simulator
Exec=nodalab %f
MimeType=application/x-nodalab-circuit;application/x-nodalab-pcb;
Terminal=false
Categories=Education;Science;Engineering;
EOF

install -m 0644 "$ROOT/assets/nodalab-circuit.png" \
    "$PACKAGE_ROOT/usr/share/icons/hicolor/256x256/mimetypes/application-x-nodalab-circuit.png"
install -m 0644 "$ROOT/assets/nodalab-pcb.png" \
    "$PACKAGE_ROOT/usr/share/icons/hicolor/256x256/mimetypes/application-x-nodalab-pcb.png"

cat > "$PACKAGE_ROOT/usr/share/mime/packages/nodalab-circuit.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
    <mime-type type="application/x-nodalab-circuit">
        <comment>NODALAB circuit project</comment>
        <glob pattern="*.csin"/>
    </mime-type>
    <mime-type type="application/x-nodalab-pcb">
        <comment>NODALAB PCB project</comment>
        <glob pattern="*.kpcb"/>
    </mime-type>
</mime-info>
EOF

mkdir -p "$ROOT/dist"
OUTPUT="$ROOT/dist/NODALAB-${VERSION}-Linux-${ARCH}.deb"
dpkg-deb --build --root-owner-group "$PACKAGE_ROOT" "$OUTPUT" >/dev/null
echo "Built $OUTPUT"
