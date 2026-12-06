#!/usr/bin/env python3
"""omaKoda — чат-обёртка над Koda CLI для Omalauncher.

Хранит чаты в ~/.local/share/koda-owl:
  index.json              — список чатов
  chats/<id>/meta.json    — заголовок, даты, сессия koda
  chats/<id>/view.json    — то, что рисует OWL-приложение (лента блоков)
  chats/<id>/history.jsonl— полная история диалога
  chats/<id>/pid          — pid воркера, пока он работает

Каждый ход — отдельный запуск `koda -p ... --append-system-prompt <история>`.
stdin koda принимает только сообщения type=user, поэтому контекст
передаётся через системный промпт.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(os.environ.get("KODA_OWL_BASE", str(Path.home() / ".local/share/koda-owl")))
KODA = os.environ.get("KODA_OWL_KODA", "koda")
MAX_VIEW_BLOCKS = 200        # блоков в view.json
HISTORY_PAIRS = 20           # пар реплик в контекст
HISTORY_MAX_CHARS = 14000    # общий лимит символов истории
WRITE_INTERVAL = 0.25        # троттлинг записи view.json, сек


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

def alive(pid: int) -> bool:
    """Живой ли это ещё наш воркер (а не переиспользованный pid)."""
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


# ── индекс чатов ───────────────────────────────────────────────────────

def index_path() -> Path:
    return BASE / "index.json"

def index_all() -> list:
    idx = load_json(index_path(), [])
    return idx if isinstance(idx, list) else []

def index_upsert(chat_id: str, **fields) -> None:
    idx = [i for i in index_all() if i.get("id") != chat_id]
    prev = next((i for i in index_all() if i.get("id") == chat_id), {})
    entry = {"id": chat_id, "title": "Чат", "preview": "", "status": "idle", "updated": now()}
    entry.update(prev)
    entry.update(fields)
    entry["updated"] = now()
    idx.append(entry)
    idx.sort(key=lambda i: i.get("updated", 0), reverse=True)
    save_json(index_path(), idx)

def index_remove(chat_id: str) -> None:
    save_json(index_path(), [i for i in index_all() if i.get("id") != chat_id])


# ── команды ────────────────────────────────────────────────────────────

def cmd_new(title: str = "") -> dict:
    chat_id = f"{ts()}-{os.urandom(3).hex()}"
    d = chat_dir(chat_id)
    d.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": chat_id,
        "title": title.strip() or "Новый чат",
        "created": now(),
        "updated": now(),
        "cwd": str(Path.home()),
    }
    save_json(d / "meta.json", meta)
    save_json(d / "view.json", {
        "id": chat_id, "title": meta["title"], "status": "idle", "running": False,
        "updated": now(), "started": 0, "tokens": 0, "turns": 0, "blocks": [],
    })
    (d / "history.jsonl").touch()
    index_upsert(chat_id, title=meta["title"], status="idle")
    return meta

def cmd_list() -> list:
    return index_all()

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
        index_upsert(chat_id, title=meta["title"])

    block = {"id": f"u-{ts()}-{os.urandom(2).hex()}", "kind": "user", "text": text, "ts": now()}
    append_lines(d / "history.jsonl", [block])

    view = load_json(d / "view.json", {}) or {}
    blocks = view.get("blocks", [])
    blocks.append(block)
    view.update({
        "id": chat_id, "title": meta["title"], "status": "thinking", "running": True,
        "updated": now(), "started": now(), "blocks": blocks[-MAX_VIEW_BLOCKS:],
    })
    save_json(d / "view.json", view)
    index_upsert(chat_id, status="thinking", preview=short(text, 80),
                 title=meta["title"])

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
    return load_json(chat_dir(chat_id) / "view.json", {}) or {}

def cmd_history(chat_id: str) -> list:
    return load_lines(chat_dir(chat_id) / "history.jsonl")


def _patch_view(chat_id: str, **fields) -> None:
    d = chat_dir(chat_id)
    view = load_json(d / "view.json", {}) or {}
    view.update(fields)
    view["updated"] = now()
    save_json(d / "view.json", view)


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
        (d / "worker.log").open("ab").write(f"spawn failed: {e}\n".encode())
        return
    (d / "pid").write_text(str(proc.pid))
    log.close()


# ── воркер: один ход ───────────────────────────────────────────────────

def build_context(d: Path) -> tuple[str, str]:
    """Возвращает (история для системного промпта, текущий вопрос)."""
    msgs = []
    for line in load_lines(d / "history.jsonl"):
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if m.get("kind") in ("user", "assistant") and m.get("text", "").strip():
            msgs.append(m)

    current = ""
    if msgs and msgs[-1]["kind"] == "user":
        current = msgs[-1]["text"].strip()
        msgs = msgs[:-1]

    parts = []
    for m in msgs[-(HISTORY_PAIRS * 2):]:
        role = "user" if m["kind"] == "user" else "assistant"
        text = m["text"].strip()
        if len(text) > 2000:
            text = text[:2000] + "…"
        parts.append(f"{role}: {text}")

    hist = "\n".join(parts)
    if len(hist) > HISTORY_MAX_CHARS:
        hist = "…\n" + hist[-HISTORY_MAX_CHARS:]
    return hist, current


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
        self.cur = None          # текущий thought/content блок
        self.tools = {}          # call_id -> блок
        self.assistant_text = []
        self.tokens = 0
        self.turns = 0
        self.error = ""

    # запись view.json с троттлингом
    def flush(self, force: bool = False) -> None:
        t = time.time()
        if not force and t - self.last_write < WRITE_INTERVAL:
            return
        self.last_write = t
        self.view["blocks"] = self.view["blocks"][-MAX_VIEW_BLOCKS:]
        self.view["updated"] = now()
        self.view["tokens"] = self.tokens
        self.view["turns"] = self.turns
        save_json(self.d / "view.json", self.view)

    def add(self, block: dict) -> None:
        self.view["blocks"].append(block)
        self.flush(force=True)

    def status(self, status: str, running: bool) -> None:
        self.view["status"] = status
        self.view["running"] = running
        self.flush(force=True)
        index_upsert(self.chat_id, status=status)

    def run(self) -> None:
        hist, prompt = build_context(self.d)
        if not prompt:
            self.status("idle", False)
            return

        cmd = [KODA, "-p", prompt, "--output-format", "stream-json",
               "--show-reasoning", "-y"]
        if hist:
            cmd += ["--append-system-prompt",
                    "Ниже — предыдущий диалог с пользователем. Продолжи его, "
                    "отвечая на последнее сообщение.\n\n" + hist]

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
        self.status("idle", False)
        self.flush(force=True)

    def handle(self, ev: dict) -> None:
        etype = ev.get("type")

        if etype == "thought":
            self.cur = self._append_stream("thought", ev.get("text", ""))

        elif etype == "content":
            block = self._append_stream("content", ev.get("text", ""))
            self.assistant_text.append(ev.get("text", ""))

        elif etype == "tool_request":
            self.cur = None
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
            self.cur = None
            self.flush(force=True)

        elif etype == "notice":
            self.add({"id": f"n-{ts()}", "kind": "notice",
                      "text": ev.get("text", ""), "ts": now()})

    def _append_stream(self, kind: str, text: str) -> dict:
        """Склеивает чанки одного типа, даже если между ними был другой тип.

        Кода отдаёт ответ мелкими чанками, между которыми попадаются
        thought-события; ответ при этом остаётся одним блоком.
        """
        if self.cur and self.cur.get("kind") == kind:
            self.cur["text"] += text
            self.flush()
            return self.cur
        if kind == "content":
            blocks = self.view.get("blocks", [])
            if blocks and blocks[-1].get("kind") == "content":
                self.cur = blocks[-1]
                self.cur["text"] += text
                self.flush()
                return self.cur
        block = {"id": f"{kind[0]}-{ts()}-{os.urandom(2).hex()}",
                 "kind": kind, "text": text, "ts": now()}
        self.cur = block
        self.add(block)
        return block


# ── CLI ────────────────────────────────────────────────────────────────

def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        sys.exit(1)

    cmd = args[0]

    if cmd == "new":
        print(json.dumps(cmd_new(args[1] if len(args) > 1 else ""), ensure_ascii=False))
    elif cmd == "list":
        print(json.dumps(cmd_list(), ensure_ascii=False))
    elif cmd == "send":
        if len(args) < 3:
            sys.exit("usage: koda-owl send <chat_id> <text>")
        print(json.dumps(cmd_send(args[1], args[2]), ensure_ascii=False))
    elif cmd == "stop":
        print(json.dumps(cmd_stop(args[1]), ensure_ascii=False))
    elif cmd == "delete":
        print(json.dumps(cmd_delete(args[1]), ensure_ascii=False))
    elif cmd == "rename":
        print(json.dumps(cmd_rename(args[1], args[2] if len(args) > 2 else ""), ensure_ascii=False))
    elif cmd == "view":
        print(json.dumps(cmd_view(args[1]), ensure_ascii=False))
    elif cmd == "history":
        for line in cmd_history(args[1]):
            print(line)
    elif cmd == "worker":
        Turn(args[1]).run()
    else:
        sys.exit(f"unknown command: {cmd}")


if __name__ == "__main__":
    main()
