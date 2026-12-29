#!/usr/bin/env python3
"""Fit the linear time model for MoE/offload decode and speculative rounds. Standard library only.

Adapted from alesha-pro/inference-optimization-playbook (MIT License, Copyright (c) 2026 alesha-pro).

  time per token  = a + b * misses
  time per round  = a + b * rows + c * rows * miss_rate      (speculative decoding)

Usage:
  python fit_cost.py runs.csv --y ms --x misses
  python fit_cost.py rounds.csv --y ms --x rows,rows_x_miss --json
  python fit_cost.py --demo
"""
import argparse
import csv
import io
import json
import math
import sys

DEMO = """misses,ms
60,40.2
45,32.4
30,25.1
15,17.4
"""  # synthetic: ~10 ms constant + 0.5 ms per miss


def solve(a, b):
    """Gaussian elimination with partial pivoting for a small dense system."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            raise ValueError("Regressors are collinear or constant: vary x between runs")
        m[col], m[piv] = m[piv], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= f * m[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (m[i][n] - sum(m[i][c] * x[c] for c in range(i + 1, n))) / m[i][i]
    return x


def fit_rows(rows, y_col="ms", x_cols=("misses",)):
    xs = [c.strip() for c in x_cols if c.strip()]
    if not xs:
        raise ValueError("At least one regressor column is required")
    try:
        y = [float(r[y_col]) for r in rows]
        feats = [[1.0] + [float(r[c]) for c in xs] for r in rows]
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError(f"Bad column or numeric value: {exc}") from exc
    if any(not math.isfinite(v) for v in y) or any(not math.isfinite(v) for f in feats for v in f):
        raise ValueError("Non-finite value in CSV")
    k = len(xs) + 1
    if len(rows) < k + 1:
        raise ValueError(f"Need at least {k + 1} rows for {k} coefficients, got {len(rows)}")

    xtx = [[sum(f[i] * f[j] for f in feats) for j in range(k)] for i in range(k)]
    xty = [sum(f[i] * yi for f, yi in zip(feats, y)) for i in range(k)]
    coef = solve(xtx, xty)
    pred = [sum(c * v for c, v in zip(coef, f)) for f in feats]
    mean = sum(y) / len(y)
    ss_tot = sum((v - mean) ** 2 for v in y)
    ss_res = sum((v - p) ** 2 for v, p in zip(y, pred))
    r2 = 1.0 - ss_res / ss_tot if ss_tot else float("nan")

    report = {
        "y": y_col,
        "x": xs,
        "n": len(rows),
        "constant": coef[0],
        "coefficients": dict(zip(xs, coef[1:])),
        "r2": r2,
        "ceiling_per_sec": (1000.0 / coef[0]) if (len(xs) == 1 and coef[0] > 0) else None,
        "runs": [],
        "cuts": {},
    }
    if len(xs) == 1 and coef[0] > 0:
        a, b = coef
        for i, (f, yi, p) in enumerate(zip(feats, y, pred), 1):
            report["runs"].append({
                "run": i,
                xs[0]: f[1],
                y_col: yi,
                "fit": p,
                "x_term_share": (b * f[1] / p) if p else None,
            })
        cur = max(feats, key=lambda f: f[1])[1]
        for cut in (0.25, 0.5, 0.75):
            t = a + b * cur * (1.0 - cut)
            report["cuts"][f"-{int(cut * 100)}%"] = {
                y_col: t,
                "per_sec": (1000.0 / t) if t > 0 else None,
            }
    return report


def format_report(report):
    lines = []
    xs = report["x"]
    y_col = report["y"]
    terms = " + ".join(f"{report['coefficients'][name]:.4g} * {name}" for name in xs)
    lines.append(f"{y_col} = {report['constant']:.4g} + {terms}      R^2 = {report['r2']:.4f}   (n = {report['n']})")
    if report["constant"] <= 0:
        lines.append("Constant term <= 0: the linear model does not fit, or x does not vary enough.")
        return "\n".join(lines)
    if len(xs) == 1:
        x0 = xs[0]
        lines.append(
            f"constant part: {report['constant']:.2f} {y_col}  ->  ceiling with {x0} = 0: "
            f"{report['ceiling_per_sec']:.1f} per second"
        )
        lines.append(f"{'run':>4} {x0:>10} {y_col:>9} {'fit':>9} {'x term share':>13}")
        for r in report["runs"]:
            share = f"{r['x_term_share'] * 100:>12.0f}%" if r["x_term_share"] is not None else f"{'n/a':>13}"
            lines.append(f"{r['run']:>4} {r[x0]:>10.2f} {r[y_col]:>9.2f} {r['fit']:>9.2f} {share}")
        max_x = max(r[x0] for r in report["runs"])
        lines.append(f"what a cut in {x0} gives, from {max_x:.1f}:")
        for label, vals in report["cuts"].items():
            tps = f"{vals['per_sec']:.1f}" if vals["per_sec"] is not None else "n/a"
            lines.append(f"  {label}: {vals[y_col]:.1f} {y_col}  ({tps} per second)")
        lines.append("If the x term share is small, work on the constant part instead.")
    else:
        lines.append(f"constant part: {report['constant']:.2f} {y_col}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="?")
    ap.add_argument("--y", default="ms", help="time column (default ms)")
    ap.add_argument("--x", default="misses", help="regressor columns, comma separated (default misses)")
    ap.add_argument("--demo", action="store_true", help="run on a built-in example")
    ap.add_argument("--json", action="store_true", help="print JSON output")
    args = ap.parse_args(argv)

    if args.demo:
        rows = list(csv.DictReader(io.StringIO(DEMO)))
    elif args.csv:
        with open(args.csv, encoding="utf-8-sig", newline="") as src:
            rows = list(csv.DictReader(src))
    else:
        ap.error("give a CSV file or --demo")

    try:
        report = fit_rows(rows, args.y, args.x.split(","))
    except ValueError as exc:
        sys.exit(str(exc))

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
