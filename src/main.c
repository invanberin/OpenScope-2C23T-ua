#include "board.h"
#include "app_config.h"
#include "debuglog.h"
#include "dmm.h"
#include "display.h"
#include "fw_update.h"
#include "irq_guard.h"
#include "remote.h"
#include "usb_cdc.h"
#include "settings.h"
#include "siggen.h"
#include "ui.h"
#include "usb_msc.h"

#include <stdint.h>

static uint16_t live_beep_hold_ms;
static uint16_t live_beep_phase_ms;
static uint16_t ui_beep_ms;
static uint8_t diode_beep_ready;
static uint8_t diode_beep_was_enabled;
// Continuity/diode latency log (DLOG_DMM) and the single beep state of u17.
static uint32_t dmm_frame_ms;
static uint32_t dmm_burst_ms;
static uint32_t dmm_burst_edge_ms;
static uint32_t dmm_burst_edges;
static uint32_t dmm_edges_seen;
static uint8_t dmm_burst_active;
static uint8_t dmm_contact_was;
static uint8_t contact_beep_src;       // 0 silent, DMM_BEEP_SRC_PC9 or DMM_BEEP_SRC_FRAME
static uint8_t pc9_alive;              // the IC beep output pulsed at least once since the mode was entered
static uint32_t pc9_edges_base;
static uint32_t pc9_last_ms;
static uint32_t contact_beep_start_ms;
static uint32_t contact_beep_end_ms;

enum {
    DMM_BURST_GAP_MS = 150,
    // In continuity the IC does not hold its beep output: it sends ~110 ms bursts with gaps of 340 ms or
    // more (u16 device log, 2026-10-25). Silence shorter than this is the same beep, not a new one.
    DMM_BEEP_BRIDGE_MS = 450,
    DMM_BEEP_SRC_PC9 = 1,
    DMM_BEEP_SRC_FRAME = 2,
};

static uint32_t clamp16(uint32_t v) {
    return v > 0xFFFFu ? 0xFFFFu : v;
}

// Bursts of the IC beep output (PC9): start, end, pulse count. Main loop only.
static void dmm_beep_edges_log(void) {
    uint32_t now = board_millis();
    uint32_t edges = board_dmm_beep_edges();

    if (edges != dmm_edges_seen) {
        uint32_t last = board_dmm_beep_last_ms();
        if (!dmm_burst_active) {
            dmm_burst_active = 1;
            dmm_burst_ms = last;
            dmm_burst_edges = 0;
            dlog(DLOG_DMM, (1u << 20) | clamp16(last - dmm_frame_ms));
        }
        dmm_burst_edges += edges - dmm_edges_seen;
        dmm_burst_edge_ms = last;
        dmm_edges_seen = edges;
    } else if (dmm_burst_active && now - dmm_burst_edge_ms > DMM_BURST_GAP_MS) {
        dmm_burst_active = 0;
        dlog(DLOG_DMM, (4u << 20) | clamp16(dmm_burst_edge_ms - dmm_burst_ms));
        dlog(DLOG_DMM, (5u << 20) | clamp16(dmm_burst_edges));
    }
}

// Every IC frame in diode/continuity: interval and whether it shows contact.
static void dmm_frame_log(void) {
    uint32_t now = board_millis();
    uint8_t contact = dmm_diode_continuity_active();

    dlog(DLOG_DMM, (3u << 20) | ((uint32_t)contact << 16) | clamp16(now - dmm_frame_ms));
    dmm_frame_ms = now;
    if (contact && !dmm_contact_was) {
        uint32_t since = (dmm_burst_ms && now - dmm_burst_ms < 2000u) ? now - dmm_burst_ms : 0xFFFFu;
        dlog(DLOG_DMM, (2u << 20) | clamp16(since));
    }
    dmm_contact_was = contact;
}

static void contact_beep_reset(void) {
    contact_beep_src = 0;
    pc9_alive = 0;
    pc9_edges_base = board_dmm_beep_edges();
    pc9_last_ms = 0;
}

