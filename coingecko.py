"""Minimal CoinGecko API client, Python standard library only.

Two modes:

- No key (public API, https://api.coingecko.com/api/v3). The classic
  endpoints work without a key: /search, /coins/{id},
  /coins/{id}/contract/{address}, /coins/{id}/market_chart,
  /coins/categories/list and /coins/markets. Every /onchain/* endpoint
  returns 401 without a key, and /simple/token_price/{platform} allows
  only 1 contract address per call. Keyless mode is rate limited
  (~5-10 calls/min), so the client sleeps between calls.
- With COINGECKO_API_KEY (Pro API, https://pro-api.coingecko.com/api/v3,
  header x-cg-pro-api-key). This unlocks the onchain endpoints used for
  liquidity (top pools), holder concentration (top holders) and token
  OHLCV. The hackathon Analyst key is claimed through the access form
  and is never committed; see .env.example.

No number is ever invented: a call that fails or a field that is absent
is reported as unavailable, with the reason, instead of a made-up value.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

PUBLIC_BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"

# Solana's network id on CoinGecko / GeckoTerminal (per the official docs).
SOLANA_NETWORK = "solana"
SOLANA_PLATFORM = "solana"


class CoinGeckoError(Exception):
    """An API call failed (HTTP error, rate limit, or bad response)."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def load_dotenv(path=".env"):
    """Tiny .env reader (KEY=VALUE lines, no external dependency).

    Returns a dict. Existing environment variables take precedence over
    the file; this function only fills in what is missing.
    """
    values = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    values[key] = value
    except FileNotFoundError:
        pass
    return values


class CoinGeckoClient:
    """Thin wrapper around the CoinGecko REST API."""

    def __init__(self, api_key=None, min_interval=2.0, timeout=20):
        self.api_key = api_key or None
        self.base = PRO_BASE if self.api_key else PUBLIC_BASE
        self.min_interval = min_interval if not self.api_key else 0.2
        self.timeout = timeout
        self._last_call = 0.0
        self.calls_made = 0

    @property
    def has_key(self):
        return self.api_key is not None

    def _headers(self):
        headers = {
            "Accept": "application/json",
            "User-Agent": "long-tail-token-dd/0.1 (Superteam Earn hackathon)",
        }
        if self.api_key:
            headers["x-cg-pro-api-key"] = self.api_key
        return headers

    def get(self, path, params=None):
        """GET a path (e.g. '/coins/bonk') and return the parsed JSON.

        Retries once on HTTP 429, honouring Retry-After when present.
        Raises CoinGeckoError on any other failure.
        """
        query = urllib.parse.urlencode(params or {})
        url = self.base + path + ("?" + query if query else "")
        wait = self.min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers=self._headers())
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self._last_call = time.monotonic()
                    self.calls_made += 1
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                self._last_call = time.monotonic()
                self.calls_made += 1
                body = exc.read().decode("utf-8", "replace")[:300]
                if exc.code == 429 and attempt == 0:
                    retry_after = exc.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else 30)
                    continue
                raise CoinGeckoError(
                    "GET %s failed: HTTP %s %s" % (path, exc.code, body),
                    status=exc.code,
                )
            except (urllib.error.URLError, TimeoutError) as exc:
                raise CoinGeckoError("GET %s failed: %s" % (path, exc))

    # -- Classic endpoints (work without a key) -------------------------

    def ping(self):
        return self.get("/ping")

    def search(self, query):
        """Resolve a ticker/name to CoinGecko coin ids."""
        return self.get("/search", {"query": query})

    def coin_by_contract(self, contract_address, platform=SOLANA_PLATFORM):
        """Full coin record for a token contract address on a platform."""
        return self.get("/coins/%s/contract/%s" % (platform, contract_address))

    def coin(self, coin_id):
        return self.get("/coins/%s" % coin_id)

    def market_chart(self, coin_id, days=7, vs_currency="usd"):
        """Price / market-cap / volume history: {'prices': [[ts, v], ...]}."""
        return self.get(
            "/coins/%s/market_chart" % coin_id,
            {"vs_currency": vs_currency, "days": days},
        )

    def categories_list(self):
        return self.get("/coins/categories/list")

    def markets_by_category(self, category_id, per_page=5, vs_currency="usd"):
        """Top coins in a category by market cap."""
        return self.get(
            "/coins/markets",
            {
                "vs_currency": vs_currency,
                "category": category_id,
                "order": "market_cap_desc",
                "per_page": per_page,
                "page": 1,
                "price_change_percentage": "24h",
            },
        )

    def simple_token_price(self, contract_addresses, vs_currencies="usd",
                           platform=SOLANA_PLATFORM):
        """Price by contract address. Keyless: 1 address per call."""
        return self.get(
            "/simple/token_price/%s" % platform,
            {
                "contract_addresses": contract_addresses,
                "vs_currencies": vs_currencies,
                "include_24hr_change": "true",
                "include_market_cap": "true",
                "include_24h_vol": "true",
            },
        )

    # -- Onchain endpoints (need an API key) ----------------------------

    def _require_key(self, what):
        if not self.api_key:
            raise CoinGeckoError(
                "%s needs COINGECKO_API_KEY (onchain endpoints return "
                "401 without a key)" % what
            )

    def onchain_token(self, address, network=SOLANA_NETWORK):
        self._require_key("onchain token data")
        return self.get("/onchain/networks/%s/tokens/%s" % (network, address))

    def onchain_token_info(self, address, network=SOLANA_NETWORK):
        self._require_key("onchain token info")
        return self.get(
            "/onchain/networks/%s/tokens/%s/info" % (network, address)
        )

    def onchain_token_pools(self, address, network=SOLANA_NETWORK):
        self._require_key("onchain token pools")
        return self.get(
            "/onchain/networks/%s/tokens/%s/pools" % (network, address)
        )

    def onchain_top_holders(self, address, network=SOLANA_NETWORK):
        self._require_key("onchain top holders")
        return self.get(
            "/onchain/networks/%s/tokens/%s/top_holders" % (network, address)
        )

    def onchain_token_ohlcv(self, address, timeframe="day", limit=7,
                            network=SOLANA_NETWORK):
        self._require_key("onchain token OHLCV")
        return self.get(
            "/onchain/networks/%s/tokens/%s/ohlcv/%s"
            % (network, address, timeframe),
            {"limit": limit},
        )
