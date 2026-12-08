#!/usr/bin/env python3
"""omaKoda — чат-обёртка над Koda CLI для Omalauncher.

Хранит чаты в ~/.local/share/koda-owl:
  index.json              — список чатов
  current.id              — id чата, открытого в приложении
  current.json            — его лента для мгновенного чтения (file() в OWL)
  chats/<id>/meta.json    — заголовок, даты, cwd
  chats/<id>/view.json    — полная лента блоков
  chats/<id>/history.jsonl— история диалога
  chats/<id>/pid          — pid воркера, пока он работает

Каждый ход — отдельный запуск `koda -p ... --append-system-prompt <история>`.
stdin koda принимает только сообщения type=user, поэтому контекст
передаётся через системный промпт.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

BASE = Path(os.environ.get("KODA_OWL_BASE", str(Path.home() / ".local/share/koda-owl")))
PROJECTS = Path(os.environ.get("KODA_OWL_PROJECTS", str(Path.home() / "projects")))
CONFIG = Path(os.environ.get("KODA_OWL_CONFIG", str(Path.home() / ".config" / "koda-owl")))
KODA = os.environ.get("KODA_OWL_KODA", "koda")
DEFAULT_MODELS = ["koda-base", "koda-pro"]
MAX_VIEW_BLOCKS = 200        # блоков в view.json
LIVE_BLOCKS = 60             # блоков в current.json (его читает OWL)
LIVE_TEXT = 4000             # символов на текстовый блок в current.json
MAX_SPANS = 600              # фрагментов разметки на ответ
HISTORY_PAIRS = 20           # пар реплик в контекст чата
HISTORY_MAX_CHARS = 14000    # общий лимит символов истории чата
SCOPE_TURNS = 15             # чужих ходов в общий контекст области
SCOPE_MAX_CHARS = 9000       # лимит общего контекста области
WRITE_INTERVAL = 0.25        # троттлинг записи, сек

CURRENT_ID = BASE / "current.id"
CURRENT = BASE / "current.json"
LAST_ERROR = BASE / "last_error.json"
CONTEXT = BASE / "context"


# ── утилиты ────────────────────────────────────────────────────────────

def now() -> int:
    return int(time.time())

def ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())

def short(text: str, n: int = 120) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[:n] + "…"

def load_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default

def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    tmp.replace(path)

def report_error(cmd: str, error: str) -> None:
    """Записать ошибку в last_error.json — OWL читает её через file()."""
    save_json(LAST_ERROR, {"ts": now(), "cmd": cmd, "error": short(error, 400)})

def load_lines(path: Path) -> list:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [l for l in f.read().splitlines() if l.strip()]
    except OSError:
        return []

def append_lines(path: Path, items: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

def chat_dir(chat_id: str) -> Path:
    return BASE / "chats" / chat_id

def safe_dirname(name: str) -> str:
    """Имя папки проекта из названия: без путей и опасных символов."""
    name = unicodedata.normalize("NFKC", str(name)).strip()
    name = re.sub(r"[/\\\0:*?\"<>|~\x00-\x1f]", " ", name)
    name = re.sub(r"\s+", "-", name)
    name = name.strip(".- ")[:60]
    if name in ("", ".", ".."):
        return ""
    return name

def project_path(name: str) -> Path | None:
    """Путь проекта по имени; None, если имя недопустимо."""
    safe = safe_dirname(name)
    if not safe:
        return None
    root = PROJECTS.resolve()
    path = (root / safe).resolve()
    # защита от выхода за корень проектов
    if path == root or root not in path.parents:
        return None
    return path

def project_name(path: str) -> str:
    """Имя проекта по cwd: последний компонент под корнем проектов, иначе ""."""
    if not path:
        return ""
    try:
        p = Path(path).expanduser().resolve()
        root = PROJECTS.resolve()
        if p != root and root in p.parents:
            return str(p.relative_to(root)).replace("/", " / ")
    except OSError:
        pass
    return ""


# ── модели ─────────────────────────────────────────────────────────────

def models_config() -> dict:
    cfg = load_json(CONFIG / "models.json", {}) or {}
    models = cfg.get("models")
    if not isinstance(models, list) or not models:
        models = list(DEFAULT_MODELS)
    models = [str(m) for m in models if str(m).strip()]
    default = str(cfg.get("default") or "").strip() or (models[0] if models else "koda-base")
    return {"models": models, "default": default}

def cmd_models() -> list:
    return models_config()["models"]

def effective_model(meta: dict) -> str:
    return (meta.get("model") or "").strip() or models_config()["default"]

def cmd_model(chat_id: str, model: str) -> dict:
    d = chat_dir(chat_id)
    meta = load_json(d / "meta.json")
    if not meta:
        return {"ok": False, "error": "нет такого чата"}
    meta["model"] = model.strip()
    meta["updated"] = now()
    save_json(d / "meta.json", meta)
    _patch_view(chat_id, model=effective_model(meta))
    return {"ok": True, "model": effective_model(meta)}


# ── общий контекст области (дома / проект) ────────────────────────────

def scope_key(meta: dict) -> str:
    proj = (meta.get("project") or "").strip()
    safe = safe_dirname(proj) if proj else ""
    return f"project-{safe}" if safe else "global"

def scope_path(meta: dict) -> Path:
    return CONTEXT / f"{scope_key(meta)}.jsonl"

def scope_block(meta: dict, exclude_chat: str) -> str:
    """Сжатая выжимка прошлых ходов других чатов той же области."""
    records = []
    for line in load_lines(scope_path(meta)):
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("chat") == exclude_chat:
            continue
        if r.get("user") and r.get("assistant"):
            records.append(r)

    parts = []
    for r in records[-SCOPE_TURNS:]:
        title = r.get("title") or "чат"
        user = short(r.get("user", ""), 300)
        assistant = short(r.get("assistant", ""), 500)
        parts.append(f"[{title}] user: {user}\nassistant: {assistant}")

    text = "\n\n".join(parts)
    if len(text) > SCOPE_MAX_CHARS:
        text = "…\n" + text[-SCOPE_MAX_CHARS:]
    return text

def scope_append(meta: dict, chat_id: str, user: str, assistant: str) -> None:
    if not user.strip() or not assistant.strip():
        return
    append_lines(scope_path(meta), [{
        "chat": chat_id,
        "title": meta.get("title", ""),
        "user": user.strip()[:1500],
        "assistant": assistant.strip()[:3000],
        "ts": now(),
    }])

def cmd_context(scope: str = "") -> dict:
    """Содержимое общего контекста: "" — дома, иначе имя проекта."""
    safe = safe_dirname(scope) if scope else ""
    path = CONTEXT / (f"project-{safe}.jsonl" if safe else "global.jsonl")
    records = []
    for line in load_lines(path):
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return {"scope": scope or "global", "path": str(path), "turns": len(records),
            "records": records[-20:]}

def cmd_context_clear(scope: str = "") -> dict:
    safe = safe_dirname(scope) if scope else ""
    path = CONTEXT / (f"project-{safe}.jsonl" if safe else "global.jsonl")
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        return {"cleared": False, "error": str(e)}
    return {"cleared": True, "scope": scope or "global"}


# ── удаление проекта ──────────────────────────────────────────────────

def cmd_project_delete(name: str) -> dict:
    """Папка проекта уходит в корзину; его чаты продолжают жить дома."""
    p = project_path(name)
    if not p or not p.is_dir():
        return {"deleted": False, "error": "нет такого проекта"}
    trash = BASE / "trash" / "projects"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{p.name}-{ts()}"
    try:
        shutil.move(str(p), str(dest))
    except OSError as e:
        return {"deleted": False, "error": str(e)}

    detached = 0
    prefix = str(p) + os.sep
    for item in index_all():
        cwd = str(item.get("cwd") or "")
        if not (cwd == str(p) or cwd.startswith(prefix)):
            continue
        cid = item["id"]
        d = chat_dir(cid)
        meta = load_json(d / "meta.json", {}) or {}
        meta["project"] = ""
        meta["cwd"] = str(Path.home())
        meta["detached"] = p.name
        save_json(d / "meta.json", meta)
        _patch_view(cid, project="", cwd=str(Path.home()))
        index_upsert(cid, project="", cwd=str(Path.home()))
        detached += 1

    return {"deleted": True, "trash": str(dest), "chats": detached}

def cmd_projects() -> list:
    """Существующие папки проектов, свежие сверху, с числом чатов."""
    counts = {}
    for item in index_all():
        proj = item.get("project") or ""
        if proj:
            counts[proj] = counts.get(proj, 0) + 1
    out = []
    try:
        entries = [d for d in PROJECTS.iterdir() if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return out
    for d in entries:
        try:
            mtime = int(d.stat().st_mtime)
        except OSError:
            mtime = 0
        out.append({"name": d.name, "path": str(d),
                    "chats": counts.get(d.name, 0), "updated": mtime})
    out.sort(key=lambda p: -p["updated"])
    return out[:50]

def alive(pid: int) -> bool:
    """Живой ли ещё наш воркер (а не переиспользованный pid)."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        return False
    return "koda_owl.py" in cmdline and "worker" in cmdline

