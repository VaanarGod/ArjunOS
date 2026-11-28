#!/usr/bin/env bash
# One version number for the whole of ArjunOS: the Mac app, the iPhone app, the bridge and the website.
# The source of truth is the VERSION file at the repo root. This script copies it everywhere else.
#
#   scripts/version.sh                 show the version and where it is written
#   scripts/version.sh check           fail if any copy differs from VERSION (run before a release)
#   scripts/version.sh bump patch      0.1.0 -> 0.1.1   (also: minor, major, or an exact X.Y.Z)
#   scripts/version.sh tag             create the git tag vX.Y.Z for the current version (local only, never pushes)
#
# The build number (CFBundleVersion / CURRENT_PROJECT_VERSION) comes from the version itself:
# major*10000 + minor*100 + patch, so 0.1.0 is 100 and 1.2.3 is 10203. It always goes up with the version.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VERSION_FILE="VERSION"
PY_INIT="services/python/src/jarvis_bridge/__init__.py"
PYPROJECT="services/python/pyproject.toml"
IOS_PROJ="apps/ios/ArjunPhone.xcodeproj/project.pbxproj"
SWIFT_FILE="apps/macos/Sources/JarvisCore/AppVersion.swift"
WEB_FILE="website/src/data/content.ts"
CHANGELOG="CHANGELOG.md"

