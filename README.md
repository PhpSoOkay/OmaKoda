# OmaKoda

Чат-приложение для Omalauncher — обёртка над Koda CLI.

**Возможности:**
- Создание и управление чатами
- **Проекты**: чат в домашней папке или в `~/projects/<имя>`; при создании нового проекта папка создаётся автоматически
- **Управление из списка** (долгое нажатие на чат): переименовать inline, удалить чат (с подтверждением), удалить проект (папка уходит в корзину, чаты остаются)
- **Поиск и фильтры** в списке чатов: по названию, проекту, вопросу; фильтры «… отвечает», «! ошибки», «▸ проекты», «⌂ дома»
- **Общий контекст**: у домашних чатов одна общая память, у чатов проекта — своя; агент знает, о чём говорили в других чатах той же области
- **Выбор модели** для каждого чата: кнопка над полем ввода, список из `koda-owl models` плюс своя модель
- **Метрики хода**: время, число шагов, токены — показываются в строке под лентой
- **Сворачивание рассуждений** по умолчанию до 3 строк, тап разворачивает полностью
- **Результат инструментов** виден: тап по строке действия разворачивает `display` (что реально сделал агент)
- **Баннер ошибок**: любая неудачная команда (send, new, model, rename) показывает ошибку в UI
- **Markdown в ответах**: заголовки, **жирный**, *курсив*, `код`, списки и блоки кода оформляются через OWL-`spans`
- Стриминг рассуждений (`thought`) и действий (`tool_request/tool_result`) Koda CLI в реальном времени
- Сохранение истории диалогов
- Передача контекста через `--append-system-prompt`

Агент в проектном чате работает в папке проекта: `pwd`, чтение и правка файлов, git — всё относительно неё.

**Архитектура:**
- `src/koda_owl.py` — Python-бэкенд: CRUD чатов, запуск воркера, стриминг событий в `view.json`
- `src/koda-chat.owl` — OWL-приложение: UI на declarative языке Omalauncher
- Данные: `~/.local/share/koda-owl/chats/<id>/{view.json,history.jsonl}`

**Установка:**

```bash
# Бэкенд
mkdir -p ~/.local/share/koda-owl ~/.local/bin
cp src/koda_owl.py ~/.local/share/koda-owl/koda-owl
chmod +x ~/.local/share/koda-owl/koda-owl
ln -sf ~/.local/share/koda-owl/koda-owl ~/.local/bin/koda-owl

# OWL-приложение
cp src/koda-chat.owl ~/.config/omalauncher/widgets/
```

**Использование:**

CLI:
```bash
koda-owl new "Мой чат"                 # чат в домашней папке
koda-owl new "Вёрстка" "лендинг"       # чат в ~/projects/лендинг (папка создастся)
koda-owl projects                      # папки проектов с числом чатов
koda-owl project-delete "лендинг"      # папка в корзину, чаты остаются дома
koda-owl list
koda-owl send <chat_id> "Привет!"
koda-owl current <chat_id>             # показать ленту (открыть чат)
koda-owl view <chat_id>
koda-owl history <chat_id>
koda-owl rename <chat_id> "Новое имя"
koda-owl delete <chat_id>
koda-owl stop <chat_id>
koda-owl models                        # доступные модели
koda-owl model <chat_id> koda-pro      # модель для чата
koda-owl context                       # общий контекст дома
koda-owl context "лендинг"             # общий контекст проекта
koda-owl context-clear                 # очистить контекст области
```

Корень проектов меняется переменной `KODA_OWL_PROJECTS` (по умолчанию `~/projects`).
Список моделей — `~/.config/koda-owl/models.json`:
```json
{ "models": ["koda-base", "koda-pro"], "default": "koda-base" }
```

**Контекст.** У каждой области (дома или проекта) свой файл `~/.local/share/koda-owl/context/*.jsonl`.
После каждого хода туда пишется пара «вопрос — краткий ответ». При новом вопросе в промпт добавляются
последние 15 ходов других чатов той же области (до 9 КБ) и история текущего чата (20 пар, до 14 КБ).

