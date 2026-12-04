# Prebuilt OpenScope-2C23T-ua firmware

Українською: [README.uk.md](README.uk.md).

Firmware files we built for **FNIRSI 2C23T HW V0.4** (HW4.0 build, application at `0x08007000`). They are
**not** for other hardware revisions. Check a file before flashing:

```sh
sha256sum -c SHA256SUMS
```

| File | Source | Contents | On a device |
|---|---|---|---|
| `F2C23T-v2026.10.1-u16-HW4.0-08007000.bin` | tag [`v2026.10.1-u16`](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/v2026.10.1-u16), branch `hw-v0.4` | based on upstream `7dcf996`; Ukrainian UI, USB modes, COM protocol, averaging, zero calibration, event log, continuity (CONT) | **verified** (known issues: continuity beeps twice; DISK+COM had link errors on u9 — use COM) |
| `F2C23T-v2026.10.1-u17-HW4.0-08007000.bin` | tag [`v2026.10.1-u17`](https://github.com/invanberin/OpenScope-2C23T-ua/releases/tag/v2026.10.1-u17), branch `hw-v0.4` | u16 + one continuity beep per contact | **not tested** |
| `F2C23T-v2026.12.4-u2.0-HW4.0-08007000.bin` | branch `u2.0`, commit `854b8ad` (firmware sources unchanged since `1e22620`) | based on upstream v2026.12.4 with the fork's additions moved onto it, see [README.md](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/README.md) | **not tested** — test plan: [docs/TESTING.md](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md) |

SHA256 values are in [SHA256SUMS](SHA256SUMS). u16 and u17 match the files of their GitHub releases.

## Which one

- You need a verified build — **u16**.
- You want to help testing — **u17** (continuity only) or **u2.0** (everything new, on current upstream).
  Please report the result: [how to report](https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md#how-to-report).

## Flashing (IAP)

1. Switch the instrument off. Hold **MENU** and switch it on — a USB disk `FNIRSI IAP` appears.
2. Copy one `.bin` file onto it
   (Linux: `cp <file> "/run/media/$USER/FNIRSI IAP/" && sync`; file managers sometimes refuse).
3. The screen blinks and the instrument switches off. Switch it on with the power key and check the version
   in Settings.

This is verified for u16 and earlier, not for u2.0. None of these builds touch the bootloader
(`0x08000000`–`0x08006FFF`), so you go back the same way with another firmware file, including the
manufacturer's (not included in this repository).

## How they were built

- u2.0: `tools/build_hw4.sh` (zig 0.13.0) on branch `u2.0`. Rebuilding gives the same SHA256.
- u16, u17: the same script on branch `hw-v0.4` at the matching tag.

No warranty (GPL-3.0, [LICENSE.md](../LICENSE.md)). You flash at your own risk.
