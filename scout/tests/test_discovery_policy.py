"""Mocked tests for discovery (poll/seen-set) and the risk policy."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from scout import discovery, horizon, policy  # noqa: E402


def asset(code, issuer="GISSUER", holders=500, pools=4, supply="1000",
          flags=None):
    return {
        "asset_type": "credit_alphanum4", "asset_code": code,
        "asset_issuer": issuer, "paging_token": f"{code}_{issuer}",
        "num_liquidity_pools": pools,
        "accounts": {"authorized": holders, "unauthorized": 0},
        "balances": {"authorized": supply, "unauthorized": "0"},
        "flags": flags or {},
    }


def pool(pid):
    return {"id": pid, "paging_token": pid, "fee_bp": 30,
            "total_trustlines": "9", "total_shares": "10",
            "reserves": [{"asset": "native", "amount": "100"}],
            "last_modified_time": "2026-12-18T00:00:00Z"}


class PagedClient:
    """Two asset pages (cursor-followed), one pool page, with a dupe."""
    def assets(self, limit=50, cursor=None):
        if cursor is None:
            return {"_embedded": {"records": [asset("AAA"), asset("BBB")]}}
        return {"_embedded": {"records": [asset("BBB"), asset("CCC")]}}

    def liquidity_pools(self, limit=50, cursor=None):
        return {"_embedded": {"records": [pool("p1"), pool("p2")]}}


class DiscoveryTest(unittest.TestCase):
    def test_poll_paginates_and_dedupes(self):
        cur = discovery.poll(PagedClient(), pages=2, limit=2)
        self.assertEqual([a["asset_code"] for a in cur["assets"]],
                         ["AAA", "BBB", "CCC"])
        self.assertEqual(len(cur["pools"]), 2)

    def test_first_poll_is_baseline_not_new(self):
        cur = discovery.poll(PagedClient(), pages=1)
        new_a, new_p, baseline = discovery.diff_new(cur, {})
        self.assertTrue(baseline)
        self.assertEqual((new_a, new_p), ([], []))

    def test_diff_reports_only_unseen(self):
        cur = discovery.poll(PagedClient(), pages=2)
        seen = {"assets": ["AAA:GISSUER"], "pools": ["p1"]}
        new_a, new_p, baseline = discovery.diff_new(cur, seen)
        self.assertFalse(baseline)
        self.assertEqual([a["asset_code"] for a in new_a], ["BBB", "CCC"])
        self.assertEqual([p["pool_id"] for p in new_p], ["p2"])

    def test_seen_roundtrip(self):
        cur = discovery.poll(PagedClient(), pages=2)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "seen.json")
            discovery.save_seen(path, cur)
            loaded = discovery.load_seen(path)
        self.assertIn("CCC:GISSUER", loaded["assets"])
        self.assertEqual(loaded["pools"], ["p1", "p2"])


class PolicyTest(unittest.TestCase):
    def summary(self, **kw):
        return horizon.asset_summary(asset("DEMO", **kw))

    def test_healthy_asset_scores_aman_with_known_concentration(self):
        r = policy.score_asset(self.summary(), top_holder_share=0.1,
                               top10_share=0.25, liquidity_usd=50000)
        self.assertEqual((r["score"], r["verdict"]), (100, "AMAN"))

    def test_unknown_concentration_deducts(self):
        r = policy.score_asset(self.summary())
        # -10 unknown concentration, -10 unknown USD liquidity.
        self.assertEqual(r["score"], 80)
        self.assertTrue(any("unknown" in x for x in r["reasons"]))

    def test_thin_clawback_asset_is_hindari(self):
        r = policy.score_asset(self.summary(
            holders=3, pools=0,
            flags={"auth_clawback_enabled": True, "auth_revocable": True}))
        self.assertEqual(r["verdict"], "HINDARI")
        self.assertLess(r["score"], 45)

    def test_every_deduction_has_a_reason(self):
        r = policy.score_asset(self.summary(holders=20, pools=1))
        deducted = sum(int(x.split()[0]) for x in r["reasons"]
                       if x.startswith("-"))
        self.assertEqual(r["score"], 100 + deducted)


    def test_lookalike_issuer_deducted(self):
        # Fake-USDC shape: many holders/pools, tiny vs dominant issuer.
        r = policy.score_asset(self.summary(holders=1948, pools=8),
                               canonical_share=0.0007)
        self.assertEqual(r["verdict"], "ALERT")
        self.assertTrue(any("impersonation" in x for x in r["reasons"]))


if __name__ == "__main__":
    unittest.main()
