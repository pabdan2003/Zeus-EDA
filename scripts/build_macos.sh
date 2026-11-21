#!/usr/bin/env sh
# Build a distributable macOS application and drag-and-drop installer image.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)
DMG="dist/Moon-${VERSION}-macOS.dmg"
DMG_RW="dist/.Moon-${VERSION}-macOS-rw.dmg"

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name Moon \
  --osx-bundle-identifier com.github.pabdan2003.kirho \
  --icon assets/apple-icon.icns \
  --add-data "moon/assets/apple-icon.png:moon/assets" \
  --add-data "moon/translations:moon/translations" \
  main.py

PLIST="dist/Moon.app/Contents/Info.plist"

/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" \
  "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $VERSION" \
  "$PLIST" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" \
    "$PLIST"

# Register .csin so Finder can use Moon's document icon and open the file.
cp assets/apple-icon.icns "dist/Moon.app/Contents/Resources/apple-icon.icns"
plist_add() {
  /usr/libexec/PlistBuddy -c "$1" "$PLIST"
}
plist_add "Add :UTExportedTypeDeclarations array"
plist_add "Add :UTExportedTypeDeclarations:0 dict"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeIdentifier string com.github.pabdan2003.kirho.csin"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeDescription string Moon Circuit"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeIconFile string apple-icon.icns"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeConformsTo array"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeConformsTo:0 string public.data"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification dict"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.filename-extension array"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.filename-extension:0 string csin"
plist_add "Add :UTExportedTypeDeclarations:0:UTTypeTagSpecification:public.mime-type string application/x-kirho-circuit"
plist_add "Add :CFBundleDocumentTypes array"
plist_add "Add :CFBundleDocumentTypes:0 dict"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeName string Moon Circuit"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeRole string Editor"
plist_add "Add :CFBundleDocumentTypes:0:LSHandlerRank string Owner"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeExtensions array"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeExtensions:0 string csin"
plist_add "Add :CFBundleDocumentTypes:0:LSItemContentTypes array"
plist_add "Add :CFBundleDocumentTypes:0:LSItemContentTypes:0 string com.github.pabdan2003.kirho.csin"
plist_add "Add :CFBundleDocumentTypes:0:CFBundleTypeIconFile string apple-icon.icns"
plutil -lint "$PLIST" >/dev/null
/usr/libexec/PlistBuddy -c \
  "Print :CFBundleDocumentTypes:0:LSItemContentTypes:0" "$PLIST" >/dev/null
/usr/libexec/PlistBuddy -c \
  "Print :UTExportedTypeDeclarations:0:UTTypeIconFile" "$PLIST" >/dev/null
codesign --force --deep --sign - "dist/Moon.app"

rm -f "$DMG" "$DMG_RW"
DMG_SIZE_KB=$(du -sk "dist/Moon.app" | awk '{print $1 + 12288}')
hdiutil create -size "${DMG_SIZE_KB}k" -fs HFS+ -volname "Moon" -ov "$DMG_RW"

MOUNT_DIR=
ICON_TMP=
cleanup() {
  [ -z "$MOUNT_DIR" ] || hdiutil detach "$MOUNT_DIR" -quiet || true
  [ -z "$ICON_TMP" ] || rm -rf "$ICON_TMP"
  rm -f "$DMG_RW"
}
trap cleanup EXIT HUP INT TERM

MOUNT_DIR=$(hdiutil attach -readwrite -noverify -noautoopen "$DMG_RW" | sed -n 's/.*\t\(\/Volumes\/.*\)$/\1/p')
ditto "dist/Moon.app" "$MOUNT_DIR/Moon.app"
ln -s /Applications "$MOUNT_DIR/Applications"
mkdir "$MOUNT_DIR/.background"
cp assets/dmg-background.png "$MOUNT_DIR/.background/background.png"
cp assets/apple-icon.icns "$MOUNT_DIR/.VolumeIcon.icns"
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
    set background picture of viewOptions to file ".background:background.png"
    set position of item "Moon.app" of container window to {180, 210}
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
cp assets/apple-icon.icns "$ICON_TMP/apple-icon.icns"
sips -i "$ICON_TMP/apple-icon.icns" >/dev/null
DeRez -only icns "$ICON_TMP/apple-icon.icns" > "$ICON_TMP/moon.rsrc"
Rez -append "$ICON_TMP/moon.rsrc" -o "$DMG"
SetFile -a C "$DMG"
