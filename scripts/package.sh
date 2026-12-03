#!/usr/bin/env bash
# Builds the ArjunOS macOS app bundle and a DMG.
#   scripts/package.sh              -> dist/ArjunOS.app  and  dist/ArjunOS-<version>.dmg
#   scripts/package.sh --open       -> also launches the app
#   scripts/package.sh --install    -> also copies the app to ~/Applications (no sudo)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${VERSION:-$(tr -d " \n" < "$ROOT/VERSION")}"   # one version for everything; bump with scripts/version.sh
BUILD_NUMBER="$(IFS=. read -r a b c <<< "$VERSION"; echo $(( a * 10000 + b * 100 + c )))"
APP_NAME="ArjunOS"
DIST="$ROOT/dist"
APP="$DIST/$APP_NAME.app"
DMG="$DIST/ArjunOS-$VERSION.dmg"
OPEN=0; INSTALL=0
for a in "$@"; do case "$a" in --open) OPEN=1;; --install) INSTALL=1;; *) echo "unknown option $a" >&2; exit 2;; esac; done

[ "$(uname -s)" = "Darwin" ] || { echo "ERROR: packaging needs macOS." >&2; exit 1; }
command -v swift >/dev/null || { echo "ERROR: swift not found. Install Xcode 15+." >&2; exit 1; }

echo "==> 1/6 Python bridge environment"
APP_SUPPORT="${JARVIS_HOME:-$HOME/Library/Application Support/JarvisOS}"
"$ROOT/scripts/setup.sh"        # idempotent; also picks up any new Python dependencies

echo "==> 2/6 Compiling (release)"
mkdir -p "$DIST"; LOG="$DIST/build.log"
if ! ( cd "$ROOT/apps/macos" && swift build -c release ) >"$LOG" 2>&1; then
  echo; echo "COMPILE FAILED. Errors (paste these lines):"; echo
  CLEAN="$LOG.txt"; perl -pe 's/\e\[[0-9;]*[A-Za-z]//g' "$LOG" > "$CLEAN" 2>/dev/null || cp "$LOG" "$CLEAN"     # the compiler colours its output; strip that first
  ERRS="$(grep -E "\.swift:[0-9]+:[0-9]+: error:" "$CLEAN" | sed 's#.*/Sources/#Sources/#' | sort -u | head -40 || true)"
  if [ -n "$ERRS" ]; then echo "$ERRS"
  else
    echo "(no file-and-line errors found; here is what the build said)"; echo
    OTHER="$(grep -iE "error|fatal|cannot|undefined|not found|failed" "$CLEAN" | sed 's#.*/Sources/#Sources/#' | sort -u | head -30 || true)"
    if [ -n "$OTHER" ]; then echo "$OTHER"; else tail -40 "$CLEAN"; fi
  fi
  echo; echo "(full log: $LOG)   to see more:  grep -n error: \"$CLEAN\" | head -60"; exit 1
fi
BIN="$(cd "$ROOT/apps/macos" && swift build -c release --show-bin-path)/JarvisOS"
[ -x "$BIN" ] || { echo "ERROR: built binary not found at $BIN" >&2; exit 1; }

echo "==> 3/6 Assembling $APP_NAME.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/bridge"
cp "$BIN" "$APP/Contents/MacOS/JarvisOS"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$ROOT/services/python/src/jarvis_bridge" "$APP/Contents/Resources/bridge/"
cp "$ROOT/CHANGELOG.md" "$APP/Contents/Resources/CHANGELOG.md"          # Settings → About → Update log
# Python itself (pinned python-build-standalone, this Mac's architecture), unpacked into Application Support on first run.
# Pin = BridgeSetup.swift standaloneAsset; the checksum is checked here and again by the app.
PY_TAG=20261124; PY_VER=3.12.16
case "$(uname -m)" in arm64) PY_ARCH=aarch64; PY_SHA=9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f; WHEEL_PLAT=macosx_11_0_arm64;;
  *) PY_ARCH=x86_64; PY_SHA=6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd; WHEEL_PLAT=macosx_10_13_x86_64;; esac