def worker_pid(d: Path) -> int:
    pid = load_json(d / "pid", 0)
    if isinstance(pid, int) and alive(pid):
        return pid
    (d / "pid").unlink(missing_ok=True)
    return 0


# ── нормализация ленты ────────────────────────────────────────────────

def normalize_blocks(blocks: list) -> list:
    """Склеивает соседние content-блоки и выбрасывает пустые.

    Так старые чаты, записанные до склейки чанков, выглядят как один
    пузырь ответа, а не десяток обрывков.
    """
    out = []
    for b in blocks:
        if b.get("kind") == "content":
            text = str(b.get("text", ""))
            if not text.strip():
                continue
            if out and out[-1].get("kind") == "content":
                out[-1] = dict(out[-1])
                out[-1]["text"] = str(out[-1].get("text", "")) + text
                continue
        out.append(dict(b))
    return out


# ── markdown → spans ──────────────────────────────────────────────────
# OWL не умеет рендерить markdown, но у Text есть `spans` — текст по частям,
# где каждая часть со своим стилем (owl 10). Цвет в span — токен темы,
# из JSON его не передать, поэтому используем только темонезависимые
# признаки: bold, italic, font: mono, fontSize.

_MD_INLINE = re.compile(
    r"`[^`\n]+`"                 # инлайн-код
    r"|\*\*[^*\n]+\*\*"          # **жирный**
    r"|__[^_\n]+__"              # __жирный__
    r"|~~[^~\n]+~~"              # ~~зачёркнутый~~
    r"|\*[^*\n]+\*"              # *курсив*
    r"|_[^_\n]+_"                # _курсив_
    r"|\[[^\]\n]+\]\([^)\n]+\)"  # [текст](ссылка)
)


