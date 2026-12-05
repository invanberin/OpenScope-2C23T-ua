"""Мова інтерфейсу 2C23T Control: українська (рядки в коді) або англійська (словник i18n_en.EN).

tr("текст") повертає англійський переклад, якщо вибрано англійську і переклад є, інакше сам текст. Мову треба
вибрати (init()) до імпорту модулів інтерфейсу: їхні константи перекладаються під час імпорту. Скрипти
(autotest.py, test_session.py) init() не викликають - у них усе лишається українською.

Вибір мови: налаштування ui/lang ("uk" / "en"); змінна оточення OPENSCOPE_LANG важливіша. Якщо мову ще не
вибирали: хто вже користувався програмою (є інші налаштування) - українська, новий користувач - за мовою
системи (українська, якщо система українською, інакше англійська). Перемикання - з наступного запуску.
"""
import os

LANG = "uk"
LANGS = (("uk", "Українська"), ("en", "English"))
_EN = None
SETTINGS = ("OpenScope", "OpenScope-USB-PC")       # ті самі, що в головному вікні


def tr(text):
    if LANG == "uk":
        return text
    return _EN.get(text, text)


def _system_lang():
    try:
        from PyQt6.QtCore import QLocale
        name = QLocale.system().name()
    except Exception:                                # noqa: BLE001
        name = os.environ.get("LANG", "")
    return "uk" if name.lower().startswith("uk") else "en"


def choose(saved, has_other_settings, system):
    """Мова за збереженим вибором, наявністю інших налаштувань і мовою системи (окремо - для перевірки)."""
    if saved in ("uk", "en"):
        return saved
    return "uk" if has_other_settings else system


def init():
    global LANG, _EN
    env = os.environ.get("OPENSCOPE_LANG", "").lower()[:2]
    if env in ("uk", "en"):
        lang = env
    else:
        try:
            from PyQt6.QtCore import QSettings
            st = QSettings(*SETTINGS)
            saved = st.value("ui/lang")
            keys = [k for k in st.allKeys() if k != "ui/lang"]
        except Exception:                            # noqa: BLE001
            saved, keys = None, []
        lang = choose(saved, bool(keys), _system_lang())
    set_lang(lang)
    return LANG


def set_lang(lang):
    global LANG, _EN
    LANG = lang if lang in ("uk", "en") else "uk"
    if LANG == "en" and _EN is None:
        from i18n_en import EN
        _EN = EN


def save_choice(lang):
    from PyQt6.QtCore import QSettings
    QSettings(*SETTINGS).setValue("ui/lang", lang)
