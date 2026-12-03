#pragma once

#include <stdint.h>

enum {
    KEY_MOVE  = 1u << 0,
    KEY_F2    = 1u << 1,
    KEY_F3    = 1u << 2,
    KEY_F4    = 1u << 3,
    KEY_AUTO  = 1u << 4,
    KEY_MENU  = 1u << 5,
    KEY_LEFT  = 1u << 6,
    KEY_RIGHT = 1u << 7,
    // Увага: на HW V0.4 (перевірено журналом u12) KEY_UP приходить від фізичної кнопки ВНИЗ,
    // а KEY_DOWN - від фізичної ВГОРУ. Увесь інтерфейс (генератор, осцилограф, меню свіпу й
    // математики, редактори цифр) уже написано під це; нові обробники мають робити так само.
    KEY_UP    = 1u << 8,   // фізично ВНИЗ
    KEY_DOWN  = 1u << 9,   // фізично ВГОРУ
    KEY_OK    = 1u << 10,
    KEY_CH1   = 1u << 11,
    KEY_CH2   = 1u << 12,
    KEY_SAVE  = 1u << 13,
    KEY_MOVE_LONG = 1u << 14,
    KEY_F2_LONG = 1u << 15,
    KEY_F3_LONG = 1u << 16,
    KEY_POWER = 1u << 17,
    KEY_REPEAT = 1u << 18,
    KEY_AUTO_LONG = 1u << 19,
    KEY_SAVE_LONG = 1u << 20,
    KEY_F4_LONG = 1u << 21,
    KEY_CH1_LONG = 1u << 22,
};

void delay_ms(uint32_t ms);
// Реальний час (u11): мілісекунди від старту та такти ядра (лічильник DWT, 192 МГц).
uint32_t board_millis(void);
uint32_t board_cycles(void);
void gpio_config_mask(uint32_t base, uint16_t mask, uint8_t cfg);
void load_counter_init(void);
uint32_t load_counter_read(void);
uint32_t load_counter_elapsed(uint32_t start, uint32_t end);

// Реальний час за кадрами USB SOF (хост шле їх рівно раз на 1 мс, поки прилад підключено).
// board_loop_mark() викликається на початку кожного проходу головного циклу.
typedef struct {
    uint32_t cpu_khz;      // частота ядра, виміряна SysTick за 8 кадрів SOF (0 - SOF немає)
    uint32_t delay1_us;    // реальна тривалість delay_ms(1), мкс
    uint16_t loop_avg_x10; // середній прохід головного циклу з минулого запиту, 0,1 мс
    uint16_t loop_max_ms;  // найдовший прохід, мс
    uint32_t loops;        // кількість проходів у вимірі
} board_timing_t;

void board_loop_mark(void);
void board_timing_measure(board_timing_t *out); // блокує ~15 мс; скидає статистику циклу

void board_init(void);
void power_key_exti_init(void);
void power_key_irq_handler(void);
uint8_t board_power_off_requested(void);
void board_power_off(void);
void board_backlight_set(uint8_t on);
void board_backlight_set_level(uint8_t percent);
void board_buzzer_init(void);
void board_buzzer_set(uint8_t on);
void board_buzzer_set_full(uint8_t on);
void board_buzzer_set_percent(uint8_t on, uint8_t percent);
void board_buzzer_set_volume(uint8_t percent);
uint8_t board_dmm_beep_active(void);
uint8_t board_dmm_beep_edge_seen(void);
uint32_t board_dmm_beep_edges(void);    // u16: лічильник фронтів сигналу писку (PC9 на HW V0.4)
uint32_t board_dmm_beep_last_ms(void);  // board_millis() останнього фронту
void board_dmm_beep_irq_arm(uint8_t enabled);
void board_dmm_beep_irq_force_full(uint8_t enabled);
void battery_init(void);
void battery_update(void);
void battery_update_charging_status(void);
uint16_t battery_millivolts(void);
uint8_t battery_percent(void);
uint8_t battery_is_charging(void);

void input_init(void);
uint32_t input_read_keys(void);
uint32_t input_pressed_events(void);