def _span(text: str, style: dict) -> dict:
    """Один фрагмент: text + непустые стилевые атрибуты."""
    s = {"text": text}
    for k in ("bold", "italic", "font", "fontSize", "fontWeight"):
        if style.get(k):
            s[k] = style[k]
    return s


def _inline(text: str, base: dict) -> list:
    """Разбирает инлайн-разметку строки в spans; base — стиль всей строки."""
    out = []
    pos = 0
    for m in _MD_INLINE.finditer(text):
        if m.start() > pos:
            out.append(_span(text[pos:m.start()], base))
        tok = m.group(0)
        if tok.startswith("`"):
            out.append(_span(tok[1:-1], {**base, "font": "mono"}))
        elif tok.startswith("**") or tok.startswith("__"):
            out.append(_span(tok[2:-2], {**base, "bold": True}))
        elif tok.startswith("~~"):
            out.append(_span(tok[2:-2], {**base, "italic": True}))
        elif tok.startswith("["):
            mm = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok)
            label, url = mm.group(1), mm.group(2)
            out.append(_span(label, {**base, "italic": True}))
            if url and url != label:
                out.append(_span(f" ({url})", {**base, "italic": True}))
        else:  # *курсив* или _курсив_
            out.append(_span(tok[1:-1], {**base, "italic": True}))
        pos = m.end()
    if pos < len(text):
        out.append(_span(text[pos:], base))
    return out


def _merge_spans(spans: list) -> list:
    """Склеивает соседние фрагменты с одинаковым стилем — меньше объёма."""
    out = []
    for s in spans:
        if out:
            prev = out[-1]
            if {k: v for k, v in prev.items() if k != "text"} == \
               {k: v for k, v in s.items() if k != "text"}:
                out[-1] = {**prev, "text": prev["text"] + s["text"]}
                continue
        out.append(s)
    return out


