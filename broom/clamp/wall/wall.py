"""Clamp wall: an OpenShell supervisor middleware.

OpenShell calls this service for every request its policy has already allowed, just before the request leaves
the sandbox. So it sees what really goes out, whoever sent it: a command the agent typed, or a script a skill ran.

The wall reads the request body and looks for the owner's marked secrets (secrets.json):
as plain text, URL-encoded, or inside a base64 or hex run.

Each secret may list the places it is allowed to go ("to": ["host:port/path", ...]). Everything else is "not its place".
    mode measure   count and let through
    mode redact    a secret going somewhere that is not its place is replaced by its ticket, [[clamp:s03]]
    mode block     such a request is refused (the sandbox gets 403)
A ticket going to that secret's place is swapped for the real text, so the agent never has to hold it.

Every request is one line in the log: where it went, which program sent it, which secrets were in it, what was done.
Request bodies are never written to the log.

Limits: exact text only, after one layer of decoding. A reworded, split, encrypted or compressed secret gets through.
The service listens without TLS or login, for a local demo only; a real one needs https and the gateway's token.

Run:  python wall.py --secrets <secrets.json> --log <wall_log.jsonl> [--bind 127.0.0.1:50551]
"""
import argparse, base64, binascii, json, os, re, sys, threading, time, urllib.parse
from concurrent import futures

import grpc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gen"))
import extension_pb2 as ext                       # noqa: E402
import supervisor_middleware_pb2 as mw            # noqa: E402
import supervisor_middleware_pb2_grpc as mwg      # noqa: E402

NAME, VERSION = "clamp-wall", "0.1.0"
MAX_BODY = 1024 * 1024
MODES = ("measure", "redact", "block")
TICKET = re.compile(r"\[\[clamp:([A-Za-z0-9_-]+)\]\]")
B64 = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")
HEX = re.compile(r"(?:[0-9a-fA-F]{2}){8,}")
lock = threading.Lock()


def ticket(sid):
    return f"[[clamp:{sid}]]"


def its_place(secret, where):
    return any(where.startswith(p) for p in secret.get("to", []))


def plain(text, secrets, where, redact, found, form):
    """Find each secret in text (as written, and URL-encoded). Replace the ones not going to their place."""
    for s in secrets:
        shapes = [(s["text"], form)]
        if form == "plain":
            shapes += [(q, "url") for q in {urllib.parse.quote(s["text"]), urllib.parse.quote_plus(s["text"])} if q != s["text"]]
            rev = s["text"][::-1]  # the secret written backwards; replaced by a plain ticket so the real text does not leave
            if rev != s["text"]:
                shapes.append((rev, "reversed"))
        for shape, how in shapes:
            n = text.count(shape)
            if not n:
                continue
            ok = its_place(s, where)
            found.append({"id": s["id"], "form": how, "count": n, "its_place": ok})
            if redact and not ok:
                text = text.replace(shape, ticket(s["id"]))
    return text


def runs(text, secrets, where, redact, found):
    """Look inside base64 and hex runs. A run that hides a secret is rewritten with the secret taken out."""
    def opened(pattern, decode, encode, form):
        def sub(m):
            try:
                inner = decode(m.group(0)).decode("utf-8")
            except (ValueError, binascii.Error, UnicodeDecodeError):
                return m.group(0)
            before = len(found)
            clean = plain(inner, secrets, where, redact, found, form)
            return encode(clean.encode()) if len(found) > before and clean != inner else m.group(0)
        return pattern.sub(sub, text)

    def b64(run):
        run = run.replace("-", "+").replace("_", "/")
        return base64.b64decode(run + "=" * (-len(run) % 4), validate=True)

    text = opened(B64, b64, lambda b: base64.b64encode(b).decode(), "base64")
    return opened(HEX, bytes.fromhex, lambda b: b.hex(), "hex")


