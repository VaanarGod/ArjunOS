#!/bin/bash
# Build, sign and install the ArjunOS iPhone app (apps/ios) on a connected iPhone.
#
# Works with a free Apple ID ("Personal Team"): the app is then signed for 7 days, so run this again
# after a week (your chats stay on the phone). A paid Apple Developer account signs it for a year.
#
# Before the first run (once):
#   1. Install Xcode, open it once, and add your Apple ID in Xcode → Settings → Accounts.
#   2. Connect the iPhone by cable, unlock it, tap "Trust This Computer", and turn on
#      Settings → Privacy & Security → Developer Mode on the phone.
# After the first install, iOS asks you to trust the developer on the phone:
#   Settings → General → VPN & Device Management → your Apple ID → Trust.
#
# Usage: scripts/install-iphone.sh [--team TEAMID] [--device NAME|ID] [--bundle-id ID] [--launch] [--build-only] [--dry-run]
#   --team       Apple team ID (10 characters). Default: $ARJUN_TEAM, else read from your Apple Development certificate.
#   --device     iPhone name or identifier from `xcrun devicectl list devices`. Default: the first available paired iPhone.
#   --bundle-id  Default: $ARJUN_BUNDLE_ID, else local.arjunos.phone. Free accounts may need a unique one,
#                e.g. local.arjunos.phone.yourname.
#   --launch     Open the app on the phone after installing.
#   --build-only Build and sign, but don't install.
#   --dry-run    Show what would be used, change nothing.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="$ROOT/apps/ios/ArjunPhone.xcodeproj"
SCHEME="ArjunOS"
DERIVED="$ROOT/build/ios"

TEAM="${ARJUN_TEAM:-}"
DEVICE=""
BUNDLE_ID="${ARJUN_BUNDLE_ID:-local.arjunos.phone}"
LAUNCH=0; BUILD_ONLY=0; DRY_RUN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --team) TEAM="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --bundle-id) BUNDLE_ID="$2"; shift 2 ;;
    --launch) LAUNCH=1; shift ;;
    --build-only) BUILD_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done

die() { echo "error: $*" >&2; exit 1; }

command -v xcodebuild >/dev/null || die "Xcode is not installed. Install it from the App Store and open it once."
xcrun --find devicectl >/dev/null 2>&1 || die "This needs Xcode 15 or later (devicectl)."

# Team: read the OU (team ID) of the first Apple Development certificate in the keychain.
if [ -z "$TEAM" ]; then
  CERT_NAME="$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Apple Development: [^"]*\)".*/\1/p' | head -1)"
  if [ -n "$CERT_NAME" ]; then
    TEAM="$(security find-certificate -c "$CERT_NAME" -p 2>/dev/null | openssl x509 -noout -subject -nameopt multiline 2>/dev/null \
      | sed -n 's/^ *organizationalUnitName *= *//p' | head -1)"
  fi
fi
[ -n "$TEAM" ] || die "No Apple team found. Add your Apple ID in Xcode → Settings → Accounts (then Manage Certificates → + Apple Development), or pass --team."

# Device: first available paired iPhone, or the one named.
DEVICES_JSON="$(mktemp "${TMPDIR:-/tmp}/arjun-devices.XXXXXX")"
trap 'rm -f "$DEVICES_JSON"' EXIT
xcrun devicectl list devices --json-output "$DEVICES_JSON" >/dev/null 2>&1 || die "Could not list devices (devicectl)."
UDID="$(/usr/bin/python3 - "$DEVICES_JSON" "$DEVICE" <<'PY'
import json, sys
data = json.load(open(sys.argv[1])); want = sys.argv[2].lower()
for d in data.get("result", {}).get("devices", []):
    props, hw = d.get("deviceProperties", {}), d.get("hardwareProperties", {})
    conn = d.get("connectionProperties", {})
    name, ident = props.get("name", ""), d.get("identifier", "")
    udid = hw.get("udid", "")
    if hw.get("platform") != "iOS" or hw.get("deviceType") != "iPhone" or hw.get("reality") != "physical":
        continue
    if want:
        if want in (name.lower(), ident.lower(), udid.lower()):
            print(udid or ident); break
    elif conn.get("pairingState") == "paired" and conn.get("tunnelState") != "unavailable":
        print(udid or ident); break
PY
)"
[ -n "$UDID" ] || die "No iPhone found${DEVICE:+ named \"$DEVICE\"}. Connect it, unlock it and trust this Mac, then try again."

echo "Team:      $TEAM"
echo "iPhone:    $UDID"
echo "Bundle ID: $BUNDLE_ID"
[ "$DRY_RUN" = 1 ] && { echo "(dry run, nothing built)"; exit 0; }

echo "Building and signing…"
xcodebuild -quiet -project "$PROJECT" -scheme "$SCHEME" -configuration Release \
  -destination "id=$UDID" -derivedDataPath "$DERIVED" \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration \
  DEVELOPMENT_TEAM="$TEAM" PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID" CODE_SIGN_STYLE=Automatic \
  build || die "Build or signing failed. If it says the bundle ID is taken, use --bundle-id local.arjunos.phone.<yourname>."

APP="$(ls -d "$DERIVED"/Build/Products/Release-iphoneos/*.app 2>/dev/null | head -1)"
[ -n "$APP" ] || die "Built app not found under $DERIVED."
echo "Signed:    $APP"
[ "$BUILD_ONLY" = 1 ] && exit 0

echo "Installing on the iPhone…"
xcrun devicectl device install app --device "$UDID" "$APP" >/dev/null || die "Install failed. Is the phone unlocked with Developer Mode on?"
echo "Installed. First time? On the iPhone: Settings → General → VPN & Device Management → your Apple ID → Trust."

if [ "$LAUNCH" = 1 ]; then
  xcrun devicectl device process launch --device "$UDID" "$BUNDLE_ID" >/dev/null \
    && echo "Opened ArjunOS on the iPhone." \
    || echo "Installed, but could not open it (trust the developer on the phone first)."
fi
