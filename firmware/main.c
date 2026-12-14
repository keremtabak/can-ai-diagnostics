#include <stdint.h>
#include "can_proto.h"

/* STM32F407 UART4 Donanim Kayitlari (Bare-Metal) */
#define UART4_SR   (*(volatile uint32_t *)0x40004C00U)
#define UART4_DR   (*(volatile uint32_t *)0x40004C04U)
#define UART4_CR1  (*(volatile uint32_t *)0x40004C0CU)

#define UART_SR_RXNE (1U << 5)
#define UART_SR_TXE  (1U << 7)

static void uart4_init(void) {
    /* UE (bit 13) | TE (bit 3) | RE (bit 2) */
    UART4_CR1 = (1U << 13) | (1U << 3) | (1U << 2);
}

static void uart4_putc(char c) {
    while ((UART4_SR & UART_SR_TXE) == 0U) {
        /* Gonderim tamponunun bosalmasini bekle */
    }
    UART4_DR = (uint32_t)(uint8_t)c;
}

static char uart4_getc_nonblock(void) {
    if ((UART4_SR & UART_SR_RXNE) != 0U) {
        return (char)(UART4_DR & 0xFFU);
    }
    return 0;
}

static void uart4_puts(const char *s) {
    while (*s != '\0') {
        uart4_putc(*s++);
    }
}

static void uart4_put_hex_nibble(uint8_t n) {
    static const char hex[] = "0123456789ABCDEF";
    uart4_putc(hex[n & 0x0FU]);
}

static void uart4_put_hex8(uint8_t v) {
    uart4_put_hex_nibble((uint8_t)(v >> 4));
    uart4_put_hex_nibble(v);
}

static void send_can_frame(const can_frame_t *f) {
    uart4_puts("CAN:");
    uart4_put_hex_nibble((uint8_t)((f->id >> 8) & 0x0FU));
    uart4_put_hex8((uint8_t)(f->id & 0xFFU));
    uart4_putc(':');
    for (uint8_t i = 0; i < f->dlc; i++) {
        uart4_put_hex8(f->data[i]);
    }
    uart4_puts("\r\n");
}

static void delay_cycles(volatile uint32_t count) {
    while (count-- > 0U) {
        __asm__ volatile ("nop");
    }
}

int main(void) {
    uart4_init();
    uart4_puts("BOOT:STM32F4_CAN_AI_NODE_READY\r\n");

    uint8_t seq = 0U;
    uint8_t fault_mode = 0U; /* 0: Normal, 1: Overtemp, 2: Undervolt, 3: Overcurrent */
    can_frame_t frame;

    while (1) {
        /* Canli ariza enjeksiyonu icin giris kontrolu */
        char cmd = uart4_getc_nonblock();
        if (cmd >= '0' && cmd <= '3') {
            fault_mode = (uint8_t)(cmd - '0');
        }

        /* 14S5P Batarya & Tahrik Varsayilan Degerleri */
        uint16_t voltage_mv = (uint16_t)(51800U + ((seq % 5U) * 20U));
        int16_t  current_ma = (int16_t)(8500 + ((seq % 4U) * 150));
        uint16_t soc_x10    = 825U; /* %82.5 */

        int16_t batt_temp_x10  = (int16_t)(340 + (seq % 6U));  /* 34.0 C */
        int16_t motor_temp_x10 = (int16_t)(480 + (seq % 8U));  /* 48.0 C */
        int16_t inv_temp_x10   = (int16_t)(410 + (seq % 5U));  /* 41.0 C */

        uint16_t rpm        = (uint16_t)(2400U + ((seq % 5U) * 30U));
        int16_t  torque_x10 = 185; /* 18.5 Nm */
        uint8_t  sys_state  = SYS_STATE_OK;

        /* Secili Ariza Senaryosunu Uygula */
        if (fault_mode == 1U) {
            batt_temp_x10 = 865; /* 86.5 C - Kritik Asiri Isinma */
            sys_state = SYS_STATE_SAFE_STOP;
        } else if (fault_mode == 2U) {
            voltage_mv = 41200U; /* 41.2 V - Kritik Dusuk Voltaj */
            sys_state = SYS_STATE_SAFE_STOP;
        } else if (fault_mode == 3U) {
            current_ma = 32000;  /* 32.0 A - Asiri Akim */
            sys_state = SYS_STATE_WARNING;
        }

        /* 1. Guc Paketi (0x100) */
        can_pack_power(&frame, voltage_mv, current_ma, soc_x10, seq);
        send_can_frame(&frame);

        /* 2. Termal Paket (0x101) */
        can_pack_thermal(&frame, batt_temp_x10, motor_temp_x10, inv_temp_x10, seq);
        send_can_frame(&frame);

        /* 3. Surus Paketi (0x102) */
        can_pack_drive(&frame, rpm, torque_x10, sys_state, fault_mode, seq);
        send_can_frame(&frame);

        /* 4. Ariza Varsa DTC Paketi (0x200) */
        if (fault_mode == 1U) {
            can_pack_fault(&frame, DTC_OVERTEMP_BATT, 3U, batt_temp_x10, 1U, seq);
            send_can_frame(&frame);
        } else if (fault_mode == 2U) {
            can_pack_fault(&frame, DTC_UNDERVOLTAGE, 3U, (int16_t)(voltage_mv / 10U), 2U, seq);
            send_can_frame(&frame);
        } else if (fault_mode == 3U) {
            can_pack_fault(&frame, DTC_OVERCURRENT, 2U, current_ma, 3U, seq);
            send_can_frame(&frame);
        }

        seq++;
        delay_cycles(400000U);
    }
}
