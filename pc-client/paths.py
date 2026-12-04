"""Де програма бере свої файли і куди пише журнали та рецепти.

- Запуск із вихідників (python openscope_gui.py): усе поруч зі скриптами, як і раніше.
- Зібрана програма (PyInstaller): незмінні файли (бібліотека рецептів, шрифти) - всередині програми;
  журнали й свої рецепти - поруч із файлом програми, а якщо туди писати не можна - у теці користувача
  (Windows: %LOCALAPPDATA%\\2C23T-Control, Linux: ~/.local/share/2C23T-Control).
"""
import os
import shutil
import sys

APP_NAME = "2C23T-Control"                             # назва програми для ПК і її файлів
APP_VERSION = "0.10.0"                                   # власна версія програми (тег pc-v<версія>), не залежить від прошивки
FROZEN = bool(getattr(sys, "frozen", False))
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", SRC_DIR)            # лише читання


def _writable(folder):
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".openscope-write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _user_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, APP_NAME)


def _data_dir():
    if not FROZEN:
        return SRC_DIR
    beside = os.path.dirname(os.path.abspath(sys.executable))
    return beside if _writable(beside) else _user_dir()


DATA_DIR = _data_dir()
LOG_DIR = os.path.join(DATA_DIR, "журнали")
PRESET_DIR = os.path.join(DATA_DIR, "presets")
LINK_LOG = os.path.join(DATA_DIR, "openscope_link.log")
FONT_DIR = os.path.join(RES_DIR, "fonts")


def ensure_presets():
    """У зібраній програмі покласти бібліотеку рецептів у записувану теку (лише якщо її там ще немає)."""
    target = os.path.join(PRESET_DIR, "бібліотека.json")
    source = os.path.join(RES_DIR, "presets", "бібліотека.json")
    if FROZEN and not os.path.exists(target) and os.path.exists(source):
        try:
            os.makedirs(PRESET_DIR, exist_ok=True)
            shutil.copyfile(source, target)
        except OSError:
            pass
    return PRESET_DIR if os.path.exists(target) else os.path.join(RES_DIR, "presets")
