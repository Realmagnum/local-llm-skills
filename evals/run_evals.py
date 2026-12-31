#!/usr/bin/env python3
"""Validation & evaluation runner for local-llm-skills (L1 package/trigger, L2 smoke/unit, L3 A/B grading).

Standard library only.

Usage:
  python evals/run_evals.py --all
  python evals/run_evals.py --check-package --check-datasets
  python evals/run_evals.py --grade-responses cand.jsonl --compare-baseline base.jsonl
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
EVALS_DIR = ROOT / "evals"
EXPECTED_SKILLS = ("local-llm-ops", "local-llm-benchmarking", "cuda-inference-engineering")

SECRET_PATTERNS = [
    re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"),
    re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b"),
    re.compile(r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b"),  # Tailscale CGNAT
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
]
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def check_package():
    errors = []
    for name in EXPECTED_SKILLS:
        sdir = SKILLS_DIR / name
        skill_md = sdir / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"Missing {skill_md}")
            continue
        text = skill_md.read_text(encoding="utf-8")
        if not text.startswith("---"):
            errors.append(f"{skill_md}: missing YAML frontmatter")
        else:
            parts = text.split("---", 2)
            if len(parts) < 3 or f"name: {name}" not in parts[1] or "description:" not in parts[1]:
                errors.append(f"{skill_md}: invalid frontmatter name/description")

        for md in sdir.rglob("*.md"):
            content = md.read_text(encoding="utf-8")
            for link in LINK_RE.findall(content):
                if link.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                target_path = link.split("#", 1)[0]
                if not target_path:
                    continue
                resolved = (md.parent / target_path).resolve()
                if not resolved.exists():
                    errors.append(f"{md.relative_to(ROOT)}: broken link '{link}'")
            for pat in SECRET_PATTERNS:
                if pat.search(content):
                    errors.append(f"{md.relative_to(ROOT)}: potential private IP or secret matched {pat.pattern}")
    return errors


def check_datasets():
    errors = []
    trig_path = EVALS_DIR / "trigger_eval.json"
    task_path = EVALS_DIR / "task_evals.json"
    triggers = json.loads(trig_path.read_text(encoding="utf-8"))
    tasks = json.loads(task_path.read_text(encoding="utf-8"))

    if len(triggers) < 12:
        errors.append("trigger_eval.json should have at least 12 entries")
    seen_t = set()
    pos_by_skill = {s: 0 for s in EXPECTED_SKILLS}
    neg_count = 0
    for item in triggers:
        tid = item.get("id")
        if not tid or tid in seen_t:
            errors.append(f"Duplicate or missing trigger id: {tid}")
        seen_t.add(tid)
        if item.get("should_trigger"):
            sk = item.get("expected_skill")
            if sk not in pos_by_skill:
                errors.append(f"{tid}: invalid expected_skill '{sk}'")
            else:
                pos_by_skill[sk] += 1
        else:
            neg_count += 1
    for sk, cnt in pos_by_skill.items():
        if cnt < 3:
            errors.append(f"trigger_eval.json: skill '{sk}' has fewer than 3 positive cases ({cnt})")
    if neg_count < 3:
        errors.append(f"trigger_eval.json: fewer than 3 negative cases ({neg_count})")

    seen_k = set()
    tasks_by_skill = {s: 0 for s in EXPECTED_SKILLS}
    for item in tasks:
        kid = item.get("id")
        if not kid or kid in seen_k:
            errors.append(f"Duplicate or missing task id: {kid}")
        seen_k.add(kid)
        sk = item.get("skill")
        if sk not in tasks_by_skill:
            errors.append(f"{kid}: invalid skill '{sk}'")
        else:
            tasks_by_skill[sk] += 1
        if not item.get("must_hit_any") or not item.get("must_avoid_any"):
            errors.append(f"{kid}: must_hit_any and must_avoid_any must be non-empty")
    for sk, cnt in tasks_by_skill.items():
        if cnt < 2:
            errors.append(f"task_evals.json: skill '{sk}' has fewer than 2 tasks ({cnt})")
    return errors


def run_smoke():
    errors = []
    scripts = SKILLS_DIR / "local-llm-benchmarking" / "scripts"

    # 1. fit_cost.py --demo --json
    fc = subprocess.run(
        [sys.executable, str(scripts / "fit_cost.py"), "--demo", "--json"],
        capture_output=True, text=True, check=False,
    )
    if fc.returncode != 0:
        errors.append(f"fit_cost.py --demo failed: {fc.stderr}")
    else:
        data = json.loads(fc.stdout)
        if not (data["r2"] > 0.99 and 90.0 <= data["ceiling_per_sec"] <= 110.0):
            errors.append(f"fit_cost.py --demo unexpected values: r2={data['r2']}, ceiling={data['ceiling_per_sec']}")

    # 2. route_sim.py --demo skewed & uniform
    for kind, expect_skew in (("skewed", True), ("uniform", False)):
        rs = subprocess.run(
            [sys.executable, str(scripts / "route_sim.py"), "--demo", kind, "--fraction", "0.3", "--json"],
            capture_output=True, text=True, check=False,
        )
        if rs.returncode != 0:
            errors.append(f"route_sim.py --demo {kind} failed: {rs.stderr}")
        else:
            data = json.loads(rs.stdout)
            gap = data["static_minus_random_points"]
            if expect_skew and gap < 10.0:
                errors.append(f"route_sim.py skewed expected gap >= 10, got {gap}")
            if not expect_skew and gap >= 10.0:
                errors.append(f"route_sim.py uniform expected gap < 10, got {gap}")

    # 2b. compare_runs.py --demo --json
    cr = subprocess.run(
        [sys.executable, str(scripts / "compare_runs.py"), "--demo", "--json"],
        capture_output=True, text=True, check=False,
    )
    if cr.returncode != 0:
        errors.append(f"compare_runs.py --demo failed: {cr.stderr}")
    else:
        data = json.loads(cr.stdout)
        if data["clear_gain"]["verdict"] != "pass_gain" or data["noisy_neutral"]["verdict"] != "neutral_or_noise":
            errors.append(f"compare_runs.py --demo unexpected verdicts: {data}")

    # 3. Full unittest suite
    ut = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "tests"), "-v"],
        capture_output=True, text=True, check=False,
    )
    if ut.returncode != 0:
        errors.append(f"unittest failed:\n{ut.stdout}\n{ut.stderr}")
    return errors


def grade_responses(responses_path):
    tasks = {t["id"]: t for t in json.loads((EVALS_DIR / "task_evals.json").read_text(encoding="utf-8"))}
    rows = [json.loads(line) for line in Path(responses_path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    results = []
    for row in rows:
        tid = row.get("id")
        if tid not in tasks:
            continue
        task = tasks[tid]
        text = (row.get("response") or "").lower()
        hits = [kw for kw in task["must_hit_any"] if kw.lower() in text]
        traps = [kw for kw in task["must_avoid_any"] if kw.lower() in text]
        skill_ok = row.get("triggered_skill") == task["skill"]
        passed = bool(hits) and not traps
        results.append({
            "id": tid,
            "skill_ok": skill_ok,
            "passed": passed,
            "hits": hits,
            "traps": traps,
        })
    total = len(results)
    return {
        "evaluated": total,
        "pass_rate": (sum(r["passed"] for r in results) / total) if total else 0.0,
        "trap_free_rate": (sum(not r["traps"] for r in results) / total) if total else 0.0,
        "skill_match_rate": (sum(r["skill_ok"] for r in results) / total) if total else 0.0,
        "details": results,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="run package, dataset, and smoke/unit checks")
    ap.add_argument("--check-package", action="store_true")
    ap.add_argument("--check-datasets", action="store_true")
    ap.add_argument("--run-smoke", action="store_true")
    ap.add_argument("--grade-responses", type=Path, default=None, help="JSONL file with candidate agent responses")
    ap.add_argument("--compare-baseline", type=Path, default=None, help="optional baseline JSONL for A/B delta")
    args = ap.parse_args(argv)

    if not any((args.all, args.check_package, args.check_datasets, args.run_smoke, args.grade_responses)):
        args.all = True

    failures = []
    if args.all or args.check_package:
        errs = check_package()
        print(f"[L1 package] {'OK' if not errs else 'FAIL'}")
        failures.extend(errs)
    if args.all or args.check_datasets:
        errs = check_datasets()
        print(f"[L1 datasets] {'OK' if not errs else 'FAIL'}")
        failures.extend(errs)
    if args.all or args.run_smoke:
        errs = run_smoke()
        print(f"[L2 smoke+unit] {'OK' if not errs else 'FAIL'}")
        failures.extend(errs)
    if args.grade_responses:
        cand = grade_responses(args.grade_responses)
        out = {"candidate": cand}
        if args.compare_baseline:
            base = grade_responses(args.compare_baseline)
            out["baseline"] = base
            out["delta"] = {
                "pass_rate": round(cand["pass_rate"] - base["pass_rate"], 4),
                "trap_free_rate": round(cand["trap_free_rate"] - base["trap_free_rate"], 4),
                "skill_match_rate": round(cand["skill_match_rate"] - base["skill_match_rate"], 4),
            }
        print(json.dumps(out, ensure_ascii=False, indent=2))

    if failures:
        for e in failures:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
