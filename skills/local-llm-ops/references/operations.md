# Управление и диагностика `llama-swap`

## Версия и первичные источники

Сверь `llama-swap -version`, `-help`, фактические флаги процесса и `GET /api/version`. Ориентируйся на схему из соответствующего tag/commit; `main` может описывать функции новее установленного бинарника.

- [Проект и API](https://github.com/mostlygeek/llama-swap)
- [Пример настроек](https://github.com/mostlygeek/llama-swap/blob/main/docs/config.example.yaml)
- [Схема](https://github.com/mostlygeek/llama-swap/blob/main/config-schema.json)

## Изменение конфигурации

1. Выясни активные `-config`, `-config-dir`, `-watch-config`, службу/задачу и клиентов.
2. Читай только нужные разделы и действующие wrappers. Проверь ID, aliases, profiles/pins, startup hooks, groups/matrix, таймауты и `Host`.
3. Подготовь минимальный diff в отдельном candidate-файле; сохрани комментарии и чужие записи. Тестовый ID не должен менять цель рабочего `assistant` или startup profile.
   - **Добавление, а не перезапись:** для нового рантайма/ветки всегда добавляй отдельный `models.*`, не перезаписывая проверенные профили.
   - **Группа GPU (`routing.router.settings.groups.gpu.members`):** каждый новый GPU-профиль обязательно вписывай в `gpu.members` (учти, что в `config.yaml` это может быть однострочный inline-список `[...]`), иначе `swap: true` не выгрузит предыдущую модель и при переключении случится OOM.
   - **Пути и `description`:** используй абсолютные пути для `logit_bias_ban_file` и конфигов (относительный `../tools/cjk_ban_ids.json` ломается при смене `cwd` на `Tundra/terminal`). В `description` фиксируй назначение, модель/квант, сборку движка, ключевые флаги, фактические скорости по задачам и точные пути.
4. Передавай `${PORT}` одинаково в `cmd`/`proxy`. В PowerShell не раскрывай `${PORT}` при генерации YAML преждевременно.
5. Проверь пути и синтаксис: `llama-swap -config <candidate> -validate` (при fragments — с `-config-dir`). Это не запускает сервер и не доказывает загрузку модели.
6. До замены live-файла проверь его исходный hash, сделай резервную копию, затем примени узкий diff. Не выводи секреты из YAML/diff.
7. Учти reload-семантику: `-watch-config` может перезагрузить процессы немедленно, сбросив KV-кэш.

## Особенности Windows PowerShell 5.1 и SSH-автоматизации

- Не передавай сложные команды с `$_`, `&&`, `||` или многострочный `python -c "..."` через `ssh <host> "..."` в Windows PowerShell 5.1 — записывай `.py`/`.cmd`/`.ps1` файл локально, отправляй через `scp` и запускай по пути.
- `serve_bench.py` (Strata/Tundra) запускай из каталога эксперимента (где лежат `payloads/*.json`), передавай в `--control` каталог `terminal` (а не `server.py`), и проверяй успех по `summary.json` / строкам шагов: при остановке сервера скрипт шлёт `CTRL_BREAK_EVENT`, из-за чего PowerShell-обёртка может вернуть exit code 1 или провалиться в `[DBG]:` даже после успешного прогона.

## Штатные операции API

| Операция | Маршрут | Эффект |
|---|---|---|
| Состояние прокси | `GET /health`, `/api/version` | Не загружает модель |
| Список ID | `GET /v1/models` | Не доказывает готовность |
| Загруженные процессы | `GET /running` | Не доказывает отсутствие активных запросов |
| Активный профиль | `GET /api/profiles` | Чтение pin-маршрутов |
| Выбор профиля | `PUT /api/profiles/active` | Влияет на будущие запросы |
| Выгрузка одного | `POST /api/models/unload/<id>` | Завершает процесс модели |
| Выгрузка всех | `POST /api/models/unload` | Широкий эффект; применять только при явном разрешении |

На Windows lifecycle должен охватывать дерево процессов (`python.exe → strata.exe`, `powershell.exe → llama-server.exe`). При зависшем процессе сначала установи точный executable, PID, parent chain, start time и порт; останавливай только подтверждённое дерево.

## Диагностика по симптомам

- **401:** проверь слой аутентификации (Basic-auth UI и Bearer API могут быть разными); не выводи ключ.
- **403 только через hostname (Strata / Tundra):** проверь заголовок `Host` и `allowed_hosts` / `STRATA_ALLOWED_HOSTS`. Не отключай DNS-rebinding защиту wildcard'ом насовсем.
- **429:** проверь admission limit и очередь клиента (это не всегда нехватка слотов инференса).
- **503 / loading:** смотри runtime log, прогресс загрузки и health timeout. `GET /health` = OK не означает `model ready`.
- **OOM / зависание / падение скорости:** сними VRAM, физическую RAM, Windows commit/pagefile, диск и WDDM/sysmem fallback. Свободная физическая RAM не гарантирует наличие commit. Для `Strata` с крупными MoE ориентир — от 64 ГБ RAM (на 32 ГБ упирается в своп SSD), а на Linux/ZFS с `recordsize 1M` чтение PLE блоками по 4 КБ режет скорость — лечится `--ple-io ram` и переносом на `ext4` ([t.me/Teo_Nex](https://t.me/Teo_Nex)).
- **Постоянные перезагрузки (swap thrashing):** проверь чередующиеся запросы к взаимоисключающим ID, TTL и группы.
- **0% попаданий в KV/prefix-кэш (высокий TTFT на повторах):** сначала убедись, что счётчик вообще отдаётся (различай `0` и `unknown`), затем проверь клиентский префикс на дрейф (`AP-1`–`AP-6`: timestamp/UUID в system prompt, пересортировка `tools`, ломка якорей при compaction, смена `reasoning_effort` посреди диалога `AP-15`) и рантайм:

| Рантайм | Где смотреть KV hit | Типичная причина `0%` или сброса |
|---|---|---|
| `llama-server` | `timings.cache_n`, `prompt_n`, `prompt_ms` | Ветвление мимо снимка на гибридах (`--ctx-checkpoints` / `--cache-ram`); `--cache-type-v q8_0/q4_0` без `--flash-attn on` |
| `vLLM` | `vllm:prefix_cache_hits_total` в `/metrics`; `cached_tokens` в ответе при `--enable-prompt-tokens-details` | Оставлен `--no-enable-prefix-caching`; не включён `--enable-prompt-tokens-details`; гибридный `block_size` (например 832 токена) |
| `SGLang` | `sglang:cached_tokens_total` или `cached_tokens` при `--enable-cache-report` | Включён `--disable-radix-cache` или не передан `--enable-cache-report` |
| `Ollama` | `prompt_eval_cached_count` и падение `prompt_eval_duration` | Смена `options.num_ctx` между запросами перезагружает модель и сбрасывает KV |

Источники по диагностике KV-кэша: [The Prefix & KV Caching Handbook (Часть 2)](https://kvhandbook.tech/ru/chapters/02-engine-kv/index.md) и [audit-prompt-caching](https://github.com/sernote/audit-prompt-caching) (для глубокого аудита агентского клиента/промпта используй `audit-prompt-caching` отдельно).

## Приёмка новой записи

Граница успеха зависит от задачи: подготовка = валидация файлов; подключение = корректный live-маршрут; рабочая модель = реальный completion; полная интеграция = SSE `[DONE]`, tool round-trip, lifecycle unload/reload и целевая нагрузка.
