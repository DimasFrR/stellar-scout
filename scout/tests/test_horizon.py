"""Mocked tests for the Horizon client — no network needed.

Fixtures mirror the real HAL shapes verified live on testnet
(11 + 16 Dec 2026): _embedded.records, paging_token, accounts/balances/
flags on assets, reserves on pools.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from scout import horizon  # noqa: E402


ASSETS_PAGE = {
    "_links": {"self": {"href": "https://horizon-testnet.stellar.org/assets"}},
    "_embedded": {"records": [
        {
            "asset_type": "credit_alphanum4",
            "asset_code": "DEMO",
            "asset_issuer": "GDEMOISSUERAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "paging_token": "DEMO_GDEMO_credit_alphanum4",
            "num_liquidity_pools": 2,
            "accounts": {"authorized": 120, "unauthorized": 3},
            "balances": {"authorized": "1000000.0000000",
                         "unauthorized": "500.5000000"},
            "flags": {"auth_required": False, "auth_revocable": True,
                      "auth_immutable": False,
                      "auth_clawback_enabled": False},
        },
    ]},
}

POOLS_PAGE = {
    "_embedded": {"records": [
        {
            "id": "abc123pool",
            "paging_token": "abc123pool",
            "fee_bp": 30,
            "type": "constant_product",
            "total_trustlines": "7",
            "total_shares": "12345.6789012",
            "reserves": [
                {"asset": "native", "amount": "5000.0000000"},
                {"asset": "DEMO:GDEMOISSUER", "amount": "250000.0000000"},
            ],
            "last_modified_time": "2026-12-16T02:37:00Z",
        },
    ]},
}


def fake_fetcher(calls):
    def fetch(path, params):
        calls.append((path, params))
        if path == "/assets":
            return ASSETS_PAGE
        if path == "/liquidity_pools":
            return POOLS_PAGE
        if path == "/":
            return {"horizon_version": "test", "network_passphrase": "Test"}
        if path == "/fee_stats":
            return {"last_ledger": "1", "last_ledger_base_fee": "100"}
        raise AssertionError(f"unexpected path {path}")
    return fetch


class HorizonClientTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.client = horizon.HorizonClient(
            network="testnet", fetcher=fake_fetcher(self.calls))

    def test_unknown_network_rejected(self):
        with self.assertRaises(horizon.HorizonError):
            horizon.HorizonClient(network="devnet")

    def test_assets_params_and_limit_cap(self):
        self.client.assets(limit=999, asset_code="DEMO", cursor="tok")
        path, params = self.calls[-1]
        self.assertEqual(path, "/assets")
        self.assertEqual(params["limit"], "200")   # capped at MAX_LIMIT
        self.assertEqual(params["asset_code"], "DEMO")
        self.assertEqual(params["cursor"], "tok")

    def test_records_and_cursor(self):
        page = self.client.liquidity_pools(limit=5)
        self.assertEqual(len(horizon.records(page)), 1)
        self.assertEqual(horizon.next_cursor(page), "abc123pool")
        self.assertIsNone(horizon.next_cursor({"_embedded": {"records": []}}))

    def test_records_bad_shape(self):
        with self.assertRaises(horizon.HorizonError):
            horizon.records({"nope": True})

    def test_asset_summary(self):
        s = horizon.asset_summary(horizon.records(ASSETS_PAGE)[0])
        self.assertEqual(s["asset_code"], "DEMO")
        self.assertEqual(s["holder_count"], 123)
        self.assertAlmostEqual(s["total_supply"], 1000500.5)
        self.assertTrue(s["flags"]["auth_revocable"])
        self.assertFalse(s["flags"]["auth_immutable"])

    def test_pool_summary(self):
        s = horizon.pool_summary(horizon.records(POOLS_PAGE)[0])
        self.assertEqual(s["pool_id"], "abc123pool")
        self.assertEqual(s["total_trustlines"], 7.0)
        self.assertEqual(s["reserves"][0],
                         {"asset": "native", "amount": 5000.0})


if __name__ == "__main__":
    unittest.main()
