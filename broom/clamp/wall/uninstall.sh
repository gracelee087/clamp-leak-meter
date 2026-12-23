#!/bin/bash
# Undo install.sh: put the gateway's config back, restart the gateway, stop the wall.
C=${OPENSHELL_GATEWAY_CONFIG:-$HOME/.config/openshell/gateway.toml}
[ -f "$C.before-clamp-wall" ] && cp "$C.before-clamp-wall" "$C" && rm "$C.before-clamp-wall" && systemctl --user restart openshell-gateway && echo "gateway config restored"
[ -f "$HOME/clamp-wall/wall.pid" ] && kill "$(cat "$HOME/clamp-wall/wall.pid")" 2>/dev/null && rm "$HOME/clamp-wall/wall.pid" && echo "wall stopped"
