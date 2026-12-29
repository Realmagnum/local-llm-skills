# Методика бенчмаркинга и честная статистика

## Последовательные ворота

1. **Файлы и метаданные:** сверь SHA-256 всех шардов, драфтера и `--expert-profile`, проверь native context в метаданных GGUF/config; для сторонних GGUF проверяй chat-шаблон на вредоносные конструкции (например, через `gguf-radar`). Не переноси вендорские бенчмарки на локальный квант.
2. **Lifecycle:** холодная загрузка, `ready`, отсутствие утечек VRAM/процессов после выгрузки.
3. **Короткое качество:** целевой язык (на агрессивных квантах вроде `GSQ-RCO` и у `Qwen4` в `llama.cpp` проверяй русский текст на иноязычные вставки — лечится `temp=0` или `qwen4-langfix`), точная арифметика, валидный JSON со схемой/типами, извлечение фактов, полный цикл `tool_call → tool_result → финальный ответ` и отсутствие зацикливания на `reasoning=none` (на `IQ3_XXS`/`UD-Q6` проверяй, не требуется ли минимальный thinking / `reasoning low`).
4. **Длинный контекст (RULER vs NIAH):** увеличивай ступенчато к целевому окну (например 32K → 64K → 128K → 250K). Считай токены родным токенизатором с реальным chat template. Простой поиск «иголки» (NIAH) завышает оценку на 10–25 пунктов относительно многошагового рассуждения по контексту (RULER) — тестируй несколько позиций ключей (начало/середина/конец), агрегацию и проверяемые задачи.
5. **Скрининг квантов по KL-дивергенции (`D_KL` против FP16/BF16):** быстрый фильтр до тяжёлых прогонов — `< 0,01` почти без потерь, `0,01–0,05` малый сдвиг, `> 0,05` заметная деградация логики/кода, `> 1,0` развал. Низкий средний `D_KL` не гарантирует отсутствие регрессии на русском языке или `tool_calls`, поэтому используй его только как первичный фильтр.
6. **Агентская нагрузка и устойчивость:** повторные длинные запросы, кодогенерация (`code-edit`, `json-write`, `diff-edit`), потоковый SSE, перекрывающиеся слоты (если слотов > 1). Подробные 5 ворот качества и правила `ABAB` / тишины на GPU — в [experiment-protocol.md](experiment-protocol.md).

## Честные времена и статистика

- **Разделяй режимы кэша:** `cold load`, холодный prompt без reuse (`--prompt-cache 0`), прогретый OS file cache и повтор с KV reuse.
- **Контракт телеметрии KV-кэша (`0` ≠ `unknown`):** различай явно измеренный промах (`timings.cache_n == 0` или `cached_tokens == 0`) и отсутствие поля в ответе (`unknown`). Не пиши «0% hit», если рантайм не отдал счётчик кэша.
- **3-запросный тест KV reuse и гибриды:** для проверки префикс-кэша отправляй `cold → warm1 → warm2` с одинаковым длинным префиксом и разными короткими хвостами. На гибридных архитектурах (DeltaNet/Mamba/GDN) сетка блоков/чекпоинтов крупная (например, в vLLM у `Qwen3.8-27B` по умолчанию `block_size=832`: префикс в 831 токен даёт `0` попаданий, а первый тёплый вызов на невыровненном гибриде может вернуть `0`). При диагностике reuse дополнительно прогоняй single-token drift (сдвиг 1 токена на `0% / 25% / 50% / 75% / 95%` префикса).
- **Разделяй метрики скорости и ITL:** end-to-end wall-time, TTFT до `<think>` и до первого текстового/tool delta, `ITL` (`p50/p95/p99` интервал между SSE-чанками), runtime PP (`tok/s`) и runtime TG (`tok/s`). При тесте перекрывающихся слотов (`slots > 1`) всегда снимай фоновый `ITL p99` — холодный длинный prefill способен зафризить соседний поток на сотни миллисекунд даже при нормальном среднем `tok/s`. Не дели `completion_tokens` на полный wall-time, называя это decode throughput.
- **Разделяй wall-time, длину ответа и число проходов:** если флаг/квант меняет greedy-траекторию (например 300 → 462 токенов или 2 прохода → 1), никогда не выдавай изменение wall-time за чистый прирост скорости ядра. Всегда указывай в таблице: `wall_s`, `completion_tokens`, число проходов, `PP tok/s`, `TG tok/s`, `finish_reason`, пик VRAM/RSS.
- **Синтетический `--bench` и community-бенчи против реального текста:** для спекулятивного декодирования (MTP / DFlash2 / DSpark) синтетический `--bench` со случайными token ID даёт 0% acceptance и занижает скорость; наоборот, встроенные community-бенчи вроде `basalt-bench --community` могут завышать цифры в разы относительно реальных промптов. Оценивай спекуляцию на реальных текстах/агентских промптах вместе с `drafts accepted/total`, базой без спекуляции и проверкой `tool_call` (MTP не всегда ускоряет и может ломать `tool_calls`).
- **Операционные грабли Windows/PowerShell:** если харнесс шлёт `CTRL_BREAK_EVENT` для остановки сервера (как `serve_bench.py`), обёртка PowerShell может провалиться в интерактивный отладчик `[DBG]:` — запускай такие прогоны отдельными вызовами.
- **Повторы и перекрёстные раунды:** для финальных сравнений делай 3–5 повторов, чередуя A/B (`AB/BA` или `3 runs × 3 crossed rounds` со сбросом кэша между раундами), указывай медиану и разброс.

