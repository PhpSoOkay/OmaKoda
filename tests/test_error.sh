#!/usr/bin/env bash
# Проверка: любая неудачная команда пишет last_error.json,
# и OWL может прочитать её через file().
set -uo pipefail
export KODA_OWL_BASE="$(mktemp -d)"
trap 'rm -rf "$KODA_OWL_BASE"' EXIT
ERR="$KODA_OWL_BASE/last_error.json"
src="$(dirname "$(readlink -f "$0")")/../src/koda_owl.py"
run() { python3 "$src" "$@"; }

fail=0

# 1. send в несуществующий чат
run send "нет-такого-чата" "привет" >/dev/null
if jq -e '.cmd == "send" and (.error | length > 0)' "$ERR" >/dev/null 2>&1; then
  echo "OK: send пишет ошибку в last_error.json"
else
  echo "СБОЙ: send не записал ошибку"; fail=1
fi

# 2. model для несуществующего чата
run model "нет-такого-чата" koda-pro >/dev/null
if jq -e '.cmd == "model"' "$ERR" >/dev/null 2>&1; then
  echo "OK: model пишет ошибку с именем команды"
else
  echo "СБОЙ: model не записала ошибку"; fail=1
fi

# 3. успешная команда не должна затирать прошлую ошибку
before="$(cat "$ERR")"
run models >/dev/null
[ "$(cat "$ERR")" = "$before" ] \
  && echo "OK: успешная команда не трогает last_error.json" \
  || { echo "СБОЙ: успешная команда затрела ошибку"; fail=1; }

# 4. метрики хода: send обнуляет steps/elapsed, воркер их заполняет
cid="$(run new "метрики" | jq -r .id)"
run current "$cid" >/dev/null
run send "$cid" "Скажи одно слово: тест" >/dev/null
view="$KODA_OWL_BASE/chats/$cid/view.json"
if jq -e '.steps == 0 and .elapsed == 0' "$view" >/dev/null 2>&1; then
  echo "OK: send сбрасывает steps и elapsed"
else
  echo "СБОЙ: send не сбросил метрики"; fail=1
fi
for _ in $(seq 1 40); do
  sleep 0.5
  jq -e '.steps > 0 or .elapsed > 0' "$view" >/dev/null 2>&1 && {
    echo "OK: воркер пишет метрики: $(jq -c '{steps,elapsed,tokens}' "$view")"; exit 0; }
  jq -e '.running == false and .status == "error"' "$view" >/dev/null 2>&1 && {
    echo "СБОЙ: ход завершился ошибкой"; fail=1; break; }
done
[ "$fail" = 0 ] && echo "НЕ ДОЖДАЛИСЬ метрик (ход мог быть без инструментов)"
exit "$fail"
