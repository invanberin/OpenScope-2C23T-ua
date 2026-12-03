#include "board.h"
#include "app_config.h"
#include "debuglog.h"
#include "dmm.h"
#include "display.h"
#include "fw_update.h"
#include "i18n.h"
#include "remote.h"
#include "settings.h"
#include "siggen.h"
#include "usb_cdc.h"
#include "ui.h"
#include "usb_msc.h"

#include <stdint.h>

static uint16_t live_beep_hold_ms;
static uint16_t live_beep_phase_ms;
static uint16_t ui_beep_ms;
static uint8_t diode_beep_ready;
static uint8_t diode_beep_was_enabled;
// u16: вимір затримки прозвонки для журналу (DLOG_DMM)
static uint32_t dmm_frame_ms;
static uint32_t dmm_burst_ms;
static uint32_t dmm_burst_edge_ms;
static uint32_t dmm_burst_edges;
static uint32_t dmm_edges_seen;
static uint8_t dmm_burst_active;
static uint8_t dmm_contact_was;
// u17: єдиний стан писку в режимах ДІОД / ПРОЗВОН (див. dmm_contact_beep)
static uint8_t contact_beep_src;       // 0 тиша, DMM_BEEP_SRC_PC9 або DMM_BEEP_SRC_FRAME
static uint8_t pc9_alive;              // від входу в режим був хоч один імпульс з PC9
static uint32_t pc9_edges_base;        // лічильник фронтів PC9 на момент останньої перевірки
static uint32_t pc9_last_ms;           // час останнього фронту PC9
static uint32_t contact_beep_start_ms;
static uint32_t contact_beep_end_ms;

enum {
    DMM_BURST_GAP_MS = 150,
    // Мікросхема на прозвонці дає не безперервний сигнал, а пачки ~110 мс з паузами >= 340 мс (журнал u16,
    // 2026-10-25). Тиша на PC9 коротша за цей час - той самий писк, а не новий.
    DMM_BEEP_BRIDGE_MS = 450,
    DMM_BEEP_SRC_PC9 = 1,
    DMM_BEEP_SRC_FRAME = 2,
};

static uint32_t clamp16(uint32_t v) {
    return v > 0xFFFFu ? 0xFFFFu : v;
}

// Пачки імпульсів писку від мікросхеми (PC9) - початок, кінець, кількість. Лише з головного циклу.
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

// Кожен кадр мікросхеми в режимі діода / прозвонки: інтервал і чи показує він контакт.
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

