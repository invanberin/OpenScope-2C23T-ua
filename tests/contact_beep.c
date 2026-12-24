// u17: перевірка писку в режимах ДІОД / ПРОЗВОН на ПК, без приладу. Справжній src/main.c, а плата,
// мікросхема мультиметра й час - заглушки. Сценарій із журналу u16 (2026-10-25): мікросхема дає дві
// пачки імпульсів на PC9 (~110 мс, пауза ~340 мс), а головний цикл час від часу застрягає на ~218 мс.
// Очікування: зумер вмикається рівно один раз на контакт; запасний шлях за кадром не дає другого писку.
//
// Збірка (zig 0.13.0):
//   python3 -m ziglang cc -std=c11 -O1 -I src -DHW_TARGET_HW40=1 tests/contact_beep.c -o contact_beep
#include <stdint.h>
#include <stdio.h>

#define main fw_main
#include "../src/main.c"
#undef main

// --- керовані заглушки ------------------------------------------------------
static uint32_t t_ms;              // «час приладу»
static uint32_t t_edges;           // лічильник фронтів PC9
static uint32_t t_edge_last;
static uint8_t t_edge_flag;
static uint8_t t_irq_armed;
static uint8_t t_buzzer;           // що зараз робить зумер
static uint32_t t_buzzer_starts;   // скільки разів зумер увімкнувся (з тиші)
static uint8_t t_frame_contact;    // розібраний кадр показує «≤ 50 Ом»
static uint32_t t_dlog_src[8];     // джерела з подій DLOG_DMM 6 (писк почався)
static uint32_t t_dlog_starts;

static void buzzer(uint8_t on) {
    if (on && !t_buzzer) {
        t_buzzer_starts++;
    }
    t_buzzer = on ? 1u : 0u;
}

// PC9: спад на виході писку. Як EXTI9_5_IRQHandler: рахує фронт і, якщо дозволено, вмикає зумер одразу.
static void pc9_edge(void) {
    t_edges++;
    t_edge_last = t_ms;
    t_edge_flag = 1;
    if (t_irq_armed) {
        buzzer(1);
    }
}

uint32_t board_millis(void) { return t_ms; }
uint32_t board_dmm_beep_edges(void) { return t_edges; }
uint32_t board_dmm_beep_last_ms(void) { return t_edge_last; }
uint8_t board_dmm_beep_active(void) { return 0; }
uint8_t board_dmm_beep_edge_seen(void) { uint8_t f = t_edge_flag; t_edge_flag = 0; return f; }
void board_dmm_beep_irq_arm(uint8_t enabled) { t_irq_armed = enabled; }
void board_dmm_beep_irq_force_full(uint8_t enabled) { (void)enabled; }
void board_buzzer_set(uint8_t on) { buzzer(on); }
void board_buzzer_set_full(uint8_t on) { buzzer(on); }
void board_buzzer_set_percent(uint8_t on, uint8_t percent) { (void)percent; buzzer(on); }
uint8_t dmm_diode_continuity_active(void) { return t_frame_contact; }
uint8_t dmm_reading_is_real(void) { return 1; }
uint8_t dmm_live_wire_active(void) { return 0; }
uint8_t ui_diode_beep_enabled(void) { return 1; }
uint8_t ui_live_beep_enabled(void) { return 0; }
void ui_set_live_wire_detected(uint8_t detected) { (void)detected; }
void dlog(uint8_t type, uint32_t data) {
    if (type == DLOG_DMM && (data >> 20) == 6u && t_dlog_starts < 8u) {
        t_dlog_src[t_dlog_starts++] = (data >> 16) & 0xFu;
    }
}

// Решта символів main.c у цьому тесті не викликається.
void battery_init(void) {}
void board_backlight_set(uint8_t on) { (void)on; }
void board_buzzer_init(void) {}
void board_init(void) {}
void board_loop_mark(void) {}
void board_power_off(void) {}
void delay_ms(uint32_t ms) { (void)ms; }
void dmm_init(void) {}
uint8_t dmm_frame_pending(void) { return 0; }
void ui_dmm_send_usb_telemetry(void) {}
dmm_frame_result_t dmm_poll(void) { return DMM_FRAME_NONE; }
uint8_t dmm_tick(uint32_t ms) { (void)ms; return 0; }
void fw_update_service(void) {}
void i18n_set_language(uint8_t l) { (void)l; }
void input_init(void) {}
uint32_t input_pressed_events(void) { return 0; }
uint32_t input_take_event(void) { return 0; }
uint8_t input_event_pending(void) { return 0; }
void board_idle_wait(void) {}
void lcd_display_on(void) {}
void lcd_init(void) {}
uint32_t load_counter_elapsed(uint32_t a, uint32_t b) { return b - a; }
void load_counter_init(void) {}
uint32_t load_counter_read(void) { return 0; }
void remote_poll(void) {}
uint32_t remote_take_keys(void) { return 0; }
void settings_flush(void) {}
uint8_t settings_language(void) { return 0; }
uint8_t settings_usb_mode(void) { return 0; }
void siggen_shutdown(void) {}
uint8_t ui_auto_sleep_due(void) { return 0; }
uint8_t ui_consume_beep_preview(void) { return 0; }
void ui_dmm_measurement_updated(uint8_t changed) { (void)changed; }
void ui_handle_keys(uint32_t e) { (void)e; }
void ui_init(void) {}
void ui_note_runtime_settings(void) {}
void ui_set_load_sample(uint32_t a, uint32_t b) { (void)a; (void)b; }
void ui_tick(uint32_t ms) { (void)ms; }
void usb_cdc_diag(uint16_t out[USB_CDC_DIAG_COUNT]) { (void)out; }
void usb_msc_init(void) {}
void usb_msc_poll(void) {}
void usb_msc_set_mode(uint8_t m) { (void)m; }

