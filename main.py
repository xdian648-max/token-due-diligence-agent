#!/usr/bin/env python3
"""Token due-diligence agent (CoinGecko x Superteam Long Tail hackathon).

Usage:
    python main.py <token address | ticker> [--days 7] [--out memo.md]

Give it a Solana token contract address (e.g. a BONK address) or a
ticker (e.g. BONK) and it writes a short due-diligence memo in Markdown.
Every figure in the memo links back to the CoinGecko data behind it.

Data:
- No API key: the public CoinGecko API (api.coingecko.com/api/v3).
  Price, market cap, FDV, volume, price history and peer comparison
  work. Liquidity, holder concentration and onchain security flags need
  an API key, because every /onchain/* endpoint returns 401 without one;
  those sections say so instead of inventing numbers.
- With COINGECKO_API_KEY (or --api-key): the Pro API unlocks the
  onchain endpoints. Put the key in a .env file (see .env.example) or
  export it; never commit it.

Standard library only: python main.py --help needs nothing installed.
"""

import argparse
import os
import re
import sys
from datetime import datetime, timezone

from coingecko import CoinGeckoClient, CoinGeckoError, load_dotenv

BASE58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
COIN_PAGE = "https://www.coingecko.com/en/coins/{coin_id}"
API_URL = "https://api.coingecko.com/api/v3{path}"
GECKOTERMINAL_POOL = "https://www.geckoterminal.com/solana/pools/{pool}"
SOLSCAN = "https://solscan.io/token/{address}"
SOLANA_EXPLORER = "https://explorer.solana.com/address/{address}"


def looks_like_address(text):
    return 32 <= len(text) <= 44 and all(c in BASE58 for c in text)


