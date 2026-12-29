# Паттерны оптимизации Ada (`sm_89`) и карт 8–32 ГБ VRAM

## Что даёт реальный эффект на `sm_89` (проверено на AD106 16 ГБ)

1. **Отключение `STRATA_PF_GEMM_W8A8=1` в дефолтах Ada:**
   - Per-row INT8 prefill GEMM сдвигает логиты на длинном контексте (247K), пробивая порог `reasoning_budget` и вызывая 2-й проход. Потеря скорости prefill при отключении ~5%, выигрыш по стабильности и времени ответа — критический.
2. **Включение bit-exact `STRATA_RTX30_Q4_EXACT=1` для дискретных `sm_89`:**
   - Расширение `rtx30_card_props_ok` и NVML-проверки на `major == 8 && (minor == 6 || minor == 9)`.
   - Даёт авто-`CUDA_MODULE_LOADING=LAZY`, синхронный прогрев cuBLAS (~1 002 мс → 111–141 мс), `GRAPH_PRIO`, `DF_PLE` и `Rtx30SpecSelector` **без lossy-сдвига логитов**.
   - **Важно:** `STRATA_RTX30_Q4=1` (fast lossy mode) оставлять строго opt-in — на 247K он возвращает регрессию рассуждений.
3. **Включение `STRATA_CPU_IQ_ALL_EXACT1=1` в дефолтах Ada:**
   - Ускоряет одиночные CPU-промахи `IQ3_XXS` через AVX-VNNI (Alder Lake и новее); полезно для спиллящих 8/12/16 ГБ карт, no-op для 20–32 ГБ.
4. **Расширение `adapt_fetch_default_card` для `sm_89` до 16 GiB:**
   - Выравнивает `sm_89` с `sm_120`: карты 8/12/16 ГБ получают `STRATA_ADAPT_FETCH=2`, а 20/24/32 ГБ сохраняют `STRATA_VERIFY_DEVICE_HITS=1` (и `VHEAD_BITPLANE` с 24 ГБ).
5. **Сохранение `--lookup-max-t 12` при `STRATA_WINDOW_MAX_T >= 12`:**
   - В `lookup_default.hpp` нельзя просто убрать `narrow_window` — это сломает 16-строчные HIP-сборки. Правильно: добавить явный флаг `cuda_wide_window`, выставляемый только под `#if !defined(STRATA_USE_HIP) && !defined(STRATA_GPU_METAL) && !defined(STRATA_ENABLE_SYCL)`.
6. **Изоляция AD106/AD107 по L2 и SM:**
   - `ad102_b6_on()` безопасно ослабить до `p.major == 8 && p.minor == 9 && p.l2CacheSize >= (30 << 20)` (подходит для 4060 Ti 32 MiB L2 и выше).
   - Таблицы `mmvq_il_parity --bench --emit-table` для AD106/AD107 (`sms <= 36`) выносить в отдельные `kIlRows_89_ad106` / `kIlRows58_89_ad106` под ключом `cc = 890`, **не трогая `kIlRows_89` для 4070/4080/4090**.
   - Типы, не прошедшие бит-в-бит parity в `mmvq_il_parity` (например `IQ4_XS`), оставлять нетронутыми.
7. **Аудит поддвижков на скрытые гейты `minor == 6` / `cc == 86`:**
   - В мультидвижковых репозиториях (Tundra: `strata`, `inkling2`, `nemochonk`, `hy4`) проверяй все поддвижки на жёсткую привязку к `sm_86`. На `sm_89` такие гейты молча отправляют карту в медленный общий путь (пример: в `tundra-inkling` v0.2.0 коммит `318c58b34` открыл compact trunk и `sm_89`-путь — trunk ужался `4,03 → 1,21 ГБ`, а decode вырос `44,2 → 66,8 tok/s`, **+51%**).

## Что откатилось (антипаттерны)

- Пачка экспериментальных флагов `AD102_B6_EXTRA`, `AD102_GDN_COMMIT`, `MMVQ_IL_86Q`, `ATTN_PF`, `UC_SWZ`, `Q8_V70` в дефолтах Ada — бисекция на 247K показала сдвиг траектории и возврат 2-го прохода; держать строго opt-in.
