"""Перевірка dmm_stats: одиниці приладу, статистика, допуск."""
import math

import dmm_stats as D

assert D.to_base(5.0, "MV") == (0.005, "В") and D.to_base(5.0, "V") == (5.0, "В")
assert D.to_base(2.2, "KOHM") == (2200.0, "Ом") and D.to_base(1.5, "MOHM") == (1.5e6, "Ом")
assert D.to_base(12.0, "MA") == (0.012, "А") and D.to_base(12.0, "mA") == (0.012, "А")
assert D.to_base(10.0, "NF")[1] == "Ф" and abs(D.to_base(10.0, "NF")[0] - 1e-8) < 1e-20
assert D.to_base(3.0, "WAT") == (3.0, "WAT")

st = D.Stats()
for v in (1.0, 2.0, 3.0, 4.0):
    st.add(v)
assert st.n == 4 and st.min == 1.0 and st.max == 4.0 and abs(st.mean - 2.5) < 1e-12
assert abs(st.sigma() - math.sqrt(5 / 3)) < 1e-12
st.reset()
assert st.n == 0 and st.sigma() == 0.0

tol = D.Tolerance(4.75, 5.25, repeat_s=2.0)
assert tol.check(5.0, 0.0) == (True, False)
assert tol.check(5.3, 0.1) == (False, True)          # вийшов за межі - сигнал
assert tol.check(5.4, 0.5) == (False, False)         # ще поза, але сигнал не частіше ніж раз на 2 с
assert tol.check(5.4, 2.2) == (False, True)
assert tol.check(5.0, 2.3) == (True, False)
assert tol.check(4.0, 2.4) == (False, True)          # новий вихід - сигнал одразу
assert tol.outside == 4 and tol.checked == 6
v, _ = D.to_base(4800.0, "MV")                         # прилад перемкнув межу: 4800 мВ = 4,8 В
assert tol.check(v, 3.0)[0]
print("dmm stats test OK")
