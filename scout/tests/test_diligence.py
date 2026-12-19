"""Mocked tests for Day 3 diligence: USD liquidity + concentration.

Fixtures mirror live Horizon shapes verified 19 Dec 2026: order_book
bids/asks with price+amount, pool reserves labelled "native" /
"CODE:ISSUER", trades with counter_amount + ledger_close_time, and
/accounts records carrying per-asset balances.
"""

import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from scout import diligence, horizon, policy  # noqa: E402

USDC = ("USDC", "GUSDCISSUER")
SUMMARY = {"asset_code": "DEMO", "asset_issuer": "GDEMO",
           "holder_count": 500, "total_supply": 1000.0,
           "num_liquidity_pools": 2, "flags": {}}


class FakeClient:
    """Fetcher-backed client answering every Day 3 endpoint."""

    def __init__(self):
        self.calls = []
        self._client = horizon.HorizonClient(
            network="testnet", fetcher=self._fetch)

    def __getattr__(self, name):
        return getattr(self._client, name)

    def _fetch(self, path, params):
        self.calls.append((path, params))
        if path == "/assets":  # dominant-USDC resolution
            return {"_embedded": {"records": [
                {"asset_code": "USDC", "asset_issuer": "GFAKE",
                 "paging_token": "a", "num_liquidity_pools": 1,
                 "accounts": {"authorized": 10, "unauthorized": 0},
                 "balances": {"authorized": "5"}, "flags": {}},
                {"asset_code": "USDC", "asset_issuer": USDC[1],
                 "paging_token": "b", "num_liquidity_pools": 9,
                 "accounts": {"authorized": 999, "unauthorized": 0},
                 "balances": {"authorized": "5"}, "flags": {}},
            ]}}
        if path == "/order_book":
            selling = params.get("selling_asset_code")
            if selling == "USDC":  # anchor book: 8 XLM per USDC
                return {"bids": [{"price": "8.0", "amount": "10"}],
                        "asks": [{"price": "8.0", "amount": "10"}]}
            if params.get("buying_asset_type") == "native":
                # bids: 100 DEMO @ 2 XLM + 50 @ 1 XLM = 250 XLM depth
                return {"bids": [{"price": "2.0", "amount": "100"},
                                 {"price": "1.0", "amount": "50"}],
                        "asks": []}
            # DEMO/USDC bids: 40 DEMO @ $0.5 = $20 depth
            return {"bids": [{"price": "0.5", "amount": "40"}],
                    "asks": []}
        if path == "/liquidity_pools":
            if params["reserves"].endswith(",native"):
                return {"_embedded": {"records": [
                    {"reserves": [{"asset": "native", "amount": "800"},
                                  {"asset": "DEMO:GDEMO",
                                   "amount": "9999"}]}]}}
            return {"_embedded": {"records": [
                {"reserves": [{"asset": "USDC:GUSDCISSUER",
                               "amount": "300"},
                              {"asset": "DEMO:GDEMO",
                               "amount": "9999"}]}]}}
        if path == "/trades":
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return {"_embedded": {"records": [
                {"counter_amount": "80", "ledger_close_time": now},
                {"counter_amount": "999",
                 "ledger_close_time": "2020-01-01T00:00:00Z"},
            ]}}
        if path == "/accounts":
            def acct(aid, bal):
                return {"account_id": aid, "balances": [
                    {"asset_code": "DEMO", "asset_issuer": "GDEMO",
                     "balance": str(bal)},
                    {"asset_type": "native", "balance": "10"}]}
            return {"_embedded": {"records": [
                acct("GDEMO", 5000),   # issuer itself: excluded
                acct("GA", 600), acct("GB", 300), acct("GC", 100)]}}
        raise AssertionError(f"unexpected path {path}")


