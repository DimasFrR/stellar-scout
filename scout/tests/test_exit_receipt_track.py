"""Mocked tests for exit check, testnet receipt and track record.

No network: Horizon is a fake fetcher, friendbot/submission are a
fake http callable. The Ed25519 implementation is pinned to the
RFC 8032 test vector so a silent arithmetic bug cannot ship.
"""

import base64
import os
import urllib.parse
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from scout import exitcheck, horizon, receipt, track  # noqa: E402

ISSUER = "GISSUERAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
USDC = ("USDC", "GUSDCISSUERAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")


def path_record(dest, received, path=()):
    if dest == "native":
        rec = {"destination_asset_type": "native"}
    else:
        rec = {"destination_asset_type": "credit_alphanum4",
               "destination_asset_code": dest[0],
               "destination_asset_issuer": dest[1]}
    rec["destination_amount"] = str(received)
    rec["path"] = [{"asset_type": "native"} if hop == "native" else
                   {"asset_type": "credit_alphanum4",
                    "asset_code": hop} for hop in path]
    return rec


class FakeExitClient:
    """strict_send_paths + order_book with canned answers."""

    network = "mainnet"

    def __init__(self, records, bids=None, fail=False):
        self._records = records
        self._bids = bids or {}
        self._fail = fail

    def strict_send_paths(self, source, amount, destinations):
        if self._fail:
            raise horizon.HorizonError("boom")
        return {"_embedded": {"records": self._records}}

    def order_book(self, selling, buying, limit=5):
        price = self._bids.get(buying)
        return {"bids": [{"price": str(price)}] if price else []}


class ExitCheckTest(unittest.TestCase):
    def test_buyable_low_slippage_both_destinations(self):
        client = FakeExitClient(
            [path_record("native", 99.5), path_record(USDC, 9.95)],
            bids={("native", None): 0.1, USDC: 0.01})
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(r["verdict"], "BUYABLE")
        self.assertEqual(len(r["options"]), 2)
        self.assertAlmostEqual(r["options"][0]["slippage"], 0.005)

    def test_no_path_is_no_exit(self):
        client = FakeExitClient([])
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(r["verdict"], "NO_EXIT")
        self.assertTrue(any("no strict-send path" in x
                            for x in r["reasons"]))

    def test_high_slippage_is_caution(self):
        client = FakeExitClient(
            [path_record("native", 80), path_record(USDC, 8)],
            bids={("native", None): 0.1, USDC: 0.01})
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(r["verdict"], "CAUTION")

    def test_single_destination_is_caution(self):
        client = FakeExitClient([path_record("native", 99.9)],
                                bids={("native", None): 0.1})
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(r["verdict"], "CAUTION")
        self.assertTrue(any("no path to USDC" in x for x in r["reasons"]))

    def test_failed_read_is_no_exit_not_assumed_safe(self):
        client = FakeExitClient([], fail=True)
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(r["verdict"], "NO_EXIT")
        self.assertIs(r["verified"], False)
        self.assertTrue(any("unverified" in x for x in r["reasons"]))

    def test_usdc_itself_only_tries_xlm(self):
        client = FakeExitClient([path_record("native", 880)],
                                bids={("native", None): 8.8})
        r = exitcheck.exit_check(client, "USDC", USDC[1], 100, usdc=USDC)
        self.assertEqual(r["destinations_tried"], ["XLM"])
        self.assertEqual(r["verdict"], "BUYABLE")

    def test_multiple_paths_keep_best_per_destination(self):
        # Live Horizon returns several candidate paths per destination.
        client = FakeExitClient(
            [path_record("native", 90), path_record("native", 99.5),
             path_record(USDC, 9), path_record(USDC, 9.95)],
            bids={("native", None): 0.1, USDC: 0.01})
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        self.assertEqual(len(r["options"]), 2)
        received = {o["destination"]: o["received"]
                    for o in r["options"]}
        self.assertEqual(received, {"XLM": 99.5, "USDC": 9.95})
        self.assertEqual(r["verdict"], "BUYABLE")

    def test_snapshot_is_json_serialisable(self):
        import json
        client = FakeExitClient(
            [path_record("native", 99, path=("USDC",))],
            bids={("native", None): 0.1})
        r = exitcheck.exit_check(client, "DEMO", ISSUER, 1000, usdc=USDC)
        json.dumps(r)  # must not raise
        self.assertEqual(r["options"][0]["path"], ["USDC"])


