#!/usr/bin/env bash
# Проверка: markdown ответов модели превращается в OWL-`spans`
# (жирный, курсив, инлайн-код, заголовки, списки, блоки кода).
# Офлайн-тест: реальный koda не запускается.
set -uo pipefail
src="$(dirname "$(readlink -f "$0")")/../src/koda_owl.py"
fail=0

python3 - "$src" <<'PY' || fail=1
import importlib.util, sys, json
spec = importlib.util.spec_from_file_location("k", sys.argv[1])
k = importlib.util.module_from_spec(spec); spec.loader.exec_module(k)

def styles(spans):
    return [(s.get("bold"), s.get("italic"), s.get("font"), s.get("fontSize"), s["text"]) for s in spans]

def has(spans, text, **want):
    for s in spans:
        if s["text"] == text and all(s.get(k) == v for k, v in want.items()):
            return True
    return False

bad = []

# 1. жирный / курсив / инлайн-код
sp = k.md_to_spans("это **важно** и *тонко*, код `x=1`")
if not has(sp, "важно", bold=True):      bad.append("bold не найден")
if not has(sp, "тонко", italic=True):    bad.append("italic не найден")
if not has(sp, "x=1", font="mono"):      bad.append("inline code не моно")

# 2. заголовок — жирный с увеличенным размером
sp = k.md_to_spans("## Заголовок")
if not has(sp, "Заголовок", bold=True, fontSize=18): bad.append("заголовок не озаглавлен")

# 3. маркированный список — маркер •
sp = k.md_to_spans("- пункт")
if not any("•" in s["text"] for s in sp): bad.append("маркер списка не подставлен")

# 4. блок кода — моноширинный, без строки-маркера ```
sp = k.md_to_spans("```python\nx = 1\n```")
if not has(sp, "  x = 1", font="mono"): bad.append("блок кода не моноширинный")
if any("```" in s["text"] for s in sp): bad.append("маркер ``` не удалён")

# 5. обычный текст без разметки не должен терять содержимое
sp = k.md_to_spans("просто текст без разметки")
if "".join(s["text"] for s in sp).strip() != "просто текст без разметки":
    bad.append("обычный текст исказился")

# 6. content-блок получает spans, другие — нет
blocks = [
    {"kind": "content", "text": "**b**"},
    {"kind": "user", "text": "**не надо**"},
]
out = k._add_spans(blocks)
if not out[0].get("spans"): bad.append("у content нет spans")
if out[1].get("spans"):     bad.append("user-блок не должен получать spans")

# 7. пустой текст — пустой результат
if k.md_to_spans("   ") != []: bad.append("пустой текст дал spans")

# 8. пустая строка между абзацами остаётся видимой: OWL рисует пустую строку
#    только если в ней есть пробел, иначе абзацы слипаются
joined = "".join(s["text"] for s in k.md_to_spans("абзац 1\n\nабзац 2"))
if "\n \n" not in joined: bad.append("пустая строка между абзацами потерялась")

# 9. несколько пустых строк подряд сжимаются
many = "".join(s["text"] for s in k.md_to_spans("a\n\n\n\n\nb"))
if many.count("\n \n") > 1: bad.append("пустые строки не сжались")

if bad:
    print("СБОЙ:\n  " + "\n  ".join(bad)); sys.exit(1)
print("OK: markdown → spans (bold/italic/code/заголовки/списки/блок кода)")
PY

exit "$fail"
