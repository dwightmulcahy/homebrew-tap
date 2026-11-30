#!/usr/bin/env bash
# Style-check, audit, install and test formulae from this checkout.
# Usage: scripts/test_formulae.sh [formula...]   (default: all in Formula/)
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd -P)
tap=dwightmulcahy/tap
tap_dir="$(brew --repository)/Library/Taps/dwightmulcahy/homebrew-tap"

# Make this checkout the tap (setup-homebrew may already have done so).
if [ "$(cd "$tap_dir" 2>/dev/null && pwd -P)" != "$root" ]; then
  mkdir -p "$(dirname "$tap_dir")"
  rm -rf "$tap_dir"
  ln -s "$root" "$tap_dir"
fi

if [ $# -eq 0 ]; then
  set -- $(cd "$root/Formula" && ls -- *.rb 2>/dev/null | sed 's/\.rb$//')
fi
[ $# -gt 0 ] || { echo "No formulae to test."; exit 0; }

export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1

for f in "$@"; do
  echo "::group::$f"
  brew style "$tap/$f"
  brew audit --strict --formula "$tap/$f"
  brew install --formula --build-from-source "$tap/$f"
  brew test "$tap/$f"
  brew uninstall --formula "$f"
  echo "::endgroup::"
done
