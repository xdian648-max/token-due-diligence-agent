# Token Due-Diligence Agent

Give it a Solana token address or ticker and it writes a short
due-diligence memo in Markdown: price history, liquidity, holder
concentration, security flags and same-category peers. **Every figure
links back to the CoinGecko data behind it** — nothing is invented.

Built for the CoinGecko x Superteam **Long Tail** hackathon, AI Agents
track (1–15 Dec 2026). New project, built from 8 Dec 2026 onwards.

## Quick start

```bash
python3 main.py BONK
python3 main.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --days 7 --out memo.md
```

Requirements: Python 3.10+ and nothing else — standard library only
(`urllib`, `json`, `argparse`). No `pip install` needed.

```bash
python3 main.py --help
```

## How it works

1. **Resolve the token.** A 32–44 char base58 string is treated as a
   Solana contract address (`/coins/solana/contract/{address}`); anything
   else is a ticker resolved through `/search`.
2. **Snapshot.** Price, 24h/7d change, market cap, FDV, 24h volume and
   supply from the coin record.
3. **Price history.** `/coins/{id}/market_chart` over the requested
   window (default 7 days): start/end/change, high/low, max drawdown.
4. **Peers.** The token's own category (preferring a Solana one) is
   mapped through `/coins/categories/list`, then `/coins/markets`
   returns the top 5 by market cap for comparison.
5. **Onchain (needs a key).** Token info, top pools and top holders
   from the `/onchain/*` endpoints. Without a key these sections say
   so explicitly instead of guessing.

## How CoinGecko API is used

| Memo section | Endpoints |
|---|---|
| Snapshot | `/coins/solana/contract/{address}` or `/coins/{id}` |
| Ticker lookup | `/search` |
| Price history | `/coins/{id}/market_chart` |
| Peers | `/coins/categories/list`, `/coins/markets` |
| Liquidity (key) | `/onchain/networks/solana/tokens/{address}/pools` |
| Holders (key) | `/onchain/networks/solana/tokens/{address}/info`, `.../top_holders` |
| Onchain price history (key) | `/onchain/networks/solana/tokens/{address}/ohlcv/{timeframe}` |

The public API (`api.coingecko.com/api/v3`) works without a key for the
classic endpoints. **Every `/onchain/*` endpoint returns 401 without a
key** (verified 2026-12-08), so the agent runs in a reduced mode until
a key is provided and never fabricates the missing numbers. With
`COINGECKO_API_KEY` set it switches to the Pro API
(`pro-api.coingecko.com/api/v3`) and unlocks the onchain sections.
Keyless mode is rate limited (~5–10 calls/min); the client sleeps
between calls and retries once on HTTP 429.

Data by CoinGecko API. Figures in the memo carry source links to the
CoinGecko coin page, the API endpoint, and the GeckoTerminal pool page.

## How Solana is used

- The token is identified by its **Solana contract address**; the
  network id used throughout is `solana` (per the CoinGecko docs).
- Liquidity and holder data come from Solana DEX pools and onchain
  token data via the CoinGecko onchain endpoints (key required).
- Every memo links the token on
  [Solscan](https://solscan.io) and the
  [Solana Explorer](https://explorer.solana.com), and every pool on
  [GeckoTerminal](https://www.geckoterminal.com/solana).

## Configuration

```bash
cp .env.example .env   # then put your key in .env
export COINGECKO_API_KEY=your_key_here   # or: python main.py BONK --api-key ...
```

Without a key the memo still runs; the onchain sections are marked
unavailable. Never commit `.env` (see `.gitignore`).

## Tests

```bash
python3 test_smoke.py
```

Runs `main.py` against three real Solana tokens (wrapped SOL, BONK,
USDC) and checks the memo renders with all sections and a source link
after every figure. It makes ~12 API calls with pauses, so it takes
about a minute.

## Screenshots

From a live keyed run on 2026-12-09 (`python3 main.py BONK`, 8 API calls):

![Terminal: one command in, memo out](screenshots/terminal-bonk.png)

![The BONK memo: snapshot, price history, liquidity, holders, security, peers](screenshots/memo-bonk.png)

## Verified examples

Real memos generated with the Analyst key on 2026-12-09 (all 8 sections
populated, every figure sourced). Full files in [`examples/`](examples/):

| Token | Price (2026-12-09) | Market cap | Holders | Top-10 share |
|---|---|---|---|---|
| Jupiter (JUP) | $0.196751 | $653.09M | 824,825 | 64.70% |
| Raydium (RAY) | $1.18 | $319.15M | 214,299 | 82.94% |
| BONK | $0.00000189 | $166.48M | 1,015,310 | 40.74% |
| Santa Hat (unlisted) | $0.0001021847 | n/a (FDV $101.02K) | 2,857 | 30.08% |

Verified tokens so far: wSOL, BONK, USDC, Santa Hat (unlisted fallback),
JUP, RAY — each memo renders all 8 sections with source links.

## What was built from 1 Dec onwards

Everything in this repo: it is a new project started 8 Dec 2026 for
this hackathon. Nothing is reused from an earlier project.

## License

MIT. Data by CoinGecko API.
