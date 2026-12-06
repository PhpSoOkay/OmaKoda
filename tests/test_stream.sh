#!/usr/bin/env bash
# Живой тест: стриминг рассуждений в current.json.
set -uo pipefail
CID=$(koda-owl new "Стриминг" | jq -r .id)
CUR="$HOME/.local/share/koda-owl/current.json"
koda-owl current "$CID" >/dev/null
echo "chat: $CID"
koda-owl send "$CID" "${1:-Посчитай сколько файлов в /etc через ls | wc -l, назови число кратко.}" >/dev/null

prev=""
for i in $(seq 1 80); do
  sleep 0.5
  cur=$(jq -r '[.status, (.blocks|length), ([.blocks[].kind]|join(","))]|join(" | ")' "$CUR" 2>/dev/null)
  if [ "$cur" != "$prev" ]; then
    printf 't=%4.1fs  %s\n' "$(echo "$i*0.5" | bc)" "$cur"
    prev="$cur"
  fi
  case "$cur" in idle*|error*) break;; esac
done

echo "=== финальная лента ==="
jq -r '.blocks[] | "\(.kind)\t[\(.state // "-")]\t\((.text // .summary // "") | gsub("\n"; " ") | .[0:60])"' "$CUR"
echo "=== content-блоков должно быть 1 ==="
jq '[.blocks[] | select(.kind=="content")] | length' "$CUR"