Имена папок нормализуются: `Мой проект` → `Мой-проект`, слэши и `..` не дают выйти за корень проектов.

OWL-приложение: откроется в app drawer Omalauncher как «koda» с иконкой.

**Требования:**
- Omalauncher (OWL 24+, проверено на 30) с установленным Linux
- Node.js и npm — для установки Koda CLI: `npm i -g @kodadev/koda-cli`
- Koda CLI (`koda` в PATH), авторизованный
- Python 3.8+ — только стандартная библиотека, сторонних пакетов не нужно

**Как это работает:**

1. OWL открывает чат: `run("koda-owl current <id>")` — бэкенд начинает писать ленту этого чата в `~/.local/share/koda-owl/current.json`
2. Отправка сообщения: `run("koda-owl send <id> <text>")` поднимает detached-воркер
3. Воркер запускает `koda -p <text> --append-system-prompt <история> --output-format stream-json --show-reasoning -y`
4. События (`init`, `thought`, `content`, `tool_request`, `tool_result`, `result`) разбираются и с троттлингом 0.25s дописываются в `view.json` и `current.json`; там же копятся `tokens`, `steps` и `elapsed`
5. OWL читает `current.json` через `file()`-источник — он обновляется в момент записи файла, поэтому рассуждения и действия видны в реальном времени
6. Список чатов OWL читает из `index.json` тоже через `file()` — мгновенно, без опроса `cmd`
7. Любая неудачная команда пишет `last_error.json`; OWL читает его через `file()` и показывает баннером (stdout `run()` в OWL не читается)

Каждый ход — отдельный запуск `koda -p`. Контекст передаётся через `--append-system-prompt` (последние 20 пар реплик, до 14 КБ).

**Разбор ленты:**
- `content` — ответ модели: все чанки хода склеиваются в один пузырь, который растёт по мере стриминга; `md_to_spans()` превращает markdown пузыря в `spans` для `Text` (жирный, курсив, инлайн- и блочный код, заголовки, списки, цитаты)
- `thought` — рассуждения: подряд идущие чанки склеиваются, рисуются курсивом без пузыря
- `tool_request`/`tool_result` — действия: одна строка с иконкой статуса (⚙ выполняется / ✓ готово / ✕ ошибка)
- `normalize_blocks()` склеивает соседние `content` при чтении, поэтому чаты, записанные старыми версиями, тоже выглядят корректно

**Документация** (`docs/`):

| Файл | О чём |
|---|---|
| [index.md](docs/index.md) | обзор и с чего начать |
| [architecture.md](docs/architecture.md) | как всё устроено и почему именно так |
| [backend.md](docs/backend.md) | команды, функции и форматы `koda_owl.py` |
| [owl-app.md](docs/owl-app.md) | состояния, источники и разметка `koda-chat.owl` |
| [data-model.md](docs/data-model.md) | где и в каком виде лежат данные |
| [operations.md](docs/operations.md) | установка, обновление, диагностика |
| [findings.md](docs/findings.md) | проверенные ограничения CLI и OWL, исправленные баги |

**Разработка:**

```bash
python3 -m py_compile src/koda_owl.py                            # синтаксис бэкенда
cd ~/.config/omalauncher/widgets && owl-check koda-chat.owl      # OWL компилируется + превью

tests/test_markdown.sh   # markdown → OWL-`spans` (bold, italic, code, заголовки, списки)
tests/test_send.sh       # отправка и появление блоков в ленте
tests/test_stream.sh     # реальное время, ровно один пузырь ответа на ход
tests/test_context.sh    # общий контекст дома vs изоляция проекта
tests/test_model.sh      # флаг -m реально уходит в процесс koda
tests/test_error.sh      # last_error.json + метрики хода (steps/elapsed)
tests/status.sh <id>     # состояние чата, pid, worker.log, история
tests/preview_menu.sh    # PNG-превью меню чата (переименование, удаление)
tests/cleanup.sh         # удалить тестовые чаты, проекты и контекст
```

**Лицензия:** Boost Software License 1.0 (см. LICENSE)
