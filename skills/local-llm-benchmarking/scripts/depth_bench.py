#!/usr/bin/env python3
"""Measure TTFT, ITL (p50/p95/p99), wall-time and KV reuse across context depths via SSE.

Clean-room implementation on top of gateway_http.py and bench_http.py (standard library only).
Supports:
  - cold mode: unique prefix salt per request to prevent unintended KV reuse
  - warm mode: 3-request probe (cold -> warm1 -> warm2) with shared prefix and distinct suffixes
               to verify real prefix/KV cache hits (including hybrid Mamba/GDN models)

Usage:
  python depth_bench.py --base-url http://127.0.0.1:9292 --model <concrete-id> \
      --depths 1024,8192,32768 --mode cold --out <evidence_dir>/depth-run-1
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from urllib.error import HTTPError

from bench_http import read_stream
from gateway_http import Client, running_ids


def _build_filler(target_tokens, corpus_text=None):
    """Build deterministic text approximately matching target_tokens (~4 chars/token heuristic
    when no external tokenizer is attached; exact prompt_tokens is always recorded from server)."""
    if target_tokens <= 0:
        return ""
    target_chars = target_tokens * 4
    if corpus_text:
        base = corpus_text.strip()
        if not base:
            raise ValueError("Corpus file is empty")
        reps = (target_chars // len(base)) + 2
        return ((base + "\n") * reps)[:target_chars]
    # Deterministic varied code/log lines to avoid trivial 100% n-gram repetition.
    chunks = []
    size = 0
    idx = 0
    while size < target_chars:
        h = hashlib.sha256(f"block-{idx}".encode("ascii")).hexdigest()[:12]
        line = f"record_{idx:06d}: module=worker_{idx % 17} status=ok digest={h} latency_ms={(idx * 37) % 997}\n"
        chunks.append(line)
        size += len(line)
        idx += 1
    return "".join(chunks)[:target_chars]


def _make_messages(prefix_text, salt, suffix_question):
    system = "You are a concise technical assistant. Follow the user instructions exactly."
    if salt:
        user = f"[run-salt:{salt}]\n{prefix_text}\n\n{suffix_question}"
    else:
        user = f"{prefix_text}\n\n{suffix_question}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def run_probe(client, model, messages, max_tokens, folder, allow_switch=False,
              reasoning_effort=None, extra_params=None):
    if not isinstance(model, str) or not model or model == "assistant":
        raise ValueError("Use an explicit concrete model ID, not assistant")
    running = client.get("/running")
    if model not in running_ids(running) and not allow_switch:
        raise ValueError("Model is not running; pass --allow-switch to permit loading/switching")

    request = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if reasoning_effort is not None:
        request["reasoning_effort"] = reasoning_effort
    if extra_params:
        request.update(extra_params)

    folder.mkdir(parents=True, exist_ok=False)
    client.write_json(folder / "request.json", request)
    started = time.monotonic()
    try:
        with client.open("/v1/chat/completions", request) as response, (
            folder / "response.sse"
        ).open("w", encoding="utf-8", newline="") as raw:
            res = read_stream(response, raw, client, started)
        usage = res.get("usage") or {}
        timings = res.get("timings") or {}
        itl = res.get("itl_seconds") or {}
        row = {
            "ok": bool(res["done"] and not res["truncated"] and res["finish_reason"] in ("stop", "length")),
            "finish_reason": res["finish_reason"],
            "truncated": res["truncated"],
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "cache_read_tokens": res["cache_read_tokens"],
            "cache_read_source": res["cache_read_source"],
            "cache_read_status": res["cache_read_status"],
            "ttft_seconds": res["first_output_seconds"],
            "first_reasoning_seconds": res["first_reasoning_seconds"],
            "wall_seconds": res["total_seconds"],
            "itl_p50_seconds": itl.get("p50"),
            "itl_p95_seconds": itl.get("p95"),
            "itl_p99_seconds": itl.get("p99"),
            "prompt_per_second": timings.get("prompt_per_second"),
            "predicted_per_second": timings.get("predicted_per_second"),
        }
    except Exception as error:
        row = {
            "ok": False,
            "error_type": type(error).__name__,
            "error": client.clean(str(error)),
            "wall_seconds": time.monotonic() - started,
        }
        if isinstance(error, HTTPError):
            row["http_status"] = error.code
    client.write_json(folder / "result.json", row)
    return row


def execute_depth_sweep(client, model, depths, out, *, mode="cold", max_tokens=128,
                        repeat=1, corpus_text=None, allow_switch=False,
                        reasoning_effort=None, min_warm_cached=None):
    if mode not in ("cold", "warm"):
        raise ValueError("mode must be 'cold' or 'warm'")
    if not depths or any(d < 0 for d in depths):
        raise ValueError("depths must be non-negative integers")
    if min_warm_cached is not None and (
        not isinstance(min_warm_cached, int) or isinstance(min_warm_cached, bool) or min_warm_cached < 0
    ):
        raise ValueError("min_warm_cached must be a non-negative integer")
    out.mkdir(parents=True, exist_ok=False)
    client.write_json(out / "manifest.json", {
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "base_url": client.base,
        "model": model,
        "depths": depths,
        "mode": mode,
        "max_tokens": max_tokens,
        "repeat": repeat,
        "allow_switch": allow_switch,
        "reasoning_effort": reasoning_effort,
        "min_warm_cached": min_warm_cached,
        "note": "Approximate input length (~4 chars/tok); exact prompt_tokens come from server usage.",
    })

    rows = []
    step_idx = 0
    for depth in depths:
        prefix = _build_filler(depth, corpus_text)
        for rep in range(repeat):
            if mode == "cold":
                phases = [("cold", f"d{depth}-r{rep}-{step_idx}", "Reply with one concise sentence summarizing the format above.")]
            else:
                # 3-request probe: cold -> warm1 -> warm2 (covers unaligned hybrid Mamba/GDN checkpoints).
                shared_salt = f"warm-d{depth}-r{rep}"
                phases = [
                    ("cold", shared_salt, "Reply with the word READY_1."),
                    ("warm1", shared_salt, "Reply with the word READY_2."),
                    ("warm2", shared_salt, "Reply with the word READY_3."),
                ]
            for phase, salt, suffix in phases:
                msgs = _make_messages(prefix, salt, suffix)
                row = run_probe(
                    client, model, msgs, max_tokens, out / f"{step_idx:03}_{depth}_{phase}",
                    allow_switch=allow_switch, reasoning_effort=reasoning_effort,
                )
                row.update(depth_target=depth, repeat=rep, phase=phase)
                if phase in ("warm1", "warm2") and min_warm_cached is not None:
                    gate_ok = (
                        row.get("cache_read_status") == "observed"
                        and (row.get("cache_read_tokens") or 0) >= min_warm_cached
                    )
                    row["warm_cache_gate_passed"] = gate_ok
                    # On unaligned hybrid models warm1 may miss while warm2 hits; fail the gate if warm2 still misses.
                    if phase == "warm2" and not gate_ok:
                        row["ok"] = False
                rows.append(row)
                step_idx += 1
                client.write_json(out / "summary.json", _summarize(rows))
                if not row.get("ok"):
                    return _summarize(rows)
    summary = _summarize(rows)
    client.write_json(out / "summary.json", summary)
    return summary


def _summarize(rows):
    walls = [r["wall_seconds"] for r in rows if r.get("wall_seconds") is not None]
    p99s = [r["itl_p99_seconds"] for r in rows if r.get("itl_p99_seconds") is not None]
    return {
        "rows": rows,
        "aggregate": {
            "count": len(rows),
            "all_ok": all(r.get("ok") for r in rows),
            "total_wall_seconds": sum(walls),
            "worst_answer_seconds": max(walls) if walls else None,
            "worst_itl_p99_seconds": max(p99s) if p99s else None,
        },
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True, help="concrete model ID (not assistant)")
    ap.add_argument("--depths", default="1024,8192,32768", help="comma-separated target prompt depths")
    ap.add_argument("--mode", choices=("cold", "warm"), default="cold")
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--corpus", type=Path, default=None, help="optional UTF-8 text file for realistic prompt body")
    ap.add_argument("--reasoning-effort", default=None)
    ap.add_argument("--min-warm-cached", type=int, default=None, help="expected cached tokens on warm1/warm2")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--token-env", default="LLAMA_SWAP_API_KEY")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--allow-switch", action="store_true")
    args = ap.parse_args(argv)

    depths = [int(x.strip()) for x in args.depths.split(",") if x.strip()]
    corpus_text = args.corpus.read_text(encoding="utf-8", errors="replace") if args.corpus else None
    client = Client(args.base_url, args.token_env, args.timeout)
    summary = execute_depth_sweep(
        client,
        args.model,
        depths,
        args.out,
        mode=args.mode,
        max_tokens=args.max_tokens,
        repeat=args.repeat,
        corpus_text=corpus_text,
        allow_switch=args.allow_switch,
        reasoning_effort=args.reasoning_effort,
        min_warm_cached=args.min_warm_cached,
    )
    print(client.clean(json.dumps(summary, ensure_ascii=False, indent=2)))
    return 0 if summary["aggregate"]["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
