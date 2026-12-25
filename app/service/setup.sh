#!/usr/bin/env bash
# Set up CAAD's PC service on this computer (Linux): its Python with build123d, the built app, the `caad` command and
# a systemd user service that starts it at boot. Safe to run again after an update. Needs Node 22+ and uv.
#   service/setup.sh [MODELS_FOLDER]     default ~/cad-models, or the one already in ~/.config/caad/config.json
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="$(dirname "$here")"
config="$HOME/.config/caad/config.json"
node="$(command -v node)"

[ -x "$here/.venv/bin/python" ] || uv venv --python 3.14 "$here/.venv"
uv pip install --quiet --python "$here/.venv/bin/python" -r "$here/requirements.txt"
(cd "$app" && { [ -d node_modules ] || npm ci --ignore-scripts; } && npm run build)

mkdir -p -m 700 "$(dirname "$config")"
if [ -n "${1:-}" ] || [ ! -e "$config" ]; then
  "$here/.venv/bin/python" - "$config" "$(realpath -m "${1:-$HOME/cad-models}")" <<'PY'
import json, os, sys
path, models = sys.argv[1:]
config = json.load(open(path)) if os.path.exists(path) else {}
json.dump({**config, "workspace": models}, open(path, "w"), indent=2)
PY
fi

mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user"
printf '#!/bin/sh\nCAAD_NODE="${CAAD_NODE:-%s}" exec "%s" "%s" "$@"\n' "$node" "$here/.venv/bin/python" "$here/cli.py" > "$HOME/.local/bin/caad"
chmod +x "$HOME/.local/bin/caad"
cat > "$HOME/.config/systemd/user/caad.service" <<UNIT
[Unit]
Description=CAAD: browser CAD on this computer's build123d

[Service]
ExecStart="$node" --no-warnings "$here/server.mjs"
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --quiet caad.service
systemctl --user restart caad.service
for _ in $(seq 50); do "$HOME/.local/bin/caad" status 2>/dev/null && break; sleep 0.2; done
echo "Open one of these links once in each browser you use (they hold the access token):"
"$HOME/.local/bin/caad" url
