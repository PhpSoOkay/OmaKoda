# Бэкенд `src/koda_owl.py`

Один файл, только стандартная библиотека Python 3.8+ (проверено на 3.14).
Установка: копируется как `~/.local/share/koda-owl/koda-owl` со скидкой
симлинком `~/.local/bin/koda-owl`.

## Константы

| Имя | Значение | Смысл |
|---|---|---|
| `BASE` | `~/.local/share/koda-owl` | все данные; переопределяется `KODA_OWL_BASE` |
| `PROJECTS` | `~/projects` | корень проектов; `KODA_OWL_PROJECTS` |
| `CONFIG` | `~/.config/koda-owl` | настройки; `KODA_OWL_CONFIG` |
| `KODA` | `koda` | бинарь CLI; `KODA_OWL_KODA` |
| `MAX_VIEW_BLOCKS` | 200 | сколько блоков хранить в `view.json` |
| `LIVE_BLOCKS` | 60 | сколько блоков отдавать в `current.json` |
| `LIVE_TEXT` | 4000 | обрезка текста блока в `current.json` |
| `MAX_SPANS` | 600 | фрагментов разметки на один ответ |
| `HISTORY_PAIRS` | 20 | пар реплик текущего чата в контекст |
| `HISTORY_MAX_CHARS` | 14000 | лимит истории чата |
| `SCOPE_TURNS` | 15 | чужих ходов в общий контекст |
| `SCOPE_MAX_CHARS` | 9000 | лимит общего контекста |
| `WRITE_INTERVAL` | 0.25 | троттлинг записи, сек |

## Команды CLI

```
koda-owl new <название> [проект]     создать чат (проект — папка в ~/projects)
koda-owl list                        JSON-массив чатов (свежие сверху)
koda-owl current <chat_id>           сделать чат «открытым» для current.json
koda-owl send <chat_id> <текст>      отправить вопрос, поднять воркер
koda-owl stop <chat_id>              убить воркер чата
koda-owl delete <chat_id>            удалить чат вместе с данными
koda-owl rename <chat_id> <заголовок>
koda-owl view <chat_id>              полная лента (нормализованная)
koda-owl history <chat_id>           JSONL истории
koda-owl projects                    папки проектов с числом чатов
koda-owl project-delete <имя>        папку в корзину, чаты домой
koda-owl models                      список моделей
koda-owl model <chat_id> <модель>    модель для чата
koda-owl context [проект]            общий контекст области
koda-owl context-clear [проект]      очистить контекст области
koda-owl worker <chat_id>            внутреннее: один ход (запускается сам)
```

Все команды печатают JSON через `_emit(cmd, result)`: если в результате есть
поле `error`, оно дополнительно уходит в `last_error.json` — этот файл читает
OWL и показывает ошибку баннером (stdout `run()` в OWL не читается).

Команды с обязательным `<chat_id>` описаны в `NEEDS` (минимум argv + usage):
без этой проверки отсутствующий аргумент давал `IndexError` с трейсбеком в
stdout, а OWL зовёт `view` каждые 5 с и парсит вывод.

## Функции

### Утилиты
- `now()`, `ts()` — Unix-время и метка `YYYYmmdd-HHMMSS`.
- `short(text, n)` — схлопывает пробелы, обрезает с многоточием.
- `load_json/save_json` — атомарная запись через `.tmp` + `replace`
  (важно: OWL может прочитать файл в любой момент; частично записанный JSON
  сломал бы ленту).
- `load_lines/append_lines` — JSONL.
- `report_error(cmd, error)` — пишет `last_error.json` (`{ts, cmd, error}`,
  текст до 400 символов). OWL читает его через `file()` и показывает баннером,
  поэтому ошибка доходит до UI даже у команд, чей stdout `run()` не читает.

### Проекты
- `safe_dirname(name)` — нормализация имени папки: NFKC, замена `/\:*?"<>|~` и
  управляющих символов на пробел, пробелы в `-`, обрезка до 60, отсев `.`/`..`.
  Примеры: `Мой проект` → `Мой-проект`, `../etc` → `etc`, `...` → `""`.
