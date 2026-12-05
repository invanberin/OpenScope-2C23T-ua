**2C23T Control 0.11.0** — desktop client for FNIRSI 2C23T HW V0.4. Українською — нижче.

New in 0.11.0 (tested only against simulators):
- **English interface.** Language switch in the window footer (applies after a restart). New users get English
  unless the system is Ukrainian; if you used an earlier version, it stays Ukrainian. Recipe library texts are
  still Ukrainian only.
- **Frequency response (Bode plot)**: Generator tab → "Frequency response…". The generator steps a sine through
  the frequencies, CH1 measures the circuit input, CH2 its output; gain and phase plot, the −3 dB point, CSV and
  PNG. Firmware u17 / u2.0 only.
- **Reference traces** R1 and R2: store a frame or open a CSV and overlay it on the live signal, aligned by time
  from the trigger. Kept between runs.
- Cursors on the math trace M; in XY mode the cursors read CH1 (X) and CH2 (Y).
- Decoders: **1-Wire** (reset, presence, bytes, ROM / scratchpad CRC) and **PWM / servo** (frequency, duty, pulse
  width, servo angle).
- The scope CSV export also holds the M trace and all measurements; recipe checks can use period, duty cycle,
  pulse widths, rise / fall, overshoot, AC RMS and the M trace.
- Multimeter recording: an "in tolerance" column and a separate file with only the out-of-limit readings.

Works with firmware u17 or u2.0 of this fork, and in a limited mode with plain upstream firmware v2026.12.4.
The client has its own name and version numbers, unrelated to firmware versions.

> **Pre-release, not tested on a device in this packaged form.** The main tabs worked with firmware u10–u16;
> use with u2.0, cursors, spectrum, decoders, the arbitrary waveform editor, the limited mode with upstream
> firmware, and everything new in 0.10.0 and 0.11.0 are untested on a device.
> Help test it — a guided session does the checks and asks you only for the physical steps:
> https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/README.md#help-test-it-on-a-device

| File | System |
|---|---|
| `2C23T-Control-*-windows-x64.zip` | Windows 10/11, 64-bit. Unsigned: SmartScreen may warn ("More info" → "Run anyway") |
| `2C23T-Control-*-linux-x86_64.tar.gz` | Linux x86-64 (built on Ubuntu 22.04; `chmod +x`, may need `libxcb-cursor0`) |

Check the download: `sha256sum -c SHA256SUMS`. Details: `README-PC.md` inside the archive.

---

**2C23T Control 0.11.0** — програма для ПК для FNIRSI 2C23T HW V0.4.

Нове в 0.11.0 (перевірено лише на симуляторах):
- **Англійський інтерфейс.** Перемикач мови в підвалі вікна (діє після перезапуску). Хто вже користувався
  програмою, лишається з українською; новим користувачам — за мовою системи. Тексти бібліотеки рецептів поки
  лише українською.
- **АЧХ (діаграма Боде)**: вкладка «Генератор» → «АЧХ (діаграма Боде)…». Генератор крокує синусом по частотах,
  CH1 міряє вхід схеми, CH2 — вихід; графік підсилення й фази, точка −3 дБ, CSV і PNG. Лише прошивка u17 / u2.0.
- **Опорні осцилограми** R1 і R2: запам'ятати кадр або відкрити CSV і накласти на живий сигнал за часом від
  тригера. Зберігаються між запусками.
- Курсори по трасі математики M; у режимі XY курсори міряють CH1 (X) і CH2 (Y).
- Декодери: **1-Wire** (скидання, присутність, байти, CRC ROM і scratchpad) і **ШІМ / серво** (частота,
  шпаруватість, ширина імпульсу, кут серво).
- В експорті CSV осцилографа — і траса M, і всі вимірювання; перевірки рецептів можуть використовувати період,
  шпаруватість, ширини імпульсів, фронти, викид, RMS змінної складової і трасу M.
- Запис мультиметра: стовпець «у допуску» і окремий файл лише з виходами за межі.

Працює з прошивкою u17 або u2.0 цього форку, а з чистою прошивкою upstream v2026.12.4 — в обмеженому режимі.
Програма має власну назву й нумерацію версій, не пов'язану з версіями прошивки.

> **Попередній випуск, у зібраному вигляді на приладі не перевірено.** Основні вкладки працювали з прошивками
> u10–u16; робота з u2.0, курсори, спектр, декодери, редактор довільної форми, обмежений режим з прошивкою
> upstream і все нове в 0.10.0 та 0.11.0 на приладі не перевірені.
> Допоможіть перевірити — покроковий майстер робить перевірки сам і просить лише про фізичні дії:
> https://github.com/invanberin/OpenScope-2C23T-ua/blob/u2.0/README.uk.md#допомогти-з-перевіркою-на-приладі

| Файл | Система |
|---|---|
| `2C23T-Control-*-windows-x64.zip` | Windows 10/11, 64 біти. Не підписана: SmartScreen може попередити («Докладніше» → «Усе одно запустити») |
| `2C23T-Control-*-linux-x86_64.tar.gz` | Linux x86-64 (зібрано на Ubuntu 22.04; `chmod +x`, може знадобитися `libxcb-cursor0`) |

Перевірка завантаження: `sha256sum -c SHA256SUMS`. Подробиці — `README-PC.uk.md` в архіві.