class ReceiptTest(unittest.TestCase):
    def test_ed25519_rfc8032_vector(self):
        seed = bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac0"
            "31cae7f60")
        self.assertEqual(
            receipt.ed25519_public_key(seed).hex(),
            "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a"
            "68f707511a")
        self.assertEqual(
            receipt.ed25519_sign(seed, b"").hex(),
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e0"
            "65224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595b"
            "be24655141438e7a100b")

    def test_strkey_shape_and_crc(self):
        key = receipt.public_key_strkey(b"\x01" * 32)
        self.assertEqual(len(key), 56)
        self.assertTrue(key.startswith("G"))

    def test_canonical_hash_is_key_order_independent(self):
        a = receipt.snapshot_hash({"b": 1, "a": [2, 3]})
        b = receipt.snapshot_hash({"a": [2, 3], "b": 1})
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)

    def test_anchor_refuses_mainnet_before_network(self):
        def boom(url, data=None):
            raise AssertionError("network must not be touched")
        with self.assertRaises(receipt.ReceiptError):
            receipt.anchor({"verdict": "BUYABLE"}, network="mainnet",
                           http=boom)

    def test_anchor_flow_with_fake_http(self):
        calls = []

        def fake_http(url, data=None):
            calls.append((url, data))
            if "friendbot" in url:
                return {"hash": "funding"}
            if "/accounts/" in url:
                return {"sequence": "12345"}
            if url.endswith("/transactions"):
                return {"hash": "deadbeef", "ledger": 999}
            raise AssertionError(url)

        r = receipt.anchor({"verdict": "BUYABLE", "asset_code": "DEMO"},
                           http=fake_http, seed=b"\x02" * 32)
        self.assertEqual(r["tx_hash"], "deadbeef")
        self.assertEqual(r["ledger"], 999)
        self.assertIn("testnet", r["explorer"])
        # The submitted envelope carries the hash, never a secret.
        submitted = calls[-1][1].decode()
        envelope = base64.b64decode(
            urllib.parse.parse_qs(submitted)["tx"][0])
        self.assertIn(r["snapshot_sha256"].encode(), envelope)
        self.assertNotIn(b"\x02" * 32, envelope)


class TrackTest(unittest.TestCase):
    def entry(self, verdict):
        return track.make_entry({
            "asset_code": "DEMO", "asset_issuer": ISSUER,
            "amount": 1000, "network": "mainnet",
            "verdict": verdict, "reasons": [], "options": []})

    def test_append_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "verdicts.jsonl")
            track.append_entry(path, self.entry("BUYABLE"))
            track.append_entry(path, self.entry("NO_EXIT"))
            entries = track.load_entries(path)
            self.assertEqual([e["verdict"] for e in entries],
                             ["BUYABLE", "NO_EXIT"])

    def test_grade_hit_and_miss_honestly(self):
        entries = [self.entry("BUYABLE"), self.entry("NO_EXIT"),
                   self.entry("CAUTION")]
        answers = iter([{"verdict": "BUYABLE"},
                        {"verdict": "BUYABLE"},   # exit appeared: MISS
                        {"verdict": "CAUTION"}])
        rows, hits, misses = track.grade(
            None, entries, check=lambda *a: next(answers))
        self.assertEqual((hits, misses), (2, 1))
        self.assertEqual(rows[1]["result"], "MISS")

    def test_failed_recheck_is_ungraded_not_a_miss_or_hit(self):
        # A Horizon read failure yields NO_EXIT/verified=False; it
        # must not turn a BUYABLE verdict into a MISS, nor a NO_EXIT
        # verdict into a free HIT.
        entries = [self.entry("BUYABLE"), self.entry("NO_EXIT")]
        failed = {"verdict": "NO_EXIT", "verified": False}
        rows, hits, misses = track.grade(
            None, entries, check=lambda *a: dict(failed))
        self.assertEqual((hits, misses), (0, 0))
        self.assertEqual([r["result"] for r in rows],
                         ["UNGRADED", "UNGRADED"])
        self.assertEqual(rows[0]["current_verdict"], "UNVERIFIED")

    def test_unverified_logged_verdict_is_ungraded(self):
        entry = track.make_entry({
            "asset_code": "DEMO", "asset_issuer": ISSUER,
            "amount": 1000, "network": "mainnet",
            "verdict": "NO_EXIT", "verified": False,
            "reasons": [], "options": []})
        rows, hits, misses = track.grade(
            None, [entry], check=lambda *a: {"verdict": "NO_EXIT"})
        self.assertEqual((hits, misses), (0, 0))
        self.assertEqual(rows[0]["result"], "UNGRADED")


if __name__ == "__main__":
    unittest.main()