// One beep per contact. The IC beep output (PC9) leads: while its pulses keep coming with gaps no longer
// than DMM_BEEP_BRIDGE_MS the buzzer stays on. The parsed "<= 50 ohm" frame is only a fallback when PC9
// gave no pulse since the mode was entered; once a beep is running the other source never restarts it.
// Start and end of each beep are logged with their source.
static uint8_t dmm_contact_beep(uint8_t ready) {
    uint32_t now = board_millis();
    uint32_t edges = board_dmm_beep_edges();
    uint8_t want = 0;

    (void)board_dmm_beep_edge_seen();
    if (edges != pc9_edges_base) {
        pc9_edges_base = edges;
        pc9_last_ms = board_dmm_beep_last_ms();
        pc9_alive = 1;
    }
    if (board_dmm_beep_active()) {
        pc9_last_ms = now;
        pc9_alive = 1;
    }
    if (ready) {
        if (pc9_alive) {
            want = (uint8_t)(now - pc9_last_ms < DMM_BEEP_BRIDGE_MS);
        } else {
            want = dmm_diode_continuity_active();
        }
    }

    if (want && !contact_beep_src) {
        contact_beep_src = pc9_alive ? DMM_BEEP_SRC_PC9 : DMM_BEEP_SRC_FRAME;
        contact_beep_start_ms = now;
        dlog(DLOG_DMM, (6u << 20) | ((uint32_t)contact_beep_src << 16) |
                           clamp16(contact_beep_end_ms ? now - contact_beep_end_ms : 0xFFFFu));
    } else if (!want && contact_beep_src) {
        contact_beep_end_ms = now;
        dlog(DLOG_DMM, (7u << 20) | ((uint32_t)contact_beep_src << 16) | clamp16(now - contact_beep_start_ms));
        contact_beep_src = 0;
    }
    return contact_beep_src ? 1u : 0u;
}

enum {
    KEY_BEEP_MS = 28,
    SETTINGS_BEEP_PREVIEW_MS = 90,
    LIVE_BEEP_HOLD_MS = 450,
    LIVE_BEEP_PERIOD_MS = 180,
    LIVE_BEEP_ON_MS = 45,
    LIVE_BEEP_VOLUME_PERCENT = 70,
    STARTUP_BEEP_MS = 55,
    SHUTDOWN_BEEP_MS = 70,
};

static void shutdown_now(uint8_t beep) {
    board_dmm_beep_irq_arm(0);
    ui_note_runtime_settings();
    siggen_shutdown();
    if (beep) {
        board_buzzer_set(1);
        delay_ms(SHUTDOWN_BEEP_MS);
    }
    board_buzzer_set(0);
    settings_flush();
    board_power_off();
}

