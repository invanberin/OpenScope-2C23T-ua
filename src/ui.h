#pragma once

#include <stdint.h>

#include "dmm.h"

void ui_init(void);
void ui_handle_keys(uint32_t events);
void ui_tick(uint32_t elapsed_ms);
#if LEGACY_RING_TRIGGER && SCOPE_HW_CAPTURE
uint8_t ui_scope_idle(void);
#endif
void ui_scope_frequency_text(char out[12], uint8_t idx);
void ui_set_load_sample(uint32_t active_ticks, uint32_t idle_ticks);
void ui_dmm_measurement_updated(uint8_t changed);
void ui_note_runtime_settings(void);
uint8_t ui_consume_beep_preview(void);
uint8_t ui_auto_sleep_due(void);
uint8_t ui_diode_beep_enabled(void);
uint8_t ui_live_beep_enabled(void);
void ui_set_live_wire_detected(uint8_t detected);
void ui_set_dmm_mode(uint8_t mode);
void ui_dmm_send_usb_telemetry(void);
void ui_set_main_mode(uint8_t mode);
void ui_scope_set_running(uint8_t run);
void ui_scope_trigger_auto(void);
void ui_scope_step_timebase(int8_t dir);
void ui_scope_step_vdiv(uint8_t ch, int8_t dir);
void ui_request_screenshot(void);
void ui_inject_keys(uint32_t events);
void ui_gen_set_output(uint8_t run);
void ui_gen_set_frequency(uint32_t hz);
void ui_gen_set_wave(uint8_t wave);
void ui_gen_set_amplitude(uint8_t tenths_v);
void ui_gen_set_duty(uint8_t duty_percent);
uint8_t ui_gen_is_running(void);
uint32_t ui_gen_frequency(void);
uint8_t ui_gen_wave(void);
uint8_t ui_gen_amplitude(void);
uint8_t ui_gen_duty(void);
const char *ui_firmware_version(void);


// --- remote access (USB COM port), implemented at the end of ui.c ---
#define UI_REMOTE_SCOPE_MAX_POINTS 300

typedef struct {
    uint8_t mode;          // 0 = multimeter, 1 = oscilloscope, 2 = generator
    uint8_t overlay;       // 0 = none, 1 = mode menu, 2 = settings
    uint8_t dmm_mode;      // 0 AUTO 1 DCV 2 ACV 3 RES 4 DIODE 5 CAP 6 LIVE
    uint8_t scope_display; // 0 Y-T, 1 ROLL, 2 X-Y
} ui_remote_state_t;

typedef struct {
    uint8_t valid;            // 1 if samples[] hold a fresh triggered Y-T capture
    uint8_t display;
    uint8_t enabled[2];
    uint8_t dc[2];            // 1 = DC coupling, 0 = AC
    uint32_t vdiv_mv[2];      // volts/div in mV, probe attenuation included
    uint32_t sample_period_ns;
    uint16_t frame_id;
    uint16_t count;           // samples per channel
    uint8_t min_raw[2];       // the instrument's own whole-record min/max used for VPP
    uint8_t max_raw[2];
    uint8_t samples[2][UI_REMOTE_SCOPE_MAX_POINTS]; // raw 0..255, 128 = centre
} ui_remote_scope_t;

void ui_remote_keepalive(void);
void ui_remote_get_state(ui_remote_state_t *out);
uint8_t ui_remote_set_dmm_mode(uint8_t mode);
void ui_remote_scope_snapshot(ui_remote_scope_t *out);

// Oscilloscope settings as a flat list of numbers (see ui_remote_scope_cfg_* in ui.c):
//  0 timebase index, 1 trigger mode (0 AUTO 1 NORMAL 2 SINGLE), 2 trigger source (1|2),
//  3 trigger edge (0 rise, 1 fall), 4 trigger level (12..243 raw), 5 horizontal position,
//  then per channel (CH1 at 6, CH2 at 11): enabled, probe x10, volts/div index, DC coupling,
//  vertical position.
#define UI_REMOTE_CFG_FIELDS 16