class PureCalcTest(unittest.TestCase):
    def test_bid_depth_counter(self):
        book = {"bids": [{"price": "2", "amount": "100"},
                         {"price": "bad", "amount": "5"}]}
        self.assertEqual(diligence.bid_depth_counter(book), 200.0)

    def test_pool_counter_amount(self):
        pools = [{"reserves": [{"asset": "native", "amount": "10"},
                               {"asset": "DEMO:G", "amount": "77"}]},
                 {"reserves": [{"asset": "native", "amount": "5"}]}]
        self.assertEqual(
            diligence.pool_counter_amount(pools, "native"), 15.0)

    def test_trades_volume_window_and_truncation(self):
        now = datetime(2026, 12, 19, tzinfo=timezone.utc)
        trades = [
            {"counter_amount": "10",
             "ledger_close_time": "2026-12-18T12:00:00Z"},
            {"counter_amount": "99",
             "ledger_close_time": "2026-12-17T12:00:00Z"}]
        vol, truncated = diligence.trades_volume_counter(trades, now=now)
        self.assertEqual((vol, truncated), (10.0, False))
        vol, truncated = diligence.trades_volume_counter(
            trades[:1], now=now)
        self.assertEqual((vol, truncated), (10.0, True))

    def test_concentration_from_balances(self):
        c = diligence.concentration_from_balances(
            [600, 300, 100, 0], 1000.0)
        self.assertEqual(c["top1_share"], 0.6)
        self.assertEqual(c["top10_share"], 1.0)
        self.assertIsNone(diligence.concentration_from_balances(
            [1], 0)["top1_share"])


class OrchestrationTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()

    def test_dominant_usdc_resolved_not_hardcoded(self):
        self.assertEqual(diligence.dominant_usdc(self.client), USDC)

    def test_xlm_usd_price_from_mid(self):
        self.assertEqual(
            diligence.xlm_usd_price(self.client, USDC), 0.125)

    def test_usd_liquidity_sums_pools_and_bids(self):
        # XLM $0.125: pools 800 XLM ($100) + 300 USDC = $400;
        # bids 250 XLM ($31.25) + $20 = $51.25; volume 80 XLM = $10.
        liq = diligence.usd_liquidity(self.client, SUMMARY,
                                      usdc=USDC, xlm_usd=0.125)
        self.assertEqual(liq["pool_usd"], 400.0)
        self.assertEqual(liq["bid_usd"], 51.25)
        self.assertEqual(liq["liquidity_usd"], 451.25)
        self.assertEqual(liq["volume24h_usd"], 10.0)
        self.assertFalse(liq["volume_truncated"])

    def test_holder_concentration_excludes_issuer_exact(self):
        conc = diligence.holder_concentration(self.client, SUMMARY)
        self.assertTrue(conc["complete"])
        self.assertEqual(conc["sampled_holders"], 3)
        self.assertEqual(conc["top1_share"], 0.6)
        self.assertEqual(conc["top10_share"], 1.0)

    def test_failed_read_degrades_to_unknown(self):
        def boom(path, params):
            raise horizon.HorizonError("down")
        client = horizon.HorizonClient(network="testnet", fetcher=boom)
        d = diligence.diligence(client, SUMMARY, usdc=USDC, xlm_usd=0.1)
        self.assertIsNone(d["liquidity"])
        self.assertIsNone(d["concentration"])


class PolicyDay3Test(unittest.TestCase):
    def score(self, **kw):
        base = dict(top_holder_share=0.1, top10_share=0.25,
                    liquidity_usd=50000)
        base.update(kw)
        return policy.score_asset(SUMMARY, **base)

    def test_thin_liquidity_deducts_with_reason(self):
        r = self.score(liquidity_usd=50)
        self.assertEqual(r["score"], 75)
        self.assertTrue(any("exit liquidity" in x for x in r["reasons"]))

    def test_unknown_liquidity_deducts(self):
        self.assertEqual(self.score(liquidity_usd=None)["score"], 90)

    def test_top10_concentration_deducts(self):
        r = self.score(top10_share=0.9)
        self.assertEqual(r["score"], 75)
        self.assertTrue(any("top 10" in x for x in r["reasons"]))

    def test_incomplete_sampling_deducts_small(self):
        r = self.score(concentration_complete=False)
        self.assertEqual(r["score"], 95)
        # ...but not on top of a concentration deduction already made.
        r = self.score(top10_share=0.9, concentration_complete=False)
        self.assertEqual(r["score"], 75)


if __name__ == "__main__":
    unittest.main()
