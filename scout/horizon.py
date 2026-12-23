"""Stellar Long-Tail Scout — Horizon API client (read-only).

Stdlib only (urllib), no third-party dependencies and no API key.
Every request is a GET against a public Horizon endpoint; the client
never signs or submits anything.

Tests inject a `fetcher(path, params) -> payload` callable so the
parsing logic can be exercised without the network.

Horizon list responses are HAL JSON:
    {"_links": {...}, "_embedded": {"records": [...]}}
Each record carries a `paging_token` used as the next page's cursor.
"""

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config


class HorizonError(Exception):
    """Anything that stops a Horizon read: HTTP error or bad shape."""


def _http_get(base_url, path, params=None, timeout=config.REQUEST_TIMEOUT_SECS):
    url = base_url + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url, headers={"Accept": "application/hal+json",
                      "User-Agent": "stellar-scout/0.1"})
    for attempt in range(config.MAX_429_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < config.MAX_429_RETRIES:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                try:
                    delay = min(float(retry_after), 30.0)
                except (TypeError, ValueError):
                    delay = 2.0 ** attempt
                time.sleep(delay)
                continue
            raise HorizonError(f"Horizon HTTP {e.code} on {path}") from e
        except (urllib.error.URLError, http.client.HTTPException,
                OSError) as e:
            # Includes IncompleteRead: a truncated chunked body is a
            # failed read (unknown), never a crash of the whole run.
            if attempt < config.MAX_429_RETRIES:
                time.sleep(2.0 ** attempt)
                continue
            raise HorizonError(f"Horizon unreachable: {e}") from e
        except (ValueError, UnicodeDecodeError) as e:
            raise HorizonError(f"Horizon returned non-JSON on {path}") from e


def records(payload):
    """A HAL list payload -> its records list (empty when absent)."""
    if not isinstance(payload, dict):
        raise HorizonError("Unexpected Horizon response shape (not an object).")
    embedded = payload.get("_embedded") or {}
    recs = embedded.get("records")
    if recs is None:
        raise HorizonError("Unexpected Horizon response shape (no records).")
    return recs


def next_cursor(payload):
    """Cursor for the next page: last record's paging_token, or None."""
    recs = records(payload)
    if not recs:
        return None
    return recs[-1].get("paging_token")


class HorizonClient:
    """Read-only Horizon client for one network (testnet by default)."""

    def __init__(self, network=config.DEFAULT_NETWORK, fetcher=None):
        if network not in config.NETWORKS:
            raise HorizonError(
                f"Unknown network {network!r}; expected one of "
                f"{sorted(config.NETWORKS)}.")
        self.network = network
        self.base_url = config.NETWORKS[network]
        self._fetcher = fetcher

    def _get(self, path, params=None):
        if self._fetcher is not None:
            return self._fetcher(path, params)
        return _http_get(self.base_url, path, params)

    # ---------------------------------------------------------- endpoints
    def root(self):
        """GET / — version, network passphrase, latest ledger."""
        return self._get("/")

    def fee_stats(self):
        """GET /fee_stats — last ledger and base fee (stroops)."""
        return self._get("/fee_stats")

    def assets(self, limit=config.DEFAULT_LIMIT, order="desc",
               asset_code=None, cursor=None):
        """GET /assets — one page of issued assets (HAL payload).

        Note: ordering is by asset code/issuer, not by creation time,
        and one code can have many issuers — never hardcode an issuer.
        """
        params = {"limit": str(min(limit, config.MAX_LIMIT)), "order": order}
        if asset_code:
            params["asset_code"] = asset_code
        if cursor:
            params["cursor"] = cursor
        return self._get("/assets", params)

    def liquidity_pools(self, limit=config.DEFAULT_LIMIT, order="desc",
                        cursor=None, reserves=None):
        """GET /liquidity_pools — one page of AMM pools (HAL payload).

        Ordering is by pool id, not chronologically; discovery of new
        pools is a polling + seen-set diff (build day 2), not this order.
        `reserves` filters to pools holding exactly those assets, e.g.
        "USDC:GISSUER,native".
        """
        params = {"limit": str(min(limit, config.MAX_LIMIT)), "order": order}
        if cursor:
            params["cursor"] = cursor
        if reserves:
            params["reserves"] = reserves
        return self._get("/liquidity_pools", params)

    def order_book(self, selling, buying, limit=200):
        """GET /order_book — bids/asks for selling -> buying.

        Assets are (code, issuer) tuples; ("native", None) is XLM.
        Bid price is buying-asset per selling-asset; bid amount is in
        the selling asset, so bid depth in the buying asset is
        sum(amount * price).
        """
        params = {"limit": str(min(limit, config.MAX_LIMIT))}
        params.update(_asset_params("selling", selling))
        params.update(_asset_params("buying", buying))
        return self._get("/order_book", params)

    def trades(self, base, counter, limit=200, order="desc"):
        """GET /trades — recent trades for a base/counter pair."""
        params = {"limit": str(min(limit, config.MAX_LIMIT)),
                  "order": order}
        params.update(_asset_params("base", base))
        params.update(_asset_params("counter", counter))
        return self._get("/trades", params)

    def accounts(self, asset=None, limit=200, cursor=None):
        """GET /accounts?asset=CODE:ISSUER — accounts holding an asset.

        Ordering is by account id, NOT by balance: for assets with
        more holders than we page through, any concentration figure
        is a sampled lower bound, never the true top holders.
        """
        params = {"limit": str(min(limit, config.MAX_LIMIT))}
        if asset:
            params["asset"] = asset
        if cursor:
            params["cursor"] = cursor
        return self._get("/accounts", params)

    def account(self, account_id):
        """GET /accounts/{id} — balances, signers, thresholds, flags."""
        return self._get(f"/accounts/{urllib.parse.quote(account_id)}")

    def strict_send_paths(self, source, source_amount, destinations):
        """GET /paths/strict-send — can `source_amount` actually exit?

        `source` is a (code, issuer) tuple; `destinations` is a list of
        such tuples (("native", None) is XLM). Horizon returns one
        record per reachable destination with the best
        destination_amount and the intermediate path. An empty records
        list is a real answer: no path exists at this size right now.
        Still a GET — path-finding never moves funds.
        """
        params = {"source_amount": f"{float(source_amount):.7f}"}
        params.update(_asset_params("source", source))
        params["destination_assets"] = ",".join(
            "native" if code == "native" or issuer is None
            else f"{code}:{issuer}" for code, issuer in destinations)
        return self._get("/paths/strict-send", params)


def _asset_params(prefix, asset):
    code, issuer = asset
    if code == "native" or issuer is None:
        return {f"{prefix}_asset_type": "native"}
    kind = "credit_alphanum4" if len(code) <= 4 else "credit_alphanum12"
    return {f"{prefix}_asset_type": kind,
            f"{prefix}_asset_code": code,
            f"{prefix}_asset_issuer": issuer}


# ------------------------------------------------------------ normalisation
def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def asset_summary(asset):
    """A raw /assets record -> the flat numbers later steps consume."""
    accounts = asset.get("accounts") or {}
    balances = asset.get("balances") or {}
    flags = asset.get("flags") or {}
    authorized = accounts.get("authorized") or 0
    unauthorized = accounts.get("unauthorized") or 0
    supply = sum(_num(balances.get(k)) or 0.0 for k in
                 ("authorized", "authorized_to_maintain_liabilities",
                  "unauthorized"))
    return {
        "asset_code": asset.get("asset_code"),
        "asset_issuer": asset.get("asset_issuer"),
        "asset_type": asset.get("asset_type"),
        "holder_count": authorized + unauthorized,
        "total_supply": supply,
        "num_liquidity_pools": asset.get("num_liquidity_pools"),
        "flags": {
            "auth_required": bool(flags.get("auth_required")),
            "auth_revocable": bool(flags.get("auth_revocable")),
            "auth_immutable": bool(flags.get("auth_immutable")),
            "auth_clawback_enabled": bool(flags.get("auth_clawback_enabled")),
        },
        "paging_token": asset.get("paging_token"),
    }


def pool_summary(pool):
    """A raw /liquidity_pools record -> reserves and pool metadata."""
    reserves = []
    for reserve in pool.get("reserves") or []:
        reserves.append({
            "asset": reserve.get("asset"),
            "amount": _num(reserve.get("amount")),
        })
    return {
        "pool_id": pool.get("id"),
        "fee_bp": pool.get("fee_bp"),
        "total_trustlines": _num(pool.get("total_trustlines")),
        "total_shares": _num(pool.get("total_shares")),
        "reserves": reserves,
        "last_modified_time": pool.get("last_modified_time"),
        "paging_token": pool.get("paging_token"),
    }
