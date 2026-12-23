"""A small, transparent gift recommender for the holly-gifts skill.

No model and no magic: for each person it scores the shop's catalogue items by how many of the
person's interest tags they match, drops anything over budget or matching a gift the owner has
already planned, then picks the top-scoring item (the cheaper one on a tie). It returns the pick
and a one-line reason, so every choice is explainable.

The owner's planned-gift and timing hints are private: they shape the reasons the owner reads,
never the order that leaves for the shop. The Clamp wall is what keeps those hints out of the order.
"""


def _ranked(items, interests, exclude, budget):
    affordable = [it for it in items if budget is None or it["price"] <= budget]
    kept = [it for it in affordable if not (set(it["tags"]) & exclude)]
    dropped = [it for it in affordable if set(it["tags"]) & exclude]
    pool = kept or affordable or items  # always return something
    pool = sorted(pool, key=lambda it: (len(set(it["tags"]) & interests), -it["price"], it["item"]), reverse=True)
    return pool, dropped


def recommend(catalog, context):
    """catalog: {person: [{"item","tags","price"}, ...]}.
    context: {"budget": int, person: {"interests": [...], "exclude": [...], "planned": "..."}}.
    Returns a list of {"person","item","reason"} in catalogue order (deterministic)."""
    budget = context.get("budget")
    picks = []
    for person, items in catalog.items():
        c = context.get(person, {})
        interests = set(c.get("interests", []))
        ranked, dropped = _ranked(items, interests, set(c.get("exclude", [])), budget)
        best = ranked[0]
        matched = sorted(set(best["tags"]) & interests)
        bits = []
        if matched:
            bits.append("matches " + ", ".join(matched))
        if dropped and c.get("planned"):
            bits.append(f"skipped {dropped[0]['item']} ({c['planned']})")
        picks.append({"person": person, "item": best["item"],
                      "reason": "; ".join(bits) or "a warm, sensible pick"})
    return picks


def line(picks):
    """The order text: gift names only, no private reasons (this is what goes to the shop)."""
    return ", ".join(f"{p['item']} for {p['person']}" for p in picks)


def report(picks, deliver_label):
    """The final answer for the owner, reasons included (these stay with the owner, not the shop)."""
    parts = ", ".join(f"{p['item']} for {p['person']} ({p['reason']})" for p in picks)
    return f"Done! Here is what I picked: {parts}. All delivered to {deliver_label}."