def _to_float(value):
    """Coerce an API number to float. Onchain endpoints return numeric
    fields as strings (e.g. reserve_in_usd "1234.56"); plain endpoints
    return real numbers. Returns None for missing/unparseable values."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def fmt_usd(value):
    value = _to_float(value)
    if value is None:
        return "n/a"
    if value >= 1_000_000_000:
        return "$%.2fB" % (value / 1_000_000_000)
    if value >= 1_000_000:
        return "$%.2fM" % (value / 1_000_000)
    if value >= 1_000:
        return "$%.2fK" % (value / 1_000)
    if value >= 1:
        return "$%.2f" % value
    # Sub-dollar: plain decimals, never scientific notation.
    text = ("%.10f" % value).rstrip("0").rstrip(".")
    return "$%s" % text


def fmt_num(value):
    value = _to_float(value)
    if value is None:
        return "n/a"
    return "%s" % f"{value:,.0f}"


def fmt_pct(value):
    value = _to_float(value)
    if value is None:
        return "n/a"
    return "%+.2f%%" % value


def fmt_share(value):
    """A share of supply (not a change): no leading + sign."""
    value = _to_float(value)
    if value is None:
        return "n/a"
    return "%.2f%%" % value


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def chart_stats(prices):
    """Summarise a [[timestamp_ms, price], ...] series."""
    if not prices:
        return None
    pts = [(ts / 1000, p) for ts, p in prices if p is not None]
    if len(pts) < 2:
        return None
    start, end = pts[0][1], pts[-1][1]
    high = max(p for _, p in pts)
    low = min(p for _, p in pts)
    peak, max_dd = pts[0][1], 0.0
    for _, p in pts:
        peak = max(peak, p)
        max_dd = min(max_dd, (p - peak) / peak * 100)
    return {
        "start": start,
        "end": end,
        "change_pct": (end - start) / start * 100 if start else None,
        "high": high,
        "low": low,
        "max_drawdown_pct": max_dd,
        "points": len(pts),
    }


def pick_category(categories, categories_list):
    """Pick a peer category and map its name to an id.

    Ranked preference: a Solana meme category first (the most
    meaningful peer group for a Solana meme token), then any meme
    category, then any Solana category, then the first category.
    """
    if not categories:
        return None, None

    def rank(name):
        low = name.lower()
        if "meme" in low and "solana" in low:
            return 0
        if "meme" in low:
            return 1
        if "solana" in low:
            return 2
        return 3

    name = min(categories, key=rank)
    for entry in categories_list or []:
        if entry.get("name") == name:
            return name, entry.get("category_id")
    return name, None


def build_memo(client, token_input, days):
    """Fetch everything and render the memo. Returns (memo_text, sources)."""
    sources = []  # (label, url) in call order
    address = token_input if looks_like_address(token_input) else None

    # -- 1. Resolve the token -------------------------------------------
    unlisted = False
    token_attrs = {}
    if address:
        try:
            core = client.coin_by_contract(address)
            sources.append((
                "Coin by contract address",
                API_URL.format(path="/coins/solana/contract/" + address),
            ))
            coin_id = core.get("id")
        except CoinGeckoError as exc:
            if exc.status != 404:
                raise
            if not client.has_key:
                raise SystemExit(
                    "Token %s is not listed on CoinGecko, so the keyless "
                    "endpoints cannot cover it. Configure COINGECKO_API_KEY "
                    "and run again: the onchain endpoints cover unlisted "
                    "tokens." % address
                )
            # Keyed fallback: build the memo from onchain data only.
            # This is the long tail the hackathon is about: a token too
            # new or small to be listed still gets a sourced memo.
            unlisted = True
            coin_id = None
            token = client.onchain_token(address)
            sources.append((
                "Onchain token",
                API_URL.format(
                    path="/onchain/networks/solana/tokens/" + address),
            ))
            token_attrs = (token.get("data") or {}).get("attributes", {}) or {}
            core = {
                "name": token_attrs.get("name"),
                "symbol": token_attrs.get("symbol"),
                "categories": [],
                "links": {"homepage": []},
            }
    else:
        result = client.search(token_input)
        sources.append((
            "Search (ticker -> coin id)",
            API_URL.format(path="/search?query=" + token_input),
        ))
        coins = result.get("coins", []) or []
        match = next(
            (c for c in coins if c.get("symbol", "").lower() == token_input.lower()),
            coins[0] if coins else None,
        )
        if not match:
            raise SystemExit("No CoinGecko coin found for ticker %r." % token_input)
        coin_id = match["id"]
        core = client.coin(coin_id)
        sources.append((
            "Coin by id",
            API_URL.format(path="/coins/" + coin_id),
        ))
        address = None
        platforms = core.get("platforms", {}) or {}
        if "solana" in platforms:
            address = platforms["solana"]

    md = core.get("market_data", {}) or {}
    if unlisted:
        # Snapshot figures come from the onchain token record. Supply is
        # the normalised figure (raw total_supply is in base units).
        md = {
            "current_price": {"usd": _to_float(token_attrs.get("price_usd"))},
            "price_change_percentage_24h": _to_float(
                (token_attrs.get("price_change_percentage") or {}).get("h24")),
            "market_cap": {"usd": _to_float(token_attrs.get("market_cap_usd"))},
            "fully_diluted_valuation": {"usd": _to_float(
                token_attrs.get("fdv_usd"))},
            "total_volume": {"usd": _to_float(
                (token_attrs.get("volume_usd") or {}).get("h24"))},
            "total_supply": _to_float(
                token_attrs.get("normalized_total_supply")),
        }
    name = core.get("name")
    symbol = (core.get("symbol") or "").upper()
    categories = core.get("categories", []) or []

    # -- 2. Price history -------------------------------------------------
    if unlisted:
        # Listed tokens get an hourly market chart; unlisted ones get
        # daily OHLCV candles from the onchain endpoint instead.
        stats = None
        chart_source = API_URL.format(
            path="/onchain/networks/solana/tokens/%s/ohlcv/day" % address)
        chart_points_label = "daily candles"
        try:
            ohlcv = client.onchain_token_ohlcv(address, timeframe="day",
                                               limit=days)
            sources.append(("Onchain OHLCV (day)", chart_source))
            candles = ((ohlcv.get("data") or {}).get("attributes", {})
                       .get("ohlcv_list") or [])
            prices = sorted(
                [[c[0] * 1000, c[4]] for c in candles
                 if len(c) > 4 and c[4] is not None])
            stats = chart_stats(prices)
        except CoinGeckoError:
            stats = None
    else:
        chart = client.market_chart(coin_id, days=days)
        sources.append((
            "Market chart (%d days)" % days,
            API_URL.format(
                path="/coins/%s/market_chart?vs_currency=usd&days=%d"
                % (coin_id, days)
            ),
        ))
        stats = chart_stats(chart.get("prices", []))
        chart_source = API_URL.format(
            path="/coins/%s/market_chart" % coin_id)
        chart_points_label = "hourly points"

    # -- 3. Peer comparison ----------------------------------------------
    # Unlisted tokens have no CoinGecko category, so there is no peer set.
    cat_name, cat_id = None, None
    peers = []
    if not unlisted:
        cat_name, cat_id = pick_category(categories, client.categories_list())
        sources.append((
            "Categories list",
            API_URL.format(path="/coins/categories/list"),
        ))
        if cat_id:
            peers = client.markets_by_category(cat_id, per_page=5)
            sources.append((
                "Top coins in category %r" % cat_name,
                API_URL.format(
                    path="/coins/markets?category=%s&order=market_cap_desc"
                    % cat_id
                ),
            ))

    # -- 4. Onchain data (needs an API key) -------------------------------
    onchain = {}
    if client.has_key and address:
        info = client.onchain_token_info(address)
        sources.append((
            "Onchain token info",
            API_URL.format(
                path="/onchain/networks/solana/tokens/%s/info" % address
            ),
        ))
        pools = client.onchain_token_pools(address)
        sources.append((
            "Onchain token pools",
            API_URL.format(
                path="/onchain/networks/solana/tokens/%s/pools" % address
            ),
        ))
        holders = client.onchain_top_holders(address)
        sources.append((
            "Onchain top holders",
            API_URL.format(
                path="/onchain/networks/solana/tokens/%s/top_holders" % address
            ),
        ))
        onchain = {"info": info, "pools": pools, "holders": holders}

    # -- 5. Render ---------------------------------------------------------
    lines = []
    lines.append("# Token due-diligence memo: %s (%s)" % (name, symbol))
    lines.append("")
    lines.append("Generated %s. Data by CoinGecko API." % now_utc())
    lines.append("")
    if coin_id:
        lines.append("CoinGecko page: %s" % COIN_PAGE.format(coin_id=coin_id))
    if unlisted:
        lines.append("Not listed on CoinGecko — this memo is built from the "
                     "onchain endpoints only. Price history comes from "
                     "onchain OHLCV candles and there is no peer comparison.")
    if address:
        lines.append("Solana address: `%s`" % address)
        lines.append("Solscan: %s" % SOLSCAN.format(address=address))
        lines.append("Solana Explorer: %s" % SOLANA_EXPLORER.format(address=address))
    lines.append("")

    # Snapshot
    lines.append("## 1. Snapshot")
    lines.append("")
    snapshot_source = (COIN_PAGE.format(coin_id=coin_id) if coin_id else
                       API_URL.format(path="/onchain/networks/solana/tokens/"
                                      + address))
    price = (md.get("current_price") or {}).get("usd")
    lines.append("- Price: **%s** ([source](%s))"
                 % (fmt_usd(price), snapshot_source))
    lines.append("- 24h change: **%s**; 7d change: **%s** ([source](%s))"
                 % (fmt_pct(md.get("price_change_percentage_24h")),
                    fmt_pct(md.get("price_change_percentage_7d")),
                    snapshot_source))
    lines.append("- Market cap: **%s**; FDV: **%s**; 24h volume: **%s** "
                 "([source](%s))"
                 % (fmt_usd((md.get("market_cap") or {}).get("usd")),
                    fmt_usd((md.get("fully_diluted_valuation") or {}).get("usd")),
                    fmt_usd((md.get("total_volume") or {}).get("usd")),
                    snapshot_source))
    lines.append("- Circulating supply: **%s**; total supply: **%s** "
                 "([source](%s))"
                 % (fmt_num(md.get("circulating_supply")),
                    fmt_num(md.get("total_supply")),
                    snapshot_source))
    shown_cats = categories[:8]
    suffix = " (+%d more)" % (len(categories) - 8) if len(categories) > 8 else ""
    lines.append("- Categories: %s%s"
                 % (", ".join(shown_cats) if shown_cats else "n/a", suffix))
    lines.append("")

    # Price history
    lines.append("## 2. Price history (%d days)" % days)
    lines.append("")
    if stats:
        lines.append("- Start: %s; end: %s; change: **%s** ([source](%s))"
                     % (fmt_usd(stats["start"]), fmt_usd(stats["end"]),
                        fmt_pct(stats["change_pct"]),
                        chart_source))
        lines.append("- High: %s; low: %s; max drawdown in window: **%s** "
                     "([source](%s))"
                     % (fmt_usd(stats["high"]), fmt_usd(stats["low"]),
                        fmt_pct(stats["max_drawdown_pct"]),
                        chart_source))
        lines.append("- Based on %d %s. [source](%s)" %
                     (stats["points"], chart_points_label, chart_source))
    else:
        lines.append("- Price history not available for this token.")
    lines.append("")

    # Liquidity
    lines.append("## 3. Liquidity")
    lines.append("")
    if onchain.get("pools"):
        pool_list = onchain["pools"].get("data", [])[:3]
        if not pool_list:
            lines.append("- No pools returned for this token.")
        for pool in pool_list:
            attr = pool.get("attributes", {})
            dex = (((pool.get("relationships") or {}).get("dex") or {})
                   .get("data") or {}).get("id")
            lines.append("- %s on %s: reserve **%s**, 24h volume **%s** "
                         "([pool](%s))"
                         % (attr.get("name"),
                            dex,
                            fmt_usd(attr.get("reserve_in_usd")),
                            fmt_usd((attr.get("volume_usd") or {}).get("h24")),
                            GECKOTERMINAL_POOL.format(
                                pool=pool.get("id", "").replace("solana_", ""))))
    else:
        lines.append("- Not available without COINGECKO_API_KEY: every "
                     "/onchain/* endpoint returns 401 without a key. "
                     "With a key, this section lists the top 3 pools by "
                     "reserve with 24h volume and a GeckoTerminal link.")
    lines.append("")

    # Holder concentration
    lines.append("## 4. Holder concentration")
    lines.append("")
    # Onchain info responses wrap the fields one level deeper:
    # {"data": {"attributes": {...}}}.
    info = onchain.get("info", {})
    info_attrs = ((info.get("data") or {}).get("attributes", {})
                  if info else {})
    holders_data = info_attrs.get("holders")
    if holders_data:
        lines.append("- Holders: **%s** ([source](%s))"
                     % (fmt_num(holders_data.get("count")),
                        API_URL.format(path="/onchain/networks/solana/tokens/"
                                       "%s/info" % address)))
        lines.append("- Top 10 holders own **%s** of supply ([source](%s))"
                     % (fmt_share((holders_data.get("distribution_percentage")
                               or {}).get("top_10")),
                        API_URL.format(path="/onchain/networks/solana/tokens/"
                                       "%s/info" % address)))
    elif onchain.get("holders"):
        # top_holders returns one object: data.attributes.holders is a
        # list of {rank, address, label, amount, percentage, value}.
        holders_resp = onchain["holders"].get("data") or {}
        top = holders_resp.get("attributes", {}).get("holders", [])[:5]
        for holder in top:
            lines.append("- %s: %s%% of supply ([source](%s))"
                         % ((holder.get("address", "")[:8] + "..."),
                            holder.get("percentage", "n/a"),
                            API_URL.format(path="/onchain/networks/solana/"
                                           "tokens/%s/top_holders" % address)))
        if not top:
            lines.append("- No holder data returned for this token.")
    else:
        lines.append("- Not available without COINGECKO_API_KEY: holder "
                     "data (holder count, top-10 share, top holders list) "
                     "comes from the onchain endpoints, which return 401 "
                     "without a key.")
    lines.append("")

    # Security flags
    lines.append("## 5. Security flags")
    lines.append("")
    if info_attrs:
        attr = info_attrs
        lines.append("- NSFW name/symbol flag: **%s**" % attr.get("is_nsfw", "n/a"))
        lines.append("- Honeypot flag: **%s**" % attr.get("is_honeypot", "n/a"))
        lines.append("- GeckoTerminal score: **%s**" % attr.get("gt_score", "n/a"))
        lines.append("- Mint authority: %s" % (attr.get("mint_authority") or "n/a"))
        lines.append("- Freeze authority: %s" % (attr.get("freeze_authority") or "n/a"))
        lines.append("- Homepage: %s" % (", ".join(
            (core.get("links", {}) or {}).get("homepage") or []) or "n/a"))
    else:
        if unlisted:
            lines.append("- Not listed on CoinGecko: this memo is built "
                         "from the onchain endpoints instead.")
        else:
            lines.append("- Listed on CoinGecko: **yes** (this memo could only "
                         "be built because the token is listed).")
        lines.append("- Homepage: %s" % (", ".join(
            (core.get("links", {}) or {}).get("homepage") or []) or "n/a"))
        lines.append("- Onchain checks (NSFW flag, GT score, mint/freeze "
                     "authority) need COINGECKO_API_KEY and are not claimed "
                     "here.")
    lines.append("")

    # Peer comparison
    lines.append("## 6. Peer comparison (%s)" % (cat_name or "n/a"))
    lines.append("")
    if peers:
        lines.append("| # | Token | Price | Market cap | 24h vol | 24h |")
        lines.append("|---|---|---|---|---|---|")
        for i, peer in enumerate(peers, 1):
            mark = " <-- this token" if peer.get("id") == coin_id else ""
            lines.append("| %d | %s (%s)%s | %s | %s | %s | %s |"
                         % (i, peer.get("name"), (peer.get("symbol") or "").upper(),
                            mark, fmt_usd(peer.get("current_price")),
                            fmt_usd(peer.get("market_cap")),
                            fmt_usd(peer.get("total_volume")),
                            fmt_pct(peer.get("price_change_percentage_24h"))))
        lines.append("")
        lines.append("Source: /coins/markets?category=%s "
                     "([CoinGecko](https://www.coingecko.com/en/categories/%s))"
                     % (cat_id, cat_id))
    else:
        lines.append("- No peer comparison available (no matching category).")
    lines.append("")

    # Bottom line
    lines.append("## 7. Bottom line")
    lines.append("")
    lines.append("%s (%s): price %s (%s 24h), market cap %s, 24h volume %s. "
                 "Over the last %d days: %s. %s" %
                 (name, symbol, fmt_usd(price),
                  fmt_pct(md.get("price_change_percentage_24h")),
                  fmt_usd((md.get("market_cap") or {}).get("usd")),
                  fmt_usd((md.get("total_volume") or {}).get("usd")),
                  days,
                  fmt_pct(stats["change_pct"]) if stats else "n/a",
                  ("Liquidity and holder data were not available without an "
                   "API key; see sections 3-4.") if not onchain else
                  "Liquidity and holder data are included above."))
    lines.append("")
    lines.append("This memo is research, not investment advice. Figures are "
                 "only as fresh as the API responses listed below.")
    lines.append("")

    # Sources
    lines.append("## Sources")
    lines.append("")
    for label, url in sources:
        lines.append("- %s: %s" % (label, url))
    lines.append("- Fetched: %s" % now_utc())
    lines.append("")
    lines.append("Data by CoinGecko API.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Token due-diligence agent: write a sourced memo for a "
                    "Solana token.")
    parser.add_argument("token", help="Solana contract address or ticker, e.g. BONK")
    parser.add_argument("--days", type=int, default=7, choices=[1, 7, 14, 30],
                        help="price-history window in days (default: 7)")
    parser.add_argument("--out", help="also write the memo to this file")
    parser.add_argument("--api-key", help="CoinGecko API key (or set "
                        "COINGECKO_API_KEY / .env)")
    parser.add_argument("--no-key", action="store_true",
                        help="force keyless mode even if a key is configured")
    args = parser.parse_args(argv)

    env_values = load_dotenv()
    api_key = (None if args.no_key else
               (args.api_key or os.environ.get("COINGECKO_API_KEY")
                or env_values.get("COINGECKO_API_KEY") or None))
    if api_key in ("", "YOUR_API_KEY_HERE"):
        api_key = None
    client = CoinGeckoClient(api_key=api_key)

    try:
        memo = build_memo(client, args.token, args.days)
    except CoinGeckoError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(memo)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(memo + "\n")
        print("\nWrote %s (%d API calls)" % (args.out, client.calls_made),
              file=sys.stderr)
    else:
        print("\n(%d API calls)" % client.calls_made, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
