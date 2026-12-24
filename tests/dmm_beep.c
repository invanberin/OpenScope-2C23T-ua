// HW4.0 beep output of the DMM IC: PC9 edges in src/board.c. How long one beep lasts is decided in
// src/main.c (tests/contact_beep.c). This fork does not use upstream's TMR6 timeout: the IC sends
// bursts while the leads stay shorted, and a 3 ms timeout would sound every burst as a separate beep.
#include <assert.h>
#include <stdio.h>
#include "sparse_regs.h"
#define __asm__
#define volatile(...)
#include "../src/board.c"
#undef volatile
#undef __asm__

static void edge(void) { pc9_set(0); EXTI_PR |= PC9_BIT; EXTI9_5_IRQHandler(); pc9_set(1); }
static int ccen(void) { return !!(TMR_CCEN(TMR5_BASE) & (1u << 4)); }

int main(void) {
    RCC_CFGR = 0; // 8 MHz
    pc9_set(1);
    board_init();
    board_buzzer_init();

    assert(((GPIO_CRH(GPIOC_BASE) >> 4) & 0xFu) == 0x8u && (GPIO_ODR(GPIOC_BASE) & PC9_BIT));
    assert(((AFIO_EXTICR3 >> 4) & 0xFu) == 0x2u);
    assert((EXTI_FTSR & PC9_BIT) && !(EXTI_RTSR & PC9_BIT) && (EXTI_IMR & PC9_BIT));
    assert(REG32(NVIC_ISER0) & (1u << 23));

    // Disarmed: the edge is counted, nothing sounds.
    edge();
    assert(board_dmm_beep_edges() == 1 && board_dmm_beep_edge_seen() && !board_dmm_beep_edge_seen());
    assert(!ccen());

    // Armed: the first edge starts the tone at once, later ones leave it alone.
    board_buzzer_set_volume(30);
    board_dmm_beep_irq_force_full(1);
    board_dmm_beep_irq_arm(1);
    edge();
    assert(ccen() && TMR_C2DT(TMR5_BASE) == 500u);
    edge();
    assert(board_dmm_beep_edges() == 3 && ccen());
    board_buzzer_set_full(0);
    assert(!ccen());
    edge();
    assert(ccen()); // and it starts again after the main loop has switched it off
    board_buzzer_set_full(0);

    // The line is high when the interrupt is served: noise, ignored.
    pc9_set(1);
    EXTI_PR |= PC9_BIT;
    EXTI9_5_IRQHandler();
    assert(board_dmm_beep_edges() == 4 && !ccen());

    // The age of the last edge is real time: the core sleeps between main-loop passes, so the DWT
    // cycle counter stands still while TMR2 keeps running.
    TMR_CNT(TMR2_BASE) = 1000000u;
    (void)board_millis();
    edge();
    REG32(0xE0001004u) += 1000u;
    TMR_CNT(TMR2_BASE) += 450000u;
    assert(board_millis() - board_dmm_beep_last_ms() == 450u);
    TMR_CNT(TMR2_BASE) = 0xFFFFFF00u; // across the counter wrap
    (void)board_millis();
    edge();
    TMR_CNT(TMR2_BASE) = 9744u;
    assert(board_millis() - board_dmm_beep_last_ms() == 10u);

    board_dmm_beep_irq_arm(0);
    board_buzzer_set_full(0);
    edge();
    assert(!ccen());

    puts("dmm_beep: PC9 edge start, noise, disarm and edge age across sleep passed");
    return 0;
}
