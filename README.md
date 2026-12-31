# Local LLM Skills

Три компактных, непересекающихся скилла для AI-агентов (Codex, Hermes Agent, Antigravity, Claude Code) по эксплуатации, честному бенчмаркингу и CUDA-оптимизации локальных LLM-рантаймов на потребительских GPU (8–32 ГБ VRAM).

Собраны на практике работы с `llama-swap`, `llama.cpp`, `Strata` / `Tundra` (`tundra.exe`, `tundra-nemochonk`, `tundra-inkling`), `maya-ik2` и `Betelgeuse` на Windows/Linux.

## Состав

| Скилл | Назначение | Ключевые файлы |
|---|---|---|
| [`skills/local-llm-ops`](skills/local-llm-ops/SKILL.md) | Эксплуатация `llama-swap`, маршруты, профили, диагностика, lifecycle процессов, RAM/VRAM/commit | `operations.md`, `runtime-profiles.md`, `probe_gateway.py` |
| [`skills/local-llm-benchmarking`](skills/local-llm-benchmarking/SKILL.md) | Честные A/B-замеры (`ABAB`, `median ± MAD`), длинный контекст (RULER vs NIAH, 5-needle canary, KL-скрининг), VRAM-бюджет для MoE и гибридов, потолок скорости и перекос роутинга, телеметрия KV-кэша, GPU clocks и ITL | `methodology.md`, `experiment-protocol.md`, `llamacpp-tuning.md`, `strata-tundra-tuning.md`, `bench_http.py`, `depth_bench.py`, `fit_cost.py`, `route_sim.py`, `compare_runs.py`, `canary_quality.py` |
| [`skills/cuda-inference-engineering`](skills/cuda-inference-engineering/SKILL.md) | Сборка и патчинг C++/CUDA-движков (Windows MSVC + Ninja + CUDA 12.8), воронка Kill-fast (`nsys` + `SpillGate`), оптимизация Ada (`sm_89`) и 8–32 ГБ VRAM, эшелоны PR (Tier 1/2/3), бисекция и апстрим-PR | `windows-cuda-build.md`, `ada-sm89-optimization.md`, `upstream-pr-discipline.md`, `nsys_triage.ps1` |

## Установка и синхронизация

### Windows (PowerShell)
```powershell
# Установка во все найденные каталоги (Antigravity, Codex, Hermes)
.\scripts\sync-skills.ps1

# С подкладкой приватного local-deployment.md (не коммитится в это репо)
.\scripts\sync-skills.ps1 -LocalDeploymentFile "D:\path\to\private\local-deployment.md"
```

### Linux / macOS (Bash)
```bash
./scripts/sync-skills.sh
# или с приватным оверлеем:
./scripts/sync-skills.sh /path/to/private/local-deployment.md
```

## Приватная топология стенда

Никаких приватных IP, Tailscale-доменов, путей дисков или ключей в этом репозитории нет. Конкретику своего стенда держите в локальном `local-deployment.md` (добавлен в `.gitignore`, шаблон — в [`skills/local-llm-ops/references/local-deployment.example.md`](skills/local-llm-ops/references/local-deployment.example.md)).

## Тесты и эвалы скиллов

```powershell
# Полная проверка: целостность скиллов (L1), smoke-тесты инструментов и unittest (L2)
python evals/run_evals.py --all
```

Подробнее о 3 уровнях оценки (Trigger Evals, Deterministic Anti-Trap Evals, Task-Level A/B Baseline vs With-Skill) — в [`evals/README.md`](evals/README.md). Лицензии адаптированных MIT-скриптов — в [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

## Источники и референсы

- *The Prefix & KV Caching Handbook* — [kvhandbook.tech/ru](https://kvhandbook.tech/ru/) ([sernote/kv-handbook](https://github.com/sernote/kv-handbook))
- *Prompt Cache Audit Skill* — [sernote/audit-prompt-caching](https://github.com/sernote/audit-prompt-caching)
- *Inference Optimization Playbook* — [alesha-pro/inference-optimization-playbook](https://github.com/alesha-pro/inference-optimization-playbook) (97 проверенных гипотез по ускорению крупных MoE на потребительских GPU + эксперты в RAM)
- Дайджест канала *TEO | SMART GLASSES ENJOYER* — [t.me/Teo_Nex](https://t.me/Teo_Nex) ([teo-channel-digest-2026-10-12.md](https://github.com/Realmagnum/local-llm-speedup-docs/blob/main/research/teo-channel-digest-2026-10-12.md))
