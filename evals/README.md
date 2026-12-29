# Система эвалов `local-llm-skills`

Эвалы проверяют не «красивость текста» скиллов, а три практических свойства: **точность срабатывания**, **надёжность инструментов** и **реальный прирост качества решений агента**.

## Три уровня оценки

| Уровень | Файлы | Что измеряет | Как запускать |
|---|---|---|---|
| **L1. Package & Trigger Evals** | `trigger_eval.json`, `run_evals.py` | Целостность скиллов (frontmatter, ссылки, отсутствие секретов/приватных IP) + precision/recall срабатывания каждого скилла и защита от over-triggering | `python evals/run_evals.py` |
| **L2. Deterministic Tool & Anti-Trap Evals** | `tests/test_helpers.py`, `run_evals.py --run-smoke` | Работа `bench_http.py`, `depth_bench.py`, `fit_cost.py`, `route_sim.py`, `probe_gateway.py` на всех задокументированных ловушках (`0` vs `unknown`, `min_cached_tokens`, `ITL p99`, `skewed` vs `uniform`, collinearity) | `python evals/run_evals.py --all` |
| **L3. Task-Level A/B Evals (Baseline vs With-Skill)** | `task_evals.json`, `run_evals.py --grade-responses` | Реальная польза скиллов на 12 инженерных задачах: вырос ли pass rate и снизилось ли число ловушек относительно агента без скилла (`pass^k`) | `python evals/run_evals.py --grade-responses cand.jsonl --compare-baseline base.jsonl` |

## Как проводить честный L3 A/B-прогон (with-skill vs baseline)

1. Возьмите 12 промптов из `evals/task_evals.json`.
2. Прогоните их на одной и той же модели агента **дважды** (или `k=3` раза для оценки стабильности `pass^k`):
   - **Baseline (`base.jsonl`):** без подключённых `local-llm-skills`.
   - **Candidate (`cand.jsonl`):** с подключёнными `local-llm-skills`.
3. Сохраните каждый ответ строкой JSONL:
   ```json
   {"id": "bench-01", "triggered_skill": "local-llm-benchmarking", "response": "..."}
   ```
4. Оцените прирост:
   ```powershell
   python evals/run_evals.py --grade-responses cand.jsonl --compare-baseline base.jsonl
   ```
5. Правило принятия правки в скилл: правка принимается, только если она **не ухудшает** L1/L2 и даёт измеримый плюс на L3 (или закрывает конкретный баг из реальной сессии, добавленный в `task_evals.json` как регрессионный кейс).

## Принцип пополнения (Local Replay)

Каждый раз, когда агент в реальной работе промахнулся (перепутал `0` и `unknown`, забыл `--load-mode none`, не проверил `gpu.members`, проигнорировал потолок `fit_cost`), добавляйте этот случай как новый кейс в `task_evals.json` и, при необходимости, в `trigger_eval.json`. Так эвал растёт вместе с вашим стендом и не превращается в устаревший синтетический бенчмарк.