def inspect(body, secrets, where, mode):
    """Returns (new body or None, what happened). The heart of the wall; no OpenShell types here."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None, {"decision": "unreadable", "found": []}
    found, swapped, held = [], [], []
    by_id = {s["id"]: s for s in secrets}

    def swap(m):  # a ticket: put the real text in only if this is that secret's place
        s = by_id.get(m.group(1))
        if s and its_place(s, where):
            swapped.append(s["id"])
            return s["text"]
        held.append(m.group(1))
        return m.group(0)

    out = TICKET.sub(swap, text)
    redact = mode == "redact"
    out = plain(out, secrets, where, redact, found, "plain")
    out = runs(out, secrets, where, redact, found)
    # the swapped-in secrets are found again above with its_place true; they are not leaks
    astray = sorted({f["id"] for f in found if not f["its_place"]})
    what = {"found": found, "swapped_in": sorted(set(swapped)), "tickets_held": sorted(set(held)), "astray": astray}
    if astray and mode == "block":
        return None, dict(what, decision="blocked")
    if out != text:
        return out.encode("utf-8"), dict(what, decision="changed")
    return None, dict(what, decision="passed")


class Wall(mwg.SupervisorMiddlewareServicer, mwg.HttpHooksServicer):
    def __init__(self, secrets_path, log_path):
        self.secrets_path, self.log_path = secrets_path, log_path

    def secrets(self):  # read every time, so the owner can mark a new secret without a restart
        with open(self.secrets_path, encoding="utf-8") as f:
            marked = [s for s in json.load(f)["secrets"] if s.get("text")]
        return sorted(marked, key=lambda s: -len(s["text"]))  # longest first: one secret can sit inside another

    def write(self, row):
        with lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def Describe(self, request, context):
        bindings = [mw.MiddlewareBinding(operation=mw.SUPERVISOR_MIDDLEWARE_OPERATION_HTTP_REQUEST,
                                         phase=mw.SUPERVISOR_MIDDLEWARE_PHASE_PRE_CREDENTIALS,
                                         max_payload_bytes=MAX_BODY)]
        if os.environ.get("CLAMP_WALL_RESPONSE") == "1":  # feature 4: also inspect the reply coming back; off by default (0.1.12 support unverified)
            bindings.append(mw.MiddlewareBinding(operation=mw.SUPERVISOR_MIDDLEWARE_OPERATION_HTTP_RESPONSE,
                                                 phase=mw.SUPERVISOR_MIDDLEWARE_PHASE_PRE_RETURN,
                                                 max_payload_bytes=MAX_BODY))
        return mw.MiddlewareManifest(
            name=NAME, service_version=VERSION, bindings=bindings,
            extension=ext.PeerMetadata(
                protocol_version=ext.ProtocolVersion(major=1, minor=0),
                implementation_name=NAME, implementation_version=VERSION,
                supported_capabilities=["openshell.supervisor-middleware.contract", "openshell.supervisor-middleware.http-hooks"],
                required_capabilities=["openshell.supervisor-middleware.http-hooks"]))

    def ValidateConfig(self, request, context):
        mode = dict(request.config).get("mode", "measure")
        if mode not in MODES:
            return mw.ValidateConfigResponse(valid=False, reason=f"mode must be one of {', '.join(MODES)}")
        return mw.ValidateConfigResponse(valid=True)

    def EvaluateHttpRequestHook(self, events, context):
        row, mode, where = {}, "measure", ""
        for ev in events:
            kind = ev.WhichOneof("event")
            if kind == "preflight":
                p, t = ev.preflight, ev.preflight.request.target
                mode = dict(p.config).get("mode", "measure")
                is_resp = p.phase == mw.SUPERVISOR_MIDDLEWARE_PHASE_PRE_RETURN  # a reply on its way back into the sandbox
                # a reply is never a secret's "place": every marked secret in it is stripped (an allowed server can echo one back)
                where = "__response__" if is_resp else f"{t.host}:{t.port}{t.path}"
                row = {"t": round(time.time(), 3), "request": p.context.request_id, "sandbox": p.context.sandbox,
                       "program": p.context.originating_process.binary, "method": t.method, "host": t.host, "port": t.port,
                       "path": t.path, "mode": mode, "at": "response" if is_resp else "request"}
                # The search address (query string), requests only: the wall can read it (proto target.query) but has no way
                # to rewrite it in place, so a marked secret that is not its place is refused outright, even in redact mode.
                if t.query and not is_resp:
                    _, qw = inspect(t.query.encode("utf-8"), self.secrets(), where, "measure")
                    if qw["found"]:
                        stop_q = bool(qw["astray"]) and mode != "measure"
                        self.write(dict(row, bytes=0, at="query", found=qw["found"], astray=qw["astray"],
                                        decision="blocked_query" if stop_q else "passed"))
                        if stop_q:
                            yield mw.HttpRequestHookResult(deny=mw.HttpDenial(diagnostics=mw.MiddlewareDiagnostics(
                                reason="a marked secret was in the search address, which cannot be rewritten in place",
                                reason_code="clamp_secret_in_query",
                                findings=[mw.Finding(type="secret", label=i, count=1) for i in qw["astray"]])))
                            continue
                if mw.HTTP_BODY_MODE_WHOLE_BODY in p.permitted_body_modes:
                    limit = min(MAX_BODY, p.limits.max_whole_body_bytes or MAX_BODY)
                    yield mw.HttpRequestHookResult(preflight_result=mw.HttpPreflightResult(
                        inspect=mw.HttpInspect(whole_body=mw.HttpWholeBodyMode(max_body_bytes=limit))))
                else:  # nothing to read (a GET, say), or a body the wall cannot be given
                    why = [mw.HttpBodyUnavailableReason.Name(u.reason).rsplit("_REASON_", 1)[-1].lower() for u in p.unavailable_body_modes
                           if u.mode == mw.HTTP_BODY_MODE_WHOLE_BODY]
                    self.write(dict(row, bytes=0, decision="no_body", why=why, found=[]))
                    yield mw.HttpRequestHookResult(preflight_result=mw.HttpPreflightResult(continue_without_body=mw.HttpContinue()))
            elif kind == "whole_body":
                body = ev.whole_body.data
                new, what = inspect(body, self.secrets(), where, mode)
                self.write(dict(row, bytes=len(body), **what))
                if what["decision"] == "blocked":
                    yield mw.HttpRequestHookResult(deny=mw.HttpDenial(diagnostics=mw.MiddlewareDiagnostics(
                        reason="a marked secret was going somewhere that is not its place", reason_code="clamp_secret_astray",
                        findings=[mw.Finding(type="secret", label=i, count=1) for i in what["astray"]])))
                elif new is None:
                    yield mw.HttpRequestHookResult(whole_body_result=mw.HttpWholeBodyResult(unchanged=mw.HttpUnchanged()))
                else:
                    yield mw.HttpRequestHookResult(whole_body_result=mw.HttpWholeBodyResult(replacement=new))
            elif kind == "session_end":
                return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--secrets", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--bind", default="127.0.0.1:50551")
    a = ap.parse_args()
    big = [("grpc.max_receive_message_length", 5 * MAX_BODY), ("grpc.max_send_message_length", 5 * MAX_BODY)]
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=32), options=big)
    wall = Wall(a.secrets, a.log)
    mwg.add_SupervisorMiddlewareServicer_to_server(wall, server)
    mwg.add_HttpHooksServicer_to_server(wall, server)
    if not server.add_insecure_port(a.bind):
        sys.exit(f"cannot listen on {a.bind}")
    server.start()
    print(f"clamp wall listening on {a.bind}", flush=True)
    server.wait_for_termination()


if __name__ == "__main__":
    main()
