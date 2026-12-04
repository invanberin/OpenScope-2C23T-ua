# -*- mode: python -*-
# Збірка програми для ПК одним файлом: pyinstaller --noconfirm OpenScope-USB-PC.spec
# Результат: dist/OpenScope-USB-PC (Linux) або dist/OpenScope-USB-PC.exe (Windows).
import sys

a = Analysis(
    ["openscope_gui.py"],
    pathex=["."],
    datas=[("presets/бібліотека.json", "presets")],
    hiddenimports=["serial.tools.list_ports"],
    excludes=["tkinter", "PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets", "PyQt6.QtQml", "PyQt6.QtQuick",
              "PyQt6.QtMultimedia", "PyQt6.QtBluetooth", "PyQt6.QtPdf", "PyQt6.Qt3DCore", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="OpenScope-USB-PC",
    console=False,
    upx=False,
    strip=sys.platform.startswith("linux"),
)