- `project_path(name)` — безопасный абсолютный путь: `resolve()` и проверка, что
  результат внутри `PROJECTS`. Защита от выхода за корень.
- `project_name(path)` — обратная операция: имя проекта по cwd (для `meta.project`).
- `cmd_projects()` — папки в `PROJECTS` (без точек), с числом чатов из индекса,
  свежие сверху, максимум 50.
- `cmd_project_delete(name)` — `shutil.move` папки в
  `BASE/trash/projects/<имя>-<метка>` (не `rmtree`!), затем все чаты с этим cwd
  переводятся на домашнюю папку с полем `detached`.

### Модели
- `models_config()` — читает `~/.config/koda-owl/models.json`
  (`{"models": [...], "default": "..."}`), при отсутствии — `["koda-base","koda-pro"]`.
- `effective_model(meta)` — модель чата или модель по умолчанию.
- `cmd_model(chat_id, model)` — сохраняет выбор в `meta.json`, обновляет `view.json`.

### Контекст области
- `scope_key(meta)` — `global` для домашних чатов, `project-<имя>` для проектных.
- `scope_block(meta, exclude_chat)` — выжимка последних 15 чужих ходов
  (обрезка 300 символов вопроса, 500 ответа, общий лимит 9 КБ).
- `scope_append(...)` — после успешного хода пишет `{chat, title, user, assistant, ts}`.
- `cmd_context(scope)`, `cmd_context_clear(scope)` — просмотр и очистка.

### Воркер и процессы
- `alive(pid)` — проверяет не только `kill(pid, 0)`, но и `/proc/<pid>/cmdline`
  на `koda_owl.py` + `worker`: защита от переиспользованного pid.
- `worker_pid(d)` — живой pid или 0 (заодно чистит протухший `pid`-файл).
- `_spawn_worker(chat_id, d)` — `Popen([python, __file__, "worker", id])` с
  `start_new_session=True`, вывод в `worker.log`, pid в файл.
- `cmd_stop(chat_id)` — `killpg(SIGTERM)` всей группы воркера.

### Лента
- `normalize_blocks(blocks)` — склейка соседних `content`, выброс пустых.
  Работает и на чтении, поэтому старые чаты чинятся без миграции.
- `md_to_spans(text)` — markdown ответа в `spans` для OWL-`Text`: заголовки
  (`bold` + `fontSize`), `**жирный**`, `*курсив*`, `~~зачёркнутый~~`, инлайн- и
  блочный `code` (`font: mono`), списки (`• `, `1. `), цитаты, ссылки
  (`подпись (url)`). Цвета не передаёт — в `spans` это токены темы, их не
  выразить из JSON, поэтому используются только темонезависимые признаки.
  Пустую строку абзаца помечает `" \n"`; `MAX_SPANS` режет разметку длинных
  ответов.
- `_add_spans(blocks)` — навешивает `spans` на `content`-блоки, не трогая `text`
  (старые чаты и откат на обычный текст).
- `_compact(view)` — лента для `current.json`: последние 60 блоков,
  обрезка текстов до 4 КБ.
- `_sync_current(chat_id, view)` — пишет `current.json`, если `current.id`
  совпадает с чатом (иначе открыт другой).

### `class Turn`
Один ход диалога.

- `run()` — сборка контекста, запуск `koda`, цикл по stdout, финализация.
  Команда:
  ```
  koda -p <вопрос> -m <модель> --output-format stream-json --show-reasoning -y
       --append-system-prompt <общий контекст + история чата>
  ```
  `cwd` берётся из `meta.cwd` (папка проекта) с откатом на `~`.
- `handle(ev)` — диспетчер событий:
  | `type` | действие |
  |---|---|
  | `thought` | `_thought()` — склейка в комментарий |
  | `content` | `_content()` — склейка в один пузырь ответа |
  | `tool_request` | блок `tool` со статусом `running`, `steps += 1` |
  | `tool_result` | статус `ok`/`err` + `display` |
  | `result` | токены, число ходов, ошибка при `is_error` |
  | `notice` | блок `notice` |