// --- сценарії ---------------------------------------------------------------
// Одна мілісекунда: фронти PC9 (меандр ~2,3 кГц - 2 спади за мс), потім сервіс писку, якщо цикл не застряг.
static void step(uint8_t pc9, uint8_t loop_runs) {
    t_ms++;
    if (pc9) {
        pc9_edge();
        pc9_edge();
    }
    if (loop_runs) {
        dmm_beep_service(1);
    }
}

static void reset_counts(void) {
    t_buzzer_starts = 0;
    t_dlog_starts = 0;
}

static void idle(uint32_t ms) {
    for (uint32_t i = 0; i < ms; ++i) {
        step(0, 1);
    }
}

static int failures;

static void expect(const char *name, uint32_t got, uint32_t want) {
    printf("%-58s %u (очікується %u) %s\n", name, (unsigned)got, (unsigned)want, got == want ? "OK" : "ПОМИЛКА");
    if (got != want) {
        failures++;
    }
}

int main(void) {
    t_ms = 1000;
    idle(50);                      // вхід у режим, готовність

    // 1. Дві пачки PC9 як у журналі u16; під час першої цикл застряг на 218 мс.
    reset_counts();
    for (uint32_t i = 0; i < 110; ++i) step(1, i >= 5 && i < 5 + 218 ? 0 : 1);
    for (uint32_t i = 0; i < 113; ++i) step(0, 0);     // застрягання триває після пачки
    idle(230);                                         // пауза до другої пачки (разом ~340 мс)
    for (uint32_t i = 0; i < 110; ++i) step(1, 1);
    idle(600);
    expect("1. дві пачки PC9 + застрягання циклу: вмикань зумера", t_buzzer_starts, 1);
    expect("   подій «писк почався»", t_dlog_starts, 1);
    expect("   джерело (1 = PC9)", t_dlog_src[0], 1);
    expect("   після кінця зумер мовчить", t_buzzer, 0);

    // 2. Утримання контакту 2 с: мікросхема дає пачки кожні ~450 мс - один безперервний писк.
    reset_counts();
    for (uint32_t burst = 0; burst < 5; ++burst) {
        for (uint32_t i = 0; i < 110; ++i) step(1, 1);
        idle(340);
    }
    idle(400);
    expect("2. утримання 2 с (5 пачок): вмикань зумера", t_buzzer_starts, 1);

    // 3. Кадр «≤ 50 Ом» приходить уже після пачки PC9: другого писку немає.
    reset_counts();
    for (uint32_t i = 0; i < 110; ++i) step(1, 1);
    t_frame_contact = 1;
    idle(300);
    t_frame_contact = 0;
    idle(600);
    expect("3. кадр «контакт» після писку PC9: вмикань зумера", t_buzzer_starts, 1);

    // 4. Новий контакт через 1 с - новий писк (не злипається з попереднім).
    reset_counts();
    idle(1000);
    for (uint32_t i = 0; i < 110; ++i) step(1, 1);
    idle(600);
    expect("4. окремий контакт через 1 с: вмикань зумера", t_buzzer_starts, 1);

    // 5. PC9 мовчить зовсім (новий вхід у режим): писк лише за кадром, джерело 2.
    diode_beep_was_enabled = 0;          // імітуємо повторний вхід у режим ПРОЗВОН
    idle(5);
    reset_counts();
    t_frame_contact = 1;
    idle(300);
    t_frame_contact = 0;
    idle(100);
    expect("5. без PC9, лише кадр: вмикань зумера", t_buzzer_starts, 1);
    expect("   джерело (2 = кадр)", t_dlog_starts ? t_dlog_src[0] : 0, 2);
    expect("   після кадру без контакту зумер мовчить", t_buzzer, 0);

    printf(failures ? "contact_beep: ПОМИЛОК %d\n" : "contact_beep: all checks passed\n", failures);
    return failures ? 1 : 0;
}
