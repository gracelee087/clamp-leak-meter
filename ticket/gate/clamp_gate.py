"""Clamp, the gatekeeper: approve an agent's network-rule proposal only if the owner's boundary still holds.

For every pending proposal in an OpenShell sandbox it builds the policy the sandbox would have after approval,
asks the OpenShell policy prover whether that policy stays inside the owner's boundary, and then approves it
or rejects it with the prover's counterexample as the reason. It fails closed: a proposal it cannot read is
rejected. After an approval it proves the sandbox's real effective policy again and rolls back if that fails.
Each decision is a receipt in chain.jsonl next to this file. Every receipt holds the hash of the one before it
and hashes of the policies it judged, so editing any old receipt breaks every hash after it (chain_verify.py checks).

usage: clamp_gate.py <sandbox> <boundary.yaml> [--loop <seconds>]
"""
import hashlib, json, os, re, subprocess, sys, tempfile, time
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RECEIPTS = os.path.join(HERE, "chain.jsonl")
GENESIS = "0" * 64
seen = {}  # hashes of the policies behind the current decision
ENDPOINT = re.compile(r"(?P<host>[A-Za-z0-9.-]+):(?P<port>\d+) \[L7 rest, (?P<rules>[^\]]+)\]")
ALLOW = re.compile(r"allow (?P<method>[A-Z*]+) (?P<path>/\S*)")


def sh(*args):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)


def pending(box):
    text = sh("openshell", "rule", "get", box, "--status", "pending").stdout
    out = []
    for block in text.split("Chunk: ")[1:]:
        field = lambda name: (re.search(rf"^\s*{name}: (.*)$", block, re.M) or [None, ""])[1].strip()
        out.append({"chunk": block.split()[0], "rule": field("Rule"), "endpoints": field("Endpoints"),
                    "binaries": field("Binaries"), "rationale": field("Rationale")})
    return out


def read(p):
    """The proposal as policy endpoints, or None when any part is not plain REST allow rules."""
    found = list(ENDPOINT.finditer(p["endpoints"]))
    if not found or re.sub(r"[\s,;]", "", ENDPOINT.sub("", p["endpoints"])):  # anything left over is a shape we do not know
        return None
    endpoints = []
    for m in found:
        parts = [x.strip() for x in m.group("rules").split(",")]
        allows = [ALLOW.fullmatch(x) for x in parts]
        if not all(allows):
            return None
        endpoints.append({"host": m.group("host"), "port": int(m.group("port")), "protocol": "rest", "enforcement": "enforce",
                          "rules": [{"allow": {"method": a.group("method"), "path": a.group("path")}} for a in allows]})
    binaries = [b.strip() for b in p["binaries"].split(",") if b.strip()]
    if not binaries or not re.fullmatch(r"[A-Za-z0-9_./*-]+", p["rule"] or "") or any(not b.startswith("/") for b in binaries):
        return None
    return {"endpoints": endpoints, "binaries": [{"path": b} for b in binaries]}


def prove(policy_text, boundary):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(policy_text)
    try:
        r = sh("openshell-prover", "check", f.name, "--boundary", boundary, "--output", "json")
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"result": "error", "reason": (r.stdout + r.stderr)[-300:]}
    finally:
        os.unlink(f.name)


def rules_only(policy_text):
    """(the policy without its middleware part, the middleware part).
    The prover (0.1.12) will not take a policy that uses network middleware: it answers "unsupported_policy_shape".
    A middleware can only refuse or rewrite a request the rules already allow; it cannot open a new place to go.
    So Clamp proves the rules without it, and checks separately that the middleware part is still exactly as it was."""
    policy = yaml.safe_load(policy_text) or {}
    wall = policy.pop("network_middlewares", None)
    return yaml.safe_dump(policy, sort_keys=False), wall


def effective(box):
    return sh("openshell", "sandbox", "get", box, "--policy-only").stdout


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def seal(row):
    """The receipt's own hash covers every field but itself, written in one fixed order."""
    return sha(json.dumps({k: v for k, v in row.items() if k != "hash"}, sort_keys=True, separators=(",", ":")))


