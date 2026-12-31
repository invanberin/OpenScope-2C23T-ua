# Testing the u2.1 branch

Українською: [TESTING.uk.md](TESTING.uk.md).

Statuses: **verified**, **partial**, **failure**, **not tested**. State as of 2026-12-24.

> **The u2.1 branch has not been run on an instrument yet.** Only what needs no device has been checked:
> firmware host tests, the build and the desktop client's tests. u2.0 got a quick check on an instrument on
> 2026-12-14: it flashes, boots, the menus work, the language switches. Everything marked "not tested" below
> waits for a device — your report helps a lot (see [How to report](#how-to-report)).

## 1. Checked without a device

| What | How | Status |
|---|---|---|
| Upstream and fork host tests (41 programs and `tests/ring_trigger.c`) | `make test` with zig and `-Werror`, for HW4.0 and older boards | pass; separately with gcc and `-fsanitize=address,undefined` |
| Protocol, event log, continuity tests | `tests/remote.c`, `tests/debuglog.c`, `tests/contact_beep.c` | pass |
| Zero calibration via `CAL:ZERO` | `tests/scope_measurements.c`: start codes, before/after, noise, cancel | passes |
| HW4.0 build | `tools/build_hw4.sh` | 245,754 B, fits |
| Older boards (&lt;HW4.0) build | `make release-lt-hw4` on GitHub, 2026-12-26 | **does not fit**: 14,803 B over the 224 KB slot; not part of `make release` |
| Desktop client | `test_link.py` (simulator), `test_presets.py`, `test_u2.py`, `test_scope_math.py`, `test_bus_decode.py`, `test_arb_wave.py`, `test_upstream.py` (upstream firmware simulator), `test_dmm_stats.py`, `test_bode.py`, `test_i18n.py` (translation completeness), `test_wizard.py` (the guided session) | pass |
| Client look | window screenshots with the simulator and synthetic frames (UART 115200, I2C 100 kHz, SPI) | checked by eye |

Running the host tests (Linux, no clang):

```sh
pip install ziglang==0.13.0
make -k test CLANG="python3 -m ziglang cc" \
  HOST_TEST_FLAGS="-std=c11 -O2 -UNDEBUG -Wall -Wextra -Werror -ffunction-sections -fdata-sections"
cd pc-client && for t in test_link test_presets test_u2 test_scope_math test_bus_decode test_arb_wave test_upstream test_dmm_stats test_bode test_i18n test_wizard; do python3 $t.py; done
```

`-UNDEBUG` is needed: `zig cc -O2` defines `NDEBUG` by itself, which removes the tests' `assert`s.

## 2. On-device test plan

Needed: FNIRSI 2C23T **HW V0.4** flashed with u2.1 (`F2C23T-v2026.12.10-u2.1-HW4.0-08007000.bin`, built with `tools/build_hw4.sh`), a USB cable.
For the P tests: a signal source (the built-in generator through a probe into CH1 will do) and, for the
decoders, any board with UART / I2C / SPI (Arduino, a USB-UART adapter, an I2C sensor).

**Easiest: the guided session** `pc-client/test_session.py` (close 2C23T Control first):

```
cd pc-client
python3 test_session.py
```

It asks which firmware is flashed (u2.1, u2.0, u17 or plain upstream) and walks through the tables below. It does and
checks whatever it can by itself: switches modes, sets up the scope and generator, reads the device log (which
tells physical keys from PC key presses and records every continuity beep with its duration, applied USB modes
and restarts), computes measurements and the spectrum from the capture, runs `autotest.py`. The person only does
physical actions (press a key, switch USB, connect a probe, power-cycle) and answers yes/no where something has
to be seen or heard. Any step can be skipped ("п"), the session stopped ("в") and resumed later, also after
reflashing another version. The result is a `журнали/перевірка-<date-time>/` folder with `звіт.md` (a table for
an issue), screenshots, CSV captures, and a `.zip` to attach. To check the upgrade to
u2.1 (U12), run the step "У12-до" on u2.0 before flashing: it saves the settings and the zero table. The wizard itself is tested only against simulators.
The prompts are in Ukrainian.

### Firmware

| # | Steps | Expected | Status |
|---|---|---|---|
| U1 | Flash over IAP, switch on | no white screen; the card at the bottom right of Settings shows `v2026.12.10-u2.1` | not tested |
| U2 | Settings → Language → UA, walk every screen: multimeter (all modes), scope (menus, trigger, Math, FFT, Bode), generator (all waves, sweep), settings, dialogs (reset, backup) | Ukrainian text never overflows cards or keys; ’ is drawn | not tested |
| U3 | Language UA → power off and on | language kept | not tested |
| U4 | Settings → USB: DISK+COM, COM, DISK (2 s between changes) | DISK+COM: disk and port (`2E3C:5720`); COM: port only (`2E3C:5722`, "OpenScope COM"); DISK: disk only (`2E3C:5723`). Re-enumeration ~1.2 s after the last press | not tested |
| U5 | USB mode → power off and on | mode kept | not tested |
| U6 | Settings grid: physical UP/DOWN | the cursor moves the way pressed | not tested |
| U7 | Scope, long `CH1` → Trace averaging 4 / 16 / 64, open input | less noise; `AVG N` in the status bar; without trigger the pill turns amber and the frame is held | not tested |
| U8 | Averaging 64, change V/div, time/div; switch to ROLL, XY, FREE | averaging restarts; off in ROLL / XY / FREE | not tested |
| U9 | Multimeter → continuity: 5 short contacts, then hold 2–3 s | exactly one beep per contact; continuous beep while held | not tested |
| U10 | Inputs to GND, long `AUTO` in the scope | "Baseline saved."; zero on every V/div within ±1 count | not tested |
| U11 | 30 min: client connected, screen mirror, averaging 64 | no hang or reset (~8.6 KB is left for the stack; the code needs up to ~2.5 KB by estimate) | not tested |
| U12 | On u2.0 pick Ukrainian, USB mode COM, averaging 16 and calibrate zero; flash u2.1 | everything is kept, also after changes and a power cycle | not tested |
| U13 | Scope measurements: enable Period, Duty, High, Low, Rise, Fall, AC RMS; window Record / Screen / T1-T2 | values match the instrument's generator; labels fit | not tested |
| U14 | Stop a capture, zoom with LEFT/RIGHT; read the frame with the PC client; run from the PC | the signal period in the client does not change; running drops the zoom | not tested |

### Desktop client and protocol

| # | Steps | Expected | Status |
|---|---|---|---|
| P1 | `openscope_gui.py` in DISK+COM and in COM mode | port picked automatically, "Connected" | not tested |
| P2 | `python autotest.py` (client closed) | report without "НІ" except known ones; averaging checks "ПРОП" (cannot be switched from the PC) | not tested |
| P3 | `python calibrate_zero.py`, inputs open or grounded | before/after for 9 ranges, summary within ±1 count | not tested |
| P4 | Log tab: switch modes, press keys, change USB mode | records for mode, key events, "USB mode applied" | not tested |
| P5 | Client closed — connect FNIRSI 2C23T Studio or another upstream tool | upstream telemetry works as in v2026.12.10 | not tested |
| P6 | Time cursors on a 1 kHz sine: X1 and X2 on adjacent edges | 1/ΔX ≈ 1 kHz | not tested |
| P7 | Spectrum: 1 kHz sine, then square; Hann and flat-top windows | peak at 1 kHz; odd harmonics for the square; flat-top peak amplitude within ±1 % | not tested |
| P8 | UART decoder: USB-UART adapter → CH1, 9600 and 115200 baud, a line of text | text matches; "Auto" finds the rate | not tested |
| P9 | I2C decoder: SCL → CH1, SDA → CH2, any sensor | address and bytes as the board's program sends, ACK | not tested |
| P10 | SPI decoder: SCK → CH1, MOSI → CH2 | bytes as the board's program sends | not tested |
| P11 | Same client with firmware u17 (branch hw-v0.4) | works as before | not tested |
| P12 | USB DISK or DISK+COM; Generator tab → "Редактор довільної форми…": Кардіограма, write as `CARDIO`; on the device Generator → ARBITRARY, pick `CARDIO`, look at the output on CH1 | the disk is found by itself; the device lists the file; the scope shows the drawn shape at the set frequency | not tested |
| P13 | Packaged client from Releases on Windows 10/11 and on Linux: start, connect, Log tab, close | starts without Python; logs and recipes next to the program file | not tested |
| P14 | Device with plain upstream v2026.12.4 firmware (no fork), USB DISK+COM; client: connect, go through the Scope, Multimeter, Generator, Screen and keys tabs | connects in ~3 s, labelled "limited mode"; the device switches mode to match the tab; scope shows 300 points, "Timebase ±" and "V/div ±" change the device's settings; meter reading shown; generator starts and changes frequency; virtual keys work | not tested |
| P15 | Device generator → CH1 (square 1 kHz, duty 25 %), CH2 a sine; "Measurements+"; math CH1 − CH2; XY | period 1 ms, duty ≈25 %, edges shown with "<" on a slow timebase; trace M matches the channel difference; XY draws a figure from both channels | not tested |
| P16 | Multimeter DC V on a steady voltage; "Tolerance" with limits around it, "Sound"; move the voltage outside | small σ; "✔ IN TOLERANCE", then "✘ OUT OF TOLERANCE" and a PC sound; switching between mV and V ranges does not break the check | not tested |
| P17 | Upstream firmware, USB DISK+COM, Screen and keys tab → "Screenshot" | IMG_NN.BMP appears on the device's disk and the client shows it; if it cannot see it, it says where to look | not tested |
| P18 | Frequency response: RC filter 1 kΩ + 100 nF; generator → R and CH1, the R-C node → CH2; Generator → "Frequency response (Bode plot)…", 100 Hz…20 kHz | ~0 dB at low frequencies; −3 dB near 1.59 kHz (±15 %), phase there ≈ −45°; afterwards the generator is off and the scope settings are restored | not tested |
| P19 | "PWM / servo" decoder: the device's generator, square 1 kHz 25 % → CH1 | frequency 1 kHz, duty ≈25 %; with a 50 Hz servo tester - angle near 90° at 1.5 ms | not tested |
| P20 | 1-Wire decoder: DS18B20 (4.7 kΩ pull-up) → CH1, an Arduino reads the temperature; timebase ≤ 100 µs/div | "RESET", "PRESENCE", bytes CC 44 / CC BE; scratchpad CRC "correct" | not tested |
| P21 | "References" → store a frame as R1, change the signal and timebase; "voltage M" cursors with math; cursors in XY | R1 lines up with the live signal in time; the M cursor readout uses the M scale; in XY the cursors read CH1 and CH2 voltage | not tested |
| P22 | Multimeter: "Tolerance" on, record ~30 s, go out of limits, save the CSV | the CSV has an in_tolerance column (1/0), next to it "…-out-of-tolerance.csv" with only the out-of-limit readings | not tested |
| P23 | Window footer → language English, restart; go through the tabs | English interface; labels fit their buttons (except recipe texts - still Ukrainian) | not tested |

## 3. Known limits

- `zig cc` has no `-fsanitize=address,undefined`; locally gcc is used for that, CI uses clang.
- The decoders see one 2048-sample frame on two channels: SPI has no CS line, words are split by clock
  pauses. A bit needs at least 3 samples — look at fast buses with a shorter timebase.
- The older-board (&lt;HW4.0) build is not supported: the image does not fit and there is nothing to test it on.
- With upstream firmware the client runs in a limited mode: the scope gets only 300 visible points per
  channel, and there is no full buffer, scope settings, recipes, screen mirror, log or calibration.

## How to report

Preferably [GitHub Issues](https://github.com/invanberin/OpenScope-2C23T-ua/issues) of this fork, template
"Test report / Звіт про тест" (for the tables above) or "Bug report" (for a failure). Successes help too:
"U4 — verified, all as described" is a report.

Include:
- the test number (U1…, P1…) and the result: yes / no / partly, and what you saw;
- the hardware revision (HW V0.4?), the version from the Settings screen and the SHA256 of the flashed file;
- the USB mode and the PC's OS;
- for a failure: steps to reproduce, the device log (`pc-client/журнали/прилад-*.log` or `LOG?`), `DIAG?`
  output, a photo or screenshot (PNG button on the "Екран і кнопки" tab).

> **Before posting**, review logs and screenshots: they can contain your user name in paths, port names and
> times.

Problems that upstream has without the fork's changes are better reported to
[rosenrot00/OpenScope-2C23T](https://github.com/rosenrot00/OpenScope-2C23T/issues).