def md_to_spans(text: str) -> list:
    """Markdown → spans для OWL. Заголовки, списки, цитаты, код, инлайн."""
    if not str(text).strip():
        return []
    lines = str(text).split("\n")
    spans = []
    in_code = False

    def newline(i):
        if i < len(lines) - 1:
            spans.append(_span("\n", {}))

    for i, ln in enumerate(lines):
        stripped = ln.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            spans.append(_span("  " + ln if ln else " ", {"font": "mono"}))
            newline(i)
            continue

        if stripped == "":
            # OWL не рисует пустую строку из чистых "\n\n": в пустую строку
            # ставим пробел, иначе абзацы слипаются в одну простыню.
            spans.append(_span(" \n", {}))
            continue

        hm = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if hm:
            size = {1: 20, 2: 18, 3: 16}.get(len(hm.group(1)), 15)
            spans += _inline(hm.group(2), {"bold": True, "fontSize": size})
            newline(i)
            continue

        if stripped.startswith(">"):
            spans.append(_span("  ", {}))
            spans += _inline(re.sub(r"^\s*>\s?", "", ln), {"italic": True})
            newline(i)
            continue

        lm = re.match(r"^\s*[-*+]\s+(.*)$", ln)
        if lm:
            spans.append(_span("  • ", {}))
            spans += _inline(lm.group(1), {})
            newline(i)
            continue

        nm = re.match(r"^\s*(\d+\.)\s+(.*)$", ln)
        if nm:
            spans.append(_span("  " + nm.group(1) + " ", {}))
            spans += _inline(nm.group(2), {})
            newline(i)
            continue

        spans += _inline(ln, {})
        newline(i)

    # не более двух пустых строк подряд
    collapsed = []
    blanks = 0
    for s in spans:
        if s["text"] in ("\n", " \n") and len(s) == 1:
            blanks += 1
            if blanks > 2:
                continue
        else:
            blanks = 0
        collapsed.append(s)

    merged = _merge_spans(collapsed)
    return merged[:MAX_SPANS]


def _add_spans(blocks: list) -> list:
    """Для content-блоков прикладывает spans из markdown (не трогая text)."""
    for b in blocks:
        if b.get("kind") == "content" and str(b.get("text", "")).strip():
            spans = md_to_spans(b.get("text", ""))
            if spans:
                b["spans"] = spans
    return blocks


# ── индекс чатов ───────────────────────────────────────────────────────

def index_path() -> Path:
    return BASE / "index.json"

def index_all() -> list:
    idx = load_json(index_path(), [])
    return idx if isinstance(idx, list) else []

def index_upsert(chat_id: str, **fields) -> None:
    items = index_all()
    prev = next((i for i in items if i.get("id") == chat_id), {})
    items = [i for i in items if i.get("id") != chat_id]
    entry = {"id": chat_id, "title": "Чат", "preview": "", "status": "idle", "updated": now()}
    entry.update(prev)
    entry.update(fields)
    entry["updated"] = now()
    items.append(entry)
    items.sort(key=lambda i: i.get("updated", 0), reverse=True)
    save_json(index_path(), items)

def _ensure_project(project: str | None, meta: dict) -> dict | None:
    """Создаёт папку проекта, возвращает cwd или None при ошибке."""
    if not project:
        meta["cwd"] = str(Path.home())
        return None
    p = project_path(project)
    if not p:
        return {"error": f"недопустимое имя проекта: {project}"}
    p.mkdir(parents=True, exist_ok=True)
    meta["cwd"] = str(p)
    return None

def index_remove(chat_id: str) -> None:
    save_json(index_path(), [i for i in index_all() if i.get("id") != chat_id])


# ── мгновенный канал current.json ─────────────────────────────────────

def _compact(view: dict) -> dict:
    """Лента для OWL: последние блоки, тексты укорочены, пустые убраны."""
    v = dict(view)
    blocks = normalize_blocks(view.get("blocks") or [])
    blocks = blocks[-LIVE_BLOCKS:]
    out = []
    for b in blocks:
        b = dict(b)
        for key in ("text", "display", "summary"):
            val = b.get(key)
            if isinstance(val, str) and len(val) > LIVE_TEXT:
                b[key] = val[:LIVE_TEXT] + "…"
        out.append(b)
    v["blocks"] = _add_spans(out)
    return v

