"""Risk policy: score 0-100, a stated reason for every deduction.

Unknown is not safe: a figure we could not derive deducts points and
says so, instead of quietly passing. Thresholds are deliberately
simple and explainable; they are calibrated against live mainnet
samples in the README, not presented as financial advice.
"""

AMAN_AT = 75
ALERT_AT = 45


def score_asset(summary, top_holder_share=None, canonical_share=None,
                liquidity_usd=None, top10_share=None,
                concentration_complete=True):
    """summary from horizon.asset_summary -> {score, verdict, reasons}."""
    score, reasons = 100, []

    def deduct(points, reason):
        nonlocal score
        score -= points
        reasons.append(f"-{points} {reason}")

    holders = summary.get("holder_count") or 0
    if holders < 10:
        deduct(30, f"only {holders} holders — exit liquidity is fragile")
    elif holders < 50:
        deduct(15, f"only {holders} holders")
    elif holders < 200:
        deduct(5, f"{holders} holders, still thin")

    pools = summary.get("num_liquidity_pools")
    if not pools:
        deduct(25, "no liquidity pools — no AMM exit route found")
    elif pools == 1:
        deduct(10, "a single liquidity pool")

    if not summary.get("total_supply"):
        deduct(20, "zero/unknown total supply")

    flags = summary.get("flags") or {}
    if flags.get("auth_clawback_enabled"):
        deduct(25, "issuer can claw back balances (auth_clawback_enabled)")
    if flags.get("auth_revocable"):
        deduct(15, "issuer can freeze/revoke trustlines (auth_revocable)")
    if flags.get("auth_required"):
        deduct(10, "holding requires issuer authorisation (auth_required)")
    if flags.get("auth_immutable"):
        reasons.append("0 issuer flags are immutable (auth_immutable)")

    if top_holder_share is None:
        deduct(10, "top-holder concentration unknown — not assumed safe")
    elif top_holder_share > 0.5:
        deduct(25, f"top holder holds {top_holder_share:.0%} of supply")
    elif top_holder_share > 0.3:
        deduct(15, f"top holder holds {top_holder_share:.0%} of supply")

    # Top-10 share (Day 3). A sampled share is a lower bound, so a
    # deduction it triggers is always justified; absence of one is
    # not proof of safety when sampling was incomplete.
    concentrated = False
    if top10_share is not None:
        if top10_share > 0.8:
            deduct(25, f"top 10 holders hold {top10_share:.0%} of supply")
            concentrated = True
        elif top10_share > 0.5:
            deduct(15, f"top 10 holders hold {top10_share:.0%} of supply")
            concentrated = True
        elif top10_share > 0.3:
            deduct(5, f"top 10 holders hold {top10_share:.0%} of supply")
            concentrated = True
    if top_holder_share is not None and not concentration_complete \
            and not concentrated:
        deduct(5, "holder concentration sampled, not complete — "
                  "unseen holders not assumed small")

    # USD exit liquidity (Day 3): AMM counter reserves + order-book
    # bids a seller can actually exit into, priced via the dominant
    # USDC issuer / XLM mid. Unknown deducts like everything else.
    if liquidity_usd is None:
        deduct(10, "USD exit liquidity unknown — not assumed safe")
    elif liquidity_usd < 100:
        deduct(25, f"only ${liquidity_usd:,.0f} USD exit liquidity")
    elif liquidity_usd < 1000:
        deduct(15, f"thin USD exit liquidity (${liquidity_usd:,.0f})")
    elif liquidity_usd < 10000:
        deduct(5, f"modest USD exit liquidity (${liquidity_usd:,.0f})")
    else:
        reasons.append(
            f"0 USD exit liquidity ${liquidity_usd:,.0f} "
            f"(AMM counter reserves + order-book bids)")

    # Same-code context (check mode): on Stellar anyone can issue "USDC".
    # Live mainnet 18 Dec 2026: 588 USDC issuers, the dominant one holds
    # 2.6M holders while lookalikes with quadrillion supply and a few
    # pools otherwise score AMAN. Relative standing fixes that.
    if canonical_share is not None and canonical_share < 0.01:
        deduct(30, "holders under 1% of the dominant issuer of this "
                   "code — impersonation risk")

    score = max(0, min(100, score))
    verdict = "AMAN" if score >= AMAN_AT else \
        "ALERT" if score >= ALERT_AT else "HINDARI"
    return {"score": score, "verdict": verdict, "reasons": reasons}
