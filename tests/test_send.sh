#!/usr/bin/env bash
# Тест бэкенда: отправка сообщения и наблюдение за стримингом.
set -uo pipefail
CID="${1:-$(koda-owl list | jq -r '.[0].id')}"
VIEW="$HOME/.local/share/koda-owl/chats/$CID/view.json"

echo "chat: $CID"
koda-owl send "$CID" "${2:-Сколько файлов в /etc? Посчитай через ls | wc -l и назови число.}"
echo "--- наблюдение ---"
for i in $(seq 1 30); do
  sleep 3
  status=$(jq -r '.status' "$VIEW")
  n=$(jq -r '.blocks | length' "$VIEW")
  echo "t=$((i*3))s status=$status blocks=$n"
  if [ "$status" = "idle" ] || [ "$status" = "error" ]; then break; fi
done
echo "=== блоки ==="
jq -r '.blocks[] | "\(.kind)\t\(.name // "")\t\(.state // "")\t\((.text // .summary // "") | .[0:70])"' "$VIEW"
echo "=== worker.log (хвост) ==="
tail -5 "$HOME/.local/share/koda-owl/chats/$CID/worker.log" 2>/dev/null
echo "=== history ==="
wc -l "$HOME/.local/share/koda-owl/chats/$CID/history.jsonl"
