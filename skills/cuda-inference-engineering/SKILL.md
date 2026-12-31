---
name: cuda-inference-engineering
description: Собирай, оптимизируй и патчи C++/CUDA инференс-движки (Tundra/Strata, llama.cpp, Betelgeuse, maya-ik2) на Windows/Linux под конкретную архитектуру GPU (включая Ada sm_89 и карты 8-32 ГБ VRAM), проводи бисекцию регрессий и готовь чистые апстрим-PR. Применяй при работе с исходниками движков; не запускай для обычной эксплуатации llama-swap.
---

# CUDA Inference Engineering

Цель — измеримое ускорение C++/CUDA-движков без скрытых регрессий точности, с сохранением совместимости по всем объёмам VRAM (8, 12, 16, 20, 24, 32 ГБ) и всем backend (CUDA, HIP, Metal, SYCL).

## Справочники

- Сборка на Windows (VS 2022 + Ninja + CUDA 12.8, изоляция от `nvcc 13.x`, вынос build/TEMP): [references/windows-cuda-build.md](references/windows-cuda-build.md).
- Паттерны оптимизации Ada (`sm_89`), разделение bit-exact и lossy путей, калибровка `MMVQ_IL` и изоляция по SKU/L2: [references/ada-sm89-optimization.md](references/ada-sm89-optimization.md).
- Дисциплина апстрим-PR, эшелоны задач (Tier 1/2/3), воронка Kill-fast, `SpillGate`, бисекция регрессий и cleanroom-проверки: [references/upstream-pr-discipline.md](references/upstream-pr-discipline.md).
- Профильный триаж топ-ядер GPU перед правками `.cu`: [scripts/nsys_triage.ps1](scripts/nsys_triage.ps1).

## Главные инженерные правила

1. **Воронка Kill-fast — сначала потолок, профиль и компилятор, потом ядра:**
   - Перед правкой кода оцени теоретический потолок (`fit_cost.py`) и перекос роутинга MoE (`route_sim.py`). На 16 ГБ `sm_89` чистая пересборка `86-real → 89-real` сама по себе даёт лишь ~0,5–1,5%. Основной выигрыш — резидентность экспертов, исправление дефолтов, `STRATA_WINDOW_MAX_T=16` и bit-exact пути (`STRATA_RTX30_Q4_EXACT`).
   - Перед оптимизацией `.cu` сними короткий `nsys profile --stats=true` (`scripts/nsys_triage.ps1`): **не оптимизируй ядра с долей `< 2–3%` суммарного времени GPU**; `ncu` Roofline запускай только на топ-1..2 горячих ядрах.
   - При любой правке `.cu`/`.cuh`/общих заголовков прогоняй компиляторный гейт (`-Xptxas -v` / `SpillGate` / `ModularSpillGate`) под базовую архитектуру (`sm_86`): **0 новых регистровых spill'ов** относительно `upstream/main`.
2. **Эталонный дамп логитов и граница bit-exact vs lossy:** перед оптимизацией сохраняй контрольный дамп логитов (на одиночном токене, батч-prefill и verify нескольких MTP-позиций) и используй линейку `KL / top-1` от собственного стокового разброса (например смена chunk size). Никогда не включай в дефолты флаги, сдвигающие логиты на длинном контексте (например `STRATA_PF_GEMM_W8A8=1` или fast lossy `STRATA_RTX30_Q4=1` на `sm_89`), без проверки на 247K+, 2-м ходе после снимка и quality suite. Для анализа чувствительных слоёв при квантовании ориентируйся на карту ошибок по тензорам ([alesha-pro/atlas](https://github.com/alesha-pro/atlas)).
3. **Изолируй правки по SKU и backend:**
   - Таблицы под конкретный чип (например AD106/AD107 `sms <= 36`) выноси под отдельный ключ (`890`), не перезаписывая общую таблицу `89` для 4070/4080/4090.
   - При правке общих дефолтов (например `lookup_default.hpp`) явно проверяй backend (`!defined(STRATA_USE_HIP) && !defined(STRATA_GPU_METAL) && !defined(STRATA_ENABLE_SYCL)`).
4. **Не ломай чужие объёмы VRAM:** проверяй ветки дефолтов и unit-тесты на всю линейку 8, 12, 16, 20, 24, 32 ГБ.
5. **Проверяй регрессии бисекцией:** при любом ухудшении на длинном контексте не гадай — дели новые флаги пополам и локализуй точного виновника до коммита.
