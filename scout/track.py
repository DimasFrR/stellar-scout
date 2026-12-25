"""Track record: append-only verdict log + honest re-grading.

Every verdict the scout issues can be appended to a JSONL log with
its timestamp, asset, verdict and key metrics (plus the snapshot
hash and testnet receipt when anchored). Later, `grade` re-runs the
exit check for each logged verdict and reports hit/miss honestly:

  BUYABLE  hit if an exit path still exists, miss if it vanished
  NO_EXIT  hit if there is still no exit, miss if one appeared
  CAUTION  hit if still CAUTION, miss if it resolved either way

A verdict whose fresh re-check could not be read (Horizon error,
verified=False) is UNGRADED, never a hit or a miss — a failed read
is not evidence about the asset. The same applies to a logged
verdict that was itself unverified when issued.

A miss is reported as a miss — that is the point of a track record.
The log is append-only: entries are never edited or deleted, and a
grading run writes nothing back into the log.
"""

import json
import os
from datetime import datetime, timezone

from . import exitcheck


def make_entry(snapshot, receipt=None, now=None):
    """Exit-check snapshot -> one log entry (JSON-serialisable)."""
    now = now or datetime.now(timezone.utc)
    entry = {
        "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asset_code": snapshot.get("asset_code"),
        "asset_issuer": snapshot.get("asset_issuer"),
        "amount": snapshot.get("amount"),
        "network": snapshot.get("network"),
        "verdict": snapshot.get("verdict"),
        "verified": snapshot.get("verified", True),
        "reasons": snapshot.get("reasons") or [],
        "options": snapshot.get("options") or [],
    }
    if receipt:
        entry["snapshot_sha256"] = receipt.get("snapshot_sha256")
        entry["receipt_tx"] = receipt.get("tx_hash")
        entry["receipt_explorer"] = receipt.get("explorer")
    return entry


def append_entry(path, entry):
    """Append one entry as a JSON line; create parent dirs."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def load_entries(path):
    if not path or not os.path.exists(path):
        return []
    entries = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def grade_entry(entry, current):
    """One logged verdict vs a fresh exit-check result -> hit/miss."""
    was, now = entry.get("verdict"), current.get("verdict")
    if entry.get("verified", True) is False:
        result = "UNGRADED"  # logged verdict was itself unverified
    elif current.get("verified", True) is False:
        result = "UNGRADED"  # re-check read failed; no evidence
        now = "UNVERIFIED"
    elif was == "BUYABLE":
        result = "HIT" if now in ("BUYABLE", "CAUTION") else "MISS"
    elif was == "NO_EXIT":
        result = "HIT" if now == "NO_EXIT" else "MISS"
    elif was == "CAUTION":
        result = "HIT" if now == "CAUTION" else "MISS"
    else:
        result = "MISS"
    return {"asset_code": entry.get("asset_code"),
            "asset_issuer": entry.get("asset_issuer"),
            "amount": entry.get("amount"),
            "logged_at": entry.get("timestamp"),
            "logged_verdict": was,
            "current_verdict": now,
            "result": result}


def grade(client, entries, check=exitcheck.exit_check):
    """Re-check every logged verdict; return (rows, hits, misses)."""
    rows = []
    for entry in entries:
        current = check(client, entry["asset_code"],
                        entry["asset_issuer"], entry["amount"])
        rows.append(grade_entry(entry, current))
    hits = sum(1 for r in rows if r["result"] == "HIT")
    misses = sum(1 for r in rows if r["result"] == "MISS")
    return rows, hits, misses
