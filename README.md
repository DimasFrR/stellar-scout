# Stellar Long-Tail Scout

**Check before you buy a Stellar long-tail asset: can you actually
exit, what will it cost, and can the verdict be verified later?**
The scout discovers new and thinly-traded assets, scores each one
**AMAN** (safe) / **ALERT** / **HINDARI** (avoid), runs a strict-send
exit check at your size (**BUYABLE** / **CAUTION** / **NO_EXIT**),
logs every verdict to an append-only track record, and can anchor a
verdict's SHA-256 on Stellar testnet as an on-chain receipt. It never
trades and never moves funds.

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
- [x] **Exit check (23 Dec)** — strict-send path-finding to XLM and
      the dominant USDC at a given amount: best path, estimated
      received amount, slippage vs the best bid (negative when an
      AMM path beats the book), verdict BUYABLE / CAUTION / NO_EXIT.
      Live mainnet 23 Dec 2026: 1,000 AQUA → 0.1859399 USDC via
      VELO → XLM, **BUYABLE**; 100 units of a 1-holder lookalike
      `USDC` issuer → **NO_EXIT**, no path at all.
- [x] **Track record (23 Dec)** — append-only JSONL verdict log
      ([`track-record/verdicts.jsonl`](track-record/verdicts.jsonl),
      seeded with the two live verdicts above) plus a `grade` mode
      that re-checks logged verdicts later and reports hit/miss
      honestly. A miss is reported as a miss.
- [x] **On-chain receipt (23 Dec)** — verdict snapshot → canonical
      JSON → SHA-256 → `manageData` anchor on Stellar **testnet**
      from a throwaway friendbot-funded keypair, generated in memory
      and discarded after one use; the secret is never printed or
      stored. Testnet-only by construction: the anchor refuses any
      other network before touching the network. Ed25519/StrKey/XDR
      are implemented in stdlib Python (RFC 8032 vector in tests),
      so zero dependencies still holds. First live anchor 23 Dec
      2026, for the AQUA BUYABLE verdict above (1,000 AQUA →
      0.1857395 USDC, snapshot SHA-256
      `0c4dd4dd99050f96d7c049bbb627f3bcc472d906022923b2870e73386811941b`):
      tx
      [`cb0ed1193b448246efa65a26410d4bb8997d794b8efb8928dd1c6b7a36b6fe55`](https://stellar.expert/explorer/testnet/tx/cb0ed1193b448246efa65a26410d4bb8997d794b8efb8928dd1c6b7a36b6fe55)
      on testnet, ledger 6397951, `manageData` name
      `scout-verdict-sha256` carrying that hash — verifiable on
      [Horizon testnet](https://horizon-testnet.stellar.org/transactions/cb0ed1193b448246efa65a26410d4bb8997d794b8efb8928dd1c6b7a36b6fe55).
- [x] **Mocked test suite (45 tests)**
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

Exit check — can you actually get out at this size? Strict-send
path-finding to XLM and the dominant USDC, with slippage vs the best
bid. Without `--issuer` the dominant issuer by holders is used
(and stated). `--exit-amount N` on check mode adds this for the
dominant issuer:

```bash
python3 -m scout.run --mode exit --network mainnet --asset AQUA --amount 1000
# -> 0.1859399 USDC via VELO -> XLM ... BUYABLE   (23 Dec 2026)
```

Log the verdict to the track record, and optionally anchor its
SHA-256 on Stellar testnet (throwaway friendbot keypair, discarded
after use; testnet only, no real funds):

```bash
python3 -m scout.run --mode exit --network mainnet --asset AQUA \
    --amount 1000 --log-file track-record/verdicts.jsonl --anchor
```

Re-grade the track record later — every logged verdict is re-checked
live and reported HIT or MISS:

```bash
python3 -m scout.run --mode grade --network mainnet \
    --log-file track-record/verdicts.jsonl
```

## Tests

Mocked, no network needed:

```bash
python3 -m unittest discover -s scout/tests -v
```

## Design notes

- **Never trades, never moves funds.** Discovery, scoring and the
  exit check are Horizon `GET`s. The only signature the scout ever
  makes is the optional testnet receipt anchor, from a throwaway
  friendbot-funded keypair generated in memory and discarded after
  one use; anchoring refuses non-testnet networks outright.
- **Verdicts are checkable.** Every exit verdict can be appended to
  the track record and anchored on-chain, then re-graded later —
  the scout cannot quietly rewrite what it said.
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
