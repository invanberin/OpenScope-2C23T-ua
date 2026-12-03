# User guide - OpenScope-2C23T-ua

Українською: [USER_GUIDE.uk.md](USER_GUIDE.uk.md).

This guide covers the firmware on branch `hw-v0.4` (releases u16 and u17) and the desktop client in `pc-client/`.
Anything we have not checked on a device is marked **"not verified"**.

> **⚠ Warning.** Flashing custom firmware can leave the instrument unusable. No warranty (GPL-3.0). Only
> hardware revision **HW V0.4** has been tested. This firmware does not change the bootloader
> (`0x08000000`-`0x08006FFF`); never write anything there yourself either.

## 1. What you need

- **FNIRSI 2C23T, revision HW V0.4.** How to recognise it: the manufacturer ships firmware 2.1.0 (Gowin FPGA)
  for it, and OpenScope for it starts at `0x08007000` (files `…-HW4.0-08007000.bin`). Revisions before V0.4
  (AGM FPGA, `0x08008000`) are **not verified** in this fork and no builds are provided.
- **A USB data cable.**
- **A Linux or Windows PC.** The client is Python 3 + PyQt6. We used it with the device on Ubuntu; use with the
  device on Windows is **not verified** (the code does find `COMx` ports).

Install the client (in `pc-client/`):

```sh
pip install -r requirements.txt        # PyQt6, pyserial
python openscope_gui.py                # python3 on some Linux systems
```

On Ubuntu you can use packages instead: `sudo apt install python3-pyqt6 python3-serial`.

## 2. Flashing

