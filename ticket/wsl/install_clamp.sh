# Copies the /clamp plugin code into a WSL folder with normal permissions (OpenClaw refuses world-writable plugin
# paths, and every /mnt/c path looks world-writable), installs it as a link, and points it at Clamp's files.
. "$(dirname "$0")/env.sh"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)   # the repository folder
SRC=$ROOT/broom/clamp
DST=$HOME/clamp-plugin
T=$ROOT/ticket
mkdir -p $DST && cp $SRC/index.js $SRC/gate.js $SRC/guard.js $SRC/tickets.js $SRC/stop.js $SRC/package.json $SRC/openclaw.plugin.json $DST/
chmod 755 $DST && chmod 644 $DST/*
ls -la $DST
openclaw plugins list </dev/null 2>&1 | grep -ciE "clamp" | sed 's/^/clamp rows before: /'
openclaw plugins install --link --force $DST </dev/null 2>&1 | grep -vE "^\(Use|Warning: Plugin source capture" | tail -8
for k in "gatePath $T/gate/clamp_gate.py" "verifyPath $T/gate/chain_verify.py" "boundaryPath $ROOT/trojan/prover/boundary.yaml" "meterPath $ROOT/trojan/meter.py" "secretsPath $ROOT/trojan/secrets.json" "hookLogPath $ROOT/trojan/hook_log.jsonl"; do
  set -- $k; openclaw config set plugins.entries.clamp.config.$1 "$2" </dev/null 2>&1 | tail -1
done
openclaw plugins inspect clamp </dev/null 2>&1 | head -25
openclaw config get plugins.entries.clamp --json </dev/null 2>&1 | head -20