## Формат JSONL для `scripts/bench_http.py`

Одна строка — один кейс (указывай конкретный Model ID, не alias вроде `assistant`):

```json
{"id":"arithmetic","request":{"model":"<model-id>","messages":[{"role":"user","content":"17 + 25? Reply only with the number."}],"max_tokens":32,"temperature":0,"reasoning_effort":"none"},"check":{"kind":"exact","expected":"42"}}
```

Поддерживаемые проверки: `exact`, `contains`, `json_fields` (ожидаемый объект с типами и значениями), `tool_call` (имя и точные аргументы). Опциональные поля валидации кейса: `expected_prompt_tokens`, `expected_slot`, `min_cached_tokens` (требует `cache_read_status == "observed"` и `cache_read_tokens >= min_cached_tokens`). В `result.json` автоматически пишутся `cache_read_tokens`, `cache_read_source`, `cache_read_status` и `itl_seconds` (`count`, `p50`, `p95`, `p99`, `max`).

## Внешние источники по методике KV/prefix-кэша

- *The Prefix & KV Caching Handbook* ([kvhandbook.tech/ru](https://kvhandbook.tech/ru/), репа [sernote/kv-handbook](https://github.com/sernote/kv-handbook)) — замеры E1 (block sweep, crossed rounds, single-token drift), E6B (гибридный порог 832 токена) и E7 (влияние холодного prefill на `p99 ITL` соседнего стрима).
- *Prompt Cache Audit Skill* ([sernote/audit-prompt-caching](https://github.com/sernote/audit-prompt-caching)) — Usage Evidence Contract (`0` vs `unknown`) и каталог антипаттернов префикса (`AP-1`–`AP-15`).
- Дайджест канала *TEO | SMART GLASSES ENJOYER* ([t.me/Teo_Nex](https://t.me/Teo_Nex), сводка [teo-channel-digest-2026-10-12.md](https://github.com/Realmagnum/local-llm-speedup-docs/blob/main/research/teo-channel-digest-2026-10-12.md)) — кейсы завышения `basalt-bench --community`, регрессии русского языка/зацикливания на `GSQ-RCO`/`IQ3_XXS`, границы применимости MTP и проверка GGUF (`gguf-radar`).
- *Inference Optimization Playbook* ([alesha-pro/inference-optimization-playbook](https://github.com/alesha-pro/inference-optimization-playbook), MIT) — протокол `ABAB`, пороги шума, тишина на GPU, 5 ворот качества и инструменты `fit_cost.py` / `route_sim.py`.