PY_FILE="cpython-$PY_VER+$PY_TAG-$PY_ARCH-apple-darwin-install_only_stripped.tar.gz"
PY_CACHE="$ROOT/.borrowed-src/scratch/python-cache"; mkdir -p "$PY_CACHE" "$APP/Contents/Resources/python"
if [ ! -f "$PY_CACHE/$PY_FILE" ] || [ "$(shasum -a 256 "$PY_CACHE/$PY_FILE" | cut -d' ' -f1)" != "$PY_SHA" ]; then
  curl -fsSL -o "$PY_CACHE/$PY_FILE" "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_TAG/${PY_FILE//+/%2B}"
fi
[ "$(shasum -a 256 "$PY_CACHE/$PY_FILE" | cut -d' ' -f1)" = "$PY_SHA" ] || { echo "ERROR: bundled Python checksum mismatch" >&2; exit 1; }
cp "$PY_CACHE/$PY_FILE" "$APP/Contents/Resources/python/"
echo "    Python $PY_VER ($PY_ARCH) bundled"
# the bridge's packages as wheels, so the first-run setup can install them without internet (cp312 = the bundled
# Python; a dev build using another Python falls back to PyPI after asking). Non-fatal: setup then uses PyPI.
WHEELS="$APP/Contents/Resources/wheels"; mkdir -p "$WHEELS"
DEPS="$("$APP_SUPPORT/venv/bin/python3" -c 'import tomllib,sys;print("\n".join(tomllib.load(open(sys.argv[1],"rb"))["project"]["dependencies"]))' "$ROOT/services/python/pyproject.toml")"
for plat in $WHEEL_PLAT; do
  echo "$DEPS" | xargs "$APP_SUPPORT/venv/bin/pip" download --quiet --disable-pip-version-check --only-binary=:all: \
    --python-version 3.12 --implementation cp --platform "$plat" --platform macosx_10_12_x86_64 --platform macosx_10_9_x86_64 \
    --platform macosx_11_0_universal2 --platform macosx_10_9_universal2 -d "$WHEELS" \
    || echo "    (could not fetch wheels for $plat; first-run setup will use PyPI for those)"
done
echo "    $(ls "$WHEELS" | wc -l | tr -d ' ') wheels bundled ($(du -sh "$WHEELS" | cut -f1))"
# markdown + math renderer (offline; test tooling is not shipped)
mkdir -p "$APP/Contents/Resources/web"
rsync -a --exclude node_modules --exclude test --exclude 'package*.json' "$ROOT/apps/macos/Web/" "$APP/Contents/Resources/web/"
[ -f "$APP/Contents/Resources/web/chat.html" ] || { echo "ERROR: renderer assets missing from the bundle" >&2; exit 1; }
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>com.arjunos.app</string>
  <key>CFBundleExecutable</key><string>JarvisOS</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSMicrophoneUsageDescription</key><string>Push-to-talk: ArjunOS listens only while you hold the mic button, turns your speech into text on this Mac and deletes the recording. Meetings: only after you press Transcribe, your side of the call is recorded and transcribed on this Mac. Websites in the built-in browser can ask too, only after you allow it.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>When no local speech model is installed, push-to-talk can use Apple's on-device speech recognition. Your voice is not sent to Apple.</string>
  <key>NSPhotoLibraryUsageDescription</key><string>Only if you turn on Photos in Knowledge sources: ArjunOS looks at your photos on this Mac to write short notes about your days. Nothing is uploaded.</string>
  <key>NSCameraUsageDescription</key><string>Only if a website you open in the built-in browser asks to use your camera, and only after you allow it. ArjunOS itself never uses the camera.</string>
  <key>NSLocalNetworkUsageDescription</key><string>Lets the ArjunOS iPhone app reach this Mac over your Wi-Fi after you pair it. Nothing else on your network is contacted.</string>
  <key>NSBonjourServices</key><array><string>_arjunos._tcp</string></array>
  <key>NSAppleEventsUsageDescription</key><string>When you ask in chat, ArjunOS adds events to Calendar and creates, adds to or reads notes in Notes. It never deletes anything.</string>
  <key>NSCalendarsFullAccessUsageDescription</key><string>Shows your week in Workspace → Calendar and saves events you add there to the Calendar app.</string>
  <key>NSCalendarsUsageDescription</key><string>Shows your week in Workspace → Calendar and saves events you add there to the Calendar app.</string>
  <key>NSRemindersFullAccessUsageDescription</key><string>Shows and adds your to-dos in Workspace → Calendar using the Reminders app.</string>
  <key>NSRemindersUsageDescription</key><string>Shows and adds your to-dos in Workspace → Calendar using the Reminders app.</string>
  <key>NSContactsUsageDescription</key><string>Shows your contacts' names instead of phone numbers in Knowledge → "See what was kept and skipped". Your contacts are read on this Mac only and never stored or sent.</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/><key>NSAllowsArbitraryLoadsInWebContent</key><true/></dict>