typedef struct {
    int16_t v[UI_REMOTE_CFG_FIELDS];
    uint8_t running;
    uint8_t timebase_count;
    uint8_t vdiv_count;
} ui_remote_cfg_t;

void ui_remote_scope_cfg_get(ui_remote_cfg_t *out);
// 0 = applied, 1 = not in oscilloscope mode, 2 = value out of range
uint8_t ui_remote_scope_cfg_set(const int16_t v[UI_REMOTE_CFG_FIELDS]);

// --- u10 ---
// Увесь буфер захоплення (count відліків на канал, CH1/CH2 почергово) або 0, якщо кадру немає.
// view_start/view_count - вікно, яке зараз видно на екрані; trig_index - відлік точки тригера.
const uint8_t *ui_remote_scope_raw(uint16_t *count, uint16_t *view_start, uint16_t *view_count,
                                   uint16_t *trig_index);
// One tenth of a division, ns (ns per division does not fit 32 bits at 5 and 10 s/div).
uint32_t ui_remote_timebase_unit_ns(void);

// Вимірювання приладу за весь запис (як на екрані з вікном MEAS = Record): мВ, Гц. ok = 0, якщо немає.
enum {
    UI_REMOTE_MEAS_VPP,
    UI_REMOTE_MEAS_VMAX,
    UI_REMOTE_MEAS_VMIN,
    UI_REMOTE_MEAS_VAVG,
    UI_REMOTE_MEAS_VRMS,
    UI_REMOTE_MEAS_FREQ,
};
int32_t ui_remote_measure(uint8_t ch, uint8_t what, uint8_t *ok);

// Пуск/стоп осцилографа; single = 1 - один запуск (тригер SINGLE). 0 = виконано, 1 = не в осцилографі.
uint8_t ui_remote_set_running(uint8_t run, uint8_t single);

typedef struct {
    uint8_t running;      // вихід увімкнено
    uint8_t wave;         // номер форми (siggen.h), список - GEN:WAVES?
    uint8_t wave_count;
    uint8_t duty_percent; // 1..100
    uint8_t amp_tenths_v; // 1..33 (0,1..3,3 В)
    uint32_t freq_hz;     // 1..2000000
} ui_remote_gen_t;

void ui_remote_gen_get(ui_remote_gen_t *out);
// 0 = застосовано, 1 = прилад у режимі мультиметра, 2 = значення поза межами
uint8_t ui_remote_gen_set(const ui_remote_gen_t *in);
uint8_t ui_remote_gen_wave_valid(uint8_t wave);
const char *ui_remote_gen_wave_name(uint8_t wave);

// --- u14 ---
const char *ui_remote_version(void);
// Налаштування з меню НАЛАШТУВ.: звук, екран, старт, сон, USB, мова, усереднення (номери значень).
#define UI_REMOTE_SETTINGS_FIELDS 7
void ui_remote_settings(uint8_t out[UI_REMOTE_SETTINGS_FIELDS]);

// --- u15: калібрування нуля ---
#include "settings.h"

typedef struct {
    uint8_t state;      // 0 не запускалось, 1 іде, 2 готово, 3 готово з помилками, 4 скасовано
    uint8_t range;      // поточний діапазон (9 - усі пройдено)
    uint8_t error_mask; // канали, де ЦАП не рухав нуль
    int16_t before_x10[2][SETTINGS_SCOPE_RANGE_COUNT]; // середнє до, 0,1 відліку від 128
    int16_t after_x10[2][SETTINGS_SCOPE_RANGE_COUNT];  // середнє після
} ui_remote_cal_status_t;

// 0 = запущено, 1 = не в осцилографі, 3 = уже йде
uint8_t ui_remote_cal_zero_start(void);
void ui_remote_cal_zero_status(ui_remote_cal_status_t *out);
void ui_remote_cal_get(uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT], uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]);
// 0 = записано, 2 = значення поза межами, 3 = іде калібрування
uint8_t ui_remote_cal_set(const uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT],
                          const uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]);
