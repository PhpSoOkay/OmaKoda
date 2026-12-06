#!/usr/bin/env bash
# Проверка: флаг -m с выбранной моделью реально уходит в процесс koda.
set -uo pipefail
CID="${1:-$(koda-owl list | jq -r '.[0].id')}"
koda-owl model "$CID" koda-pro >/dev/null
koda-owl send "$CID" "Скажи одно слово: тест" >/dev/null
for _ in $(seq 1 20); do
  sleep 0.5
  pid=$(pgrep -f "koda .*-p" | head -1 || true)
  [ -n "${pid:-}" ] || continue
  if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q -- "-m koda-pro"; then
    echo "OK: -m koda-pro найден в командной строке процесса $pid"
    exit 0
  fi
done
echo "НЕ НАЙДЕН флаг -m (процесс мог уже завершиться)"
