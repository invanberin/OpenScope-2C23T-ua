# FNIRSI 2C23T HW V0.4 — hardware notes

Each statement says where it comes from:

- **[device]** — observed on our own HW V0.4 unit (event log, measurements over USB, behaviour);
- **[stock fw]** — read from the manufacturer's firmware 2.1.0 (disassembly);
- **[upstream]** — taken from upstream OpenScope source code, not checked by us separately;
- **[unverified]** — an assumption.

A component list from opening the case is **not included**: we have no written record of it yet.
Chip markings below come from other sources, as marked.

## Main parts

| Part | Notes | Source |
|---|---|---|
| MCU | Artery AT32F403A (Cortex-M4F). Core clock 192.0 MHz, set by the bootloader; measured against USB SOF frames | [upstream] part; [device] clock |
| FPGA | Gowin GW1N-UV2QN48C7/I6 on V0.4 (older boards: AGM AG1KLPQ48) | Dr. Blast stock firmware notes; [unverified] by us |
| Display | 320×240 RGB565 | [device] (screen readout over USB) |
| DMM | separate meter IC on USART3, 9600 baud, 9-byte frames; mode command bytes `14 0C 0D 0B 0E 0A 12 12 13 10 11 15 16` in stock firmware | [stock fw], [upstream] |
| SPI flash | W25Q series (USB disk, settings, CSV files) | [upstream] |

## Memory map

| Region | Notes | Source |
|---|---|---|
| `0x08000000`–`0x08006FFF` | bootloader (28 KiB) on HW4.0; **never overwrite** | [upstream]; our bootloader export read back and CRC-verified [device] |
| `0x08007000` | application start on HW4.0 (older hardware: `0x08008000`) | [upstream], [device] |
| RAM | 0x36078 bytes used by the linker script; with u17 about 8 KB are left for the stack | build output |

## Pins

| Function | Pin | Source |
|---|---|---|
| FPGA parallel bus | PC0–PC7 | [upstream] |
| FPGA config CLK / MISO (also capture ready) / MOSI / select | PB3 / PB4 / PB5 / PA15 | [upstream] |
| FPGA reset / aux | PC8 / PC10 | [upstream] |
| DMM IC beep output, active low; a ~2.3 kHz square wave in bursts while the leads are shorted | **PC9**, EXTI9 falling edge (PC7 on older boards) | [stock fw] EXTI9 on port C, falling; [device] edges counted in the u16 event log |
| Buzzer | PA1, TMR5 CH2 PWM | [upstream] |
| Backlight | PA0, TMR5 CH1 | [upstream] |
| Power key | PD3, EXTI3 | [upstream] |

## Behaviour worth knowing

- **Keys:** the physical DOWN key reports `KEY_UP` and UP reports `KEY_DOWN`. Upstream compensates in most
  screens; u13 fixes the settings grid and the remote key names. [device]
- **Old `delay_ms`:** a busy loop calibrated for another clock, `delay_ms(1)` took about 750 µs at 192 MHz.
  u11 uses the DWT cycle counter. [device]
- **Scope:** 2048 samples per channel, 8-bit, 128 = 0 V, 26.5 counts per vertical division, 25 samples per
  horizontal division. [upstream]; sample depth and the zero offset table [device].
- **Zero offset:** one 12-bit offset DAC value per channel and range (2 × 9), stored in flash; with the
  default value the zero was 4–10 counts off on our unit, ±0.1 after the u15 auto-zero. [device]
- **Continuity:** the DMM IC has no separate continuity command; the stock "Diode/On-off" mode is the diode
  command `0x0E`. With the leads shorted the beep output came as bursts of ~110 ms separated by 340 ms or
  more (two contacts recorded). [stock fw], [device]
- **Main loop:** with the screen mirror running, the u16 log shows a main-loop pass of ~218 ms twice a
  second. Cause not investigated. [device]

## Not verified

- Other hardware revisions (anything other than V0.4).
- Volt scale and x10 probe accuracy, triggering on real edges, generator amplitude — need probes and a known
  signal.
- Any statement above marked [upstream] or [unverified].