static void dmm_beep_service(uint32_t elapsed_ms) {
    uint8_t dmm_beep_seen;
    uint8_t buzzer_on = 0;
    uint8_t force_full = 0;
    uint8_t fixed_volume = 0;
    uint8_t diode_mode = ui_diode_beep_enabled();
    uint8_t live_mode = ui_live_beep_enabled();

    if (diode_mode && !diode_beep_was_enabled) {
        diode_beep_ready = 0;
        board_dmm_beep_irq_arm(0);
        (void)board_dmm_beep_edge_seen();
        contact_beep_reset();
    } else if (!diode_mode) {
        diode_beep_ready = 0;
    }
    diode_beep_was_enabled = diode_mode;

    if (ui_beep_ms && !diode_mode && !live_mode) {
        board_dmm_beep_irq_arm(0);
        if (elapsed_ms >= ui_beep_ms) {
            ui_beep_ms = 0;
            board_buzzer_set(0);
        } else {
            ui_beep_ms = (uint16_t)(ui_beep_ms - elapsed_ms);
            board_buzzer_set(1);
        }
        return;
    }

    if (diode_mode) {
        dmm_beep_edges_log();
        board_dmm_beep_irq_force_full(1);
        if (!diode_beep_ready && dmm_reading_is_real()) {
            diode_beep_ready = 1;
            (void)board_dmm_beep_edge_seen();
        }
        // The PC9 IRQ turns the buzzer on at once (as stock firmware does); only dmm_contact_beep turns it
        // off, after PC9 has been quiet for DMM_BEEP_BRIDGE_MS, so the IC's bursts sound as one beep.
        board_dmm_beep_irq_arm(diode_beep_ready);
        buzzer_on = dmm_contact_beep(diode_beep_ready);
        live_beep_hold_ms = 0;
        live_beep_phase_ms = 0;
        force_full = 1;
    } else if (live_mode) {
        board_dmm_beep_irq_force_full(0);
        board_dmm_beep_irq_arm(0);
        (void)board_dmm_beep_edge_seen();
        dmm_beep_seen = dmm_live_wire_active();
        if (dmm_beep_seen) {
            if (!live_beep_hold_ms) {
                live_beep_phase_ms = 0;
            }
            live_beep_hold_ms = LIVE_BEEP_HOLD_MS;
        } else if (live_beep_hold_ms > elapsed_ms) {
            live_beep_hold_ms = (uint16_t)(live_beep_hold_ms - elapsed_ms);
        } else {
            live_beep_hold_ms = 0;
        }

        if (live_beep_hold_ms) {
            live_beep_phase_ms = (uint16_t)((live_beep_phase_ms + elapsed_ms) % LIVE_BEEP_PERIOD_MS);
        } else {
            live_beep_phase_ms = 0;
        }
        buzzer_on = (live_beep_hold_ms && live_beep_phase_ms < LIVE_BEEP_ON_MS) ? 1u : 0u;
        fixed_volume = LIVE_BEEP_VOLUME_PERCENT;
    } else {
        board_dmm_beep_irq_arm(0);
        live_beep_hold_ms = 0;
        live_beep_phase_ms = 0;
        (void)board_dmm_beep_edge_seen();
    }

    ui_set_live_wire_detected((uint8_t)(live_mode && live_beep_hold_ms));

    // A PC9 edge may start the buzzer between the decision above and the write below; without the guard
    // it could be left marked as on while its PWM channel is off, silent for the whole contact.
    uint32_t mask = irq_save();
    if (ui_beep_ms && !buzzer_on) {
        if (elapsed_ms >= ui_beep_ms) {
            ui_beep_ms = 0;
            board_buzzer_set(0);
        } else {
            ui_beep_ms = (uint16_t)(ui_beep_ms - elapsed_ms);
            board_buzzer_set(1);
        }
    } else if (force_full) {
        if (buzzer_on) {
            ui_beep_ms = 0;
        }
        board_buzzer_set_full(buzzer_on);
    } else if (fixed_volume) {
        if (buzzer_on) {
            ui_beep_ms = 0;
        }
        board_buzzer_set_percent(buzzer_on, fixed_volume);
    } else if (ui_beep_ms) {
        if (elapsed_ms >= ui_beep_ms) {
            ui_beep_ms = 0;
            board_buzzer_set(0);
        } else {
            ui_beep_ms = (uint16_t)(ui_beep_ms - elapsed_ms);
            board_buzzer_set(1);
        }
    } else {
        board_buzzer_set(buzzer_on);
    }
    irq_restore(mask);
}

// A new reading and a reading that just went stale both change what the
// screen and the USB telemetry must show.
static void service_dmm(uint32_t elapsed_ms) {
    dmm_frame_result_t frame = dmm_poll();
    if (frame != DMM_FRAME_NONE && ui_diode_beep_enabled()) {
        dmm_frame_log();
    }
    if (frame != DMM_FRAME_NONE) {
        if (frame == DMM_FRAME_CHANGED) dmm_beep_service(0);
        ui_dmm_measurement_updated(frame == DMM_FRAME_CHANGED);
        if (frame == DMM_FRAME_CHANGED) ui_dmm_send_usb_telemetry();
    }
    if (dmm_tick(elapsed_ms)) {
        ui_dmm_measurement_updated(1);
        ui_dmm_send_usb_telemetry();
    }
}

