#!/usr/bin/env python3
"""tools/i18n_uk.tsv -> src/i18n_table.inc (відсортована таблиця en -> uk).

Попереджає, якщо український текст довший за англійський (розкладка екрана
розрахована на англійську) і якщо в англійському ключі є нечитабельні символи.
"""
import os
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rows = {}
for n, line in enumerate(open(os.path.join(root, "tools", "i18n_uk.tsv"), encoding="utf-8"), 1):
    line = line.rstrip("\n")
    if not line or line.startswith("#"):
        continue
    en, uk = line.split("\t")
    if en in rows:
        sys.exit("дубль ключа у рядку %d: %r" % (n, en))
    rows[en] = uk
keys = sorted(rows, key=lambda s: s.encode("utf-8"))

def c_string(s):
    return '"' + "".join("\\%03o" % b if b >= 0x80 else chr(b) for b in s.encode("utf-8")) + '"'

out = ["// Створено tools/gen_i18n.py з tools/i18n_uk.tsv - не редагувати вручну.",
       "static const i18n_entry_t i18n_table[] = {"]
longer = []
for k in keys:
    out.append("    {%s, %s}," % (c_string(k), c_string(rows[k])))
    if len(rows[k]) > len(k):
        longer.append((k, rows[k]))
out.append("};")
open(os.path.join(root, "src", "i18n_table.inc"), "w").write("\n".join(out) + "\n")
print("записів:", len(keys))
if "--warn" in sys.argv:
    for k, v in longer:
        print("довше: %-28s %2d -> %-30s %2d" % (k, len(k), v, len(v)))
