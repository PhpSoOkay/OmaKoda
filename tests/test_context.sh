#!/usr/bin/env bash
# Проверка общего контекста: факт из чата A должен быть известен чату B дома,
# но не чату проекта.
set -uo pipefail
VIEW_DIR="$HOME/.local/share/koda-owl"

wait_idle() { # $1 = chat id
  local d="$VIEW_DIR/chats/$1"
  for _ in $(seq 1 100); do
    sleep 2
    st=$(jq -r .status "$d/view.json" 2>/dev/null)
    [ "$st" = "idle" ] && return 0
    [ "$st" = "error" ] && return 1
  done
  return 1
}

answer() { jq -r '[.blocks[] | select(.kind=="content") | .text] | last // ""' "$VIEW_DIR/chats/$1/view.json" | tr -s '\n' ' ' | cut -c1-160; }

A=$(koda-owl new "Контекст A" | jq -r .id)
koda-owl current "$A" >/dev/null
koda-owl send "$A" "Меня зовут Марк, я делаю проект OmaKoda. Запомни, ответь одним словом: ок." >/dev/null
wait_idle "$A" && echo "A готов: $(answer "$A")"

B=$(koda-owl new "Контекст B" | jq -r .id)
koda-owl current "$B" >/dev/null
koda-owl send "$B" "Как меня зовут и что я делаю? Ответь одной строкой." >/dev/null
wait_idle "$B" && echo "B ответил: $(answer "$B")"

P=$(koda-owl new "Контекст P" "Контекст-проект" | jq -r .id)
koda-owl current "$P" >/dev/null
koda-owl send "$P" "Как меня зовут? Если не знаешь — скажи 'не знаю'. Одной строкой." >/dev/null
wait_idle "$P" && echo "P (проект) ответил: $(answer "$P")"

echo "=== global context ==="
koda-owl context | jq -r '.records[] | "\(.title): \(.user | .[0:50])"'
echo "=== project context ==="
koda-owl context "Контекст-проект" | jq -r '"turns=\(.turns)"'
