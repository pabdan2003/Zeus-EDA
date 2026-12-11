#!/usr/bin/env sh
# Build a distributable macOS application and drag-and-drop installer image.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)
DMG="dist/NODALAB-${VERSION}-macOS.dmg"
DMG_RW="dist/.NODALAB-${VERSION}-macOS-rw.dmg"

NATIVE_LIBRARY=$(python3 scripts/build_native.py)
python3 -c 'import cascadio, trimesh' || {
  echo 'Install the build and models3d extras before building NODALAB.' >&2
  exit 1
}

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name NODALAB \
  --osx-bundle-identifier com.github.pabdan2003.nodalab \
  --collect-all cascadio \
  --collect-submodules trimesh.exchange \
  --icon assets/nodalab.icns \
  --add-binary "${NATIVE_LIBRARY}:nodalab/engine" \
  --add-data "nodalab/assets/nodalab.png:nodalab/assets" \
  --add-data "nodalab/translations:nodalab/translations" \
  main.py

PLIST="dist/NODALAB.app/Contents/Info.plist"

/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" \
  "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $VERSION" \
  "$PLIST" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" \
    "$PLIST"

# Register schematic and PCB projects with their own Finder icons.
plist_add() {
  /usr/libexec/PlistBuddy -c "$1" "$PLIST"
}
register_document() {
  declaration=":UTExportedTypeDeclarations:$1"
  handler=":CFBundleDocumentTypes:$1"
  extension="$2"
  kind="$3"
  icon="nodalab-$4.icns"
  identifier="com.github.pabdan2003.nodalab.$extension"

  cp "assets/$icon" "dist/NODALAB.app/Contents/Resources/"
  plist_add "Add $declaration dict"
  plist_add "Add $declaration:UTTypeIdentifier string $identifier"
  plist_add "Add $declaration:UTTypeDescription string $kind"
  plist_add "Add $declaration:UTTypeIconFile string $icon"
  plist_add "Add $declaration:UTTypeConformsTo array"
  plist_add "Add $declaration:UTTypeConformsTo:0 string public.data"
  plist_add "Add $declaration:UTTypeTagSpecification dict"
  plist_add "Add $declaration:UTTypeTagSpecification:public.filename-extension array"
  plist_add "Add $declaration:UTTypeTagSpecification:public.filename-extension:0 string $extension"
  plist_add "Add $declaration:UTTypeTagSpecification:public.mime-type string application/x-nodalab-$4"
  plist_add "Add $handler dict"
  plist_add "Add $handler:CFBundleTypeName string $kind"
  plist_add "Add $handler:CFBundleTypeRole string Editor"
  plist_add "Add $handler:LSHandlerRank string Owner"
  plist_add "Add $handler:CFBundleTypeExtensions array"
  plist_add "Add $handler:CFBundleTypeExtensions:0 string $extension"
  plist_add "Add $handler:LSItemContentTypes array"
  plist_add "Add $handler:LSItemContentTypes:0 string $identifier"
  plist_add "Add $handler:CFBundleTypeIconFile string $icon"
}
plist_add "Add :UTExportedTypeDeclarations array"
plist_add "Add :CFBundleDocumentTypes array"
register_document 0 csin "NODALAB Circuit" circuit
register_document 1 kpcb "NODALAB PCB" pcb

# Prefer the system-rendered icon while retaining CFBundleIconFile for older macOS.
if ! xcrun --find actool >/dev/null 2>&1 \
    && [ -z "${DEVELOPER_DIR:-}" ] \
    && [ -d /Applications/Xcode.app/Contents/Developer ]; then
  export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
