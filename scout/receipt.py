"""On-chain receipt: anchor a verdict snapshot hash on Stellar testnet.

A score nobody can verify later is just an opinion. This module
hashes a verdict snapshot (canonical JSON, SHA-256) and anchors the
hash in a `manageData` operation on Stellar **testnet**, so anyone
can later check that this exact verdict existed at that ledger —
the scout cannot quietly rewrite its track record.

Safety rails, by construction:
  * Testnet only. `anchor()` refuses any other network outright;
    there is no mainnet code path and no real funds are ever used.
  * The signing keypair is a throwaway generated in memory, funded
    by friendbot (testnet faucet), used once and discarded. The
    secret is never printed, logged or written to disk.
  * Zero dependencies: Ed25519 (RFC 8032), StrKey and the XDR
    transaction encoding are implemented here in ~150 lines of
    stdlib Python, verified against the RFC 8032 test vector in
    the test suite. The scout's "stdlib only" claim stays true.
"""

import base64
import hashlib
import json
import os
import struct
import urllib.error
import urllib.parse
import urllib.request

from . import config

TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
FRIENDBOT_URL = "https://friendbot.stellar.org"
DATA_NAME = "scout-verdict-sha256"


class ReceiptError(Exception):
    """Anything that stops an anchor: wrong network, faucet, submit."""


# ------------------------------------------------------------- snapshot
def canonical_json(snapshot):
    """Deterministic JSON: sorted keys, tight separators, UTF-8."""
    return json.dumps(snapshot, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)


def snapshot_hash(snapshot):
    """SHA-256 hex of the canonical snapshot — what gets anchored."""
    return hashlib.sha256(canonical_json(snapshot).encode()).hexdigest()


# --------------------------------------------------------------- StrKey
def _crc16_xmodem(data):
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 \
                else (crc << 1) & 0xFFFF
    return crc


def strkey_encode(version_byte, payload):
    raw = bytes([version_byte]) + payload
    raw += struct.pack("<H", _crc16_xmodem(raw))
    return base64.b32encode(raw).decode().rstrip("=")


def public_key_strkey(pubkey):
    return strkey_encode(6 << 3, pubkey)  # 'G...'


# -------------------------------------------------------------- Ed25519
# RFC 8032 reference arithmetic. Slow but correct; signing one
# transaction takes well under a second.
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data):
    return hashlib.sha512(data).digest()


def _xrecover(y):
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * _I % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * pow(5, _P - 2, _P) % _P
_BX = _xrecover(_BY)
_B = (_BX, _BY)


def _edwards(p, q):
    x1, y1 = p
    x2, y2 = q
    denom = pow(1 + _D * x1 * x2 * y1 * y2, _P - 2, _P)
    x3 = (x1 * y2 + x2 * y1) * denom % _P
    denom = pow(1 - _D * x1 * x2 * y1 * y2, _P - 2, _P)
    y3 = (y1 * y2 + x1 * x2) * denom % _P
    return x3, y3


def _scalarmult(p, e):
    if e == 0:
        return 0, 1
    q = _scalarmult(p, e // 2)
    q = _edwards(q, q)
    if e & 1:
        q = _edwards(q, p)
    return q


def _encode_int(y):
    return y.to_bytes(32, "little")


def _encode_point(p):
    x, y = p
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8))
                 for i in range(32))


def _hint(data):
    return int.from_bytes(_sha512(data), "little")


