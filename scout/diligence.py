"""Day 3 diligence: USD exit liquidity + holder concentration.

Two questions the Day 2 policy could only mark "unknown":

1. Liquidity in USD — how many dollars can a seller actually exit
   into? We sum the counter-asset side a seller receives from
   (a) AMM pools against XLM and the dominant USDC issuer, and
   (b) order-book bids against the same counters, converting XLM at
   the live USDC/XLM order-book mid. Recent (24h) trade volume
   against XLM is reported alongside as activity evidence. The USD
   anchor is resolved, never hardcoded: the USDC issuer with the
   most holders on this network (mainnet has 588 USDC issuers;
   only the dominant one is treated as $1).

2. Holder concentration — balances from /accounts?asset=, sorted
   locally. Horizon orders accounts by id, not balance, so for an
   asset with more holders than we page through the top-1/top-10
   shares are a sampled *lower bound* and are labelled as such;
   the policy deducts for incompleteness instead of assuming the
   unseen holders are small. For assets we can page fully, the
   shares are exact. The issuer account itself is excluded.

Everything is a Horizon GET. Any failed read yields None for that
figure — unknown, never assumed safe.
"""

from datetime import datetime, timedelta, timezone

from . import horizon

NATIVE = ("native", None)


def _f(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------- anchor
def dominant_usdc(client, max_pages=5):
    """(code, issuer) of the USDC issuer with the most holders."""
    best, cursor = None, None
    for _ in range(max_pages):
        page = client.assets(limit=200, asset_code="USDC", cursor=cursor)
        batch = horizon.records(page)
        if not batch:
            break
        for rec in batch:
            s = horizon.asset_summary(rec)
            if best is None or s["holder_count"] > best["holder_count"]:
                best = s
        cursor = horizon.next_cursor(page)
        if not cursor or len(batch) < 200:
            break
    if not best:
        return None
    return (best["asset_code"], best["asset_issuer"])


def xlm_usd_price(client, usdc):
    """USD per XLM from the USDC/XLM order-book mid, or None."""
    if not usdc:
        return None
    book = client.order_book(usdc, NATIVE, limit=5)
    prices = []
    for side in ("bids", "asks"):
        rows = book.get(side) or []
        if rows:
            p = _f(rows[0].get("price"))
            if p:
                prices.append(p)  # XLM per USDC
    if not prices:
        return None
    return 1.0 / (sum(prices) / len(prices))


# ---------------------------------------------------- pure calculations
def bid_depth_counter(book):
    """Order-book bids -> depth in the counter (buying) asset."""
    total = 0.0
    for bid in book.get("bids") or []:
        amount, price = _f(bid.get("amount")), _f(bid.get("price"))
        if amount is not None and price is not None:
            total += amount * price
    return total


def pool_counter_amount(pools, counter_key):
    """Sum of one reserve asset across pool records.

    counter_key is "native" or "CODE:ISSUER" as Horizon labels
    reserves. This is the side a seller of the other asset receives.
    """
    total = 0.0
    for pool in pools:
        for reserve in pool.get("reserves") or []:
            if reserve.get("asset") == counter_key:
                total += _f(reserve.get("amount")) or 0.0
    return total


def trades_volume_counter(trade_records, hours=24, now=None):
    """(counter-asset volume in the last `hours`, truncated flag).

    truncated=True when every sampled trade is inside the window,
    i.e. the real volume is at least this much.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    total, inside = 0.0, 0
    for trade in trade_records:
        stamp = trade.get("ledger_close_time") or ""
        try:
            when = datetime.strptime(
                stamp, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc)
        except ValueError:
            continue
        if when >= cutoff:
            inside += 1
            total += _f(trade.get("counter_amount")) or 0.0
    truncated = bool(trade_records) and inside == len(trade_records)
    return total, truncated


def concentration_from_balances(balances, total_supply):
    """Sorted balances -> top-1 / top-10 share of supply."""
    if not total_supply:
        return {"top1_share": None, "top10_share": None}
    ranked = sorted((b for b in balances if b and b > 0), reverse=True)
    return {
        "top1_share": (ranked[0] / total_supply) if ranked else 0.0,
        "top10_share": sum(ranked[:10]) / total_supply,
    }


def account_asset_balance(account, code, issuer):
    """One /accounts record -> its balance of CODE:ISSUER, or None."""
    for bal in account.get("balances") or []:
        if (bal.get("asset_code") == code
                and bal.get("asset_issuer") == issuer):
            return _f(bal.get("balance"))
    return None


# --------------------------------------------------------- orchestration
def holder_concentration(client, summary, max_pages=None):
    # /accounts payloads are heavy (every balance of every account).
    # Assets we can page fully get exact shares; huge-holder assets
    # get a 400-account sampled lower bound instead of 1000.
    if max_pages is None:
        holders = summary.get("holder_count") or 0
        max_pages = 2 if holders > 2000 else 5
    """Sampled (or exact) top-holder concentration for one asset."""
    code, issuer = summary["asset_code"], summary["asset_issuer"]
    balances, cursor, complete = [], None, False
    for _ in range(max_pages):
        page = client.accounts(asset=f"{code}:{issuer}",
                               limit=200, cursor=cursor)
        batch = horizon.records(page)
        for account in batch:
            if account.get("account_id") == issuer:
                continue  # issuer's own account is not a holder
            bal = account_asset_balance(account, code, issuer)
            if bal is not None:
                balances.append(bal)
        cursor = horizon.next_cursor(page)
        if not batch or len(batch) < 200 or not cursor:
            complete = True
            break
    result = concentration_from_balances(balances,
                                         summary.get("total_supply"))
    result.update({"sampled_holders": len(balances),
                   "complete": complete})
    return result


def usd_liquidity(client, summary, usdc=None, xlm_usd=None):
    """USD exit liquidity: AMM counter reserves + order-book bids.

    Returns dict with liquidity_usd (None when nothing could be
    priced), the pool/bid split, 24h trade volume in USD, and the
    anchor actually used — so the number is auditable, not magic.
    """
    asset = (summary["asset_code"], summary["asset_issuer"])
    if usdc is None:
        usdc = dominant_usdc(client)
    if xlm_usd is None:
        xlm_usd = xlm_usd_price(client, usdc)
    counters = []  # (asset tuple, reserve key, usd price)
    if xlm_usd:
        counters.append((NATIVE, "native", xlm_usd))
    if usdc and usdc != asset:
        counters.append((usdc, f"{usdc[0]}:{usdc[1]}", 1.0))
    if asset == usdc and xlm_usd is None:
        counters = []
    if not counters:
        return {"liquidity_usd": None, "pool_usd": None,
                "bid_usd": None, "volume24h_usd": None,
                "volume_truncated": False, "xlm_usd": xlm_usd,
                "usdc_issuer": usdc[1] if usdc else None}

    pool_usd = bid_usd = 0.0
    for counter, reserve_key, price in counters:
        pools = horizon.records(client.liquidity_pools(
            limit=200,
            reserves=f"{asset[0]}:{asset[1]},{reserve_key}"))
        pool_usd += pool_counter_amount(pools, reserve_key) * price
        book = client.order_book(asset, counter, limit=200)
        bid_usd += bid_depth_counter(book) * price

    volume_usd, truncated = None, False
    if xlm_usd:
        trades = horizon.records(client.trades(asset, NATIVE, limit=200))
        volume_xlm, truncated = trades_volume_counter(trades)
        volume_usd = volume_xlm * xlm_usd

    return {"liquidity_usd": pool_usd + bid_usd,
            "pool_usd": pool_usd, "bid_usd": bid_usd,
            "volume24h_usd": volume_usd,
            "volume_truncated": truncated, "xlm_usd": xlm_usd,
            "usdc_issuer": usdc[1] if usdc else None}


def diligence(client, summary, usdc=None, xlm_usd=None):
    """Both Day 3 figures; a failed read degrades to unknown."""
    out = {"liquidity": None, "concentration": None}
    try:
        out["liquidity"] = usd_liquidity(client, summary,
                                         usdc=usdc, xlm_usd=xlm_usd)
    except horizon.HorizonError:
        pass
    try:
        out["concentration"] = holder_concentration(client, summary)
    except horizon.HorizonError:
        pass
    return out
