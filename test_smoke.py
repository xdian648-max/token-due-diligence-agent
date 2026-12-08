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
"""

import re
import subprocess
import sys

TOKENS = [
    # (input, expected name fragment)
    ("So11111111111111111111111111111111111111112", "Wrapped SOL"),
    ("BONK", "Bonk"),
    ("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC"),
]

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


def run_token(token):
    proc = subprocess.run(
        [sys.executable, "main.py", token, "--days", "7"],
        capture_output=True, text=True, timeout=300,
    )
    return proc


def main():
    failures = []
    for token, expected_name in TOKENS:
        print("== %s ==" % token)
        proc = run_token(token)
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
    if failures:
        print("\n%d FAILURES:" % len(failures))
        for f in failures:
            print(" -", f)
        return 1
    print("\nAll smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
