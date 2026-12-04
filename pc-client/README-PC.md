# 2C23T Control — desktop client

Українською: [README-PC.uk.md](README-PC.uk.md).

Version **0.10.0**. The client has its own version numbers, unrelated to firmware versions. The early builds
`pc-v2026.12.4` and `pc-v2026.12.5` are the same program under its old name, OpenScope-USB-PC.

Desktop client for the **FNIRSI 2C23T HW V0.4** running firmware from the
[OpenScope-2C23T-ua](https://github.com/invanberin/OpenScope-2C23T-ua) fork: u17 (branch `hw-v0.4`) or u2.0
(branch `u2.0`). It does **not** work with the stock firmware.

With upstream firmware without the fork's changes (v2026.12.4, its own CDC protocol) the client runs in a
**limited mode**: multimeter, generator (built-in waveforms, frequency, amplitude, duty cycle, writing an
arbitrary waveform to the disk), virtual keys, and a scope with 300 visible points per channel and settings
in steps (timebase ±, V/div ±); single screenshots via `SHOT` instead of the screen mirror. There is no full
buffer, trigger and channel settings, recipes, live mirror, log or calibration. The device follows the open tab's mode. Tested only against a simulator.

## Features

- **Scope**: the full 2048-point buffer, time and voltage cursors, spectrum (FFT, windows, averaging),
  UART / I2C / SPI decoders, CSV, PNG and PulseView `.sr` export; extra measurements from the whole buffer
  (period, duty cycle, 10–90 % rise and fall, overshoot, AC RMS), channel math (CH1 ± CH2, CH1 × CH2) and XY.
- **Measurement recipes**: ready-made scope setups for common tasks.
- **Multimeter**: reading, graph, CSV logging; min / max / mean / σ; tolerance check with a PC sound.
- **Generator**: waveform, frequency, amplitude, duty cycle; **arbitrary waveform editor** (draw with the
  mouse, ready-made shapes, write the CSV to the device's disk).
- **Screen and keys**: mirror of the device's screen, virtual keys, PNG snapshot; with upstream firmware a
  single screenshot via its `SHOT` command (the device saves `IMG_NN.BMP` to its disk, needs DISK+COM).
- **Log**: device events (keys, modes, USB, calibration).

## Tested on a device

The main tabs (scope, multimeter, generator, mirror, log) worked with firmware u10–u16. **Not tested on a
device**: use with u2.0, cursors, spectrum, decoders, the arbitrary waveform editor, these packaged builds, the limited mode with upstream firmware, the extra
measurements, channel math and XY, the multimeter tolerance check, the `SHOT` screenshot.
Please report what you find:
[how to report](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md#how-to-report).

## Running

**Windows 10/11**: unzip and run `2C23T-Control.exe`. It is not code-signed, so SmartScreen may warn:
"More info" → "Run anyway". No driver is needed (standard USB CDC).

**Linux (x86-64)**: unpack and run:

```sh
chmod +x 2C23T-Control
./2C23T-Control
```

If the port cannot be opened because of permissions: `sudo usermod -aG dialout $USER`, then log out and in.
If it fails to start with an `xcb` error: `sudo apt install libxcb-cursor0`.

**From source** (any OS with Python 3.10+):

```sh
pip install -r requirements.txt   # PyQt6, pyserial; numpy is optional and speeds up the FFT
python openscope_gui.py
```

## Connecting

On the device: Settings → USB → `COM` (recommended) or `DISK+COM`. The port is found by its USB ID
`2E3C:5722` (COM) or `2E3C:5720` (DISK+COM on u2.0). Writing a generator waveform needs the disk: `DISK+COM`
or `DISK`.

Do not open the port with this client and FNIRSI 2C23T Studio (or another upstream tool) at the same time: on
Windows the second one will not connect, on Linux the replies get mixed up. Close one before starting the other.

## Where files go

Logs (`журнали/`), your own recipes (`presets/`) and `openscope_link.log` go next to the program file. If that
folder is not writable: `%LOCALAPPDATA%\2C23T-Control` (Windows) or `~/.local/share/2C23T-Control`
(Linux). Window settings are stored where the OS keeps them (Windows registry, `~/.config/OpenScope` on Linux).

## Scripts

Not part of the packaged program; run them from source: `test_session.py` (guided on-device test session, see
`docs/TESTING.md`), `autotest.py` (tests without probes),
`calibrate_zero.py` (zero calibration), `probe_tests.py` (tests with probes), `scpi_demo.py`.

GPL-3.0, no warranty.
