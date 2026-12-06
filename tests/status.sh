#!/usr/bin/env bash
# Диагностика состояния воркера.
CID="${1:?usage: status.sh <chat_id>}"
D="$HOME/.local/share/koda-owl/chats/$CID"
echo "=== view ==="
jq -r '"status=\(.status) running=\(.running) blocks=\(.blocks|length) updated=\(.updated) now=\(now|floor)"' "$D/view.json"
echo "=== pid ==="
if [ -f "$D/pid" ]; then
  PID=$(cat "$D/pid")
  echo "pid=$PID"
  ps -o pid,stat,etime,args -p "$PID" 2>/dev/null || echo "  процесса $PID нет"
  echo "  дети:"
  pgrep -P "$PID" -a 2>/dev/null | head -5 || echo "  нет"
else
  echo "pid-файла нет"
fi
echo "=== koda-процессы ==="
pgrep -af "koda_owl.py|koda --" 2>/dev/null | head -10 || echo "нет"
echo "=== worker.log ==="
tail -20 "$D/worker.log" 2>/dev/null || echo "  лога нет"
echo "=== история ==="
wc -l "$D/history.jsonl" 2>/dev/null
