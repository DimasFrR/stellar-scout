"""Discovery by polling + seen-set diff.

Horizon has no "new / trending" endpoint and /assets ordering is by
code+issuer, not creation time. So "new" here means exactly one honest
thing: present in this poll, absent from the previous poll's seen-set.
The first poll is a baseline, never reported as a flood of "new" assets.
"""

import json
import os

from . import horizon


def asset_key(summary):
    return f"{summary.get('asset_code')}:{summary.get('asset_issuer')}"


def pool_key(summary):
    return summary.get("pool_id")


def _poll_pages(fetch_page, summarise, pages, limit):
    """Follow paging_token cursors for `pages` pages; dedupe by identity."""
    out, seen_keys, cursor = [], set(), None
    for _ in range(max(1, pages)):
        payload = fetch_page(limit=limit, cursor=cursor)
        recs = horizon.records(payload)
        if not recs:
            break
        for rec in recs:
            s = summarise(rec)
            key = asset_key(s) if "asset_code" in s else pool_key(s)
            if key and key not in seen_keys:
                seen_keys.add(key)
                out.append(s)
        cursor = horizon.next_cursor(payload)
        if not cursor:
            break
    return out


def poll(client, pages=3, limit=50):
    """One discovery poll: asset + pool summaries, deduped."""
    assets = _poll_pages(
        lambda limit, cursor: client.assets(limit=limit, cursor=cursor),
        horizon.asset_summary, pages, limit)
    pools = _poll_pages(
        lambda limit, cursor: client.liquidity_pools(limit=limit, cursor=cursor),
        horizon.pool_summary, pages, limit)
    return {"assets": assets, "pools": pools}


def diff_new(current, seen):
    """(new_assets, new_pools, is_baseline) vs a stored seen-set dict."""
    if not seen:
        return [], [], True
    seen_assets = set(seen.get("assets") or [])
    seen_pools = set(seen.get("pools") or [])
    new_assets = [a for a in current["assets"]
                  if asset_key(a) not in seen_assets]
    new_pools = [p for p in current["pools"]
                 if pool_key(p) not in seen_pools]
    return new_assets, new_pools, False


def seen_snapshot(current):
    return {
        "assets": sorted(asset_key(a) for a in current["assets"]),
        "pools": sorted(pool_key(p) for p in current["pools"] if pool_key(p)),
    }


def load_seen(path):
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else {}


def save_seen(path, current):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(seen_snapshot(current), fh, indent=2, sort_keys=True)
    os.replace(tmp, path)  # atomic: a crash never leaves a torn seen-set
