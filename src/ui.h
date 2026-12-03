#pragma once

#include <stdint.h>

void ui_init(void);
void ui_handle_keys(uint32_t events);
void ui_tick(uint32_t elapsed_ms);
void ui_set_load_sample(uint32_t active_ticks, uint32_t idle_ticks);
void ui_dmm_measurement_updated(void);
void ui_note_runtime_settings(void);
uint8_t ui_consume_beep_preview(void);
uint8_t ui_auto_sleep_due(void);
uint8_t ui_diode_beep_enabled(void);
uint8_t ui_live_beep_enabled(void);
void ui_set_live_wire_detected(uint8_t detected);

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
    uint8_t min_raw[2];       // the instrument's own (whole-buffer, averaged) min/max used for VPP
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
