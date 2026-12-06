# OmaKoda

Чат-приложение для Omalauncher — обёртка над Koda CLI.

**Возможности:**
- Создание и управление чатами
- Стриминг рассуждений (`thought`) и действий (`tool_request/tool_result`) Koda CLI в реальном времени
- Сохранение истории диалогов
- Передача контекста через `--append-system-prompt`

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
koda-owl new "Мой чат"
koda-owl list
koda-owl send <chat_id> "Привет!"
koda-owl view <chat_id>
koda-owl stop <chat_id>
```

OWL-приложение: откроется в app drawer Omalauncher как «koda» с иконкой.

**Требования:**
- Omalauncher (OWL 12+)
- Koda CLI (`koda` в PATH)
- Python 3.8+, стандартная библиотека

**Как это работает:**

1. OWL-приложение через `source cmd(...)` читает `view.json` открытого чата
2. Отправка сообщения: `run("koda-owl send <id> <text>")` поднимает detached-воркер
3. Воркер запускает `koda -p <text> --append-system-prompt <история> --output-format stream-json --show-reasoning -y`
4. События (`init`, `thought`, `content`, `tool_request`, `tool_result`, `result`) разбираются и дописываются в `view.json`
5. OWL через `file()`-источник мгновенно видит изменения и перерисовывает ленту

Каждый ход — отдельный запуск `koda -p`. Контекст передаётся через `--append-system-prompt` (последние 20 пар реплик).

**Лицензия:** Boost Software License 1.0 (см. LICENSE)