fi
if xcrun --find actool >/dev/null 2>&1; then
  (
    CATALOG_TMP=$(mktemp -d)
    trap 'rm -rf "$CATALOG_TMP"' EXIT
    xcrun actool assets/NODALABAppIcon.icon \
      --compile "$CATALOG_TMP" \
      --app-icon NODALABAppIcon \
      --output-partial-info-plist "$CATALOG_TMP/IconInfo.plist" \
      --enable-on-demand-resources NO \
      --development-region en \
      --target-device mac \
      --minimum-deployment-target 12.0 \
      --platform macosx
    test -s "$CATALOG_TMP/Assets.car"
    cp "$CATALOG_TMP/Assets.car" "dist/NODALAB.app/Contents/Resources/"
    plist_add "Add :CFBundleIconName string NODALABAppIcon"
    if test -s "$CATALOG_TMP/NODALABAppIcon.icns"; then
      cp "$CATALOG_TMP/NODALABAppIcon.icns" "dist/NODALAB.app/Contents/Resources/"
      plist_add "Set :CFBundleIconFile NODALABAppIcon"
    fi
  )
else
  echo "Xcode asset compiler unavailable. Using the static macOS icon." >&2
fi
plutil -lint "$PLIST" >/dev/null
for index in 0 1; do
  /usr/libexec/PlistBuddy -c \
    "Print :CFBundleDocumentTypes:$index:LSItemContentTypes:0" "$PLIST" >/dev/null
  /usr/libexec/PlistBuddy -c \
    "Print :UTExportedTypeDeclarations:$index:UTTypeIconFile" "$PLIST" >/dev/null
done
MACOSX_DEPLOYMENT_TARGET=12.0 xcrun swiftc -emit-library -O \
  scripts/macos_print.swift -o "dist/NODALAB.app/Contents/Frameworks/libnodalab_print.dylib"
codesign --force --deep --sign - "dist/NODALAB.app"

if [ "${1:-}" = "--app-only" ]; then
  exit 0
fi

rm -f "$DMG" "$DMG_RW"
DMG_SIZE_KB=$(du -sk "dist/NODALAB.app" | awk '{print $1 + 12288}')
hdiutil create -size "${DMG_SIZE_KB}k" -fs HFS+ -volname "NODALAB" -ov "$DMG_RW"

MOUNT_DIR=
ICON_TMP=
cleanup() {
  [ -z "$MOUNT_DIR" ] || hdiutil detach "$MOUNT_DIR" -quiet || true
  [ -z "$ICON_TMP" ] || rm -rf "$ICON_TMP"
  rm -f "$DMG_RW"
}
trap cleanup EXIT HUP INT TERM

MOUNT_DIR=$(hdiutil attach -readwrite -noverify -noautoopen "$DMG_RW" | sed -n 's/.*\t\(\/Volumes\/.*\)$/\1/p')
ditto "dist/NODALAB.app" "$MOUNT_DIR/NODALAB.app"
ln -s /Applications "$MOUNT_DIR/Applications"
cp assets/nodalab.icns "$MOUNT_DIR/.VolumeIcon.icns"
SetFile -a V "$MOUNT_DIR/.VolumeIcon.icns"
SetFile -a C "$MOUNT_DIR"

osascript - "$MOUNT_DIR" <<'APPLESCRIPT'
on run argv
set volumeName to do shell script "/usr/bin/basename " & quoted form of (item 1 of argv)
tell application "Finder"
  tell disk volumeName
    open
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set bounds of container window to {100, 100, 740, 500}
    set viewOptions to the icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 128
    set position of item "NODALAB.app" of container window to {180, 210}
    set position of item "Applications" of container window to {470, 210}
    close
  end tell
end tell
end run
APPLESCRIPT

sync
hdiutil detach "$MOUNT_DIR"
MOUNT_DIR=
hdiutil convert "$DMG_RW" -format UDZO -imagekey zlib-level=9 -ov -o "$DMG"

ICON_TMP=$(mktemp -d)
cp assets/nodalab.icns "$ICON_TMP/nodalab.icns"
sips -i "$ICON_TMP/nodalab.icns" >/dev/null
DeRez -only icns "$ICON_TMP/nodalab.icns" > "$ICON_TMP/nodalab.rsrc"
Rez -append "$ICON_TMP/nodalab.rsrc" -o "$DMG"
SetFile -a C "$DMG"
