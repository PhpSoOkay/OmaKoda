# OmaKoda

Чат-приложение для Omalauncher — обёртка над Koda CLI.

**Возможности:**
- Создание и управление чатами
- **Проекты**: чат в домашней папке или в `~/projects/<имя>`; при создании нового проекта папка создаётся автоматически
- **Управление из списка** (долгое нажатие на чат): переименовать inline, удалить чат, удалить проект (папка уходит в корзину, чаты остаются)
- **Общий контекст**: у домашних чатов одна общая память, у чатов проекта — своя; агент знает, о чём говорили в других чатах той же области
- **Выбор модели** для каждого чата: кнопка над полем ввода, список из `koda-owl models` плюс своя модель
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
koda-owl view <chat_id>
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

Корень проектов меняется переменной `KODA_OWL_PROJECTS` (по умолчанию `~/projects`).

Имена папок нормализуются: `Мой проект` → `Мой-проект`, слэши и `..` не дают выйти за корень проектов.

OWL-приложение: откроется в app drawer Omalauncher как «koda» с иконкой.

**Требования:**
- Omalauncher (OWL 12+)
- Koda CLI (`koda` в PATH)
- Python 3.8+, стандартная библиотека

**Как это работает:**

1. OWL открывает чат: `run("koda-owl current <id>")` — бэкенд начинает писать ленту этого чата в `~/.local/share/koda-owl/current.json`
2. Отправка сообщения: `run("koda-owl send <id> <text>")` поднимает detached-воркер
3. Воркер запускает `koda -p <text> --append-system-prompt <история> --output-format stream-json --show-reasoning -y`
4. События (`init`, `thought`, `content`, `tool_request`, `tool_result`, `result`) разбираются и с троттлингом 0.25s дописываются в `view.json` и `current.json`
5. OWL читает `current.json` через `file()`-источник — он обновляется в момент записи файла, поэтому рассуждения и действия видны в реальном времени

Каждый ход — отдельный запуск `koda -p`. Контекст передаётся через `--append-system-prompt` (последние 20 пар реплик, до 14 КБ).

**Разбор ленты:**
- `content` — ответ модели: все чанки хода склеиваются в один пузырь, который растёт по мере стриминга
- `thought` — рассуждения: подряд идущие чанки склеиваются, рисуются курсивом без пузыря
- `tool_request`/`tool_result` — действия: одна строка с иконкой статуса (⚙ выполняется / ✓ готово / ✕ ошибка)
- `normalize_blocks()` склеивает соседние `content` при чтении, поэтому чаты, записанные старыми версиями, тоже выглядят корректно

**Лицензия:** Boost Software License 1.0 (см. LICENSE)
