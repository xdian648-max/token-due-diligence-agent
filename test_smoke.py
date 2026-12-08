#!/usr/bin/env python3
"""Smoke test: run main.py against real Solana tokens and verify the memo.

Checks, for each token:
- exit code 0
- all memo sections present (Snapshot, Price history, Liquidity,
  Holder concentration, Security flags, Peer comparison, Bottom line,
  Sources)
- every figure line carries a source link (http link or "source" marker)
- no section claims a number it does not have (onchain sections must
  say "Not available" in keyless mode, never a fabricated value)

Uses the keyless public API, so it makes ~4 calls per token with the
client's built-in pacing (~2s between calls). Total runtime ~1 minute.

Runs main.py with --no-key so the presence of a configured .env key
cannot mask the keyless checks. When a key is configured, one extra
run verifies the keyed path populates the onchain sections instead
of the "Not available" notice.
"""

import os
import re
import subprocess
import sys

TOKENS = [
    # (input, expected name fragment)
    ("So11111111111111111111111111111111111111112", "Wrapped SOL"),
    ("BONK", "Bonk"),
    ("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC"),
]

# Unlisted on CoinGecko (verified 2026-12-08 via coin_by_contract 404)
# but covered by the onchain endpoints: a real long-tail token found in
# the trending pools. If it gets listed later, the keyless check below
# accepts exit 0 as well.
UNLISTED_TOKEN = (
    "4it4auVMDWy5Bf4VhvYPhfV4LERvei5sTmyeKm5fj1Ru", "Santa Hat",
)

SECTIONS = [
    "## 1. Snapshot",
    "## 2. Price history",
    "## 3. Liquidity",
    "## 4. Holder concentration",
    "## 5. Security flags",
    "## 6. Peer comparison",
    "## 7. Bottom line",
    "## Sources",
]


def run_token(token, extra_args=None):
    proc = subprocess.run(
        [sys.executable, "main.py", token, "--days", "7"]
        + (extra_args or []),
        capture_output=True, text=True, timeout=300,
    )
    return proc


def key_available():
    if os.environ.get("COINGECKO_API_KEY"):
        return True
    try:
        with open(".env", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("COINGECKO_API_KEY="):
                    value = line.split("=", 1)[1].strip().strip("\"").strip("'")
                    if value and value != "YOUR_API_KEY_HERE":
                        return True
    except FileNotFoundError:
        pass
    return False


def main():
    failures = []
    for token, expected_name in TOKENS:
        print("== %s ==" % token)
        proc = run_token(token, ["--no-key"])
        out = proc.stdout
        if proc.returncode != 0:
            failures.append("%s: exit %d, stderr: %s"
                            % (token, proc.returncode, proc.stderr.strip()[:200]))
            print("  FAIL: exit", proc.returncode, proc.stderr.strip()[:200])
            continue
        if expected_name.lower() not in out.lower():
            failures.append("%s: expected name %r not in memo" % (token, expected_name))
            print("  FAIL: name missing")
            continue
        missing = [s for s in SECTIONS if s not in out]
        if missing:
            failures.append("%s: missing sections %s" % (token, missing))
            print("  FAIL: missing", missing)
            continue
        # every "- ..." figure line in sections 1-2 must carry a source
        figure_lines = [ln for ln in out.splitlines()
                        if ln.startswith("- ") and ("$" in ln or "%" in ln)]
        unsourced = [ln for ln in figure_lines
                     if "source" not in ln.lower() and "http" not in ln]
        if unsourced:
            failures.append("%s: figure lines without a source: %s"
                            % (token, unsourced[:2]))
            print("  FAIL: unsourced figures", unsourced[:2])
            continue
        # keyless mode must not fabricate onchain data
        if "Not available without COINGECKO_API_KEY" not in out:
            failures.append("%s: onchain sections do not flag missing key"
                            % token)
            print("  FAIL: onchain gating missing")
            continue
        print("  OK (%d chars)" % len(out))
    # Keyed path: with a configured key the onchain sections must show
    # real data instead of the "Not available" notice.
    if key_available():
        print("== keyed run (wSOL) ==")
        proc = run_token(TOKENS[0][0])
        out = proc.stdout
        if proc.returncode != 0:
            failures.append("keyed run: exit %d" % proc.returncode)
            print("  FAIL: exit", proc.returncode)
        elif "Not available without COINGECKO_API_KEY" in out:
            failures.append("keyed run: onchain sections still gated")
            print("  FAIL: onchain still gated")
        elif "reserve" not in out or "Holders:" not in out:
            failures.append("keyed run: onchain data missing")
            print("  FAIL: onchain data missing")
        else:
            print("  OK (%d chars)" % len(out))
        # Keyed unlisted-token fallback: a token with no CoinGecko
        # listing must still produce a full sourced memo from the
        # onchain endpoints.
        print("== keyed run (unlisted %s) ==" % UNLISTED_TOKEN[1])
        proc = run_token(UNLISTED_TOKEN[0])
        out = proc.stdout
        if proc.returncode != 0:
            failures.append("keyed unlisted run: exit %d, stderr: %s"
                            % (proc.returncode, proc.stderr.strip()[:200]))
            print("  FAIL: exit", proc.returncode, proc.stderr.strip()[:200])
        elif UNLISTED_TOKEN[1].lower() not in out.lower():
            failures.append("keyed unlisted run: name missing")
            print("  FAIL: name missing")
        elif "Not listed on CoinGecko" not in out:
            failures.append("keyed unlisted run: unlisted note missing")
            print("  FAIL: unlisted note missing")
        elif "reserve" not in out or "Holders:" not in out:
            failures.append("keyed unlisted run: onchain data missing")
            print("  FAIL: onchain data missing")
        elif "Not available without COINGECKO_API_KEY" in out:
            failures.append("keyed unlisted run: onchain sections gated")
            print("  FAIL: onchain gated")
        else:
            print("  OK (%d chars)" % len(out))
    else:
        print("keyed check skipped (no key configured)")
    # Keyless unlisted token: must fail cleanly saying the token is not
    # listed (unless it has been listed since, in which case exit 0 is
    # also fine — the token is no longer a good unlisted fixture).
    print("== keyless run (unlisted %s) ==" % UNLISTED_TOKEN[1])
    proc = run_token(UNLISTED_TOKEN[0], ["--no-key"])
    if proc.returncode == 2 and "not listed" in proc.stderr.lower():
        print("  OK (clean exit 2: not listed)")
    elif proc.returncode == 0:
        print("  OK (token has since been listed; fixture retired)")
    else:
        failures.append("keyless unlisted run: exit %d, stderr: %s"
                        % (proc.returncode, proc.stderr.strip()[:200]))
        print("  FAIL: exit", proc.returncode, proc.stderr.strip()[:200])
    if failures:
        print("\n%d FAILURES:" % len(failures))
        for f in failures:
            print(" -", f)
        return 1
    print("\nAll smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
