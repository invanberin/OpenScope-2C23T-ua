Desktop client for FNIRSI 2C23T HW V0.4 with firmware u17 or u2.0 of this fork. Українською — нижче.

> **Pre-release, not tested on a device in this packaged form.** The main tabs worked with firmware u10–u16;
> use with u2.0, cursors, spectrum, decoders, the arbitrary waveform editor and the limited mode with upstream
> firmware are untested on a device.
> Please report: https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md#how-to-report

| File | System |
|---|---|
| `OpenScope-USB-PC-*-windows-x64.zip` | Windows 10/11, 64-bit. Unsigned: SmartScreen may warn ("More info" → "Run anyway") |
| `OpenScope-USB-PC-*-linux-x86_64.tar.gz` | Linux x86-64 (built on Ubuntu 22.04; `chmod +x`, may need `libxcb-cursor0`) |

Check the download: `sha256sum -c SHA256SUMS`. Details: `README-PC.md` inside the archive.

New in 2026.12.5: a **limited mode for plain upstream firmware** (v2026.12.4 without the fork's changes). The
client detects it by itself in about 3 s and offers the multimeter, generator, virtual keys and a 300-point
scope with timebase and V/div steps; the device follows the open tab's mode. The full buffer, scope settings,
recipes, screen mirror and log need the fork's firmware. Tested only against a simulator.

New in 2026.12.4, since the earlier source-only client: support for firmware u2.0 (USB IDs, settings layout, upstream
telemetry on the same port is skipped), scope cursors, spectrum (FFT), UART / I2C / SPI decoders, arbitrary
waveform editor for the generator.

---

Програма для ПК для FNIRSI 2C23T HW V0.4 з прошивкою u17 або u2.0 цього форку.

> **Попередній випуск, у зібраному вигляді на приладі не перевірено.** Основні вкладки працювали з прошивками
> u10–u16; робота з u2.0, курсори, спектр, декодери, редактор довільної форми й обмежений режим з прошивкою
> upstream на приладі не перевірені.
> Будь ласка, напишіть результат: https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.uk.md#як-повідомити

| Файл | Система |
|---|---|
| `OpenScope-USB-PC-*-windows-x64.zip` | Windows 10/11, 64 біти. Не підписана: SmartScreen може попередити («Докладніше» → «Усе одно запустити») |
| `OpenScope-USB-PC-*-linux-x86_64.tar.gz` | Linux x86-64 (зібрано на Ubuntu 22.04; `chmod +x`, може знадобитися `libxcb-cursor0`) |

Перевірка завантаження: `sha256sum -c SHA256SUMS`. Подробиці — `README-PC.uk.md` в архіві.

Нове у 2026.12.5: **обмежений режим для чистої прошивки upstream** (v2026.12.4 без змін форку). Програма сама
розпізнає її приблизно за 3 с і дає мультиметр, генератор, віртуальні кнопки та осцилограф на 300 точок із
кроками розгортки й В/под; прилад перемикається в режим відкритої вкладки. Повний буфер, налаштування
осцилографа, рецепти, дзеркало екрана й журнал потребують прошивки форку. Перевірено лише на симуляторі.

Нове у 2026.12.4 порівняно з попередньою програмою (лише вихідники): підтримка прошивки u2.0 (USB ID, розкладка налаштувань,
пропуск телеметрії upstream на тому самому порті), курсори осцилографа, спектр (FFT), декодери UART / I2C / SPI,
редактор довільної форми для генератора.
