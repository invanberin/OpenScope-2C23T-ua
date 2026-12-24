# USB COM protocol

The firmware exposes a CDC virtual COM port (USB ID `2E3C:5722`) when Settings → USB is `COM` or `DISK+COM`.
Text lines end with `\n`; case does not matter. The port only answers while the host holds it open (DTR)
and never sends anything unasked. Errors are `ERR,<reason>`.

The version in parentheses is the first firmware build that has the command.

**Branches u2.0 and u2.1** (on upstream v2026.12.4 and v2026.12.10, **not tested on a device**): the same commands, with these differences.
- USB IDs: `COM` mode is `2E3C:5722` ("OpenScope COM"); `DISK+COM` keeps upstream's `2E3C:5720`
  ("Runtime Storage"); `DISK` (`2E3C:5723`) has no port.
- The port also carries upstream's own CDC protocol (`MODE:`, `KEY:`, `GEN:`, `UPD?`, `SHOT`, `SCOPE:…`,
  `BENCH:…`) and its unsolicited telemetry; those lines go to upstream's handler. The first command of this
  protocol opens a session that mutes upstream's telemetry until the host drops DTR. `VER?` before a session
  answers in upstream's format, inside one in this protocol's.
- `DMM?` can report the meter modes upstream adds: 8 TEMP, 9 AC-HI-CURR, 10 DC-HI-CURR, 11 AC-LO-CURR,
  12 DC-LO-CURR, 13 TEMP-F. `DMM:MODE` still accepts 0..7.
- `SETTINGS?` fields are the same; `<averaging>` is set in the scope's Analytical / Math menu.
- `CAL:ZERO` runs upstream's baseline calibration (see below).
- u2.1: min, max and Vpp describe the whole latest record (u2.0 averaged them over 10 frames). A capture zoomed on
  the instrument is reported by `SCOPE?` as the zoomed window, with the true time per point.

## Device and state

| Command | Reply |
|---|---|
| `*IDN?` | `F2C23T,OpenScope-USB-2,HW4.0` |
| `VER?` (u14) | `VER,v2026.10.1-u17` |
| `STATE?` | `STATE,<mode 0 DMM/1 scope/2 generator>,<overlay 0/1 menu/2 settings>,<dmm mode>,<scope display>` |
| `SETTINGS?` (u14) | `SETTINGS,<beep>,<display>,<start>,<sleep>,<usb>,<language 0 en/1 uk>,<averaging 0..3>` |
| `KEY <NAME>` | `OK`. Names: `MOVE F2 F3 F4 AUTO MENU LEFT RIGHT UP DOWN OK CH1 CH2 SAVE`; `_LONG` suffix for `MOVE F2 F3 F4 AUTO SAVE CH1`. `POWER` is refused. `UP`/`DOWN` mean the physical keys (u13+). Remote keys bypass the key scanner. |
| `SCREEN?` | `BIN,SCREEN,153600,320,240,RGB565LE\n` + 153 600 bytes + `\n` |
| `DIAG?` | `DIAG,` 9 USB counters (bus reset, DTR low, DTR high, suspend, wakeup, write timeouts, dropped writes, RX overflows, USB errors); u10+: `,<CPU kHz>,<delay_ms(1) µs>,<loop avg 0.1 ms>,<loop max ms>,<passes>` measured against USB SOF frames |
| `LOG?` (u12) | `BIN,LOG,<bytes>,<records>,<now ms>,<dropped>,<capacity>\n` + records + `\n`. Record: 8 bytes LE, `ms` (u32) and `type<<24 | data` (u32). Read records are removed. Types are listed in `src/debuglog.h`; `pc-client/openscope_link.py: describe_log()` decodes them. |

## Multimeter

| Command | Reply |
|---|---|
| `DMM?` | `DMM,<mode>,<value>,<unit>,<real 0/1>` |
| `DMM:MODE <n>` | `OK` or `ERR,NOT_IN_DMM`. 0 AUTO, 1 DCV, 2 ACV, 3 RES, 4 DIODE, 5 CAP, 6 LIVE, 7 CONT (u16+) |

## Oscilloscope