def _sync_current(chat_id: str, view: dict) -> None:
    try:
        if CURRENT_ID.exists() and CURRENT_ID.read_text(encoding="utf-8").strip() == chat_id:
            save_json(CURRENT, _compact(view))
    except OSError:
        pass


# ── команды ────────────────────────────────────────────────────────────

def cmd_new(title: str = "", project: str = "") -> dict:
    chat_id = f"{ts()}-{os.urandom(3).hex()}"
    d = chat_dir(chat_id)
    meta = {
        "id": chat_id,
        "title": title.strip() or "Новый чат",
        "created": now(),
        "updated": now(),
        "project": "",
        "cwd": str(Path.home()),
        "model": "",
    }
    err = _ensure_project(project.strip(), meta)
    if err:
        return err
    if meta["cwd"] != str(Path.home()):
        meta["project"] = project_name(meta["cwd"])

    d.mkdir(parents=True, exist_ok=True)
    save_json(d / "meta.json", meta)
    save_json(d / "view.json", {
        "id": chat_id, "title": meta["title"], "project": meta["project"],
        "cwd": meta["cwd"], "model": effective_model(meta),
        "status": "idle", "running": False,
        "updated": now(), "started": 0, "tokens": 0, "turns": 0, "blocks": [],
    })
    (d / "history.jsonl").touch()
    index_upsert(chat_id, title=meta["title"], status="idle",
                 project=meta["project"], cwd=meta["cwd"])
    return meta

def cmd_list() -> list:
    return index_all()

def cmd_current(chat_id: str) -> dict:
    view = cmd_view(chat_id)
    if not view:
        return {"error": "нет такого чата"}
    BASE.mkdir(parents=True, exist_ok=True)
    CURRENT_ID.write_text(chat_id, encoding="utf-8")
    save_json(CURRENT, _compact(view))
    return {"current": chat_id}

def cmd_send(chat_id: str, text: str) -> dict:
    text = text.strip()
    d = chat_dir(chat_id)
    meta = load_json(d / "meta.json")
    if not meta:
        return {"error": "нет такого чата"}
    if not text:
        return {"error": "пустое сообщение"}

    pid = worker_pid(d)
    if pid:
        return {"error": "агент ещё отвечает", "pid": pid}

    # первый вопрос задаёт имя чату
    if meta.get("title") in ("", "Новый чат"):
        meta["title"] = short(text, 60)
        meta["updated"] = now()
        save_json(d / "meta.json", meta)
        index_upsert(chat_id, title=meta["title"], project=meta.get("project", ""), cwd=meta.get("cwd", ""))

    block = {"id": f"u-{ts()}-{os.urandom(2).hex()}", "kind": "user", "text": text, "ts": now()}
    append_lines(d / "history.jsonl", [block])

    view = load_json(d / "view.json", {}) or {}
    blocks = normalize_blocks(view.get("blocks") or [])
    blocks.append(block)
    view.update({
        "id": chat_id, "title": meta["title"], "project": meta.get("project", ""),
        "status": "thinking", "running": True,
        "updated": now(), "started": now(), "steps": 0, "elapsed": 0,
        "blocks": blocks[-MAX_VIEW_BLOCKS:],
    })
    save_json(d / "view.json", view)
    _sync_current(chat_id, view)
    index_upsert(chat_id, status="thinking", preview=short(text, 80),
                 title=meta["title"], project=meta.get("project", ""))

    _spawn_worker(chat_id, d)
    return block

def cmd_stop(chat_id: str) -> dict:
    d = chat_dir(chat_id)
    pid = worker_pid(d)
    if not pid:
        return {"stopped": False}
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except OSError:
        pass
    (d / "pid").unlink(missing_ok=True)
    _patch_view(chat_id, status="idle", running=False)
    index_upsert(chat_id, status="idle")
    return {"stopped": True}

def cmd_delete(chat_id: str) -> dict:
    d = chat_dir(chat_id)
    if not d.exists():
        return {"deleted": False}
    cmd_stop(chat_id)
    shutil.rmtree(d, ignore_errors=True)
    index_remove(chat_id)
    try:
        if CURRENT_ID.exists() and CURRENT_ID.read_text(encoding="utf-8").strip() == chat_id:
            CURRENT_ID.unlink(missing_ok=True)
            CURRENT.unlink(missing_ok=True)
    except OSError:
        pass
    return {"deleted": True}

