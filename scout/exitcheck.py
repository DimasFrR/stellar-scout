"""Exit check: can you actually get out, at this size, right now?

The risk score answers "does this asset look healthy?". This module
answers the consequential question a buyer actually faces: if I hold
`amount` of this asset, is there a real path back to XLM or to the
dominant USDC, how much would I receive, and how much does the exit
cost versus the best bid (slippage)?

It uses Horizon's strict-send path-finding (a GET — nothing is
traded or signed) against two destinations: native XLM and the
dominant USDC issuer resolved at runtime, never hardcoded.

Verdicts:
  BUYABLE  a path exists and estimated slippage vs the best bid is
           at most 2% (or no bid exists to compare, stated openly)
  CAUTION  a path exists but slippage is over 2%, or the exit only
           reaches one of the two destinations
  NO_EXIT  no path to either destination at this size — whatever the
           score says, do not buy what you cannot sell

Unknown is not safe: a failed Horizon read yields NO_EXIT with the
failure stated, never an assumed exit.
"""

from . import diligence, horizon

NATIVE = ("native", None)
BUYABLE_MAX_SLIPPAGE = 0.02
CAUTION_MAX_SLIPPAGE = 0.10


def _f(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _asset_label(asset):
    code, issuer = asset
    return "XLM" if code == "native" or issuer is None else code


def _path_label(record):
    hops = []
    for hop in record.get("path") or []:
        if hop.get("asset_type") == "native":
            hops.append("XLM")
        else:
            hops.append(hop.get("asset_code") or "?")
    return hops


def parse_paths(payload, amount):
    """Strict-send HAL payload -> best exit option per destination.

    Horizon returns several candidate paths per destination; only the
    best received amount per destination is a real choice, the rest
    is noise.
    """
    options = []
    for rec in horizon.records(payload):
        dest_type = rec.get("destination_asset_type")
        if dest_type == "native":
            dest = NATIVE
        else:
            dest = (rec.get("destination_asset_code"),
                    rec.get("destination_asset_issuer"))
        received = _f(rec.get("destination_amount"))
        if received is None or received <= 0:
            continue
        options.append({
            "destination": _asset_label(dest),
            "destination_asset": dest,
            "received": received,
            "effective_price": received / amount if amount else None,
            "path": _path_label(rec),
        })
    best = {}
    for opt in options:
        key = opt["destination_asset"]
        if key not in best or opt["received"] > best[key]["received"]:
            best[key] = opt
    return list(best.values())


def best_bid_price(client, source, destination):
    """Best bid (destination per source) from the order book, or None."""
    try:
        book = client.order_book(source, destination, limit=5)
    except horizon.HorizonError:
        return None
    bids = book.get("bids") or []
    if not bids:
        return None
    return _f(bids[0].get("price"))


def verdict_for(options, destinations_tried):
    """Pure verdict from parsed options (each may carry slippage)."""
    reasons = []
    if not options:
        return "NO_EXIT", [
            "no strict-send path to "
            + " or ".join(destinations_tried)
            + " at this size — exit is not currently possible"]
    # Received amounts in XLM vs USDC are not comparable; rank by
    # slippage when known, else keep Horizon's order.
    priced = [o for o in options if o.get("slippage") is not None]
    best = min(priced, key=lambda o: o["slippage"]) if priced else options[0]
    reachable = sorted({o["destination"] for o in options})
    reasons.append(
        f"exit path exists to {', '.join(reachable)}; best received "
        f"{best['received']:,.7f} {best['destination']}"
        + (f" via {' -> '.join(best['path'])}" if best["path"]
           else " (direct)"))
    slippages = [o["slippage"] for o in options
                 if o.get("slippage") is not None]
    worst_best = min(slippages) if slippages else None
    if len(reachable) < len(destinations_tried):
        missing = [d for d in destinations_tried if d not in reachable]
        reasons.append(f"no path to {' or '.join(missing)}")
    if worst_best is None:
        reasons.append("no order-book bid to measure slippage against "
                       "— cost of exit is unverified")
        return "CAUTION", reasons
    if worst_best < 0:
        reasons.append(f"best exit beats the best bid by "
                       f"{-worst_best:.2%} (negative slippage)")
    else:
        reasons.append(f"best-exit slippage vs best bid: "
                       f"{worst_best:.2%}")
    if worst_best > CAUTION_MAX_SLIPPAGE:
        reasons.append("slippage over 10% — the exit eats the trade")
        return "CAUTION", reasons
    if worst_best > BUYABLE_MAX_SLIPPAGE:
        return "CAUTION", reasons
    if len(reachable) < len(destinations_tried):
        return "CAUTION", reasons
    return "BUYABLE", reasons


def exit_check(client, code, issuer, amount, usdc=None):
    """Full exit check for `amount` of CODE:ISSUER.

    Returns a JSON-serialisable dict: verdict, reasons, per-destination
    options (received, effective price, slippage vs best bid, path),
    and the inputs — the snapshot that gets logged and anchored.
    """
    amount = float(amount)
    if amount <= 0:
        raise ValueError("amount must be positive")
    source = (code, issuer)
    if usdc is None:
        try:
            usdc = diligence.dominant_usdc(client)
        except horizon.HorizonError:
            usdc = None
    destinations = [NATIVE]
    if usdc and usdc != source:
        destinations.append(usdc)
    tried = [_asset_label(d) for d in destinations]
    result = {
        "asset_code": code,
        "asset_issuer": issuer,
        "amount": amount,
        "network": client.network,
        "destinations_tried": tried,
        "options": [],
        "verdict": "NO_EXIT",
        "reasons": [],
        "verified": True,
    }
    try:
        payload = client.strict_send_paths(source, amount, destinations)
        options = parse_paths(payload, amount)
    except horizon.HorizonError as e:
        # Conservative for a buy decision, but NOT evidence about the
        # asset: verified=False so grading never counts a failed read
        # as a hit or a miss.
        result["verified"] = False
        result["reasons"] = [f"path-finding read failed ({e}) — "
                             "exit unverified, treated as no exit"]
        return result
    for opt in options:
        bid = best_bid_price(client, source, opt["destination_asset"])
        opt["best_bid"] = bid
        if bid and bid > 0:
            spot_received = amount * bid
            # Negative slippage is real (an AMM path can beat the
            # order book's best bid) and is reported as-is.
            opt["slippage"] = 1.0 - opt["received"] / spot_received
        else:
            opt["slippage"] = None
        # Tuples are not JSON; keep the snapshot serialisable.
        opt["destination_asset"] = (
            "native" if opt["destination_asset"] == NATIVE
            else f"{opt['destination_asset'][0]}:"
                 f"{opt['destination_asset'][1]}")
    verdict, reasons = verdict_for(options, tried)
    result.update({"options": options, "verdict": verdict,
                   "reasons": reasons})
    return result
