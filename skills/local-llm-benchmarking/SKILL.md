---
name: local-llm-benchmarking
description: Проводи воспроизводимый бенчмаркинг локальных LLM на потребительских GPU (8-32 ГБ VRAM), подбирай VRAM/RAM-бюджет для MoE и гибридных моделей (llama.cpp, Strata/Tundra, NemoChonk, maya-ik2), проверяй длинный контекст и качество. Применяй при intake новых моделей/квантов, A/B-тестах и анализе скорости; не запускай для обычного чата.
---

# Local LLM Benchmarking

Цель — честные, воспроизводимые замеры с чётким разделением: **подтверждённый полезный контекст**, **качество**, **cold load / TTFT / PP / TG** и **wall-time**. Никогда не называй профиль оптимальным по одному короткому smoke-тесту и не смешивай вендорские цифры с локально измеренными фактами.

## Справочники и инструменты

- Методика A/B, последовательные ворота, честная статистика и синтаксис `bench_http.py`: [references/methodology.md](references/methodology.md).
- Протокол экспериментов, карточка ситуации, 5 ворот качества, `ABAB` и evidence labels: [references/experiment-protocol.md](references/experiment-protocol.md).
- Тюнинг `llama.cpp` (VRAM-бюджет, `--fit`, `override-tensor`, `--n-cpu-moe`, `--load-mode none`, `llama-bench`): [references/llamacpp-tuning.md](references/llamacpp-tuning.md).
- Тюнинг и ловушки `Strata` / `Tundra` / `NemoChonk` (гибридные GDN/QSA, PLE, `--expert-profile`, `CUDA_MODULE_LOADING=LAZY`, скрытый 2-й проход `answer_room` / `reasoning_budget`): [references/strata-tundra-tuning.md](references/strata-tundra-tuning.md).

## Базовые правила эксперимента

1. **Проверь артефакты до запуска:** точный SHA-256 весов/драфтеров/профилей, ревизия/коммит рантайма, нативный контекст из метаданных, совместимость токенизатора и драфтера.
2. **Разделяй два типа тестов:**
   - **A/B одного фактора** — меняй строго один флаг/параметр при одинаковых промптах, seed, `temperature=0`, кэшах и нагрузке.
   - **Лучший профиль модели** — индивидуальный тюнинг; выигрыш относи ко всей конфигурации, а не к одному кванту.
3. **Изолируй артефакты:** каждый прогон пиши в новый каталог raw evidence (вне Git-репозитория с отчётами). Старые логи не перезаписывай.
4. **Запускай тяжёлые прогоны строго по одному** (проверяй `nvidia-smi` и `RAM/commit` до старта).
5. **Останови матрицу при провале ворот:** OOM, truncation, битый JSON, зависший SSE или провал качества фиксируются как неуспех, а не подменяются удачным повтором.

## Инструменты (только стандартная библиотека Python)

```powershell
# 1. Быстрый HTTP/SSE-прогон синтетических кейсов (с проверкой cache_read и ITL p50/p95/p99)
python scripts/bench_http.py --base-url http://127.0.0.1:9292 --cases <cases.jsonl> --out <evidence_dir>/run-1

# 2. Замер TTFT / ITL / wall-time / KV reuse на реальной глубине контекста (cold или 3-шаговый warm)
python scripts/depth_bench.py --base-url http://127.0.0.1:9292 --model <model-id> --depths 4096,16384,32768 --mode warm --out <evidence_dir>/depth-1

# 3. Линейная модель стоимости промахов и потолок скорости (time = a + b * misses)
python scripts/fit_cost.py <runs.csv> --y ms --x misses

# 4. Симулятор MoE-кэша экспертов на трейсе роутера (static vs LRU vs heat vs Belady)
python scripts/route_sim.py <trace.jsonl> --fraction 0.5

# 5. Сравнение серий A vs B по median +/- MAD с порогом значимости (>= 2% и >= 2x MAD)
python scripts/compare_runs.py --baseline <a.json> --candidate <b.json> --metric timings.predicted_per_second

# 6. Лёгкая Tier-3 проверка качества: smoke parity + детектор петель + 5-needle 128K
python scripts/canary_quality.py --base-url http://127.0.0.1:9292 --model <model-id> --context-tokens 128000 --out <evidence_dir>/canary.json
```

Ключ API передавай через `LLAMA_SWAP_API_KEY` или `--token-env`, никогда через аргумент командной строки или промпт.