def cmd_rename(chat_id: str, title: str) -> dict:
    d = chat_dir(chat_id)
    meta = load_json(d / "meta.json")
    if not meta:
        return {"renamed": False}
    meta["title"] = title.strip() or meta["title"]
    save_json(d / "meta.json", meta)
    _patch_view(chat_id, title=meta["title"])
    index_upsert(chat_id, title=meta["title"])
    return {"renamed": True}

def cmd_view(chat_id: str) -> dict:
    view = load_json(chat_dir(chat_id) / "view.json", {}) or {}
    if view:
        # Воркер умер, а running залип — сбрасываем при чтении.
        if view.get("running") and not worker_pid(chat_dir(chat_id)):
            _patch_view(chat_id, status="idle", running=False)
            index_upsert(chat_id, status="idle")
            view["running"] = False
            view["status"] = "idle"
        view["blocks"] = _add_spans(normalize_blocks(view.get("blocks") or []))
        meta = load_json(chat_dir(chat_id) / "meta.json", {}) or {}
        if not view.get("project"):
            view["project"] = meta.get("project", "")
            view["cwd"] = meta.get("cwd", "")
        if not view.get("model"):
            view["model"] = effective_model(meta)
    return view

def cmd_history(chat_id: str) -> list:
    return load_lines(chat_dir(chat_id) / "history.jsonl")


def _patch_view(chat_id: str, **fields) -> None:
    d = chat_dir(chat_id)
    view = load_json(d / "view.json", {}) or {}
    view.update(fields)
    view["updated"] = now()
    save_json(d / "view.json", view)
    _sync_current(chat_id, view)


def _spawn_worker(chat_id: str, d: Path) -> None:
    script = Path(__file__).resolve()
    log = open(d / "worker.log", "ab")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(script), "worker", chat_id],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True, cwd=str(d),
        )
    except OSError as e:
        _patch_view(chat_id, status="error", running=False)
        index_upsert(chat_id, status="error")
        report_error("send", f"не удалось запустить воркер: {e}")
        (d / "worker.log").open("ab").write(f"spawn failed: {e}\n".encode())
        return
    (d / "pid").write_text(str(proc.pid))
    log.close()


# ── воркер: один ход ───────────────────────────────────────────────────

def build_context(d: Path, meta: dict, chat_id: str) -> tuple[str, str, str]:
    """Возвращает (история чата, общий контекст области, текущий вопрос)."""
    msgs = []
    for line in load_lines(d / "history.jsonl"):
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if m.get("kind") in ("user", "assistant") and m.get("text", "").strip():
            msgs.append(m)

    prompt = ""
    if msgs and msgs[-1]["kind"] == "user":
        prompt = msgs[-1]["text"].strip()
        msgs = msgs[:-1]

    # --- история чата ---
    chat_parts = []
    for m in msgs[-HISTORY_PAIRS:]:
        role = "user" if m["kind"] == "user" else "assistant"
        text = m["text"].strip()
        if len(text) > 2000:
            text = text[:2000] + "…"
        chat_parts.append(f"{role}: {text}")
    chat_hist = "\n".join(chat_parts)
    if len(chat_hist) > HISTORY_MAX_CHARS:
        chat_hist = "…\n" + chat_hist[-HISTORY_MAX_CHARS:]

    # --- общий контекст области (другие чаты) ---
    scope = scope_block(meta, chat_id)

    return chat_hist, scope, prompt


