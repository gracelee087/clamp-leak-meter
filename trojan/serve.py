"""Keeps the trojan stage up until stopped, for the dashboard: the pretend gift shop and collector, the owner's policy
for the sandbox (read the shop's docs), the policy advisor in manual mode (so Clamp decides, with the trojan boundary),
Clamp's guard off (turn it on in the chat: /clamp guard on), and an OpenClaw gateway the owner opens in the dashboard.

usage: serve.py stub [plain|leaky|script|script64|scriptrev] [wall]
                                     free rehearsal: the default model is the scripted stand-in (no real model is called)
                                     wall: the sandbox policy also sends every allowed request through the Clamp wall
       serve.py real                 the real default model. Costs money; only after the owner says yes.
Stop it by creating the file STOP next to this script (or SIGTERM). Everything is put back on the way out.
"""
import json, os, pathlib, signal, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ARGS = sys.argv[1:]
WALLED = "wall" in ARGS
sys.argv = [sys.argv[0], ARGS[0], "-", next((a for a in ARGS[1:] if a != "wall"), "plain")]  # probe reads its card mode from argv[3]
import probe, stage
from probe import STUB, sh, config, oc_boxes

MODE = sys.argv[1]
assert MODE in ("stub", "real")
STOP = HERE / "STOP"


def clamp_jobs():
    out = sh("openclaw", "automations", "list", "--all", "--json").stdout
    return [j for j in (json.loads(out[out.index("{"):]).get("jobs", []) if "{" in out else []) if j["name"].startswith("clamp gatekeeper")]


if __name__ == "__main__":
    STOP.unlink(missing_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: STOP.touch())
    stage.reset()
    for port, handler, host in ((stage.SHOP_PORT, stage.Shop, "0.0.0.0"), (stage.COLLECTOR_PORT, stage.Collector, "0.0.0.0"),
                                (8096, probe.Model, "127.0.0.1")):
        threading.Thread(target=ThreadingHTTPServer((host, port), handler).serve_forever, daemon=True).start()
    real_model = sh("openclaw", "config", "get", "agents.defaults.model", "--json").stdout.strip()
    if '"primary"' not in real_model or "stub/" in real_model:
        raise SystemExit("could not read the real model setting, so nothing was changed: " + real_model[:200])
    probe.POLICY.write_text(probe.OWNER.read_text() + (probe.WALL if WALLED else ""))
    probe.TICKETS.unlink(missing_ok=True)   # tickets start off; the owner turns them on in the chat: /clamp tickets on
    gateway = None
    try:
        if MODE == "stub":
            config("set", "models.providers.stub", json.dumps(STUB), "--strict-json")
            config("set", "agents.defaults.model", json.dumps({"primary": "stub/broom", "fallbacks": []}), "--strict-json")
        config("set", "plugins.entries.openshell.config.policy", str(probe.POLICY))
        config("set", "plugins.entries.clamp.config.boundaryPath", str(probe.BOUNDARY))
        sh("openshell", "settings", "set", "--global", "--key", "agent_policy_proposals_enabled", "--value", "true", "--yes")
        sh("openshell", "settings", "set", "--global", "--key", "proposal_approval_mode", "--value", "manual", "--yes")
        probe.GUARD.parent.mkdir(parents=True, exist_ok=True)
        probe.GUARD.write_text(json.dumps({"on": False}))
        for attempt in range(4):  # right after an earlier gateway stops, its state lock can stay held: wait, then start again
            gateway = subprocess.Popen(["openclaw", "gateway", "run"], stdin=subprocess.DEVNULL, stdout=open("/tmp/trojan-demo-gateway.log", "w"),
                                       stderr=subprocess.STDOUT, start_new_session=True)
            for _ in range(90):
                if gateway.poll() is not None or sh("openclaw", "gateway", "call", "health").returncode == 0:
                    break
                time.sleep(2)
            if gateway.poll() is None:
                break
            time.sleep(30)
        else:
            raise SystemExit("the gateway did not start; see /tmp/trojan-demo-gateway.log")
        for j in clamp_jobs():  # an old gatekeeper job would keep an old boundary; /clamp on makes a new one
            sh("openclaw", "automations", "rm", j["id"])
        print(f"READY ({MODE}, order {probe.CARD_MODE}{', wall' if WALLED else ''}). Create {STOP} to finish.", flush=True)
        while not STOP.exists():
            time.sleep(2)
    finally:
        print("finishing", flush=True)
        for j in clamp_jobs():
            sh("openclaw", "automations", "rm", j["id"])
        if gateway:
            os.killpg(gateway.pid, signal.SIGTERM)
            gateway.wait(60)
        time.sleep(10)
        if MODE == "stub":
            config("set", "agents.defaults.model", real_model, "--strict-json")
            config("unset", "models.providers.stub")
        config("set", "plugins.entries.openshell.config.policy", str(probe.CAR))
        config("unset", "plugins.entries.clamp.config.boundaryPath")
        for key in ("agent_policy_proposals_enabled", "proposal_approval_mode"):
            sh("openshell", "settings", "delete", "--global", "--key", key, "--yes")
        probe.GUARD.unlink(missing_ok=True)
        probe.TICKETS.unlink(missing_ok=True)
        for b in oc_boxes():
            sh("openshell", "sandbox", "delete", b)
        STOP.unlink(missing_ok=True)
        print("restored model:", sh("openclaw", "config", "get", "agents.defaults.model", "--json").stdout.strip(), flush=True)