| Command | Reply |
|---|---|
| `SCOPECFG?` | `SCOPECFG,<16 numbers>,<running>,<timebase count>,<V/div count>` |
| `SCOPECFG a,b,...` | `OK`, `ERR,NOT_IN_SCOPE`, `ERR,OUT_OF_RANGE` or `ERR,BAD_ARG`. Order: timebase, trigger mode (0 AUTO 1 NORMAL 2 SINGLE), source (1/2), edge (0 rise 1 fall), level (12..243), horizontal position, then per channel CH1 and CH2: enabled, x10 probe, V/div index, DC, vertical position |
| `SCOPE?` | `BIN,SCOPE,<len>,<valid>,<display>,<count>,<period ns>,<frame>,<en1>,<mV/div1>,<dc1>,<en2>,<mV/div2>,<dc2>,<min1>,<max1>,<min2>,<max2>\n` + CH1 + CH2 + `\n` (visible points, 8-bit, 128 = 0 V) |
| `SCOPE:ALL?` (u10) | like `SCOPE?` with all 2048 samples per channel plus `<view start>,<view length>,<trigger sample>` |

Volts = (byte − 128) × mV/div ÷ (20000/754) ÷ 1000 (26.5 counts per division). `min`/`max` are raw bytes over
the device's whole capture.

## Generator (u10)

| Command | Reply |
|---|---|
| `GEN?` | `GEN,<output 0/1>,<wave>,<freq Hz>,<duty %>,<amplitude in 0.1 V>,<wave count>` |
| `GEN a,b,c,d,e` | `OK`, `ERR,IN_DMM`, `ERR,OUT_OF_RANGE`, `ERR,BAD_ARG` (same order) |
| `GEN:WAVES?` | `WAVES,0=SINE,1=RECT,...` (only waves the generator accepts) |

## Zero calibration (u15)

| Command | Reply |
|---|---|
| `CAL?` | `CAL,<offset DAC CH1 ×9>,<CH2 ×9>,<step CH1 ×9>,<CH2 ×9>` |
| `CAL:SET <36 numbers>` | `OK`, `ERR,OUT_OF_RANGE`, `ERR,BUSY` (same order, 0..4095) |
| `CAL:ZERO` | `OK`, `ERR,NOT_IN_SCOPE`, `ERR,BUSY` — auto-zero of all ranges, inputs must be free. u2.0: starts upstream's baseline calibration on both channels (the same as a long `AUTO`); `NOT_IN_SCOPE` also while a menu is open; `CAL:SET` answers `BUSY` while it runs |
| `CAL:ZERO?` | `CALZERO,<state 0..4>,<range>,<failed channels>,<before CH1 ×9>,<CH2 ×9>,<after CH1 ×9>,<CH2 ×9>` (means in 0.1 count; state 1 running, 2 done, 3 with errors, 4 aborted by key). u2.0: "before" is the first measurement of a range with the stored DAC code, "after" the best one; on state 3 (noise or zero out of reach) and 4 (MENU or leaving the scope) nothing is saved, `<range>` is where it stopped |

## SCPI subset (u10)

Commands without `?` return nothing; read errors with `:SYST:ERR?`. Short and long forms are accepted.

```
*OPC?  *CLS  :RUN  :STOP  :SINGle
:WAVeform:SOURce CHAN1|CHAN2   :WAVeform:SOURce?
:WAVeform:DATA?      -> #42048 + 2048 bytes (8-bit, 128 = 0 V) + \n
:WAVeform:PREamble?  -> 0,0,<points>,1,<x step s>,<x origin s>,0,<V per count>,0,128
:MEASure:VPP|VMAX|VMIN|VAVerage|VRMS|FREQuency? [CHAN1|CHAN2]   (9.9E37 = no value; VAVG alias, u11)
:TIMebase:SCALe?   :CHANnel1:SCALe? / :COUPling? / :DISPlay? / :PROBe?
:SOURce:FUNCtion <name or number>|?   :SOURce:FREQuency <Hz>|?   :SOURce:VOLTage <V>|?
:SOURce:DCYCle <%>|?   :OUTPut ON|OFF|?
:DMM:READ?   :DMM:UNIT?
:SYSTem:ERRor?
```

Numbers are returned as `<integer>E<exponent>`, e.g. `680E-3` = 0.68 V.

`pc-client/scpi_demo.py` shows a complete session.