enum {
    KEY_BEEP_MS = 28,
    SETTINGS_BEEP_PREVIEW_MS = 90,
    LIVE_BEEP_HOLD_MS = 450,
    LIVE_BEEP_PERIOD_MS = 180,
    LIVE_BEEP_ON_MS = 45,
    LIVE_BEEP_VOLUME_PERCENT = 70,
    STARTUP_BEEP_MS = 55,
    SHUTDOWN_BEEP_MS = 70,
    STARTUP_INPUT_SETTLE_MS = 200,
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

static void contact_beep_reset(void) {
    contact_beep_src = 0;
    pc9_alive = 0;
    pc9_edges_base = board_dmm_beep_edges();
    pc9_last_ms = 0;
}

// u17: один писк на один контакт. Ведучий - вихід писку мікросхеми (PC9): поки його імпульси йдуть з
// паузами не довшими за DMM_BEEP_BRIDGE_MS, зумер звучить безперервно. Розібраний кадр «є контакт» -
// лише запасний шлях, коли від входу в режим з PC9 не прийшло жодного імпульсу; якщо писк уже йде,
// друге джерело його не перезапускає. Початок і кінець писку пишуться в журнал разом із джерелом.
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

static void dmm_beep_service(uint8_t elapsed_ms) {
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
        // Переривання від PC9 вмикає зумер одразу (як у заводській прошивці); вимикає - лише dmm_contact_beep,
        // коли PC9 мовчить довше за DMM_BEEP_BRIDGE_MS, тож пачки імпульсів мікросхеми звучать як один писк.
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
            live_beep_phase_ms = (uint16_t)(live_beep_phase_ms + elapsed_ms);
            if (live_beep_phase_ms >= LIVE_BEEP_PERIOD_MS) {
                live_beep_phase_ms = (uint16_t)(live_beep_phase_ms % LIVE_BEEP_PERIOD_MS);
            }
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
}

int main(void) {
    uint16_t input_settle_ms = STARTUP_INPUT_SETTLE_MS;

    board_init();
    battery_init();
    input_init();
    dmm_init();
    board_buzzer_init();

    lcd_init();
    i18n_set_language(settings_language());
    usb_msc_set_mode(settings_usb_mode());
    usb_msc_init();
    ui_init();
    lcd_display_on();
    delay_ms(50);
    board_backlight_set(1);
    load_counter_init();
    ui_beep_ms = STARTUP_BEEP_MS;

    // u11: таймери отримують реальний час проходу циклу, а не умовні 20 мс (З7).
    uint32_t loop_last_ms = board_millis();
    uint32_t tick_pending_ms = 0;
    uint16_t usb_seen[USB_CDC_DIAG_COUNT] = {0};
    uint32_t long_logged_ms = 0;   // журнал: коли востаннє писали «довгий прохід»
    uint16_t long_skipped = 0;     // скільки довгих проходів не записано з того часу

    dlog(DLOG_BOOT, 0);

    while (1) {
        uint32_t active_start = load_counter_read();
        uint32_t loop_now_ms = board_millis();
        uint32_t loop_ms = loop_now_ms - loop_last_ms;

        loop_last_ms = loop_now_ms;
        if (loop_ms > 500u) {
            loop_ms = 500u; // після довгих блокувальних операцій (оновлення прошивки тощо)
        }
        tick_pending_ms += loop_ms;
        // u14 (Ж1): в осцилографі кожен прохід ~80 мс (захоплення + малювання) - це норма. Пишемо
        // лише проходи понад 150 мс і не частіше раза на секунду; решту рахуємо в старших бітах.
        if (loop_ms > 150u) {
            if ((uint32_t)(loop_now_ms - long_logged_ms) >= 1000u) {
                dlog(DLOG_LOOP_LONG, (loop_ms > 4095u ? 4095u : loop_ms) | ((uint32_t)long_skipped << 12));
                long_logged_ms = loop_now_ms;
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
        board_loop_mark();
        if (dmm_poll()) {
            if (ui_diode_beep_enabled()) {
                dmm_frame_log();
            }
            dmm_beep_service(0);
            ui_dmm_measurement_updated();
        }
        uint32_t events = input_pressed_events();
        uint32_t remote_events = remote_take_keys(); // keys pressed from the host over the USB COM port

        if (events) {
            dlog(DLOG_KEY_EVENT, events);
        }
        if (remote_events) {
            dlog(DLOG_KEY_REMOTE, remote_events);
        }
        events |= remote_events;
        if (events && !input_settle_ms) {
            if (events & KEY_POWER) {
                shutdown_now(1);
            }
            ui_handle_keys(events);
            if (events & KEY_REPEAT) {
                ui_beep_ms = 0;
            } else if (ui_consume_beep_preview()) {
                ui_beep_ms = SETTINGS_BEEP_PREVIEW_MS;
            } else {
                ui_beep_ms = KEY_BEEP_MS;
            }
            dmm_beep_service(0);
        } else {
            ui_tick(tick_pending_ms ? tick_pending_ms : 1u);
            tick_pending_ms = 0;
        }
        if (ui_auto_sleep_due()) {
            shutdown_now(0);
        }
        fw_update_service();
        uint32_t active_ticks = load_counter_elapsed(active_start, load_counter_read());

        uint32_t idle_start = load_counter_read();
        for (uint8_t i = 0; i < 20u; ++i) {
            usb_msc_poll();
            remote_poll();
            delay_ms(1);
            dmm_beep_service(1);
        }
        dmm_tick(loop_ms);
        if (input_settle_ms > loop_ms) {
            input_settle_ms = (uint16_t)(input_settle_ms - loop_ms);
        } else {
            input_settle_ms = 0;
        }
        uint32_t idle_ticks = load_counter_elapsed(idle_start, load_counter_read());
        ui_set_load_sample(active_ticks, idle_ticks);
    }
}
