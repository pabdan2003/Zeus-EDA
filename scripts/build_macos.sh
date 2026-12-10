#!/usr/bin/env sh
# Build a distributable macOS application and drag-and-drop installer image.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)
DMG="dist/NODALAB-${VERSION}-macOS.dmg"
DMG_RW="dist/.NODALAB-${VERSION}-macOS-rw.dmg"

NATIVE_LIBRARY=$(python3 scripts/build_native.py)

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name NODALAB \
  --osx-bundle-identifier com.github.pabdan2003.nodalab \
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

# Register .csin with a dedicated document icon for Finder.
cp assets/nodalab-circuit.icns "dist/NODALAB.app/Contents/Resources/"
plist_add() {
  /usr/libexec/PlistBuddy -c "$1" "$PLIST"
}
plist_add "Add :UTExportedTypeDeclarations array"
plist_add "Add :UTExportedTypeDeclarations:0 dict"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeIdentifier string com.github.pabdan2003.nodalab.csin"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeDescription string NODALAB Circuit"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeIconFile string nodalab-circuit.icns"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeConformsTo array"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeConformsTo:0 string public.data"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification dict"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.filename-extension array"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.filename-extension:0 string csin"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.mime-type string application/x-nodalab-circuit"
plist_add "Add :CFBundleDocumentTypes array"
plist_add "Add :CFBundleDocumentTypes:0 dict"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeName string NODALAB Circuit"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeRole string Editor"
plist_add "Add :CFBundleDocumentTypes:0:LSHandlerRank string Owner"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeExtensions array"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeExtensions:0 string csin"
plist_add "Add :CFBundleDocumentTypes:0:LSItemContentTypes array"
plist_add "Add :CFBundleDocumentTypes:0:LSItemContentTypes:0 string com.github.pabdan2003.nodalab.csin"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeIconFile string nodalab-circuit.icns"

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
  )
else
  echo "Xcode asset compiler unavailable. Using the static macOS icon." >&2
fi
plutil -lint "$PLIST" >/dev/null
/usr/libexec/PlistBuddy -c \
  "Print :CFBundleDocumentTypes:0:LSItemContentTypes:0" "$PLIST" >/dev/null
/usr/libexec/PlistBuddy -c \
  "Print :UTExportedTypeDeclarations:0:UTTypeIconFile" "$PLIST" >/dev/null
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
