"""Stellar Long-Tail Scout — configuration.

Alert-only discovery and risk scoring for Stellar assets, built on the
public Horizon API. No API key, no signing, no trading, no fund movement.

Day 1 (16 Dec 2026): network endpoints and the Horizon client scaffold.
Risk thresholds are calibrated from live data in a later build step, so
they deliberately do not live here yet.
"""

AGENT_NAME = "Stellar Long-Tail Scout"

# Public Horizon endpoints (verified live 11 Dec 2026, no key required).
NETWORKS = {
    "testnet": "https://horizon-testnet.stellar.org",
    "mainnet": "https://horizon.stellar.org",
}
DEFAULT_NETWORK = "testnet"

REQUEST_TIMEOUT_SECS = 20
DEFAULT_LIMIT = 10          # records per discovery page / smoke sample
MAX_LIMIT = 200             # Horizon page-size ceiling
MAX_429_RETRIES = 2         # polite backoff on rate limiting