</dict></plist>
PLIST

echo "==> 4/6 Icon (non-fatal if it fails)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
if cp "$ROOT/assets/icon/arjunos-icon-mac-1024.png" "$TMP/icon.png" 2>/dev/null || python3 "$ROOT/scripts/make_icon.py" "$TMP/icon.png" 2>/dev/null; then
  mkdir "$TMP/AppIcon.iconset"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns" && echo "    icon ok" || echo "    (icon skipped)"
else echo "    (icon skipped)"; fi

# A stable signing identity keeps the same code requirement on every build, so macOS remembers the permissions
# (Microphone, Accessibility, Screen Recording, Full Disk Access, Automation…) across reinstalls. Ad-hoc signing changes the
# requirement (a cdhash) on every build, which is why macOS asked again after each reinstall.
# Order: $SIGN_IDENTITY, an "Apple Development" certificate, the self-made "Personal Jarvis Local Signing" one, then ad-hoc.
pick_identity() {
  [ -n "${SIGN_IDENTITY:-}" ] && { echo "$SIGN_IDENTITY"; return; }
  local ids; ids="$(security find-identity -v -p codesigning 2>/dev/null)"
  local dev; dev="$(printf '%s\n' "$ids" | sed -nE 's/.*"(Apple Development: [^"]+)".*/\1/p' | head -1)"
  [ -n "$dev" ] && { echo "$dev"; return; }
  printf '%s\n' "$ids" | grep -q '"Personal Jarvis Local Signing"' && { echo "Personal Jarvis Local Signing"; return; }
  echo "-"
}
IDENTITY="$(pick_identity)"
if [ "$IDENTITY" = "-" ]; then echo "==> 5/6 Ad-hoc signing (no signing certificate found; macOS will ask for permissions again after each reinstall)"
else echo "==> 5/6 Signing with \"$IDENTITY\" (stable, so permissions survive reinstalls; not notarized)"; fi
codesign --force --deep --sign "$IDENTITY" "$APP" && codesign --verify --deep --strict "$APP" && echo "    signature ok"
codesign -dr - "$APP" 2>&1 | sed -n 's/^designated => /    requirement: /p'

echo "==> 6/6 Disk image"
STAGE="$TMP/stage"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"; hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
echo
echo "Built:"; echo "  $APP"; echo "  $DMG"
echo "Run it:      open \"$APP\""
echo "Install it:  drag it onto Applications in the DMG, or re-run with --install"
echo "Note: signed ad-hoc, so macOS may ask you to right-click > Open the first time if you move it between Macs."
[ "$INSTALL" = 1 ] && { mkdir -p "$HOME/Applications"; rm -rf "$HOME/Applications/$APP_NAME.app"; cp -R "$APP" "$HOME/Applications/"; echo "Installed to ~/Applications/$APP_NAME.app"; }
[ "$OPEN" = 1 ] && open "$APP"
exit 0
