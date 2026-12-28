# Тюнинг и ловушки `Strata` / `Tundra` / `NemoChonk`

## Главный рычаг на 8–16 ГБ VRAM — резидентность экспертов

На картах с узкой шиной (128-bit) и PCIe 4.0 x8 (~13 ГБ/с) скорость decode почти полностью определяется процентом попадания экспертов в VRAM-кэш:

1. **`CUDA_MODULE_LOADING=LAZY`** — экономит ~250–300 МиБ VRAM до расчёта `--expert-cache auto` (+150–320 слотов экспертов на 16 ГБ карте). Всегда фиксируй в манифесте A/B.
2. **Проверка SHA-256 `--expert-profile`:**
   - Некалиброванный равномерный (uniform) профиль вроде `2d2b771d…` раскладывает экспертов вслепую и просаживает hit rate.
   - Калиброванный профиль (например `qwen4_strp_ranks.bin`) поднимает hit rate до 93–99,9% даже при 58–92% экспертов в VRAM.
3. **Не занижай кэш вручную:** `--expert-cache auto` + `--resident-budget-gib 12` + `--ple-io ram` + `--kv int8` (и `--kv-resident 16384` для DFlash2) на 16 ГБ VRAM + 64 ГБ RAM работают заметно лучше жёсткого `--expert-cache 7000 --expert-cache-per-layer`.
4. **`tundra-nemochonk` (95B-A7B):** динамическое продвижение горячих экспертов (`--promote 3`, `--kv q8_0`, `--overlap 1`) даёт ~85–87% VRAM hit rate при 25% экспертов в VRAM (+55–60% decode против статического `--n-cpu-moe` в `llama.cpp`).

## Ловушки обёрток и замеров

### 1. Скрытый 2-й проход `answer_room` / `reasoning_budget` при `--prompt-cache 0`
- В `terminal/serve/server.py` (Strata / Tundra) при малом `max_tokens` (например `1024`) по умолчанию включается защита `answer_room`, которая режет бюджет `<think>` пополам (`512` токенов).
- Если модель не закрыла `</think>` к 512-му токену, `server.py` дописывает фразу завершения + `</think>` и отправляет в движок **2-й проход** с полным промптом.
- В продакшене с `--prompt-cache 8 --conversation-cache-mib 16384` это незаметно. Но в бенчмарке при `--prompt-cache 0` сборки **до коммита Tundra `e7695b1cb`** (*«Preserve private KV reuse across reasoning_budget wrap-up passes»*) выбрасывают KV и заново пережёвывают весь prefill (на 247K — +85 с впустую, искажая wall-time и средний PP в 2×).
- **Как диагностировать:** ищи в `server.log` строки `thinking limited to ... ("answer_room": false)` и `thinking budget reached (...) wrapping up`.
- **Как исключить искажение:** используй сборку `>= e7695b1cb`, либо явно ставь `"answer_room": false` в профиле / `max_tokens` с запасом, и всегда записывай число проходов отдельно от скорости prefill/decode.

### 2. Широкое окно (`STRATA_WINDOW_MAX_T=16`) и `--lookup-max-t`
- В сборках без фикса `lookup_default.hpp` широкое окно отключало дефолтный `--lookup-max-t 12` на MTP4, просаживая скорость на 20–30% и меняя траекторию JSON. Проверяй в логе строку `--lookup-max-t 12`.

### 3. Совместимость драфтеров
- `tundra-inkling 0.1.0` не читает новый mainline layout `dspark-Inkling-2-Mini-Q8_0.gguf` (`missing 'fuse_weight'`) — проверяй лог загрузки на строку `DSpark took 0 MiB`, иначе фактически замеряешь прогон без спекуляции.
