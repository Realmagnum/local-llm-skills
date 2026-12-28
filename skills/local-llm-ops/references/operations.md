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
4. Передавай `${PORT}` одинаково в `cmd`/`proxy`. В PowerShell не раскрывай `${PORT}` при генерации YAML преждевременно.
5. Проверь пути и синтаксис: `llama-swap -config <candidate> -validate` (при fragments — с `-config-dir`). Это не запускает сервер и не доказывает загрузку модели.
6. До замены live-файла проверь его исходный hash, сделай резервную копию, затем примени узкий diff. Не выводи секреты из YAML/diff.
7. Учти reload-семантику: `-watch-config` может перезагрузить процессы немедленно, сбросив KV-кэш.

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
- **OOM / зависание / падение скорости:** сними VRAM, физическую RAM, Windows commit/pagefile, диск и WDDM/sysmem fallback. Свободная физическая RAM не гарантирует наличие commit.
- **Постоянные перезагрузки (swap thrashing):** проверь чередующиеся запросы к взаимоисключающим ID, TTL и группы.

## Приёмка новой записи

Граница успеха зависит от задачи: подготовка = валидация файлов; подключение = корректный live-маршрут; рабочая модель = реальный completion; полная интеграция = SSE `[DONE]`, tool round-trip, lifecycle unload/reload и целевая нагрузка.
