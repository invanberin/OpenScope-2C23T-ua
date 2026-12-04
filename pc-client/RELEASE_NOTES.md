**2C23T Control 0.10.0** — desktop client for FNIRSI 2C23T HW V0.4. Українською — нижче.

New in 0.10.0 (tested only against simulators):
- Scope, "Measurements+": period, duty cycle, 10–90 % rise and fall, overshoot, AC RMS from the whole buffer;
  an edge faster than two samples is shown as "< …".
- Channel math M = CH1 + CH2, CH1 − CH2, CH1 × CH2 with its own scale, and XY mode.
- Multimeter: σ and a tolerance check (limits in V / Ω / F / A, so mV ↔ V range changes do not matter) with an
  optional PC sound.
- With upstream firmware: a screenshot via its `SHOT` command (saved as `IMG_NN.BMP` on the device's disk and
  shown in the client; needs DISK+COM).

Works with firmware u17 or u2.0 of this fork, and in a limited mode with plain upstream firmware v2026.12.4.
The client has its own name and version numbers, unrelated to firmware versions. The earlier builds
`pc-v2026.12.4` and `pc-v2026.12.5` are the same program under its old name, OpenScope-USB-PC.

> **Pre-release, not tested on a device in this packaged form.** The main tabs worked with firmware u10–u16;
> use with u2.0, cursors, spectrum, decoders, the arbitrary waveform editor and the limited mode with upstream
> firmware, and everything new in 0.10.0 are untested on a device.
> Please report: https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.md#how-to-report

| File | System |
|---|---|
| `2C23T-Control-*-windows-x64.zip` | Windows 10/11, 64-bit. Unsigned: SmartScreen may warn ("More info" → "Run anyway") |
| `2C23T-Control-*-linux-x86_64.tar.gz` | Linux x86-64 (built on Ubuntu 22.04; `chmod +x`, may need `libxcb-cursor0`) |

Check the download: `sha256sum -c SHA256SUMS`. Details: `README-PC.md` inside the archive.

Features: full 2048-point scope buffer, cursors, spectrum (FFT), UART / I2C / SPI decoders, CSV / PNG /
PulseView export, measurement recipes, multimeter with graph and CSV log, generator with an arbitrary waveform
editor, screen mirror with virtual keys, device log.

With plain upstream firmware (no fork changes) the client detects it in about 3 s and offers the multimeter,
generator, virtual keys and a 300-point scope with timebase and V/div steps; the device follows the open
tab's mode. Tested only against a simulator.

If you used an earlier build: window settings are kept. When the folder next to the program is not writable,
logs and recipes now go to `2C23T-Control` instead of `OpenScope-USB-PC` in the user data folder.

---

**2C23T Control 0.10.0** — програма для ПК для FNIRSI 2C23T HW V0.4.

Нове в 0.10.0 (перевірено лише на симуляторах):
- Осцилограф, «Вимірювання+»: період, шпаруватість, фронти 10–90 %, викид, RMS змінної складової з усього
  буфера; фронт, швидший за 2 відліки, показується як «< …».
- Математика каналів M = CH1 + CH2, CH1 − CH2, CH1 × CH2 зі своєю шкалою і режим XY.
- Мультиметр: σ і перевірка допуску (межі у В / Ом / Ф / А, тож перемикання мВ ↔ В не заважає) зі звуком ПК.
- З прошивкою upstream: знімок екрана через її команду `SHOT` (зберігається як `IMG_NN.BMP` на диску приладу й
  показується в програмі; потрібен ДИСК+COM).

Працює з прошивкою u17 або u2.0 цього форку, а з чистою прошивкою upstream v2026.12.4 — в обмеженому режимі.
Програма має власну назву й нумерацію версій, не пов'язану з версіями прошивки. Попередні збірки
`pc-v2026.12.4` і `pc-v2026.12.5` — це та сама програма під старою назвою OpenScope-USB-PC.

> **Попередній випуск, у зібраному вигляді на приладі не перевірено.** Основні вкладки працювали з прошивками
> u10–u16; робота з u2.0, курсори, спектр, декодери, редактор довільної форми й обмежений режим з прошивкою
> upstream, а також усе нове в 0.10.0 на приладі не перевірені.
> Будь ласка, напишіть результат: https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/docs/TESTING.uk.md#як-повідомити

| Файл | Система |
|---|---|
| `2C23T-Control-*-windows-x64.zip` | Windows 10/11, 64 біти. Не підписана: SmartScreen може попередити («Докладніше» → «Усе одно запустити») |
| `2C23T-Control-*-linux-x86_64.tar.gz` | Linux x86-64 (зібрано на Ubuntu 22.04; `chmod +x`, може знадобитися `libxcb-cursor0`) |

Перевірка завантаження: `sha256sum -c SHA256SUMS`. Подробиці — `README-PC.uk.md` в архіві.

Можливості: повний буфер осцилографа 2048 точок, курсори, спектр (FFT), декодери UART / I2C / SPI, експорт CSV /
PNG / PulseView, рецепти вимірювань, мультиметр із графіком і записом у CSV, генератор із редактором довільної
форми, дзеркало екрана з віртуальними кнопками, журнал приладу.

З чистою прошивкою upstream (без змін форку) програма сама розпізнає її приблизно за 3 с і дає мультиметр,
генератор, віртуальні кнопки та осцилограф на 300 точок із кроками розгортки й В/под; прилад перемикається в
режим відкритої вкладки. Перевірено лише на симуляторі.

Якщо ви користувалися попередньою збіркою: налаштування вікна збережуться. Якщо в папку поруч із програмою писати
не можна, журнали й рецепти тепер ідуть у `2C23T-Control` замість `OpenScope-USB-PC` у папці даних користувача.