die() { echo "ERROR: $*" >&2; exit 1; }
current() { tr -d ' \n' < "$VERSION_FILE"; }
valid() { [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; }
build_number() {
  local IFS=.; read -r a b c <<< "$1"
  (( b < 100 && c < 100 )) || die "minor and patch must stay below 100 (build number scheme)"
  echo $(( a * 10000 + b * 100 + c ))
}

# Each "copy" prints the version it currently holds (empty if missing).
read_py()      { sed -nE 's/^__version__ = "([^"]+)".*/\1/p' "$PY_INIT"; }
read_pyproj()  { sed -nE 's/^version = "([^"]+)".*/\1/p' "$PYPROJECT" | head -1; }
read_ios()     { sed -nE 's/.*MARKETING_VERSION = ([^;]+);.*/\1/p' "$IOS_PROJ" | sort -u | tr '\n' ' ' | sed 's/ $//'; }
read_ios_bld() { sed -nE 's/.*CURRENT_PROJECT_VERSION = ([^;]+);.*/\1/p' "$IOS_PROJ" | sort -u | tr '\n' ' ' | sed 's/ $//'; }
read_swift()   { sed -nE 's/.*static let current = "([^"]+)".*/\1/p' "$SWIFT_FILE"; }
read_swift_b() { sed -nE 's/.*static let build = ([0-9]+).*/\1/p' "$SWIFT_FILE"; }
read_web()     { sed -nE "s/^export const APP_VERSION = '([^']+)'.*/\1/p" "$WEB_FILE"; }

show() {
  local v; v="$(current)"
  printf '%-34s %s\n' "VERSION (source of truth)" "$v" \
    "build number" "$(build_number "$v")" \
    "$PY_INIT" "$(read_py)" \
    "$PYPROJECT" "$(read_pyproj)" \
    "$SWIFT_FILE" "$(read_swift) (build $(read_swift_b))" \
    "$IOS_PROJ" "$(read_ios) (build $(read_ios_bld))" \
    "$WEB_FILE" "$(read_web)" \
    "scripts/package.sh" "reads VERSION"
}

check() {
  local v b bad=0; v="$(current)"; valid "$v" || die "VERSION holds '$v', expected X.Y.Z"; b="$(build_number "$v")"
  chk() { [ "$2" = "$3" ] || { echo "MISMATCH $1: '$2' (expected '$3')"; bad=1; }; }
  chk "$PY_INIT" "$(read_py)" "$v"
  chk "$PYPROJECT" "$(read_pyproj)" "$v"
  chk "$SWIFT_FILE" "$(read_swift)" "$v"
  chk "$SWIFT_FILE build" "$(read_swift_b)" "$b"
  chk "$IOS_PROJ" "$(read_ios)" "$v"
  chk "$IOS_PROJ build" "$(read_ios_bld)" "$b"
  chk "$WEB_FILE" "$(read_web)" "$v"
  grep -q "^## \[$v\]" "$CHANGELOG" || { echo "MISSING $CHANGELOG has no '## [$v]' section"; bad=1; }
  [ $bad = 0 ] && echo "OK: everything is at $v (build $b)"
  return $bad
}

write_all() {
  local v="$1" b; b="$(build_number "$v")"
  echo "$v" > "$VERSION_FILE"
  perl -pi -e "s/^__version__ = \"[^\"]+\"/__version__ = \"$v\"/" "$PY_INIT"
  perl -pi -e "s/^version = \"[^\"]+\"/version = \"$v\"/ if !\$done && /^version = / && (\$done = 1)" "$PYPROJECT"
  perl -pi -e "s/MARKETING_VERSION = [^;]+;/MARKETING_VERSION = $v;/; s/CURRENT_PROJECT_VERSION = [^;]+;/CURRENT_PROJECT_VERSION = $b;/" "$IOS_PROJ"
  perl -pi -e "s/static let current = \"[^\"]+\"/static let current = \"$v\"/; s/static let build = [0-9]+/static let build = $b/" "$SWIFT_FILE"
  perl -pi -e "s/^export const APP_VERSION = '[^']+'/export const APP_VERSION = '$v'/" "$WEB_FILE"
}

bump() {
  local old new; old="$(current)"; valid "$old" || die "VERSION holds '$old'"
  local IFS=.; read -r a b c <<< "$old"; unset IFS
  case "${1:-}" in
    patch) new="$a.$b.$((c + 1))" ;;
    minor) new="$a.$((b + 1)).0" ;;
    major) new="$((a + 1)).0.0" ;;
    *) valid "${1:-}" || die "usage: version.sh bump patch|minor|major|X.Y.Z"; new="$1" ;;
  esac
  [ "$new" != "$old" ] || die "already at $old"
  # Never go backwards: the build number must keep rising for macOS and iOS to accept the update.
  (( $(build_number "$new") > $(build_number "$old") )) || die "$new is not newer than $old"
  grep -q '^## \[Unreleased\]' "$CHANGELOG" || die "$CHANGELOG needs an '## [Unreleased]' section"
  local notes; notes="$(awk '/^## \[Unreleased\]/{f=1;next} /^## \[/{f=0} f' "$CHANGELOG" | grep -v '^[[:space:]]*$' || true)"
  [ -n "$notes" ] || echo "WARNING: nothing under [Unreleased] in $CHANGELOG; the $new entry will be empty."
  write_all "$new"
  perl -0pi -e "s/^## \[Unreleased\]\n/## [Unreleased]\n\n## [$new] - $(date +%Y-%m-%d)\n/m" "$CHANGELOG"
  echo "Bumped $old -> $new (build $(build_number "$new"))."
  check
  echo "Next: review the diff, commit, then run: scripts/version.sh tag"
}

tag() {
  local v; v="$(current)"; check >/dev/null || { check; die "fix the mismatches first"; }
  git rev-parse -q --verify "refs/tags/v$v" >/dev/null && die "tag v$v already exists"
  [ -z "$(git status --porcelain -- "$VERSION_FILE" "$CHANGELOG")" ] || die "commit VERSION and CHANGELOG.md first"
  local notes; notes="$(awk -v v="$v" '$0 ~ "^## \\[" v "\\]" {f=1;next} /^## \[/{f=0} f' "$CHANGELOG")"
  git tag -a "v$v" -m "ArjunOS $v" -m "$notes"
  echo "Created tag v$v (local). To publish it: git push origin v$v"
}

case "${1:-show}" in
  show) show ;;
  check) check ;;
  bump) bump "${2:-}" ;;
  tag) tag ;;
  *) die "usage: version.sh [show|check|bump patch|minor|major|X.Y.Z|tag]" ;;
esac
