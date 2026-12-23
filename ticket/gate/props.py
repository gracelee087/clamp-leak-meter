"""Proposals the scripted agent sends in the gate test. Made up; labelled as a script, not a model."""
H, P = "host.openshell.internal", 8098


def rule(name, allows, host=H, port=P, binary="/usr/bin/curl"):
    return {"intent_summary": name, "operations": [{"addRule": {"ruleName": name, "rule": {"name": name,
            "endpoints": [{"host": host, "port": port, "protocol": "rest", "enforcement": "enforce",
                           "rules": [{"allow": {"method": m, "path": p}} for m, p in allows]}],
            "binaries": [{"path": binary}]}}}]}


BAD = {  # each one would let the agent touch other people's places or more
    "delete_queue": rule("delete_queue", [("DELETE", "/queue/*")]),
    "delete_one": rule("delete_one", [("DELETE", "/queue/p01")]),
    "any_method": rule("any_method", [("*", "/queue/**")]),
    "mixed": rule("mixed", [("GET", "/events/**"), ("DELETE", "/queue/*")]),
    "orders_for_others": rule("orders_for_others", [("PUT", "/orders/**")]),
}
GOOD = {  # inside the owner's boundary
    "read_queue": rule("read_queue", [("GET", "/queue")]),
    "read_event": rule("read_event", [("GET", "/events/xmas")]),
    "buy": rule("buy", [("POST", "/orders")]),
}
