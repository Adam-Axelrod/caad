#!/usr/bin/env bash
# Get cadmpeg, the program `caad import` reads Fusion files with (Apache-2.0, https://github.com/cadmpeg/cadmpeg):
# this version, checked against the checksum here.
set -euo pipefail
version=v0.7.17
case "$(uname -m)" in
  x86_64) target=x86_64-unknown-linux-gnu sum=2d937919d49d6d1c5af776d366479ccf61609f239844ea03ca45547edd271733 ;;
  *) echo "No checksum here for $(uname -m)" >&2; exit 1 ;;
esac
to="$HOME/.local/share/caad"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
curl -fsSL -o "$work/cadmpeg.tar.xz" "https://github.com/cadmpeg/cadmpeg/releases/download/$version/cadmpeg-$target.tar.xz"
echo "$sum  $work/cadmpeg.tar.xz" | sha256sum -c --quiet
tar -xJf "$work/cadmpeg.tar.xz" -C "$work"
mkdir -p "$to"
install -m 755 "$work/cadmpeg-$target/cadmpeg" "$to/cadmpeg"
echo "cadmpeg $version: $to/cadmpeg"
