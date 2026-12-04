# Testing and debugging - OpenScope-2C23T-ua

Українською: [TESTING.uk.md](TESTING.uk.md).

For people who want to help find bugs. Statuses below are as of 2026-12-03, on our HW V0.4 unit.

> **Before posting logs or screenshots**, review them: files can contain paths with your user name, port names
> and times.

> **Guided test session (`u2.0` branch).** `pc-client/test_session.py` walks through the test plan for u2.0,
> u17 or plain upstream and asks only for physical actions; the result is a report and a `.zip` for an issue.
> Instructions: [README, "Help test it on a device"](../README.md#help-test-it-on-a-device), plan:
> [TESTING.md on u2.0](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md).

## 1. Autotest `autotest.py` (needs the device)

Checks over USB everything that can be checked without probes and without hands. Requires firmware u14+, USB mode
**COM**, open scope inputs, and the **GUI `openscope_gui.py` closed** (there is one port).

```sh
cd pc-client
python autotest.py            # finds the port itself; or: python autotest.py COM5 / /dev/ttyACM0
```

Takes ~3-4 min. Sections: identification; clock and loop (`DIAG?`); long presses from the PC; settings menu
(9 steps from the PC compared with the device log); multimeter modes from the PC; generator (UP/DOWN, all
waveforms, both languages - with screenshots); averaging and the AVG icon; zero map; full buffer and SCPI; 25
recipes (applied and read back); event log (long passes). At the end the device state is restored, and that is
checked too.

**Result:** in the console and in `pc-client/журнали/автотест-<date-time>/звіт.txt` - lines `ТАК` (yes) / `НІ`
(no) and a summary "N з M перевірок пройдено" (N of M checks passed). The same folder has `нуль-каналів.csv` and
screenshots (worth looking at).

**Known zero "failure".** On u15 the result was 40 of 41: the strict zero check of CH1 at 20 mV/div with an
**open** input failed. On the most sensitive ranges the zero of an open input wanders by a few counts (probably
the floating input). The autotest now checks zero strictly (±1 count) only on 200 mV-10 V/div and reports
20-100 mV/div for information. The shorted-input check (test Є5) has not been done.

**Does not check:** physical keys (presses from the PC bypass the key scanner), probes and signals, USB mode
changes, persistence after power-off, battery without cable.

The autotest has **not been run** on u16 or u17. On u15 and older there is no CONT mode; the autotest marks it as
"firmware before u16".

## 2. Tests without the device

### Firmware host tests (`tests/`)

Needs zig 0.13.0 (`pip install ziglang==0.13.0`). From the repository root:

```sh
python -m ziglang cc -std=c11 -O1 -Isrc -DHW_TARGET_HW40=1 tests/remote.c src/remote.c -lm -o remote_test && ./remote_test
python -m ziglang cc -std=c11 -O1 -Isrc tests/debuglog.c src/debuglog.c -o debuglog_test && ./debuglog_test
python -m ziglang cc -std=c11 -O1 -Isrc -DHW_TARGET_HW40=1 tests/contact_beep.c -o contact_beep && ./contact_beep
```

| Test | What it checks | State |
|---|---|---|
| `tests/remote.c` | COM protocol: all commands and replies | passes |
| `tests/debuglog.c` | event-log ring buffer | passes |
| `tests/contact_beep.c` | continuity beep (u17) on the PC9 burst pattern from a u16 log | passes |
| `tests/dmm.c` (upstream) | DMM frame decoding | passes (the expected command table now has CONT = diode command, as since u16) |
| all host tests (`make test`) | upstream and fork tests, both board layouts | pass with zig (`-UNDEBUG`) and with gcc + `-fsanitize=address,undefined`; GitHub CI runs them with clang on every push |

All host tests at once (`-UNDEBUG` is needed: `zig cc -O2` defines `NDEBUG`, which removes the `assert`s):

```sh
make -k test CLANG="python3 -m ziglang cc" \
  HOST_TEST_FLAGS="-std=c11 -O2 -UNDEBUG -Wall -Wextra -Werror -ffunction-sections -fdata-sections"
```

Full firmware: `tools/build_hw4.sh` - the result must match the release SHA256.

### Client tests (`pc-client/`)

```sh
python test_presets.py        # recipe calculations
python test_link.py           # client protocol against the simulator (Linux only: sim_device.py uses a pseudo-terminal)
```

## 3. Test map

Statuses: **verified**, **partial**, **failed**, **not verified**. IDs are those of our working test map.

### Without probes

| Test | Steps | Expected | Status |
|---|---|---|---|
| А0 | Flash via IAP, Settings → INFO | right version, no white screen, language and USB mode kept | verified (u9) |
| А1 | AVERAGE=16, open input, 200 mV/div AC, level 128 and 119 | noise drops, stable trigger | partial: without trigger averaging does not run (an icon now shows the state) |
| А2 | AVERAGE 4 and 64 triggering on noise | Vpp drops as N grows, no freezes | verified |
| А3 | AVERAGE without trigger, switching N, changing V/div and time/div | no broken frames, averaging restarts | not verified |
| А4 | Generator ARBITRARY without files, both languages | no crashes, "NO FILE" fits the chip | verified |
| А5 | Generator chip texts for all waveforms, both languages | text fits the chips | partial (some Ukrainian waveforms) |
| А6 | Zero map on an open input, all V/div | offset within ±2 counts | verified; before calibration −4…−10 counts, after ±1 on 50 mV-10 V/div (20 mV: see section 1) |
| А7 | CH2 interference with and without the cable | does the ~2 kHz wave disappear without the cable? | not verified |
| А8 | DISK+COM 30 min, then COM 30 min | COM: 0 errors; DISK+COM: error rate | not verified |
| А9 | Switching USB mode while connected | device re-enumerates, COM and disk as expected | not verified |
| А10 | Settings after power-off | all kept | not verified |
| А11 | Battery % and mV while charging and without | without charging % drops to the real value | not verified |
| А12 | Measure a 1.5 V cell with the multimeter (DCV) | stable value - reference for Б3 | not verified |
| А13 | Settings menu keys: physical, with mirror, from PC | 0 skips | replaced by test Д3 |
| В2 / Г1 | `DIAG?`: core clock, `delay_ms(1)`, loop | 192 MHz, 1000 µs | verified (loop only with mirror on) |
| В5 | Full buffer, CSV, .sr | PulseView opens .sr | verified |
| В6 | Generator from the PC | device applies changes | verified |
| В7 | Multimeter graph | graph and statistics | partial |
| В8 | SCPI from a script | correct replies | verified (`:MEAS:VAVG?` added in u11, not re-checked, Г7) |
| В1 / Г2 → Д3 | Skipped items in the settings menu | physical DOWN goes down, UP goes up | failed on u10/u11 → verified on u13 |
| Г3 | Long press ~0.7 s, arrow auto-repeat | works, nothing sticks | not verified |
| Г4 / Г5 | AVG icon does not blink; not shown over menus | yes | not verified |
| Г8 | Auto-sleep on time | yes | not verified |
| Д0 | Event log (`LOG?`) | "firmware START" record | verified |
| Е0 | `autotest.py` on u14 | all checks | verified (38 of 38) |
| Є1 | `calibrate_zero.py` | auto-zero of 9 ranges, ±1 check | verified (45 s) |
| Є2 | `autotest.py` after calibration | zero 50 mV-10 V within ±1 | verified (40 of 41, see section 1) |
| Є3 | Abort calibration with a key | table unchanged (`CAL?`) | not verified |
| Є4 | Zero stability after 15-20 min and on battery | within ±1 | partial: after ~80 min CH1 20-100 mV wandered to −4.4 counts |
| Ж0 / Ж1р | `test_presets.py`; 25 recipes into the device and back | unchanged | verified |
| И0 | Flash u16, INFO | V2026.10.1-U16 | verified |
| И1 | DIODE / CAP / CONT group | three modes in a cycle | partial: from the PC yes; with SELECT not verified; chips not redrawn |
| И2-И7 | Continuity on u16: beep, log, DIODE, resistance limit, from PC, other modes | one beep, no stray beeps | partial: u16 beeps twice per contact (cause found in the log) |

### With probes (all not verified)

| Test | Steps | Expected | Status |
|---|---|---|---|
| Б1 | CH1 x1 probe on the generator, 1 kHz sine, 200 µs/div; AUTO/NORMAL, rising/falling; AVERAGE OFF/16/64 | stable picture, **edge triggering** works | not verified |
| Б2 | Known-amplitude signal on each V/div | Vpp = generator amplitude ± a few % (**scale**) | not verified |
| Б3 | DC, 1.5 V cell, trigger level onto the trace | line and mV label ≈ value from А12 | not verified |
| Б4 | **x10** probe and setting, repeat Б2 | same values as x1 | not verified |
| Б5 | Generator ARBITRARY from `examples/sine.csv` | waveform matches the file | not verified |
| Б6 | Both probes on the generator | same Vpp and phase | not verified |
| Б7 | Vpp/min/max in the client and on the device | match | not verified |
| Є5 | **Zero with a shorted input** (probe tip on its ground), calibration and 20 mV drift | stable within ±1 count | not verified |
| Ж3р | "Buck …" recipes on a real DC-DC converter | ripple within 2-4 divisions, sensible verdict | not verified |

### И8 - u17: continuity, one beep (not verified on a device)

Prerequisite: u17 flashed (INFO = `V2026.10.1-U17`), client on the "Журнал" (log) tab.

1. Multimeter → CONT (SELECT key or from the PC). Leads open: OPEN, silence.
2. Touch the leads together briefly and open them - **5 times**. Each time exactly **one** beep.
3. Close and **hold 2-3 s**: continuous beep, no gaps; after opening it stops within ~0.5 s.
4. In the log (`LOG?`) each contact gives exactly one pair "прозвонка: ПИСК почався (джерело PC9)" (beep started,
   source PC9) / "ПИСК скінчився (джерело PC9), тривав N мс" (beep ended, lasted N ms). Between them there may be
   "почався / скінчився писк мікросхеми (PC9)" records - bursts of the meter IC itself within one beep. Source
   "кадр ≤ 50 Ом" (frame) means PC9 gave no pulses.
5. The same in DIODE mode.

Failure: two beeps for one contact or two "ПИСК почався" events - note the time and keep the log file.

## 4. Known bugs

| Bug | How to reproduce | State |
|---|---|---|
| DISK+COM: link errors ~every 21 s | Settings → USB → DISK+COM, client connected, "Екран і кнопки" tab; watch the status bar ("Збоїв N") and `pc-client/openscope_link.log` | seen on u9; not measured on later builds (test А8) |
| Zero wanders on 20-100 mV/div with an open input | open input, 20 mV/div, a few minutes; `autotest.py` "zero map" section or `SCOPE:ALL?` | CH1 up to ±4 counts; shorted input not verified (Є5) |
| Screen mirror lag ~0.5 s | "Екран і кнопки" tab, live mirror on, press a key on the device | a 150 KB frame takes ~200 ms plus scope requests |
| Battery % too high while charging | Settings → INFO on the cable and 1-2 min after unplugging | 90-91 % at 3903-3917 mV while charging |
| DMM soft-key chips not redrawn after choosing a mode from the PC | "Мультиметр" tab → ПРОЗВОНКА; the group chip on the device is not highlighted | u16; not fixed |
| Continuity beeps twice (u16) | see И2 | fixed in u17, not verified on a device |
| Main-loop pass of ~218 ms twice a second | mirror on, "Журнал" tab, "ЦИКЛ" records | seen in the u16 log; cause not investigated |

## 5. Diagnostics

COM-port commands (full description: [PROTOCOL.md](PROTOCOL.md)); send them from any terminal, `scpi_demo.py`, or
`openscope_link.py` in Python:

| Command | What it gives |
|---|---|
| `VER?` | firmware version (`VER,v2026.10.1-u17`) |
| `STATE?` | mode, overlay (menu / settings), DMM mode, scope display |
| `SETTINGS?` | beep, display, start, sleep, USB, language, averaging |
| `DIAG?` | USB counters (resets, DTR, suspend, timeouts, overflows, errors) + core clock, `delay_ms(1)`, loop |
| `LOG?` | event log (128 records in RAM; read records are removed) |

**Log in the client.** The "Журнал" tab reads `LOG?` continuously and writes everything to
`pc-client/журнали/прилад-<date-time>.log` (button "Тека журналів"). `pc-client/openscope_link.log` records
client link errors. Records are decoded by `describe_log()` in `pc-client/openscope_link.py`; types are listed in
`src/debuglog.h`.

**Decoding DLOG_DMM (type 14, continuity).** Data = event << 20 | value:

| Event | Value | In the log |
|---|---|---|
| 1 | ms since the last IC frame | IC beep started (PC9) |
| 2 | ms since the burst started (0xFFFF - no burst) | frame first showed contact |
| 3 | contact << 16 \| ms since the previous frame | IC frame |
| 4 | burst length, ms | IC beep ended |
| 5 | pulses in the burst | pulses in the burst |
| 6 (u17) | source << 16 (1 PC9, 2 frame) \| ms since the previous beep ended | beep started |
| 7 (u17) | source << 16 \| duration, ms | beep ended |

## 6. Writing a good bug report

Include:
- device revision (HW V0.4?) and the firmware version from Settings → INFO, plus the SHA256 of the file you flashed;
- USB mode (COM / DISK+COM / DISK) and the PC's OS;
- steps to reproduce, what you expected and what happened;
- logs: the file from `pc-client/журнали/прилад-*.log` (or `LOG?` output) and `DIAG?` output;
- a photo or screenshot if useful (PNG button on the "Екран і кнопки" tab).

GitHub Issues has two templates: "Bug report" for a failure and "Test report" for the result of tests from
the map above (successes are useful too). Review logs for personal data before posting.
