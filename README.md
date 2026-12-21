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
- [x] **Discovery: polling `/liquidity_pools` + `/assets` with a seen-set**
      (Horizon has no "new/trending" endpoint, so new = not seen before;
      first poll is a baseline, never a flood of "new" assets)
- [x] **Risk policy: score 0–100, a reason for every deduction** —
      holders, pools, supply, issuer flags, unknown concentration, and
      same-code impersonation (holders <1% of the dominant issuer)
- [x] **CLI `discover` + `check` modes**
- [x] **Day 3 — USD exit liquidity + holder concentration**:
      AMM counter reserves + order-book bids against XLM and the
      dominant USDC issuer (resolved by holder count, never
      hardcoded; XLM priced from the USDC/XLM order-book mid),
      24h trade volume, and top-1/top-10 holder share from
      `/accounts` balances — exact when fully paged, a labelled
      sampled lower bound otherwise. Both feed the risk policy.
- [x] **Mocked test suite (28 tests)**
- [x] **Static demo page** — live at
      <https://dimasfrr.github.io/stellar-scout/demo/>
      ([`demo/index.html`](demo/index.html)), a single self-contained
      file with a live mainnet USDC snapshot captured 19 Dec 2026

## How to run

Smoke test against Stellar **testnet** (read-only, no key, no funds):

```bash
python3 -m scout.run --mode smoke --network testnet --limit 5
```

This prints the Horizon version and network passphrase, the latest
ledger and base fee, and a small sample of issued assets and liquidity
pools with holder counts, supply and reserves.

`--network mainnet` reads mainnet instead (still read-only).

Discovery poll (writes/updates a seen-set JSON; run it again later and
only genuinely new assets/pools are reported, each with a risk score):

```bash
python3 -m scout.run --mode discover --network testnet --pages 3 --limit 50
```

Check one asset code across **all** its issuers, ranked by holders,
with Day 3 diligence (USD exit liquidity, 24h volume, holder
concentration) per issuer. Live mainnet example (19 Dec 2026):
`USDC` has **588 issuers** — the dominant one (2.64M holders, 923
pools, $3.44M USD exit liquidity) scores AMAN 80/100, while
lookalikes with quadrillion-unit supply score HINDARI once same-code
impersonation risk is counted. `--no-diligence` skips the extra
reads and scores those factors as unknown:

```bash
python3 -m scout.run --mode check --network mainnet --asset USDC
```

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
  assuming the asset is fine. Same for concentration: Horizon orders
  accounts by id, not balance, so a sampled top-holder share is a
  lower bound and incompleteness itself deducts points.
- **Issuer authority is first-class.** Unlike chains where mint/freeze
  authority is opaque, Stellar exposes issuer flags, signers and
  thresholds directly — the scout scores them explicitly.

## Data attribution

Data by the Stellar Horizon API (Stellar Development Foundation).

## License

MIT — see [LICENSE](LICENSE).
