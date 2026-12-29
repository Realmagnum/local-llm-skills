# Тюнинг `llama.cpp` на 8–32 ГБ VRAM

## Расчёт VRAM (dense vs MoE)

1. **Свободная VRAM под KV и буферы:** `VRAM_total − VRAM_OS (~0.5–1.0 GiB) − weights_on_GPU − compute_buffers (~0.5–1.0 GiB)`.
2. **Dense KV:** `bytes_per_token = 2 × n_layers × n_kv_heads × head_dim × bytes_per_elem`.
   - Для гибридных моделей (SSM/GDN/QSA) эта формула **неверна** — реальный размер KV в разы меньше, смотри логи загрузки.
3. **Обязательный запас:** выделенные `262144` токенов не равны 262K полезного входа — оставляй запас под reasoning и ответ.

## Ключевые рычаги

1. **`--load-mode none` при CPU-offload MoE (`--n-cpu-moe`):**
   - **Критично на Windows:** при дефолтном `mmap` + `--n-cpu-moe` CPU-эксперты читаются с диска (2–4 tok/s вместо 22–28 tok/s).
   - Цена — веса целиком в RAM+VRAM; заранее проверяй физическую RAM и Windows commit.
2. **`--fit on` + `--fit-target <MiB>`:**
   - Автоматически раскладывает слои/эксперты под VRAM.
   - **Ограничение:** `--fit` конфликтует с явным `-ngl N` — используй `-ngl -1` или не передавай `-ngl`.
   - KV-кэш не сбрасывается в RAM автоматически — при нехватке VRAM уменьшай `-c`, квантуй KV или увеличивай `--n-cpu-moe`.
3. **Точечный offload (`-ot` / `override-tensor`):**
   - Пример переноса MoE-экспертов верхних слоёв в CPU: `-ot "blk\.(2[0-9]|3[0-9])\.ffn_.*_exps\.=CPU"`.
   - Внимание/dense-слои и роутер всегда оставляй на GPU.
4. **Батч prefill (`-ub 2048`):**
   - На 2K–64K увеличение `-ub 512 → 2048` даёт заметный прирост prefill (+50–65% на тяжёлых MoE) при умеренном росте scratch VRAM.
5. **KV-квантизация (`-ctk` / `-ctv`) на Ada (`sm_89`):**
   - В `llama-server` квантизация V-кэша (`--cache-type-v q8_0` / `q4_0`, блочные форматы GGML) требует `--flash-attn on`.
   - `q8_0` почти не снижает качество и вдвое экономит KV относительно `f16` (часто быстрее `f16` на длинном контексте за счёт пропускной способности памяти).
   - **Асимметричный KV (`-ctk f16 -ctv q8_0`):** оставление `f16` для K-кэша при квантованном V — хороший кандидат для A/B: меньше искажает attention и на части моделей (например, `Qwen3.8-27B`) даёт прирост скорости относительно полного квантования.
   - `q4_0` и некалиброванный `fp8` KV (в замере E6A [kv-handbook](https://kvhandbook.tech/ru/reference/benchmarks.md) некалиброванный FP8 дал 5/6 против 6/6 на BF16) требуют обязательной проверки на NIAH/JSON/код.
6. **Потоки CPU при MoE-оффлоаде (`-t`):**
   - Не отдавай 100% ядер рантайму — оставляй **20–30% ядер CPU** под процессы шлюза и агента; на многоканальной памяти упор в ПСП часто наступает раньше максимума потоков.
7. **`llama-bench`:**
   - Синтаксис: `llama-bench -m <model.gguf> -p 512,2048 -n 128 -fa 1 -ctk q8_0 -ctv q8_0` (флаг `-fa` принимает `0|1`, не `on|off`).

## Источники

- *The Prefix & KV Caching Handbook* ([kvhandbook.tech/ru](https://kvhandbook.tech/ru/), [Часть 2: локальные раннеры](https://kvhandbook.tech/ru/chapters/02-engine-kv/index.md), [E6A](https://kvhandbook.tech/ru/reference/benchmarks.md)).
- Дайджест канала *TEO | SMART GLASSES ENJOYER* ([t.me/Teo_Nex](https://t.me/Teo_Nex), сводка [teo-channel-digest-2026-10-12.md](https://github.com/Realmagnum/local-llm-speedup-docs/blob/main/research/teo-channel-digest-2026-10-12.md)) — асимметричный F16 K-кэш и запас ядер CPU при MoE-оффлоаде.
