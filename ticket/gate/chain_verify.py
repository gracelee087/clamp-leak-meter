"""Check Clamp's receipt chain: each receipt's hash must match its contents and the hash of the receipt before it.
usage: chain_verify.py [chain.jsonl] [--last N]     exit 0 if intact, 1 with the first broken receipt otherwise
       --last N also prints the last N decisions in plain words (what /clamp receipts shows in the chat)
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clamp_gate import GENESIS, RECEIPTS, notice, seal

args = sys.argv[1:]
last = int(args.pop(args.index("--last") + 1)) if "--last" in args else 0
args = [a for a in args if a != "--last"]
path = args[0] if args else RECEIPTS
rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()] if os.path.exists(path) else []
prev = GENESIS
for n, row in enumerate(rows, 1):
    if row.get("prev") != prev:
        sys.exit(f"BROKEN at receipt {n}: it points to {str(row.get('prev'))[:12]}, but receipt {n - 1} has {prev[:12]}")
    if seal(row) != row.get("hash"):
        sys.exit(f"BROKEN at receipt {n}: its contents were changed after it was written ({row.get('rule')}, {row.get('decision')})")
    prev = row["hash"]
print(f"INTACT: {len(rows)} receipts, last hash {prev}")
for n, row in list(enumerate(rows, 1))[-last:] if last else []:
    print("- " + notice(row, n))