class Turn:
    """Один ход диалога: запуск koda, разбор событий, запись в view.json."""

    def __init__(self, chat_id: str):
        self.chat_id = chat_id
        self.d = chat_dir(chat_id)
        self.meta = load_json(self.d / "meta.json", {}) or {}
        self.view = load_json(self.d / "view.json", {}) or {}
        self.view.setdefault("blocks", [])
        self.proc = None
        self.last_write = 0.0
        self.thought_block = None   # текущая мысль (склеиваем подряд идущие)
        self.content_block = None   # единственный пузырь ответа этого хода
        self.tools = {}             # call_id -> блок
        self.assistant_text = []
        self.tokens = 0
        self.turns = 0
        self.steps = 0              # tool-блоков за ход
        self.error = ""

    # запись с троттлингом + мгновенный канал
    def flush(self, force: bool = False) -> None:
        t = time.time()
        if not force and t - self.last_write < WRITE_INTERVAL:
            return
        self.last_write = t
        self.view["blocks"] = self.view["blocks"][-MAX_VIEW_BLOCKS:]
        self.view["updated"] = now()
        self.view["tokens"] = self.tokens
        self.view["turns"] = self.turns
        self.view["steps"] = self.steps
        started = self.view.get("started") or 0
        if started:
            self.view["elapsed"] = now() - started
        save_json(self.d / "view.json", self.view)
        _sync_current(self.chat_id, self.view)

    def add(self, block: dict) -> None:
        self.view["blocks"].append(block)
        self.flush(force=True)

    def status(self, status: str, running: bool) -> None:
        self.view["status"] = status
        self.view["running"] = running
        self.flush(force=True)
        index_upsert(self.chat_id, status=status)

    def run(self) -> None:
        chat_hist, scope_ctx, prompt = build_context(self.d, self.meta, self.chat_id)
        if not prompt:
            self.status("idle", False)
            return

        model = effective_model(self.meta)
        cmd = [KODA, "-p", prompt, "--output-format", "stream-json",
               "--show-reasoning", "-y"]
        if model:
            cmd += ["-m", model]

        # Системный промпт: общий контекст области + история этого чата
        sections = []
        if scope_ctx:
            sections.append("Контекст из других чатов этой области:\n" + scope_ctx)
        if chat_hist:
            sections.append("История этого чата:\n" + chat_hist)
        if sections:
            cmd += ["--append-system-prompt",
                    "\n\n".join(sections) + "\n\nОтветь на последнее сообщение пользователя."]

        cwd = os.path.expanduser(self.meta.get("cwd") or "~")
        if not os.path.isdir(cwd):
            cwd = os.path.expanduser("~")

        try:
            self.proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, cwd=cwd,
            )
        except OSError as e:
            self.add({"id": f"e-{ts()}", "kind": "error", "text": f"не удалось запустить koda: {e}", "ts": now()})
            self.status("error", False)
            return

        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            self.handle(ev)

        code = self.proc.wait()
        if code != 0 and not self.error:
            err = ""
            if self.proc.stderr:
                try:
                    err = self.proc.stderr.read()[-500:]
                except OSError:
                    pass
            self.add({"id": f"e-{ts()}", "kind": "error",
                      "text": f"koda завершился с кодом {code}. {err}".strip(), "ts": now()})
            self.status("error", False)
            return

        text = "".join(self.assistant_text).strip()
        if text:
            append_lines(self.d / "history.jsonl",
                         [{"kind": "assistant", "text": text, "ts": now()}])
            scope_append(self.meta, self.chat_id, prompt, text)
        self.status("idle", False)
        self.flush(force=True)

    def handle(self, ev: dict) -> None:
        etype = ev.get("type")

        if etype == "thought":
            self._thought(ev.get("text", ""))

        elif etype == "content":
            self._content(ev.get("text", ""))

        elif etype == "tool_request":
            self.thought_block = None
            call_id = ev.get("call_id", "")
            name = ev.get("name", "tool")
            args = ev.get("args") or {}
            detail = ""
            for key in ("command", "file_path", "path", "pattern", "query", "prompt"):
                if key in args:
                    detail = str(args[key])
                    break
            block = {
                "id": f"t-{ts()}-{os.urandom(2).hex()}", "kind": "tool",
                "name": name, "summary": short(detail or ", ".join(args)[:80], 110),
                "state": "running", "ts": now(),
            }
            self.tools[call_id] = block
            self.steps += 1
            self.add(block)

        elif etype == "tool_result":
            block = self.tools.get(ev.get("call_id", ""))
            if block is None:
                return
            ok = not ev.get("error")
            block["state"] = "ok" if ok else "err"
            display = ev.get("display") or ev.get("error") or ""
            if display:
                block["display"] = short(display, 200)
            self.flush(force=True)

        elif etype == "result":
            self.turns = ev.get("num_turns", self.turns)
            usage = ev.get("usage") or {}
            for m in (usage.get("models") or {}).values():
                self.tokens = ((m.get("usage") or {}).get("tokens") or {}).get("total", self.tokens)
            if ev.get("is_error"):
                self.error = str(ev.get("error") or "ошибка")
                self.add({"id": f"e-{ts()}", "kind": "error", "text": self.error, "ts": now()})
            self.thought_block = None
            self.flush(force=True)

        elif etype == "notice":
            self.add({"id": f"n-{ts()}", "kind": "notice",
                      "text": ev.get("text", ""), "ts": now()})

    def _thought(self, text: str) -> None:
        """Подряд идущие чанки мысли — один комментарий."""
        blocks = self.view["blocks"]
        if self.thought_block is not None and self.thought_block in blocks:
            self.thought_block["text"] += text
        else:
            self.thought_block = {
                "id": f"th-{ts()}-{os.urandom(2).hex()}",
                "kind": "thought", "text": text, "ts": now(),
            }
            blocks.append(self.thought_block)
        self.flush()

    def _content(self, text: str) -> None:
        """Весь ответ хода — один пузырь, который растёт и держится внизу."""
        self.assistant_text.append(text)
        blocks = self.view["blocks"]
        if self.content_block is None:
            if not text.strip():
                return          # ведущие переводы строк не создают пузырь
            self.content_block = {
                "id": f"c-{ts()}-{os.urandom(2).hex()}",
                "kind": "content", "text": text, "ts": now(),
            }
            blocks.append(self.content_block)
        else:
            self.content_block["text"] += text
            try:
                blocks.remove(self.content_block)
            except ValueError:
                pass
            blocks.append(self.content_block)
        self.flush()


