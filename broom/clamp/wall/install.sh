#!/bin/bash
# Sets up the Clamp wall next to an OpenShell gateway on this computer:
#   1. a private Python environment with gRPC             (~/clamp-wall/venv)
#   2. the gRPC code from OpenShell's proto files         (./_gen)
#   3. the wall itself, listening on an address that both the gateway and the sandbox supervisors can reach
#   4. one [[openshell.supervisor.middleware]] entry in the gateway's config (a backup is kept), and a gateway restart
# usage: install.sh <secrets.json> <wall_log.jsonl>      undo: uninstall.sh
# Local demo only: the wall listens without TLS or login (allow_insecure_transport). A real one needs https.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
SECRETS=${1:?secrets.json}; LOG=${2:?where to write wall_log.jsonl}
HOME_DIR=$HOME/clamp-wall; C=${OPENSHELL_GATEWAY_CONFIG:-$HOME/.config/openshell/gateway.toml}
ADDR=${CLAMP_WALL_ADDR:-$(ip -4 -o addr show eth0 | sed -E 's/.*inet ([0-9.]+).*/\1/')}; PORT=${CLAMP_WALL_PORT:-50551}
mkdir -p "$HOME_DIR"
[ -x "$HOME_DIR/venv/bin/python" ] || python3 -m venv "$HOME_DIR/venv"
"$HOME_DIR/venv/bin/python" -c "import grpc_tools" 2>/dev/null || "$HOME_DIR/venv/bin/pip" install --quiet grpcio grpcio-tools
PY="$HOME_DIR/venv/bin/python" sh "$HERE/build.sh"
if [ -f "$HOME_DIR/wall.pid" ] && kill -0 "$(cat "$HOME_DIR/wall.pid")" 2>/dev/null; then kill "$(cat "$HOME_DIR/wall.pid")"; sleep 1; fi
PYTHONDONTWRITEBYTECODE=1 setsid nohup "$HOME_DIR/venv/bin/python" "$HERE/wall.py" --secrets "$SECRETS" --log "$LOG" --bind "$ADDR:$PORT" > "$HOME_DIR/wall.out" 2>&1 < /dev/null &
echo $! > "$HOME_DIR/wall.pid"
sleep 2; cat "$HOME_DIR/wall.out"
kill -0 "$(cat "$HOME_DIR/wall.pid")" || { echo "the wall did not start"; exit 1; }
# the gateway calls the wall when it starts, so the wall has to be up first
[ -f "$C.before-clamp-wall" ] || cp "$C" "$C.before-clamp-wall"
cp "$C.before-clamp-wall" "$C"
cat >> "$C" <<TOML

# Clamp wall: is handed the body of every allowed request before it leaves a sandbox. Remove this block to undo.
[[openshell.supervisor.middleware]]
name = "clamp-wall"
grpc_endpoint = "http://$ADDR:$PORT"
max_payload_bytes = 1048576
timeout = "3s"
allow_insecure_transport = true
TOML
systemctl --user restart openshell-gateway
for i in $(seq 1 20); do sleep 2; openshell status >/dev/null 2>&1 && break; done
if openshell status >/dev/null 2>&1; then echo "OpenShell gateway is up with the wall registered at $ADDR:$PORT"
else echo "the gateway did not come back: putting its config back"; cp "$C.before-clamp-wall" "$C"; systemctl --user restart openshell-gateway; exit 1; fi
echo 'Attach it to a sandbox by adding this to the sandbox policy:
network_middlewares:
  clamp-wall:
    middleware: clamp-wall
    endpoints:
      include: ["<the host your rules allow>"]
    config:
      mode: redact        # measure | redact | block'
