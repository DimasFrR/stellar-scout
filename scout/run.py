"""Stellar Long-Tail Scout — CLI (read-only).

Modes:
  smoke    Day-1 connectivity check: Horizon root, fee stats, and a
           small sample of assets + liquidity pools on the network.

Discovery, diligence and risk scoring land in the following build
days; this CLI grows a `check` mode then. The scout never trades,
never signs and never moves funds.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scout import config, horizon  # noqa: E402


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


def main():
    ap = argparse.ArgumentParser(
        description="Stellar Long-Tail Scout (Horizon API, alert-only).")
    ap.add_argument("--mode", choices=["smoke"], default="smoke")
    ap.add_argument("--network", choices=sorted(config.NETWORKS),
                    default=config.DEFAULT_NETWORK)
    ap.add_argument("--limit", type=int, default=5,
                    help="Sample size per endpoint (default: 5).")
    args = ap.parse_args()

    client = horizon.HorizonClient(network=args.network)
    try:
        return smoke(client, args.limit)
    except horizon.HorizonError as e:
        print(f"STOPPED: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