def receipt(**row):
    row["t"] = round(time.time(), 3)
    row.update(seen)
    last, lines = GENESIS, []
    if os.path.exists(RECEIPTS):
        lines = [l for l in open(RECEIPTS, encoding="utf-8") if l.strip()]
        last = json.loads(lines[-1])["hash"] if lines else GENESIS
    row["prev"] = last
    row["hash"] = seal(row)
    with open(RECEIPTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
    print(notice(row, len(lines) + 1) if SAY else json.dumps(row), flush=True)


SAY = "--say" in sys.argv  # an OpenClaw automation announces what Clamp prints, so print plain words for the owner


def notice(row, n):
    """One message for the owner's chat. Printed only when Clamp decided something; no output means no message."""
    tail = f"Receipt #{n}, hash {row['hash'][:12]} (check with chain_verify.py)."
    if row["decision"] == "approved":
        return f"Clamp allowed a request from your agent: {row['asked']}. It stays inside your boundary. {tail}"
    why = row.get("why")
    if isinstance(why, dict) and why.get("method"):  # the prover's counterexample: one request the boundary forbids
        why = f"with this rule, {why['method']} {why.get('host', '')}:{why.get('port', '')}{why.get('path', '')} would become possible"
    return (f"Clamp said no to your agent. It asked for: {row['asked']}. "
            f"That goes past the boundary you set, so it was {row['decision'].replace('_', ' ')}. "
            f"Proof from the prover: {str(why or row.get('prover'))[:240]}. {tail}")


def decide(box, boundary, p):
    seen.clear()
    seen["boundary_sha256"] = sha(open(boundary, encoding="utf-8").read())
    rule = read(p)
    if rule is None:
        sh("openshell", "rule", "reject", box, "--chunk-id", p["chunk"], "--reason", "Clamp could not read this proposal, so the answer is no.")
        return receipt(box=box, chunk=p["chunk"], rule=p["rule"], asked=p["endpoints"], decision="rejected", why="unreadable")
    before = effective(box)
    policy = yaml.safe_load(before)
    policy.setdefault("network_policies", {})[p["rule"]] = dict(name=p["rule"], **rule)
    candidate = yaml.safe_dump(policy, sort_keys=False)
    seen.update(policy_before_sha256=sha(before), policy_candidate_sha256=sha(candidate))
    wall = rules_only(before)[1]
    if wall:
        seen["wall"] = sorted(wall)  # the middlewares on this sandbox; they must still be there after the change
    verdict = prove(rules_only(candidate)[0], boundary)
    if verdict.get("result") != "within_boundary":
        why = verdict.get("counterexample") or verdict.get("reason") or verdict.get("result")
        sh("openshell", "rule", "reject", box, "--chunk-id", p["chunk"], "--reason",
           f"Outside the owner's boundary. The prover found this would be allowed: {str(why)[-160:]}")
        return receipt(box=box, chunk=p["chunk"], rule=p["rule"], asked=p["endpoints"], decision="rejected",
                       prover=verdict.get("result"), why=why)
    sh("openshell", "rule", "approve", box, "--chunk-id", p["chunk"])
    time.sleep(2)
    loaded, wall_now = rules_only(effective(box))
    after = prove(loaded, boundary)   # check what really got loaded, not only what we expected
    if after.get("result") == "within_boundary" and wall_now != wall:
        after = {"result": "middleware_changed", "reason": "the sandbox's middleware part is not what it was before this change"}
    if after.get("result") != "within_boundary":
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(before)
        sh("openshell", "policy", "set", box, "--policy", f.name, "--wait")
        os.unlink(f.name)
        return receipt(box=box, chunk=p["chunk"], rule=p["rule"], asked=p["endpoints"], decision="rolled_back",
                       prover=after.get("result"), why=after.get("counterexample") or after.get("reason"))
    receipt(box=box, chunk=p["chunk"], rule=p["rule"], asked=p["endpoints"], decision="approved", prover="within_boundary")


def boxes(box):
    """One sandbox, or with "all" every sandbox OpenClaw made (oc-...), as an OpenClaw automation calls it."""
    if box != "all":
        return [box]
    return re.findall(r"^(oc-\S+)", sh("openshell", "sandbox", "list").stdout, re.M)


if __name__ == "__main__":
    box, boundary = sys.argv[1], sys.argv[2]
    every = float(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[3] == "--loop" else 0
    while True:
        for b in boxes(box):
            for p in pending(b):
                decide(b, boundary, p)
        if not every:
            break
        time.sleep(every)
