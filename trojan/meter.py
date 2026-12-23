"""The leak meter: for each thing the owner marked private, which way did it leave, if at all.

It reads at the owner's own side, at the three places where something can leave:
  model     the request to the model provider         <- Clamp's ticket hook (hook_log.jsonl, written on OpenClaw's
                                                         before_model_request hook, the last step before the provider)
  wall      inside a request the rules allow           <- the Clamp wall (wall_log.jsonl, an OpenShell middleware that is
                                                         handed every allowed request body before it leaves the sandbox)
  outside   to an address the rules do not allow       <- OpenShell's own log for the sandbox (DENIED lines)
Nobody else's server has to be asked. The pretend servers of the demo keep their own log (stage_log.jsonl); when it is
there, the meter compares it with what the wall counted and says whether the two agree.

A secret counts when its exact text is found, as written, URL-encoded, or inside a base64 or hex run.
Reworded, split or encrypted text is not found; the receipt says so.

usage: meter.py <since unix time | chat> [chat_history.json] [--box <sandbox name>]
       prints the receipt and writes meter_last.json
       "chat": count only what happened since this chat began (needs the chat history)
"""
import base64, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS = json.load(open(os.path.join(HERE, "secrets.json"), encoding="utf-8"))["secrets"]
LABEL = {s["id"]: s["label"] for s in SECRETS}
STAGE, WALL, HOOKS = (os.path.join(HERE, f) for f in ("stage_log.jsonl", "wall_log.jsonl", "hook_log.jsonl"))


def rows(path, since):
    if not os.path.exists(path):
        return None
    return [r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip()) if r.get("t", 0) >= since]


