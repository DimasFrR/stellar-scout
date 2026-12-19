"""Stellar Long-Tail Scout — CLI (read-only).

Modes:
  smoke     Connectivity check: Horizon root, fee stats, sample data.
  discover  Poll assets + pools; report only entries absent from the
            seen-set file (first run writes a baseline, reports none).
  check     Score every issuer of one asset code (never assume one).

The scout never trades, never signs and never moves funds.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scout import config, diligence, discovery, horizon, policy  # noqa: E402


def smoke(client, limit):
    root = client.root()
    fees = client.fee_stats()
    assets = horizon.records(client.assets(limit=limit))
    pools = horizon.records(client.liquidity_pools(limit=limit))

    print(f"{config.AGENT_NAME} — smoke — network {client.network}")
    print(f"Horizon: {root.get('horizon_version')}")
    print(f"Network passphrase: {root.get('network_passphrase')}")
    print(f"Latest ledger: {root.get('history_latest_ledger')} "
          f"(fee_stats last_ledger {fees.get('last_ledger')}, "
          f"base fee {fees.get('last_ledger_base_fee')} stroops)")

    print(f"\nAssets sample ({len(assets)}):")
    for asset in assets:
        s = horizon.asset_summary(asset)
        print(f"  {s['asset_code']}  issuer {s['asset_issuer']}  "
              f"holders {s['holder_count']}  supply {s['total_supply']:,.7f}  "
              f"pools {s['num_liquidity_pools']}")

    print(f"\nLiquidity pools sample ({len(pools)}):")
    for pool in pools:
        s = horizon.pool_summary(pool)
        reserves = ", ".join(
            f"{r['asset']}={r['amount']:,.7f}" if r["amount"] is not None
            else f"{r['asset']}=?" for r in s["reserves"])
        print(f"  {s['pool_id']}  trustlines {s['total_trustlines']:.0f}  "
              f"reserves [{reserves}]  modified {s['last_modified_time']}")
    return 0


def discover(client, pages, limit, seen_file):
    current = discovery.poll(client, pages=pages, limit=limit)
    seen = discovery.load_seen(seen_file)
    new_assets, new_pools, baseline = discovery.diff_new(current, seen)
    print(f"{config.AGENT_NAME} — discover — network {client.network}")
    print(f"Polled {len(current['assets'])} assets, "
          f"{len(current['pools'])} pools.")
    if baseline:
        print("No seen-set yet: this poll is the baseline, "
              "nothing reported as new.")
    else:
        print(f"New since last poll: {len(new_assets)} assets, "
              f"{len(new_pools)} pools.")
        for a in new_assets:
            r = policy.score_asset(a)
            print(f"  NEW {a['asset_code']} issuer {a['asset_issuer']} "
                  f"holders {a['holder_count']} pools "
                  f"{a['num_liquidity_pools']} -> {r['verdict']} "
                  f"{r['score']}/100")
        for p in new_pools:
            print(f"  NEW pool {p['pool_id']} trustlines "
                  f"{p['total_trustlines']:.0f}")
    discovery.save_seen(seen_file, current)
    print(f"Seen-set saved to {seen_file}")
    return 0


def check(client, code, issuer=None, with_diligence=True):
    # One code can have hundreds of issuers (USDC on mainnet: >200), and
    # Horizon order is by issuer, not legitimacy — page through them all
    # (bounded), then rank by holders so the real one is not buried.
    recs, cursor = [], None
    for _ in range(10):
        page = client.assets(limit=200, asset_code=code, cursor=cursor)
        batch = horizon.records(page)
        if not batch:
            break
        recs.extend(batch)
        cursor = horizon.next_cursor(page)
        if not cursor or len(batch) < 200:
            break
    if issuer:
        recs = [r for r in recs if r.get("asset_issuer") == issuer]
    recs.sort(key=lambda r: horizon.asset_summary(r)["holder_count"],
              reverse=True)
    total = len(recs)
    recs = recs[:10]
    print(f"{config.AGENT_NAME} — check {code} — network {client.network}")
    if not recs:
        print(f"No issuer of {code} found on {client.network}.")
        return 0
    print(f"{total} issuer(s) found; top {len(recs)} by holders — "
          "same code is not the same asset:")
    top_holders = max(
        (horizon.asset_summary(r)["holder_count"] for r in recs), default=0)
    # Resolve the USD anchor once for the whole check, not per issuer.
    usdc = xlm_usd = None
    if with_diligence:
        try:
            usdc = diligence.dominant_usdc(client)
            xlm_usd = diligence.xlm_usd_price(client, usdc)
        except horizon.HorizonError:
            usdc = xlm_usd = None
        if usdc:
            print(f"USD anchor: dominant USDC issuer {usdc[1]}"
                  + (f", XLM ${xlm_usd:.4f}" if xlm_usd else
                     ", XLM price unknown"))
    for rank, rec in enumerate(recs):
        s = horizon.asset_summary(rec)
        share = (s["holder_count"] / top_holders) if top_holders else None
        liq = conc = None
        # Diligence reads are heavy; top 5 issuers get them, the rest
        # score those factors as unknown (stated in their reasons).
        if with_diligence and rank < 5:
            d = diligence.diligence(client, s, usdc=usdc, xlm_usd=xlm_usd)
            liq, conc = d["liquidity"], d["concentration"]
        r = policy.score_asset(
            s, canonical_share=share,
            top_holder_share=conc["top1_share"] if conc else None,
            top10_share=conc["top10_share"] if conc else None,
            concentration_complete=conc["complete"] if conc else True,
            liquidity_usd=liq["liquidity_usd"] if liq else None)
        print(f"\n  {s['asset_code']} issuer {s['asset_issuer']}")
        print(f"  holders {s['holder_count']}  supply "
              f"{s['total_supply']:,.7f}  pools {s['num_liquidity_pools']}")
        if liq and liq["liquidity_usd"] is not None:
            vol = liq["volume24h_usd"]
            print(f"  USD exit liquidity ${liq['liquidity_usd']:,.0f} "
                  f"(pools ${liq['pool_usd']:,.0f} + bids "
                  f"${liq['bid_usd']:,.0f}); 24h volume "
                  + (f"${vol:,.0f}" + ("+" if liq["volume_truncated"]
                                        else "") if vol is not None
                     else "unknown"))
        if conc:
            kind = "exact" if conc["complete"] else \
                f"sampled lower bound, {conc['sampled_holders']} holders"
            print(f"  concentration ({kind}): top1 "
                  f"{conc['top1_share']:.1%}, top10 "
                  f"{conc['top10_share']:.1%} of supply")
        print(f"  -> {r['verdict']} {r['score']}/100")
        for reason in r["reasons"]:
            print(f"     {reason}")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="Stellar Long-Tail Scout (Horizon API, alert-only).")
    ap.add_argument("--mode", choices=["smoke", "discover", "check"],
                    default="smoke")
    ap.add_argument("--network", choices=sorted(config.NETWORKS),
                    default=config.DEFAULT_NETWORK)
    ap.add_argument("--limit", type=int, default=5,
                    help="Sample size per endpoint (default: 5).")
    ap.add_argument("--pages", type=int, default=3,
                    help="Discovery pages per endpoint (default: 3).")
    ap.add_argument("--seen-file", default=None,
                    help="Seen-set JSON (default: .seen-<network>.json).")
    ap.add_argument("--asset", default=None,
                    help="Asset code for --mode check, e.g. USDC.")
    ap.add_argument("--issuer", default=None,
                    help="Optional issuer filter for --mode check.")
    ap.add_argument("--no-diligence", action="store_true",
                    help="check mode: skip USD liquidity / holder "
                         "concentration reads (scored as unknown).")
    args = ap.parse_args()

    client = horizon.HorizonClient(network=args.network)
    try:
        if args.mode == "discover":
            seen = args.seen_file or f".seen-{args.network}.json"
            return discover(client, args.pages, args.limit, seen)
        if args.mode == "check":
            if not args.asset:
                ap.error("--mode check needs --asset CODE")
            return check(client, args.asset, args.issuer,
                         with_diligence=not args.no_diligence)
        return smoke(client, args.limit)
    except horizon.HorizonError as e:
        print(f"STOPPED: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