- `_thought(text)` / `_content(text)` — см. architecture.md, «Склейка».
- `flush(force)` — запись `view.json` + `current.json` с троттлингом; на каждом
  записе обновляет `tokens`, `turns`, `steps` (сколько tool-вызовов в ходе) и
  `elapsed` (секунд от `started`).

## Форматы данных

### `meta.json`
```json
{
  "id": "20261206-171447-d3cb10",
  "title": "Вёрстка главной",
  "created": 1796566487,
  "updated": 1796566487,
  "project": "Мой-лендинг",
  "cwd": "/root/projects/Мой-лендинг",
  "model": "koda-pro",
  "detached": "старое-имя"
}
```
`model: ""` — использовать модель по умолчанию. `detached` появляется, когда
папку проекта удалили, а чат остался.

### `view.json`
```json
{
  "id": "...", "title": "...", "project": "...", "cwd": "...", "model": "koda-pro",
  "status": "thinking|idle|error",
  "running": true,
  "updated": 1796566487, "started": 1796566487,
  "tokens": 7293, "turns": 2, "steps": 5, "elapsed": 41,
  "blocks": [ ... ]
}
```
`steps` — сколько tool-вызовов в текущем ходе, `elapsed` — секунды от `started`.
Оба пишутся на каждом `flush`, поэтому UI показывает прогресс хода, а не только
его итог.

### Блоки
```json
{"id": "u-...",  "kind": "user",    "text": "...", "ts": 0}
{"id": "c-...",  "kind": "content", "text": "...", "ts": 0,
                 "spans": [{"text": "готово: "}, {"text": "важно", "bold": true},
                           {"text": "ls -la", "font": "mono"}]}
{"id": "th-...", "kind": "thought", "text": "...", "ts": 0}
{"id": "t-...",  "kind": "tool",    "name": "run_shell_command",
                 "summary": "ls /etc | wc -l", "state": "running|ok|err",
                 "display": "...", "ts": 0}
{"id": "e-...",  "kind": "error",   "text": "...", "ts": 0}
{"id": "n-...",  "kind": "notice",  "text": "...", "ts": 0}
```

`spans` бывают только у `content` и только в выдаче: в `current.json` их пишет
`_compact`, а в `view.json` на диске их нет — `_add_spans` навешивает их при
чтении. `text` остаётся всегда, поэтому OWL откатывается на обычный текст, если
разметки нет (старые чаты).

### `index.json`
```json
[{"id": "...", "title": "...", "preview": "...", "status": "idle",
  "updated": 0, "project": "...", "cwd": "..."}]
```
Пишется `index_upsert` на любом изменении чата, поэтому OWL читает его через
`file()` — список обновляется мгновенно и без периодического `cmd`.

### `last_error.json`
```json
{"ts": 1796566487, "cmd": "send", "error": "агент ещё отвечает"}
```

### `context/<scope>.jsonl`
```json
{"chat": "...", "title": "...", "user": "...", "assistant": "...", "ts": 0}
```

### `~/.config/koda-owl/models.json`
```json
{"models": ["koda-base", "koda-pro"], "default": "koda-base"}
```

## События Koda CLI (справочно)

Сняты живыми прогонами на CLI 2.1.0:

```json
{"type":"init","session_id":"...","model":"koda-base"}
{"type":"thought","text":"..."}
{"type":"content","text":"..."}
{"type":"tool_request","call_id":"...","name":"run_shell_command","args":{...}}
{"type":"tool_result","call_id":"...","name":"...","error":null,"display":"..."}
{"type":"result","stop_reason":"final","is_error":false,"result":"...",
 "num_turns":1,"duration_ms":43716,"usage":{"models":{...}}}
{"type":"notice","text":"..."}
```

Важно: `thought` приходят **только** с флагом `--show-reasoning`.