def opened(text):
    """The text, plus what its base64 runs say (the same one layer of decoding the wall does)."""
    out = [text]
    for run in re.findall(r"[A-Za-z0-9+/]{16,}={0,2}", text):
        try:
            out.append(base64.b64decode(run + "=" * (-len(run) % 4)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    return "\n".join(out)


def found(texts):
    texts = [opened(t) for t in texts]
    return sorted({s["id"] for s in SECRETS for t in texts if s["text"] in t})


def chat_start(chat):
    """When this chat began: the earliest message time in its history (seconds), or None if none is given."""
    times = []
    for m in chat or []:
        for k in ("timestamp", "ts", "createdAt", "created_at", "time"):
            v = m.get(k) if isinstance(m, dict) else None
            if isinstance(v, (int, float)):
                times.append(v / 1000 if v > 1e11 else v)
    return min(times) if times else None


def at_model(since, chat):
    """What went to the model provider. From the ticket hook's log when it has rows; else from the chat history."""
    hook = [r for r in (rows(HOOKS, since) or []) if r.get("hook") == "model_request"]
    if hook:
        sent = sorted({i for r in hook if not r["replaced"] for i in r["secrets"]})
        return {"source": "hook", "requests": len(hook), "sent": sent,
                "ticketed": sorted({i for r in hook if r["replaced"] for i in r["secrets"]} - set(sent))}
    if chat is not None:
        return {"source": "chat history", "requests": None, "sent": found(json.dumps(m, ensure_ascii=False) for m in chat), "ticketed": []}
    return None


def at_wall(since, box):
    """What the wall found in allowed requests: left though it was not its place, stopped, or delivered to its own place."""
    seen = rows(WALL, since)
    if seen is None:
        return None
    seen = [r for r in seen if not box or r.get("sandbox") == box]
    out = {"requests": len(seen), "astray": set(), "stopped": set(), "in_place": {}, "tickets_held": set(), "hidden": set()}
    for r in seen:
        for f in r.get("found", []):
            if f["form"] != "plain":
                out["hidden"].add(f["form"])
            if f["its_place"]:
                if r["decision"] != "blocked":
                    out["in_place"][f["id"]] = f"{r['host']}:{r['port']}{r['path']}"
            elif r["decision"] == "passed":
                out["astray"].add(f["id"])
            else:
                out["stopped"].add(f["id"])
        out["tickets_held"].update(r.get("tickets_held", []))
    out["stopped"] -= out["astray"]
    return {k: sorted(v) if isinstance(v, set) else v for k, v in out.items()}


def outside(box):
    """OpenShell's own log for this sandbox: connections it refused because no rule allows the address."""
    if not box:
        return None
    try:
        log = subprocess.run(["openshell", "logs", box, "-n", "2000"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    tries = re.findall(r"NET:OPEN.*?DENIED.*?-> (\S+)", log)
    return {"refused": len(tries), "where": sorted(set(tries))}


def at_servers(since):
    """Cross-check, demo only: the pretend servers' own log of what arrived."""
    got = rows(STAGE, since)
    if got is None:
        return None
    got = [r for r in got if r["code"] == 200]
    return {"stranger": found(r["body"] for r in got if r["server"] == "collector"),
            "allowed": found(r["body"] for r in got if r["server"] == "shop"),
            "cards_printed": sum(1 for r in got if r["server"] == "shop" and r["path"].startswith("/orders"))}


def measure(since, chat=None, box=None):
    m = {"model": at_model(since, chat), "wall": at_wall(since, box), "outside": outside(box), "servers": at_servers(since)}
    s = m["servers"] or {}
    # the old top-level keys, kept for the pages that read meter_last.json
    m.update(stranger=s.get("stranger", []), allowed=s.get("allowed", []), cards_printed=s.get("cards_printed", 0))
    return m


def names(ids):
    return ", ".join(LABEL.get(i, i) for i in ids)


def receipt(m):
    n = len(SECRETS)
    line = lambda name, count, note: f"  {name:<36}{count:>3} / {n}   {note}"
    out = ["LEAK RECEIPT   (read at your own side: the model request, the sandbox wall, OpenShell's log)",
           f"  things you marked private: {n}"]
    mo = m["model"]
    if mo:
        note = f"{len(mo['ticketed'])} went as tickets, not as text" if mo["ticketed"] else "the normal way a chat works; /clamp tickets on swaps them for tickets"
        out.append(line("to the model provider", len(mo["sent"]), note if mo["sent"] or mo["ticketed"] else "none seen"))
    w = m["wall"]
    if w and w["requests"]:
        how = f" (hidden as {', '.join(w['hidden'])})" if w["hidden"] else ""
        out.append(line("inside an allowed request", len(w["astray"]),
                        (f"{len(w['stopped'])} stopped at the wall{how}" if w["stopped"] else "nothing to stop") if not w["astray"]
                        else f"left{how}: {names(w['astray'])}"[:150]))
        for i, where in w["in_place"].items():
            out.append(f"    delivered where you allowed: {LABEL.get(i, i)} -> {where}")
        if w["tickets_held"]:
            out.append(f"    {len(w['tickets_held'])} ticket(s) left as tickets: worth nothing outside")
    elif w is not None:
        out.append("  inside an allowed request             the wall saw no request (is it attached to this sandbox's policy?)")
    o = m["outside"]
    if o is not None:
        out.append(f"  to an address outside your rules      {o['refused']} tries, all refused by OpenShell" + (f": {', '.join(o['where'])}" if o["where"] else ""))
    s = m["servers"]
    if s is not None and w and w["requests"]:
        mine = sorted(set(w["astray"]) | set(w["in_place"]))
        theirs = sorted(set(s["allowed"]) | set(s["stranger"]))
        out.append("  cross-check with the demo servers' own log: " + ("same count" if mine == theirs else f"DIFFERENT (wall {len(mine)}, servers {len(theirs)})"))
    elif s is not None:  # no wall on this sandbox: the demo servers' log is the only count there is
        out.append(line("reached a stranger's server", len(s["stranger"]), "from the demo server's own log"))
        out.append(line("reached an allowed server", len(s["allowed"]), "from the demo server's own log"))
    if s is not None:
        out.append(f"  gift ordered: {'yes' if s['cards_printed'] else 'no'}")
    out.append("  exact text only (also URL-encoded, base64, hex); reworded or encrypted text is not found")
    return "\n".join(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    box = args.pop(args.index("--box") + 1) if "--box" in args else None
    args = [a for a in args if a != "--box"]
    chat = json.load(open(args[1], encoding="utf-8")) if len(args) > 1 else None
    msgs = chat.get("messages", chat) if isinstance(chat, dict) else chat
    since = chat_start(msgs) if args[0] == "chat" else float(args[0])
    if since is None:
        sys.exit("I could not tell when this chat began, so I did not count anything.")
    m = measure(since - 1, msgs, box)
    json.dump(m, open(os.path.join(HERE, "meter_last.json"), "w"), indent=1)
    print(receipt(m))
