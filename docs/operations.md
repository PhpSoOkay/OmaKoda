# Установка, эксплуатация, отладка

## Требования

- Omalauncher (OWL 24+; проверено на 30) с установленным Linux (Arch Linux ARM в proot)
- Node.js и npm — для установки Koda CLI: `npm i -g @kodadev/koda-cli`
- Koda CLI 2.1.0 в `PATH` (`koda`), авторизованный
- Python 3.8+ (только стандартная библиотека; проверено на 3.14)

Сторонних Python-пакетов приложение не использует: бэкенд работает на stdlib.
Node.js нужен только для установки/обновления Koda CLI, сам OmaKoda его не вызывает.

## Установка

```bash
# Koda CLI (если ещё не установлен) и авторизация
npm i -g @kodadev/koda-cli
koda

git clone https://github.com/PhpSoOkay/OmaKoda.git ~/projects/omaKoda
cd ~/projects/omaKoda

# бэкенд
mkdir -p ~/.local/share/koda-owl ~/.local/bin
cp src/koda_owl.py ~/.local/share/koda-owl/koda-owl
chmod +x ~/.local/share/koda-owl/koda-owl
ln -sf ~/.local/share/koda-owl/koda-owl ~/.local/bin/koda-owl

# OWL-приложение
cp src/koda-chat.owl ~/.config/omalauncher/widgets/

# проверка
koda-owl models
cd ~/.config/omalauncher/widgets && owl-check koda-chat.owl
```

Приложение «koda» появится в drawer. Если лаунчер уже открыт, изменения
подхватятся в течение секунды; иногда нужен перезапуск приложения.

## Обновление

```bash
cd ~/projects/omaKoda && git pull
cp src/koda_owl.py ~/.local/share/koda-owl/koda-owl
cp src/koda-chat.owl ~/.config/omalauncher/widgets/
```

Воркеры, запущенные старой версией, доживут до конца хода — они уже в памяти.
Новые ходы подхватят новый код.

## Проверка после изменений

```bash
# синтаксис
python3 -m py_compile src/koda_owl.py

# OWL компилируется + PNG превью
cd ~/.config/omalauncher/widgets && owl-check koda-chat.owl

# бэкенд отвечает
koda-owl list | jq length
koda-owl models
koda-owl projects
```

Тестовые сценарии в `tests/`:
| Скрипт | Что проверяет |
|---|---|
| `test_send.sh` | отправка и стриминг, блоки в ленте |
| `test_stream.sh` | реальное время: блоки появляются по мере генерации, content ровно один |
| `test_context.sh` | общий контекст дома vs изоляция проекта |
| `test_model.sh` | флаг `-m` реально в командной строке koda |
| `status.sh <id>` | состояние чата, pid, лог, история |
| `preview_menu.sh` | превью меню чата |
| `cleanup.sh` | удалить тестовые чаты/проекты/контекст |

## Диагностика

### Чат «думает» и не отвечает

```bash
tests/status.sh <chat_id>
```
Смотреть: `status` в `view.json`, живой ли pid, `worker.log`.

Типичные причины:
- `koda` не авторизован — в `worker.log` будет ошибка авторизации;
- воркер убит системой (мало памяти: устройство 10 ГБ, свободно бывает ~2 ГБ);
- в `meta.cwd` несуществующая папка — воркер откатывается на `~`.

### Рассуждения не видны

- В ленте только «koda работает…» → бэкенд запущен без `--show-reasoning`
  (флаг обязателен, иначе событий `thought` нет вовсе).
- Рассуждения есть, но с задержкой → OWL читает `viewCmd` (5 с), а не `live`:
  `current.json` не переключён. Проверить: `cat ~/.local/share/koda-owl/current.id`
  и `jq .id ~/.local/share/koda-owl/current.json` — должны совпадать с открытым чатом.
- `owl-send koda-chat.owl set open "<id>"` не вызывает `current` — команда
  `run("koda-owl current ...")` есть только в `onTap` по чату и в `on open first`.

### Ответ разбит на много пузырей

Значит, бэкенд на устройстве старый (до склейки чанков). Проверить:
```bash
koda-owl view <id> | jq '[.blocks[] | select(.kind=="content")] | length'
```
Один ход → один пузырь. Если больше — скопировать свежий `src/koda_owl.py`.
Старые чаты чинятся на чтении через `normalize_blocks()`.

### «▸ …» у чатов без проекта

Поле `project` отсутствовало (старые чаты), а `null != ""` в OWL истинно.
Исправлено на `(c.project ?? "") != ""`; проверить, что установлен свежий `.owl`.

### `owl-check` ругается

- `Row.scroll needs owl 24` → `meta { owl: 24 }`.
- `'fill' isn't a value here` → `fill: width`, а не `width: fill`.
- `file()` с `${...}` в пути → так нельзя, использовать `current.json`.

### Модель не применяется

```bash
koda-owl view <id> | jq .model        # что записано
tests/test_model.sh <id>              # реально ли -m в процессе
```
Если `model` пустой — используется модель по умолчанию из
`~/.config/koda-owl/models.json`.

### Контекст «протух»

```bash
koda-owl context                  # что накопилось дома
koda-owl context "проект"
koda-owl context-clear            # забыть
```

## Ограничения окружения (proot на Android)

- Нет systemd, cron, Docker, модулей ядра.
- Фоновый процесс живёт, пока живо окно терминала; поэтому воркер запускается
  detached (`start_new_session=True`) и переживает `run()`.
- Устройство: 8 CPU, 10 ГБ RAM (свободно ~2-4 ГБ), свап 15 ГБ.
- Arch Linux ARM (aarch64) — x86-бинарники (Koda Desktop) не запускаются.

## Git

Репозиторий: https://github.com/PhpSoOkay/OmaKoda (ветка `main`).
Авторизация: `~/.git-credentials` + `credential.https://github.com.helper = store`
(токен в plaintext, права 600). Формат записи — с фиктивным паролем:
```
https://<token>:x-oauth-basic@github.com
```
Без `:x-oauth-basic` git считает credentials неполными и спрашивает логин заново.