int main(void) {
    board_init();
    siggen_shutdown();
    battery_init();
    input_init();
    dmm_init();
    board_buzzer_init();

    lcd_init();
    usb_msc_set_mode(settings_usb_mode()); // fork: DISK+COM / COM / DISK
    usb_msc_init();
    ui_init();
    lcd_display_on();
    delay_ms(50);
    board_backlight_set(1);
    load_counter_init();
    ui_beep_ms = STARTUP_BEEP_MS;
    uint32_t last_tick = board_millis(), last_beep = last_tick;
    uint32_t long_logged_ms = 0;
    uint16_t long_skipped = 0;
    uint16_t usb_seen[USB_CDC_DIAG_COUNT] = {0};
    dlog(DLOG_BOOT, 0);

    while (1) {
        board_loop_mark(); // DIAG?: real main-loop pass time against USB SOF frames
        uint32_t active_start = load_counter_read();
        uint32_t now = board_millis();
        uint32_t elapsed_ms = now - last_tick;
        last_tick = now;
        // Event log: passes over 150 ms, at most one record per second, the rest counted in bits 12+.
        if (elapsed_ms > 150u) {
            if (now - long_logged_ms >= 1000u) {
                dlog(DLOG_LOOP_LONG, (elapsed_ms > 4095u ? 4095u : elapsed_ms) | ((uint32_t)long_skipped << 12));
                long_logged_ms = now;
                long_skipped = 0;
            } else if (long_skipped < 4095u) {
                ++long_skipped;
            }
        }
        {
            uint16_t usb_now[USB_CDC_DIAG_COUNT];
            usb_cdc_diag(usb_now);
            for (uint8_t i = 0; i < USB_CDC_DIAG_COUNT; ++i) {
                if (usb_now[i] != usb_seen[i]) {
                    dlog(DLOG_USB, ((uint32_t)i << 16) | usb_now[i]);
                    usb_seen[i] = usb_now[i];
                }
            }
        }
        service_dmm(elapsed_ms);
        uint32_t events = input_take_event();
        if (events) {
            dlog(DLOG_KEY_EVENT, events); // keys are scanned in a timer IRQ; log them here, in the main loop
        }
        if (events & KEY_POWER) shutdown_now(1);
        // Account for the previous interval before a key starts a new timeout.
        ui_tick(elapsed_ms);
        if (events) {
            ui_handle_keys(events);
            if (events & KEY_REPEAT) {
                ui_beep_ms = 0;
            } else if (ui_consume_beep_preview()) {
                ui_beep_ms = SETTINGS_BEEP_PREVIEW_MS;
            } else {
                ui_beep_ms = KEY_BEEP_MS;
            }
            dmm_beep_service(0);
            last_beep = board_millis();
        }
        if (ui_auto_sleep_due()) {
            shutdown_now(0);
        }
        fw_update_service();
        uint32_t active_ticks = load_counter_elapsed(active_start, load_counter_read());

        uint32_t idle_start = load_counter_read();
        uint32_t idle_ms = board_millis();
        do {
            usb_msc_poll();
            remote_poll(); // line protocol of the PC client (remote.c), next to upstream's commands
#if !HW_TARGET_HW40
            lcd_service_pending_rows();
#endif
#if LEGACY_RING_TRIGGER && SCOPE_HW_CAPTURE
            if (ui_scope_idle()) break;
#endif
            now = board_millis();
            dmm_beep_service(now - last_beep);
            last_beep = now;
            if (input_event_pending() || now - idle_ms >= 20u) break;
#if HW_TARGET_HW40
            // A frame can carry the continuity fallback: decode it now
            // instead of after the rest of the idle window.
            if (dmm_frame_pending() && ui_diode_beep_enabled()) break;
#endif
            board_idle_wait();
        } while (1);
        uint32_t idle_ticks = load_counter_elapsed(idle_start, load_counter_read());
        ui_set_load_sample(active_ticks, idle_ticks);
    }
}
