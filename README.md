# Stellar Long-Tail Scout

An alert-only agent that discovers new and thinly-traded assets on
Stellar, checks their liquidity, holder concentration and issuer
authority, and scores each one **AMAN** (safe) / **ALERT** /
**HINDARI** (avoid) — so retail traders get a filter before touching a
long-tail asset. It never trades, never signs and never moves funds.

Built for **Stellar Hacks: Full Orbit** (Stellar Development
Foundation, via DoraHacks). All data comes from the public
[Stellar Horizon API](https://developers.stellar.org/docs/data/apis/horizon)
— no API key required. Python 3.11+ standard library only, zero
dependencies.

## Status

Build in progress (16–28 Dec 2026):

- [x] **Day 1 — Horizon client scaffold + testnet smoke test**
- [ ] Discovery: polling `/liquidity_pools` + `/assets` with a seen-set
      (Horizon has no "new/trending" endpoint, so new = not seen before)
- [ ] Diligence: USD liquidity via order book / trades, holder counts,
      issuer flags (`auth_required`, `auth_revocable`, `auth_immutable`,
      `auth_clawback_enabled`), top-holder concentration
- [ ] Risk policy: score 0–100 with a reason for every deduction
- [ ] Report + CLI `check` mode, mocked test suite
- [ ] Static demo page

## Run it

Smoke test against Stellar **testnet** (read-only, no key, no funds):

```bash
python3 -m scout.run --mode smoke --network testnet --limit 5
```

This prints the Horizon version and network passphrase, the latest
ledger and base fee, and a small sample of issued assets and liquidity
pools with holder counts, supply and reserves.

`--network mainnet` reads mainnet instead (still read-only).

## Tests

Mocked, no network needed:

```bash
python3 -m unittest discover -s scout/tests -v
```

## Design notes

- **Alert-only by construction.** Every request is a Horizon `GET`.
  There is no keypair, no signing code and no submission path.
- **Never hardcode an issuer.** On Stellar one asset code can have many
  issuers (mainnet alone has several different `USDC` issuers), so
  canonical assets are resolved through `/assets?asset_code=` first.
- **Unknown is not safe.** When a price or liquidity figure cannot be
  derived, the policy treats it as unknown and deducts score instead of
  assuming the asset is fine.
- **Issuer authority is first-class.** Unlike chains where mint/freeze
  authority is opaque, Stellar exposes issuer flags, signers and
  thresholds directly — the scout scores them explicitly.

## Data attribution

Data by the Stellar Horizon API (Stellar Development Foundation).

## License

MIT — see [LICENSE](LICENSE).
