# Профили и обязательные флаги локальных рантаймов

Краткая шпаргалка по проверенным параметрам для 8–32 ГБ VRAM (в особенности 16 ГБ Ada / Ampere).

## 1. `Strata` / `Tundra` (`tundra.exe`, `q4_lite` — Qwen4-35B-A3B / Qwen3.6)

- **`CUDA_MODULE_LOADING=LAZY`** — высвобождает ~250–300 МиБ VRAM до аллокации кэша экспертов (даёт +150–320 резидентных экспертов на 16 ГБ карте).
- **`--expert-profile <calibrated.bin>`** — проверяй SHA-256: равномерный (uniform) профиль вроде `2d2b771d…` резко снижает hit rate. Используй калиброванный (`qwen4_strp_ranks.bin`).
- **Эксперты и PLE на 16 ГБ VRAM + 64 ГБ RAM:** `--expert-cache auto --resident-budget-gib 12 --ple-io ram --kv int8 --vram-reserve-mib 1200` (для DFlash2: `--kv-resident 16384 --vram-reserve-mib 900`).
- **Совпадение `server.py` и `tundra.exe`:** для Tundra v0.2.0 обязательно используй родной `Tundra/terminal/serve/server.py` и держи включённым `--prompt-cache 8` — это активирует KV reuse на 2-м проходе `reasoning_budget` (`e7695b1cb`) и исправляет prefill на задачах планирования.
- **Отсечка `answer_room`:** при малом `max_tokens` (например `1024`) `server.py` режет `<think>` пополам и шлёт 2-й проход. В продакшене с `--prompt-cache 8 --conversation-cache-mib 16384` и сборками `>= e7695b1cb` это стоит ~41 мс; при `--prompt-cache 0` на старых сборках вызывает повторный полный prefill — отключай через `"answer_room": false` или держи `max_tokens` с запасом.
- **Спекуляция:** MTP4 (`--spec 4 --mtp-q4 all --spec-min-p 0.35`) для длинного контекста 64K–256K; DFlash2 (`--draft dflash2 --spec 6 --draft-conf 0.7`) для агентских задач и кодогенерации.

## 2. `tundra-nemochonk` (Mistral 5 NemoChonk 95B-A7B / 422B)

- На 16 ГБ VRAM предпочтительнее `llama.cpp` благодаря динамическому LRU-кэшу горячих экспертов (`--promote 3`, ~85–87% VRAM hit rate при 25% экспертов в VRAM) и AVX2-FMA CPU-overlap: +55–60% decode относительно статического `--n-cpu-moe` в `llama.cpp`.
- Рекомендуемые флаги (Tundra v0.2.0): `--kv q4 --elastic 1 --kv-init 4096 --promote 3 --overlap 1` (+ `CUDA_MODULE_LOADING=LAZY`) для 128K на 16 ГБ VRAM (для 8K–32K `--kv q8_0` и `--kv q4` близки по скорости ~40–43 tok/s).
- Для 95B GSQ-RCO (~48 ГиБ) требуется 64 ГБ RAM впритык (холодная загрузка ~91 с) — не запускай параллельно тяжёлые процессы. `/health` возвращает `503` при загрузке и `200` при готовности (совместим с `llama-swap`).

## 3. `llama.cpp` (`llama-server`)

- **`--load-mode none` обязателен при `--n-cpu-moe`:** при `mmap` по умолчанию CPU-эксперты читаются с диска (2–4 tok/s вместо 22–28 tok/s).
- **`-ub 2048`** заметно ускоряет prefill на 2K–64K относительно дефолтного `512`.
- **`--fit on`** несовместим с явным `-ngl N` (только `-ngl -1` или без `-ngl`).
- **KV-квантизация на Ada (`sm_89`):** `q8_0` почти без потери качества и часто быстрее `f16` на длинном контексте; `q4_0` экономит память, но требует проверки качества на retrieval/JSON.

## 4. `maya-ik2` vs `tundra-inkling` (Inkling-2-Mini)

- В **Tundra v0.2.0** (`318c58b34` + `--kv q4`) `tundra-inkling` получил компактный trunk на `sm_89` (`4,03 → 1,21 ГБ`, +51% decode до `66,8 tok/s` без драфтера и весь 256K KV в VRAM с запасом >4 ГиБ).
- Однако новый layout `dspark-Inkling-2-Mini-Q8_0.gguf` (`missing 'fuse_weight'`) всё ещё требует `maya-ik2` (`70,6 tok/s` база / `117,9 tok/s` с DSpark) или старый `_Old.gguf` / `mtp.safetensors` для `tundra-inkling`.
