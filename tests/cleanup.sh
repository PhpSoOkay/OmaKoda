#!/usr/bin/env bash
# Чистка тестовых чатов/проектов после проверок.
set -uo pipefail
koda-owl list | jq -r '.[] | select(.title | startswith("Контекст")) | .id' | while read -r id; do
  [ -n "$id" ] && koda-owl delete "$id" >/dev/null
done
koda-owl project-delete "Контекст-проект" | jq -c .
koda-owl context-clear | jq -c .
echo "=== осталось ==="
koda-owl list | jq -r '.[].title'
ls ~/projects/
