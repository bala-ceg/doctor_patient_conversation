"""
Monthly Soniox (VOICE_TO_TEXT) usage reconciliation.

Totals our recorded audio for a month and, if given, compares it with the
audio hours shown in the Soniox console.

Usage:
  python reconcile_soniox_usage.py --month 2026-12
  python reconcile_soniox_usage.py --month 2026-12 --console-hours 41.5 --tolerance 5
"""

import argparse
import json
import os
from collections import defaultdict

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))
import usage  # noqa: E402  (reads rates from .env)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", required=True, help="YYYY-MM (UTC, by session start)")
    ap.add_argument("--console-hours", type=float, help="Audio hours shown in the Soniox console for the month")
    ap.add_argument("--tolerance", type=float, default=5.0, help="Allowed difference in percent (default 5)")
    ap.add_argument("--log", default=os.getenv("USAGE_LOG_PATH") or usage._DEFAULT_LOG)
    args = ap.parse_args()

    if not os.path.exists(args.log):
        print(f"No usage log at {args.log}")
        return 1

    sessions, seconds, bad = 0, 0.0, 0
    by_role = defaultdict(float)
    by_mode = defaultdict(float)
    with open(args.log, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if not str(r.get("started_at", "")).startswith(args.month):
                continue
            s = float(r.get("audio_seconds") or 0)
            sessions += 1
            seconds += s
            by_role[r.get("role") or "unknown"] += s
            by_mode["translation" if r.get("translation") else "transcription only"] += s

    hours = seconds / 3600
    trans_hours = by_mode.get("translation", 0) / 3600
    cost = usage.estimate_cost(seconds - by_mode.get("translation", 0), False)
    cost_tr = usage.estimate_cost(by_mode.get("translation", 0), True)

    print(f"VOICE_TO_TEXT usage for {args.month}")
    print(f"  sessions:        {sessions}")
    print(f"  audio hours:     {hours:.3f}  (translation: {trans_hours:.3f})")
    for role, s in sorted(by_role.items()):
        print(f"    {role:<14} {s / 3600:.3f} h")
    if cost is None and cost_tr is None:
        print("  estimated cost:  n/a (set SONIOX_RATE_PER_HOUR in .env)")
    else:
        print(f"  estimated cost:  ${(cost or 0) + (cost_tr or 0):.2f}")
    if bad:
        print(f"  skipped {bad} unreadable line(s)")

    if args.console_hours is None:
        return 0
    diff = hours - args.console_hours
    pct = (diff / args.console_hours * 100) if args.console_hours else float("inf")
    status = "OK" if abs(pct) <= args.tolerance else "MISMATCH"
    print(f"  console hours:   {args.console_hours:.3f}")
    print(f"  difference:      {diff:+.3f} h ({pct:+.1f}%)  -> {status} (tolerance {args.tolerance}%)")
    return 0 if status == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