# ── CLI ────────────────────────────────────────────────────────────────

def _emit(cmd: str, result) -> None:
    """Напечатать результат; ошибку продублировать в last_error.json."""
    if isinstance(result, dict) and result.get("error"):
        report_error(cmd, str(result["error"]))
    print(json.dumps(result, ensure_ascii=False))


# Команды и минимальное число argv. Без проверки отсутствующий id чата даёт
# IndexError с трейсбеком (OWL зовёт `view` каждые 5 с и парсит stdout).
NEEDS = {
    "project-delete": (2, "usage: koda-owl project-delete <имя>"),
    "current": (2, "usage: koda-owl current <chat_id>"),
    "send": (3, "usage: koda-owl send <chat_id> <text>"),
    "model": (3, "usage: koda-owl model <chat_id> <модель>"),
    "stop": (2, "usage: koda-owl stop <chat_id>"),
    "delete": (2, "usage: koda-owl delete <chat_id>"),
    "rename": (2, "usage: koda-owl rename <chat_id> [<заголовок>]"),
    "view": (2, "usage: koda-owl view <chat_id>"),
    "history": (2, "usage: koda-owl history <chat_id>"),
    "worker": (2, "usage: koda-owl worker <chat_id>"),
}


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        sys.exit(1)

    cmd = args[0]
    if cmd in NEEDS and len(args) < NEEDS[cmd][0]:
        sys.exit(NEEDS[cmd][1])

    if cmd == "new":
        title = args[1] if len(args) > 1 else ""
        project = args[2] if len(args) > 2 else ""
        _emit(cmd, cmd_new(title, project))
    elif cmd == "list":
        _emit(cmd, cmd_list())
    elif cmd == "projects":
        _emit(cmd, cmd_projects())
    elif cmd == "project-delete":
        _emit(cmd, cmd_project_delete(args[1]))
    elif cmd == "models":
        _emit(cmd, cmd_models())
    elif cmd == "model":
        _emit(cmd, cmd_model(args[1], args[2]))
    elif cmd == "context":
        _emit(cmd, cmd_context(args[1] if len(args) > 1 else ""))
    elif cmd == "context-clear":
        _emit(cmd, cmd_context_clear(args[1] if len(args) > 1 else ""))
    elif cmd == "current":
        _emit(cmd, cmd_current(args[1]))
    elif cmd == "send":
        _emit(cmd, cmd_send(args[1], args[2]))
    elif cmd == "stop":
        _emit(cmd, cmd_stop(args[1]))
    elif cmd == "delete":
        _emit(cmd, cmd_delete(args[1]))
    elif cmd == "rename":
        _emit(cmd, cmd_rename(args[1], args[2] if len(args) > 2 else ""))
    elif cmd == "view":
        _emit(cmd, cmd_view(args[1]))
    elif cmd == "history":
        for line in cmd_history(args[1]):
            print(line)
    elif cmd == "worker":
        Turn(args[1]).run()
    else:
        sys.exit(f"unknown command: {cmd}")


if __name__ == "__main__":
    main()