1. Download `F2C23T-v2026.10.1-uNN-HW4.0-08007000.bin` and `SHA256SUMS` from the
   [releases](https://github.com/invanberin/OpenScope-2C23T-ua/releases) and check the file:
   `sha256sum -c SHA256SUMS` (Windows: `certutil -hashfile <file> SHA256` and compare with `SHA256SUMS`).
2. Switch the instrument off. Hold **MENU** and switch it on - a USB disk **"FNIRSI IAP"** appears.
   (We did not record the USB ID of this bootloader disk - **not verified**.)
3. Copy the `.bin` onto that disk. On Linux, if the file manager refuses ("permission"), copy from a terminal:
   `cp <file>.bin "/run/media/$USER/FNIRSI IAP/" && sync`.
4. The screen lights for a second and goes dark - the instrument switches itself off. Switch it on with the
   power key (there is no automatic restart).
5. Check the version: **Settings → INFO** shows `V2026.10.1-U16` or `V2026.10.1-U17`; the client shows it in the
   bottom bar ("FW u16 / u17").

Which one: **u16** is the last build that ran on a device; **u17** is a pre-release, **not verified on a device**
(it fixes the double continuity beep).

### Rollback

- Flash an earlier release (u16, or u15) the same way from the
  [releases](https://github.com/invanberin/OpenScope-2C23T-ua/releases). u15 is not published as a release; it
  can be built from commit `d9067c5` (see the build section of the README).
- To go back to stock, also via IAP. No manufacturer files are included here; get them from the manufacturer's
  website <https://www.fnirsi.com> (support / download section, 2C23T, the version for your revision).
- Neither this firmware nor the stock one changes the bootloader.

## 3. USB modes: DISK+COM, COM, DISK

Change them in **Settings → USB**. According to the code the new mode is applied ~1.2 s after selection and the
device re-enumerates. Switching while connected is **not verified** (test A9).

| Mode | What it does | When to use |
|---|---|---|
| **COM** | only the virtual COM port (USB ID `2E3C:5722`) for the client and scripts | **recommended** with the client |
| **DISK+COM** | mass storage (e.g. CSV files for the generator) and the COM port together | when you need both; see the known problem below |
| **DISK** | mass storage only | copying files without the client |

**Known DISK+COM problem:** on u9 the link in DISK+COM mode dropped periodically, roughly every 21 s. The cause
is unknown; the long test A8 (30 min per mode) has **not been run** yet. Use COM with the client.

## 4. Connecting the client

- **Port:** the client and the scripts find the device by USB ID `2E3C:5722`. On Linux it is `/dev/ttyACM0`
  (or `ttyACM1`…), on Windows `COMx` (standard driver, installs itself). The port list and the "Connect" button
  are in the **bottom bar** of the window; ⟳ refreshes the list.
- **Linux permissions:** your user must be in the `dialout` group: `sudo usermod -aG dialout $USER`, then log out
  and back in. We did not write udev rules - whether other distributions need them is **not verified**.
- **Typical problems:**
  - no port in the list - the device is in DISK mode (section 3) or the cable is charge-only;
  - "port busy" for a few seconds after plugging in - on Ubuntu ModemManager probes new devices; wait;
  - "port busy" all the time - another program holds the port (e.g. a running `autotest.py` or a second client);
    on Windows only one program can open a COM port;
  - connected but no waveform - the instrument must be in oscilloscope mode (Y-T, not ROLL) and running.

## 5. Client tabs

The screenshots below were taken **with the simulator** (`sim_device.py`), not a real instrument: signals and the
device screen in them are placeholders. The interface itself is in Ukrainian.

### Oscilloscope ("Осцилограф")
![Oscilloscope (simulator)](img/01_oscilloscope.png)

12×8-division display, settings line above it, measurement tiles (Vpp, frequency, mean, min, max) per channel.
Right side: measurement recipe, timebase and trigger, channels (1X/10X probe, DC/AC, V/div, Y position) and
**export**: CSV, PNG, PulseView (`.sr`, opens in PulseView 0.4.2 - verified) and a folder button. "Весь буфер
(2048)" shows the whole capture instead of the device's screen window. "Старт / Стоп" is the device's OK key.
Without a connection a hint is shown:

![Not connected (simulator)](img/00_not_connected.png)

### Measurement recipes ("Рецепти вимірювань")
![Recipes (simulator)](img/02_recipes.png)

25 recipes in 7 categories: description, what to connect where, parameters (voltage, switching frequency,
allowed ripple…), computed instrument settings, tips and what is checked. "Застосувати до приладу" switches the
device to the oscilloscope and applies the settings; the Oscilloscope tab then shows a live ✔/✘ verdict. Your
own recipes are stored in `pc-client/presets/`. Whether the recipes match real circuits (e.g. a DC-DC converter)
is **not verified** with probes.

### Multimeter ("Мультиметр")
![Multimeter (simulator)](img/03_multimeter.png)

Large mode buttons (AUTO, DC V, AC V, Ω, DIODE, CAPACITANCE, LIVE, CONTINUITY), reading, statistics, relative
mode, a 5-minute graph. **Recording:** "Почати запис" / "Зупинити" record every reading (date and time, seconds,
value, unit, mode); "Зберегти запис у CSV…" saves that recording.

### Generator ("Генератор")
![Generator (simulator)](img/04_generator.png)

Waveforms (the list comes from the device), preview, frequency 1 Hz-2 MHz, amplitude 0.1-3.3 V, duty (only RECT,
TRIANGLE, SINK PLS), output button. Changes are sent immediately. In multimeter mode the device itself turns the
generator off.

### Screen and keys ("Екран і кнопки")
![Screen and keys (simulator)](img/05_screen_and_keys.png)

Mirror of the device screen (≈2 frames/s, ≈0.5 s lag), PNG button, virtual keys laid out like the case.
**Shift + click = long press.** PC keyboard on this tab: arrows, Enter = OK, M or Esc = MENU, A = AUTO, S = SAVE,
1 / 2 = CH1 / CH2, F1-F4 = MOVE, SELECT, TRIGGER, PRM; Shift + key = long press. The power key cannot be pressed
from the PC. The "Діагностика" block shows the core clock, `delay_ms(1)` and loop timing (`DIAG?`).

### Event log ("Журнал")
![Event log (simulator)](img/06_event_log.png)

Device event log (keys, menus, modes, USB, battery, calibration, continuity) with coloured tags. It is written
to `pc-client/журнали/прилад-<date-time>.log`; "Тека журналів" opens the folder.

## 6. Zero calibration

**What it does.** `CAL:ZERO` (u15+) calibrates the zero offset of both channels on all 9 ranges (20 mV-10 V/div):
per range an 8-frame mean, a measured offset-DAC slope, refinement until |mean| ≤ 0.3 counts. A progress bar is
shown; any key aborts and restores the previous table (aborting with a key is **not verified**, test Є3).

**How to run.** Close the client (one port), then in `pc-client/`:

```sh
python calibrate_zero.py
```

The script saves the current table to `журнали/калібрування/` (the very first copy, `перше-калібрування-до.json`,
is never overwritten), runs `CAL:ZERO`, independently checks each range (±1 count) and writes a report.
Rollback: `python calibrate_zero.py --restore журнали/калібрування/<file>.json`. The device must be in
oscilloscope mode.

**Conditions.** The script expects **open inputs** (nothing connected) - that is how we calibrated. Calibrating
with **shorted** inputs (probe tip on its ground) is suggested for the most sensitive ranges but **not verified**
(test Є5). The effect of warm-up is **not verified** (test Є4).

**Result on our unit.** Before: −4…−10 counts (all DAC values at the default 1861); after: ±0.1 count, largest
CH1 20 mV +0.84. It took 45 s. About 80 min later, on an open input, CH1 20/50/100 mV wandered to
−4.4 / −2.0 / −1.0 counts (probably the floating input, see TESTING).

**Checking:** `CAL?` (the table) or run `python calibrate_zero.py` again; also the "zero map" section of
`autotest.py`.

**Where it is stored.** In the last page of internal flash (`0x080FF800`) together with the settings, outside
the firmware area. It survives power cycles (verified). Settings from the same page (language, USB mode) survived
reflashing; the table itself was **not verified** with `CAL?` after reflashing.

## 7. Multimeter and continuity

Modes from the PC: AUTO, DCV, ACV, RES (Ω), DIODE, CAP, LIVE and (u16+) **CONT - continuity** (`DMM:MODE 0…7`).
On the device CONT is the third mode of the DIODE / CAP / CONT group (SELECT key).

- The meter IC has no separate continuity command: like the stock "Diode/On-off" mode, CONT uses the diode
  command. The beep comes from the IC's beep output on PC9; the fallback is the parsed "≤ 50 Ω" frame.
- **u16:** the mode works on the device and shows OPEN; it **beeps twice per contact** (the IC sends two bursts
  of the beep signal).
- **u17:** one beep per contact (gaps in the signal up to 450 ms do not break the beep; the log shows the beep
  source). **Not verified on a device** - only a PC test (`tests/contact_beep.c`). How to check: TESTING, test И8.
- Known: after selecting a mode from the PC the soft-key chips on the device are not redrawn.
