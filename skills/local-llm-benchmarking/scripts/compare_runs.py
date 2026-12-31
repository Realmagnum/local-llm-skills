#!/usr/bin/env python3
"""Compare baseline (A) vs candidate (B) benchmark series using median +/- MAD and noise-floor gating.

Standard library only. Prevents declaring thermal/boost jitter as a speedup:
requires |delta_pct| >= min_effect_pct (default 2.0%) AND |delta_pct| >= mad_multiplier * max(MAD_A%, MAD_B%).

Usage:
  python scripts/compare_runs.py --demo --json
  python scripts/compare_runs.py --baseline a.json --candidate b.json --metric decode_per_s
"""
import argparse
import json
import statistics
import sys
from pathlib import Path


def robust_stats(vals):
    """Return median, MAD, MAD%, and robust CV% (1.4826 * MAD / median * 100)."""
    nums = [float(x) for x in vals if x is not None]
    if not nums:
        return {"n": 0, "med": None, "mad": None, "mad_pct": None, "cv_pct": None}
    med = statistics.median(nums)
    mad = statistics.median([abs(x - med) for x in nums])
    mad_pct = (mad / abs(med) * 100.0) if med else None
    cv_pct = (1.4826 * mad / abs(med) * 100.0) if med else None
    return {
        "n": len(nums),
        "med": round(med, 4),
        "mad": round(mad, 4),
        "mad_pct": round(mad_pct, 2) if mad_pct is not None else None,
        "cv_pct": round(cv_pct, 2) if cv_pct is not None else None,
    }


def compare_series(baseline_vals, candidate_vals, min_effect_pct=2.0, mad_multiplier=2.0, higher_is_better=True):
    """Compare candidate B against baseline A with median +/- MAD significance gating."""
    a = robust_stats(baseline_vals)
    b = robust_stats(candidate_vals)
    if a["med"] is None or b["med"] is None or a["med"] == 0:
        return {
            "baseline": a,
            "candidate": b,
            "delta_pct": None,
            "noise_floor_pct": None,
            "threshold_pct": min_effect_pct,
            "verdict": "missing",
        }
    raw_delta = (b["med"] - a["med"]) / abs(a["med"]) * 100.0
    signed_gain = raw_delta if higher_is_better else -raw_delta
    noise_floor = max(a["mad_pct"] or 0.0, b["mad_pct"] or 0.0) * mad_multiplier
    threshold = max(min_effect_pct, noise_floor)
    if signed_gain >= threshold:
        verdict = "pass_gain"
    elif signed_gain <= -threshold:
        verdict = "regression"
    else:
        verdict = "neutral_or_noise"
    return {
        "baseline": a,
        "candidate": b,
        "delta_pct": round(raw_delta, 2),
        "gain_pct": round(signed_gain, 2),
        "noise_floor_pct": round(noise_floor, 2),
        "threshold_pct": round(threshold, 2),
        "verdict": verdict,
    }


def extract_metric(path: Path, metric: str):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = data if isinstance(data, list) else data.get("rows") or data.get("steps") or []
    vals = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cur = row
        for part in metric.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            vals.append(float(cur))
    return vals


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline", type=Path, help="Baseline JSON summary (list of dicts or {rows/steps: [...]})")
    ap.add_argument("--candidate", type=Path, help="Candidate JSON summary")
    ap.add_argument("--metric", default="total_seconds", help="Dot-path numeric field (e.g. timings.predicted_per_second)")
    ap.add_argument("--lower-is-better", action="store_true", help="Treat lower values as gains (e.g. latency/TTFT)")
    ap.add_argument("--min-effect-pct", type=float, default=2.0)
    ap.add_argument("--mad-multiplier", type=float, default=2.0)
    ap.add_argument("--demo", action="store_true", help="Run built-in demo comparing noisy vs clear gain")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable JSON")
    args = ap.parse_args()

    if args.demo:
        out = {
            "clear_gain": compare_series([50.0, 50.2, 49.8, 50.1], [52.4, 52.6, 52.2, 52.5],
                                         args.min_effect_pct, args.mad_multiplier, higher_is_better=True),
            "noisy_neutral": compare_series([50.0, 51.5, 48.5, 50.2], [50.8, 52.1, 49.2, 50.9],
                                            args.min_effect_pct, args.mad_multiplier, higher_is_better=True),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if not args.baseline or not args.candidate:
        ap.error("--baseline and --candidate are required unless --demo is set")

    a_vals = extract_metric(args.baseline, args.metric)
    b_vals = extract_metric(args.candidate, args.metric)
    res = compare_series(
        a_vals, b_vals,
        min_effect_pct=args.min_effect_pct,
        mad_multiplier=args.mad_multiplier,
        higher_is_better=not args.lower_is_better,
    )
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"metric={args.metric} A={res['baseline']['med']} +/- {res['baseline']['mad']} "
            f"B={res['candidate']['med']} +/- {res['candidate']['mad']} "
            f"delta={res['delta_pct']}% threshold={res['threshold_pct']}% verdict={res['verdict']}"
        )
    return 0 if res["verdict"] != "regression" else 1


if __name__ == "__main__":
    sys.exit(main())
