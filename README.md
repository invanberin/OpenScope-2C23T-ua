# OpenScope-2C23T-ua

Community fork of [rosenrot00/OpenScope-2C23T](https://github.com/rosenrot00/OpenScope-2C23T) — open firmware
for the **FNIRSI 2C23T** pocket oscilloscope / multimeter / signal generator — with fixes and additions for
hardware revision **V0.4**, a Ukrainian user interface and a desktop client.

Українською: [README.uk.md](README.uk.md).

## Latest versions

| What | Version | Download | On a device |
|---|---|---|---|
| Firmware, newest | **u2.0** (branch `u2.0`, on upstream v2026.12.4) | [v2026.12.4-u2.0](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/v2026.12.4-u2.0)| quick check 2026-12-14: flashes, boots, menus, language switch; the rest not tested |
| Firmware, last tested | **u16** (branch `hw-v0.4`, on upstream `7dcf996`) | [v2026.10.1-u16](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/v2026.10.1-u16) | tested |
| Firmware | u17 (branch `hw-v0.4`) | [v2026.10.1-u17](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/v2026.10.1-u17) | not tested |
| Desktop client | **2C23T Control 0.11.0** (Windows, Linux) | [pc-v0.11.0](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/pc-v0.11.0) | 0.11.0 not tested; the 0.9.0 build starts on Windows |

All releases: [Releases](https://github.com/invanberin/OpenScope-2C23T-ua/releases).

> **New: branch [`u2.0`](https://github.com/invanberin/OpenScope-2C23T-ua/tree/u2.0)** — the fork's additions
> moved onto upstream release v2026.12.4, plus scope cursors, FFT and UART / I2C / SPI decoders in the desktop
> client. **Only a quick check on a device so far** (2026-12-14: flashes, boots, menus, language switch); test plan and how to report: [docs/TESTING.md on u2.0](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md).

> ## ⚠ Warning
> Flashing custom firmware can leave the instrument unusable. This software comes with **no warranty**
> (see [LICENSE.md](LICENSE.md), GPL-3.0). You flash it at your own risk.
> Only **HW V0.4** has been tested. Builds for other revisions are not provided and not guaranteed.
> Never overwrite the bootloader (`0x08000000`–`0x08006FFF`); this firmware does not touch it.

## Help test it on a device

A script walks you through the [test plan](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md): it sets up the instrument, measures,
reads the device event log and writes a report. You only do the physical actions (press a key, switch USB,
connect a probe, power-cycle) and answer yes/no where something has to be seen or heard. You need Python 3 and a
USB cable; some steps also need a probe, a 1.5 V battery or a USB-UART adapter (those steps can be skipped).
The prompts are in Ukrainian.

1. Flash the instrument ([prebuilt files and flashing steps](https://github.com/invanberin/OpenScope-2C23T-ua/tree/u2.0/prebuilt)), then on the instrument
   Settings → USB → `COM` or `DISK+COM`.
2. Get the `u2.0` branch sources (or the [zip](https://github.com/invanberin/OpenScope-2C23T-ua/archive/refs/heads/u2.0.zip)) and install the dependencies:
   ```sh
   git clone -b u2.0 https://github.com/invanberin/OpenScope-2C23T-ua.git
   cd OpenScope-2C23T-ua/pc-client
   pip install -r requirements.txt
   ```
3. Close 2C23T Control if it is open (it holds the port) and run `python3 test_session.py`
   (on Windows: `python test_session.py`).
4. Pick the flashed firmware and follow the prompts. "п" skips a step, "в" stops; the next run offers to resume,
   also after reflashing u17 or plain upstream. Zero calibration changes the table in the instrument, so the
   script asks first and saves a copy.
5. At the end it prints the path of a `.zip` with the report; attach it to a [new issue](https://github.com/invanberin/OpenScope-2C23T-ua/issues/new) (it holds
   the results table, screenshots and scope captures). Review it first: logs can contain paths with your user
   name and port names.

The script itself is tested only against simulators and has not been run on Windows.

## Differences from upstream

Based on upstream commit `7dcf996` (2026-10-04). **All comparisons below refer to upstream at that commit.**
Upstream has changed a lot since then (151 commits up to `9f5b00f`, release v2026.12.3 of 2026-12-03); where
upstream has since fixed the same problem, the table says so. One commit per topic, see `git log`.

| Area | Change | Verified on a device |
|---|---|---|
| Display | White screen on HW V0.4: LCD reset timing and FPU enable. Fixed in upstream since `aad9b85` (FPU, 2026-11-04) and `151d32d` (LCD reset, 2026-12-02); here we are based on an older version | yes |
| Flash | FPGA bitstreams packed (zero runs), ~90 KB flash freed | yes |
| Language | Ukrainian UI and Cyrillic font (Settings → LANGUAGE) | yes |
| USB | Composite device: mass storage + virtual COM port; Settings → USB: DISK+COM / COM / DISK. Upstream has its own USB CDC port since `1f1b2d8` (2026-11-05) with a different, telemetry-style protocol; the two protocols are not compatible | yes (DISK+COM shows USB errors, see below) |
| PC protocol | Text commands over COM: screen, scope config and data, DMM, keys, diagnostics ([docs/PROTOCOL.md](docs/PROTOCOL.md)) | yes |
| PC protocol | Full 2048-sample buffer, generator control, SCPI subset, event log, version and settings readout | yes |
| Keys | UP/DOWN swapped on HW V0.4 fixed in the settings grid and in remote key names | yes |
| Timing | Real time from the DWT cycle counter (old `delay_ms(1)` was ~750 µs); per-key debounce in ms. Partly addressed in upstream since `a4b33b3` (2026-11-28: elapsed time from DWT and a hardware timer); there `delay_ms` on HW4.0 is still the busy loop | yes |
| Scope | Averaging OFF/4/16/64 with status icon, trigger level line in mV, 26.5 counts/div scale | yes (no probes yet) |
| Calibration | Zero offset auto-calibration of all ranges, table read/write over USB | yes (zero only; scale not yet) |
| Multimeter | Continuity mode (CONT); beep driven by the meter IC output on PC9 | u16: yes, but beeps twice |
| Multimeter | One beep per contact | **u17: not tested on a device** |
| Diagnostics | Event log in RAM (`LOG?`), CPU clock and loop timing (`DIAG?`) | yes |

## Documentation

- [User guide](docs/USER_GUIDE.md) ([українською](docs/USER_GUIDE.uk.md)) - flashing, USB modes, the desktop client, calibration.
- [Testing and debugging](docs/TESTING.md) ([українською](docs/TESTING.uk.md)) - autotest, host tests, test map, known bugs, bug reports.
- [COM protocol](docs/PROTOCOL.md), [hardware notes](docs/HARDWARE.md).

## Hardware

Only **FNIRSI 2C23T HW V0.4** (FPGA Gowin, firmware starts at `0x08007000`). How to tell: the stock firmware
for this revision is 2.1.0 ("GW"). Notes on pins and behaviour: [docs/HARDWARE.md](docs/HARDWARE.md).

## Flashing (IAP)

1. Switch the instrument off. Hold **MENU** and switch it on — a USB disk `FNIRSI IAP` appears.
2. Copy `F2C23T-v2026.10.1-uNN-HW4.0-08007000.bin` from the release (or from the [`prebuilt/`](prebuilt/README.md) folder,
   which also has the u2.0 build, only quick-checked so far) onto that disk.
   On Linux, if the file manager refuses, use `cp <file> "/run/media/$USER/FNIRSI IAP/" && sync`.
3. The screen lights for a second and the instrument switches off. Switch it on with the power key.
4. Check Settings → INFO for the version.

Verify the download first: `sha256sum -c SHA256SUMS`.

## Going back to stock

Flash the manufacturer's firmware the same way (IAP). This repository does **not** include stock firmware;
get it from the manufacturer's website <https://www.fnirsi.com> (support / download section, 2C23T, the version for
your hardware revision). The bootloader is not changed by either firmware.

## Building

```sh
pip install ziglang==0.13.0
tools/build_hw4.sh            # -> build-zig-hw4/F2C23T-<version>-HW4.0-08007000.bin
```

The commit history builds reproducibly: the tip of `main` gives exactly the released u17 image
(MD5 `5fae09112a96ebc6c45ef39aeec2a45f`). Host tests: `tests/remote.c`, `tests/debuglog.c`,
`tests/contact_beep.c` (build commands in each file or in `tools/build_hw4.sh`'s style with `zig cc`).

## Desktop client

`pc-client/` — **2C23T Control**, Python 3 + PyQt6 (Windows and Linux). Ready-made Windows and Linux builds of
the current version (u2.0 branch, also works with u17): [pc-v0.11.0](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/pc-v0.11.0).

```sh
cd pc-client
pip install -r requirements.txt
python openscope_gui.py
```

Set Settings → USB on the instrument to `COM` (recommended) or `DISK+COM`. The port is found
automatically by its USB ID `2E3C:5722`. Tabs: oscilloscope (full buffer, CSV, PNG, PulseView `.sr`
export), measurement recipes, multimeter with graph and CSV recording, generator, screen mirror with
virtual keys, device event log.

Scripts: `test_session.py` (guided on-device test session, `u2.0` branch only, see above), `autotest.py`
(tests without probes, the GUI must be closed), `calibrate_zero.py` (zero
calibration with backup and verification), `probe_tests.py` (semi-automatic tests with probes),
`scpi_demo.py`. Simulator for development: `sim_device.py` (Linux pseudo-terminal).

## Known problems

- USB mode DISK+COM shows periodic USB errors; use COM.
- Battery percentage while charging reads too high.
- The screen mirror on the PC lags by ~0.5 s.
- The instrument draws every third sample without peak detection; fast signals can look slower.
- On a 20 mV/div range with an **open** input the zero drifts by a few counts (probably the floating input).
- A burst of interference appears on CH2 at the start of each capture.
- After selecting a DMM mode from the PC the soft-key chips are not redrawn.
- With the screen mirror running, a main-loop pass takes ~218 ms twice a second.

## Not verified on a device

- Anything that needs probes and a real signal: volt scale on each range, x10 probes, edge triggering,
  generator amplitude, recipes on a real DC-DC converter.
- u17 (single continuity beep) as a whole.
- Hardware revisions other than V0.4.

## License

GPL-3.0, same as upstream ([LICENSE.md](LICENSE.md)). The FPGA bitstreams in `src/fpga_bitstream*.c` come
from upstream; their origin and license are not stated there (see the notes in this fork's release text).
