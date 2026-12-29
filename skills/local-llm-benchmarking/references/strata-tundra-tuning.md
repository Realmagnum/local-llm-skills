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

### 3. Совместимость драфтеров и синтетический `--bench`
- `tundra-inkling` не читает новый mainline layout `dspark-Inkling-2-Mini-Q8_0.gguf` (`missing 'fuse_weight'`) — проверяй лог загрузки на строку `DSpark took 0 MiB`, иначе фактически замеряешь прогон без спекуляции.
- **Не оценивай MTP и DSpark по синтетическому `--bench`:**
  - `tundra-nemochonk --bench --mtp 1` подаёт синтетические/случайные token ID, поэтому принятие черновиков падает в `0%` (`0/15`), а накладные расходы VRAM снижают скорость.
  - `tundra-inkling --bench` не активирует DSpark (`DSpark took 0 MiB`) даже с совместимым `_Old.gguf`.
  - Всегда проверяй спекулятивное декодирование на реальном тексте (`--serve` / `--chat`).

### 4. Совпадение версии движка и `terminal/serve/server.py`
- Всегда запускай `tundra.exe` в паре с `terminal/serve/server.py` (`--control`) **той же версии**. Запуск нового `tundra.exe v0.2.0` через старый `Strata-main\terminal` отключает переиспользование KV на 2-м проходе `reasoning_budget` (`e7695b1cb`) и просаживает prefill на задачах планирования (`361,6 → 1 639,8 tok/s` после перехода на родной `Tundra\terminal`).

### 5. Слепое пятно агентских тестов (lookup vs чистая генерация)
- Задачи `code-edit`, `json-write` и `diff-edit` дают 85–99% попаданий suffix/prompt-lookup (316–346 tok/s), скрывая реальную скорость генерации нового текста.
- Обязательно включай в матрицу задачу длинного проектирования/планирования на **4K–8K выходных токенов без кода, diff и JSON** (например `steps-arch-plan.json`), чтобы измерять честную генеративную скорость (на `Swift-Qwen4` MTP4 — ~115 tok/s при 53,6% принятия черновиков).

### 6. Квантование KV в Tundra v0.2.0 (`--kv q4` / `q8` / `fp8`)
- `tundra-nemochonk`: `--kv q4 --elastic 1` экономит VRAM на 32K–128K под дополнительные слоты экспертов (на 32K разница 136 vs 200 МиБ, на 128K–256K — сотни МиБ).
- `tundra-inkling` v0.2.0: `--kv q4` укладывает весь 256K-контекст целиком в VRAM (`vmm-elastic`, 0 host) с запасом >4 ГиБ на 16 ГБ карте.
- Некалиброванный `--kv fp8` проверяй на quality suite так же строго, как `q4`: по замеру E6A в [kv-handbook](https://kvhandbook.tech/ru/reference/benchmarks.md) некалиброванный FP8 может проваливать smoke-пробы, которые проходят в BF16/FP16.

### 7. Совместная работа MTP/драфтера и prefix-кэша на гибридах
- На плотных и особенно гибридных моделях (DeltaNet/Mamba/GDN) откат неподтверждённых draft-токенов и зависимость последнего блока драфтера от следующего токена могут незаметно резать переиспользование префикса ([Часть 2 kv-handbook](https://kvhandbook.tech/ru/chapters/02-engine-kv/index.md)).
- При оценке спекуляции вместе с `--prompt-cache` всегда сравнивай `cached_tokens` / `cache_n` и TTFT на повторе **со спекуляцией и без неё** — ускорение decode не должно маскировать просадку prefix reuse.

### 8. ФС и объём RAM для крупных MoE в `Strata`
- **Порог RAM:** для `Strata` с крупными MoE ориентируйся минимум на **64 ГБ RAM** — на 32 ГБ модели упираются в своп SSD (~0.5–4 ГБ/с) и резко деградируют.
- **ZFS на Linux:** на ZFS с `recordsize 1M` чтение PLE идёт блоками по 4 КБ и резко роняет скорость — используй `--ple-io ram` и держи веса на `ext4` (источник: канал [TEO | SMART GLASSES ENJOYER](https://t.me/Teo_Nex), сводка [teo-channel-digest-2026-10-12.md](https://github.com/Realmagnum/local-llm-speedup-docs/blob/main/research/teo-channel-digest-2026-10-12.md)).

## Источники

- *Inference Optimization Playbook* ([alesha-pro/inference-optimization-playbook](https://github.com/alesha-pro/inference-optimization-playbook)) — 97 проверенных гипотез по ускорению крупных MoE на потребительских GPU + эксперты в RAM.
- *The Prefix & KV Caching Handbook* ([kvhandbook.tech/ru](https://kvhandbook.tech/ru/), [Часть 2](https://kvhandbook.tech/ru/chapters/02-engine-kv/index.md), [E6A](https://kvhandbook.tech/ru/reference/benchmarks.md)).
- Дайджест канала *TEO | SMART GLASSES ENJOYER* ([t.me/Teo_Nex](https://t.me/Teo_Nex), [teo-channel-digest-2026-10-12.md](https://github.com/Realmagnum/local-llm-speedup-docs/blob/main/research/teo-channel-digest-2026-10-12.md)).
