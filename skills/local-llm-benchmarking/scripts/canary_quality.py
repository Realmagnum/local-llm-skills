#!/usr/bin/env python3
"""Lightweight Tier-3 quality canary for local LLM engines (stdlib only).

Two checks against a running OpenAI-compatible server:
1. Deterministic smoke parity (temp=0): verifies finish_reason=="stop", output SHA-256,
   and catches tail repetition loops (e.g. finish_reason=="length" runaway loops).
2. Multi-needle long-context recall: embeds 5 seeded factual needles at 10/30/50/70/90%
   depth inside a filler haystack up to --context-tokens and scores exact recall N/5.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

SMOKE_PROMPTS = [
    {
        "id": "json-strict",
        "prompt": (
            'Return ONLY valid JSON with keys "engine", "arch", "ports" (array of 3 ints 8080, 8081, 8082) '
            'and "ampere_first" (true). No markdown fences, no commentary.'
        ),
        "max_tokens": 128,
        "expect_json": True,
    },
    {
        "id": "code-bugfix",
        "prompt": (
            "Fix the off-by-one bug in this Python binary search and reply with ONLY the fixed function:\n"
            "def bsearch(arr, x):\n"
            "    lo, hi = 0, len(arr)\n"
            "    while lo < hi:\n"
            "        mid = (lo + hi) // 2\n"
            "        if arr[mid] == x: return mid\n"
            "        elif arr[mid] < x: lo = mid\n"
            "        else: hi = mid\n"
            "    return -1"
        ),
        "max_tokens": 256,
        "expect_json": False,
    },
    {
        "id": "math-exact",
        "prompt": "Compute (17 * 23) + (41 * 19) - 85 step by step and end with 'FINAL: <integer>'.",
        "max_tokens": 256,
        "expect_substr": "1085",
    },
]

NEEDLES = [
    ("alpha_code", "KESTREL-4821", "The calibration token for sector Alpha is KESTREL-4821."),
    ("beta_port", "19437", "The telemetry relay for sector Beta listens on port 19437."),
    ("gamma_date", "2029-11-04", "The scheduled maintenance window for sector Gamma is 2029-11-04."),
    ("delta_mass", "734.6 kg", "The payload mass limit for sector Delta is 734.6 kg."),
    ("epsilon_city", "Novosibirsk", "The backup archive mirror for sector Epsilon is located in Novosibirsk."),
]

FILLER_PARAGRAPH = (
    "System operations log entry: routine thermal inspection completed across rack clusters without anomalies. "
    "Memory bandwidth counters remained nominal during periodic scrubbing cycles and scheduled checkpoint syncs. "
    "Network telemetry showed stable packet latency across redundant fiber trunks with zero retransmissions. "
    "Storage controllers verified checksum integrity for cold archive partitions and rotated diagnostic journals.\n"
)


def detect_repetition_loop(text: str, min_block: int = 32, repeats: int = 4) -> bool:
    """Detect degenerate tail repetition loops."""
    s = (text or "").strip()
    if len(s) < min_block * repeats:
        return False
    tail = s[-(min_block * repeats * 2):]
    for block_len in range(min_block, min(256, len(tail) // repeats) + 1, 8):
        chunk = tail[-block_len:]
        if tail.count(chunk) >= repeats:
            return True
    return False


def chat_complete(base_url: str, model: str, prompt: str, max_tokens: int, timeout_s: int, token: str = "") -> dict:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "top_p": 1.0,
        "seed": 42,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    wall_s = round(time.time() - t0, 2)
    choice = (body.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    usage = body.get("usage") or {}
    timings = body.get("timings") or {}
    return {
        "content": content,
        "finish_reason": choice.get("finish_reason"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "prompt_per_s": timings.get("prompt_per_second"),
        "decode_per_s": timings.get("predicted_per_second"),
        "wall_s": wall_s,
    }


def build_haystack(target_tokens: int) -> str:
    target_chars = max(4000, int(target_tokens * 3.8))
    n_paras = max(20, target_chars // len(FILLER_PARAGRAPH))
    depths = [0.10, 0.30, 0.50, 0.70, 0.90]
    insert_at = {int(n_paras * d): NEEDLES[i][2] for i, d in enumerate(depths)}

    parts = [f"LOG ARCHIVE (sections={n_paras})\n"]
    for idx in range(n_paras):
        if idx in insert_at:
            parts.append(f"[RECORD-{idx:05d}] {insert_at[idx]}\n")
        parts.append(f"[{idx:05d}] {FILLER_PARAGRAPH}")
    parts.append(
        "\nQUESTION: Extract all 5 sector facts from the archive above and return ONLY a JSON object with keys "
        '"alpha_code", "beta_port", "gamma_date", "delta_mass", "epsilon_city".\n'
    )
    return "".join(parts)


def run_smoke(base_url: str, model: str, timeout_s: int, token: str = "") -> list:
    rows = []
    for item in SMOKE_PROMPTS:
        res = chat_complete(base_url, model, item["prompt"], item["max_tokens"], timeout_s, token)
        ans = res["content"]
        loop = detect_repetition_loop(ans)
        ok = res["finish_reason"] == "stop" and bool(ans.strip()) and not loop
        if item.get("expect_json"):
            try:
                clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", ans.strip())
                parsed = json.loads(clean)
                ok = ok and isinstance(parsed, dict) and parsed.get("ampere_first") is True
            except Exception:
                ok = False
        if item.get("expect_substr"):
            ok = ok and (item["expect_substr"] in ans)
        rows.append({
            "id": item["id"],
            "ok": ok,
            "finish_reason": res["finish_reason"],
            "loop_detected": loop,
            "prompt_tokens": res["prompt_tokens"],
            "completion_tokens": res["completion_tokens"],
            "wall_s": res["wall_s"],
            "answer_sha16": hashlib.sha256(ans.encode("utf-8")).hexdigest()[:16],
        })
    return rows


def run_needles(base_url: str, model: str, target_tokens: int, timeout_s: int, token: str = "") -> dict:
    prompt = build_haystack(target_tokens)
    res = chat_complete(base_url, model, prompt, max_tokens=256, timeout_s=timeout_s, token=token)
    ans = res["content"]
    hits = {key: (expected.lower() in ans.lower()) for key, expected, _ in NEEDLES}
    score = sum(1 for v in hits.values() if v)
    return {
        "target_context_tokens": target_tokens,
        "actual_prompt_tokens": res["prompt_tokens"],
        "completion_tokens": res["completion_tokens"],
        "finish_reason": res["finish_reason"],
        "loop_detected": detect_repetition_loop(ans),
        "prompt_per_s": res["prompt_per_s"],
        "decode_per_s": res["decode_per_s"],
        "wall_s": res["wall_s"],
        "recall_score": f"{score}/{len(NEEDLES)}",
        "recall_passed": score == len(NEEDLES) and res["finish_reason"] == "stop",
        "hits": hits,
        "answer_sha16": hashlib.sha256(ans.encode("utf-8")).hexdigest()[:16],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", default="http://127.0.0.1:9292", help="OpenAI-compatible server base URL")
    ap.add_argument("--model", required=True, help="Concrete model ID exposed by the server")
    ap.add_argument("--token-env", default="LLAMA_SWAP_API_KEY", help="Env var holding optional Bearer token")
    ap.add_argument("--mode", choices=["smoke", "needles", "all"], default="all")
    ap.add_argument("--context-tokens", type=int, default=128000, help="Target context size for 5-needle recall")
    ap.add_argument("--timeout", type=int, default=900, help="Per-request timeout in seconds")
    ap.add_argument("--out", required=True, help="Path to write compact JSON report")
    args = ap.parse_args()

    token = os.environ.get(args.token_env, "") if args.token_env else ""
    report = {
        "protocol_id": "canary-quality-v1",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "base_url": args.base_url,
        "model": args.model,
        "mode": args.mode,
    }
    if args.mode in ("smoke", "all"):
        report["smoke"] = run_smoke(args.base_url, args.model, args.timeout, token)
        report["smoke_passed"] = all(r["ok"] for r in report["smoke"])
    if args.mode in ("needles", "all"):
        report["needles"] = run_needles(args.base_url, args.model, args.context_tokens, args.timeout, token)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    ok = True
    if "smoke_passed" in report:
        ok = ok and report["smoke_passed"]
    if "needles" in report:
        ok = ok and report["needles"]["recall_passed"]
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
