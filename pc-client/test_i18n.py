"""Перевірка перекладу: вибір мови, повнота англійського словника, збіг форматів %s / %d."""
import ast
import os
import re

import i18n
from i18n_en import EN

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = ["openscope_gui.py", "bode_window.py", "arb_editor.py", "theme.py", "openscope_link.py", "presets.py",
           "bus_decode.py", "upstream_link.py", "arb_wave.py", "dmm_stats.py"]

assert i18n.choose("en", True, "uk") == "en" and i18n.choose("uk", False, "en") == "uk"
assert i18n.choose(None, True, "en") == "uk"          # хто вже користувався програмою - українська
assert i18n.choose(None, False, "en") == "en" and i18n.choose(None, False, "uk") == "uk"

# кожен tr("...") у коді має переклад
used = []
for fn in MODULES:
    for n in ast.walk(ast.parse(open(os.path.join(HERE, fn), encoding="utf-8").read())):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "tr" and n.args \
                and isinstance(n.args[0], ast.Constant):          # tr(змінна) - переклад даних, перевірка нижче
            used.append((fn, n.lineno, n.args[0].value))
missing = ["%s:%d %r" % u for u in used if u[2] not in EN]
assert not missing, "немає перекладу:\n" + "\n".join(missing)

# дані, що перекладаються під час показу: вікна й режими спектра, категорії рецептів, одиниці допуску
import dmm_stats  # noqa: E402
import scope_math as SM  # noqa: E402
data = list(SM.WINDOWS) + [SM.WINDOW_HINTS[k] for k in SM.WINDOWS] + SM.MODES + ["Мої", "Інше"]
data += [u for _k, u in list(dmm_stats.UNITS.values()) + list(dmm_stats.LOWER.values())]
assert not [d for d in data if re.search("[А-Яа-яЇїІіЄє]", d) and d not in EN], [d for d in data if d not in EN]

fmt = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdgfxXcr%]")
bad = [k for k, v in EN.items() if sorted(fmt.findall(k)) != sorted(fmt.findall(v))]
assert not bad, "різні формати: %r" % bad[:5]
cyr = re.compile("[А-Яа-яЇїІіЄєҐґ]")
assert not [v for v in EN.values() if cyr.search(v)], "кирилиця в перекладі"

i18n.set_lang("en")
assert i18n.tr("Осцилограф") == "Oscilloscope" and i18n.tr("немає такого") == "немає такого"
i18n.set_lang("uk")
assert i18n.tr("Осцилограф") == "Осцилограф"
print("i18n test OK: %d рядків у коді, %d у словнику" % (len(set(u[2] for u in used)), len(EN)))