def ed25519_public_key(seed):
    """32-byte seed -> 32-byte public key."""
    h = _sha512(seed)
    a = 2 ** 254 + sum(2 ** i * ((h[i // 8] >> (i % 8)) & 1)
                       for i in range(3, 254))
    return _encode_point(_scalarmult(_B, a))


def ed25519_sign(seed, message):
    """32-byte seed + message -> 64-byte signature (RFC 8032)."""
    h = _sha512(seed)
    a = 2 ** 254 + sum(2 ** i * ((h[i // 8] >> (i % 8)) & 1)
                       for i in range(3, 254))
    pubkey = _encode_point(_scalarmult(_B, a))
    r = _hint(h[32:] + message) % _L
    r_point = _encode_point(_scalarmult(_B, r))
    s = (r + _hint(r_point + pubkey + message) * a) % _L
    return r_point + _encode_int(s)


# ------------------------------------------------------------------ XDR
def _xdr_bytes(data):
    pad = (4 - len(data) % 4) % 4
    return struct.pack(">I", len(data)) + data + b"\x00" * pad


def _xdr_string(text):
    return _xdr_bytes(text.encode())


def build_manage_data_tx(pubkey, sequence, data_name, data_value,
                         fee=100):
    """Unsigned Transaction XDR: one manageData op, no memo."""
    tx = b""
    tx += struct.pack(">I", 0)          # sourceAccount: ED25519 muxed
    tx += pubkey
    tx += struct.pack(">I", fee)        # fee (stroops)
    tx += struct.pack(">q", sequence)   # seqNum
    tx += struct.pack(">I", 0)          # cond: PRECOND_NONE
    tx += struct.pack(">I", 0)          # memo: MEMO_NONE
    tx += struct.pack(">I", 1)          # operations: 1
    tx += struct.pack(">I", 0)          # op sourceAccount: none
    tx += struct.pack(">I", 10)         # op body: MANAGE_DATA
    tx += _xdr_string(data_name)
    tx += struct.pack(">I", 1)          # dataValue: present
    tx += _xdr_bytes(data_value)
    tx += struct.pack(">I", 0)          # tx ext: v0
    return tx


def signed_envelope_b64(seed, sequence, data_name, data_value,
                        passphrase=TESTNET_PASSPHRASE, fee=100):
    """Base64 TransactionEnvelope ready for Horizon POST /transactions."""
    pubkey = ed25519_public_key(seed)
    tx = build_manage_data_tx(pubkey, sequence, data_name, data_value,
                              fee=fee)
    payload = (hashlib.sha256(passphrase.encode()).digest()
               + struct.pack(">I", 2)   # ENVELOPE_TYPE_TX
               + tx)
    # Stellar signs the transaction HASH (SHA-256 of the payload
    # above), not the payload itself — signing the raw payload is
    # rejected on-chain as tx_bad_auth (found live 23 Dec 2026).
    signature = ed25519_sign(seed, hashlib.sha256(payload).digest())
    envelope = struct.pack(">I", 2) + tx
    envelope += struct.pack(">I", 1)    # signatures: 1
    envelope += pubkey[-4:]             # hint
    envelope += _xdr_bytes(signature)
    return base64.b64encode(envelope).decode()


# ------------------------------------------------------------ anchoring
def _http_json(url, data=None, timeout=config.REQUEST_TIMEOUT_SECS):
    req = urllib.request.Request(
        url, data=data,
        headers={"Accept": "application/json",
                 "User-Agent": "stellar-scout/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        # Surface Horizon's result_codes (e.g. tx_bad_auth) instead
        # of a truncated body that hides the actual failure.
        try:
            codes = json.loads(body)["extras"]["result_codes"]
            body = f"result_codes={codes}"
        except (ValueError, KeyError, TypeError):
            body = body[:500]
        raise ReceiptError(f"HTTP {e.code} from {url}: {body}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ReceiptError(f"request to {url} failed: {e}") from e


def anchor(snapshot, network="testnet", http=_http_json, seed=None):
    """Anchor a snapshot hash on testnet; return the receipt dict.

    Generates a throwaway keypair in memory, funds it via friendbot,
    submits one manageData transaction carrying the SHA-256 hex, and
    discards the secret. Refuses non-testnet networks before any
    network call. `http`/`seed` are injectable for tests only.
    """
    if network != "testnet":
        raise ReceiptError(
            f"refusing to anchor on {network!r}: receipts are "
            "testnet-only by construction, no real funds ever")
    digest = snapshot_hash(snapshot)
    seed = seed or os.urandom(32)
    pubkey = ed25519_public_key(seed)
    account_id = public_key_strkey(pubkey)
    horizon = config.NETWORKS["testnet"]
    http(f"{FRIENDBOT_URL}?addr={urllib.parse.quote(account_id)}")
    account = http(f"{horizon}/accounts/{account_id}")
    try:
        sequence = int(account["sequence"]) + 1
    except (KeyError, TypeError, ValueError) as e:
        raise ReceiptError(f"no sequence for funded account: {e}") from e
    envelope = signed_envelope_b64(seed, sequence, DATA_NAME,
                                   digest.encode())
    # Secret's job is done; drop the reference before submitting.
    seed = None
    result = http(f"{horizon}/transactions",
                  data=urllib.parse.urlencode(
                      {"tx": envelope}).encode())
    tx_hash = result.get("hash")
    if not tx_hash:
        raise ReceiptError(f"submission returned no hash: {result}")
    return {
        "network": "testnet",
        "snapshot_sha256": digest,
        "data_name": DATA_NAME,
        "account": account_id,
        "tx_hash": tx_hash,
        "ledger": result.get("ledger"),
        "explorer": f"https://stellar.expert/explorer/testnet/tx/{tx_hash}",
        "horizon": f"{horizon}/transactions/{tx_hash}",
    }
