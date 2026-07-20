/* Throwaway HUB12 wiring diagnostic — NOT part of the real firmware
 * (main.c). Walks a single lit pixel across known (row,col) coordinates
 * in hub12.c's logical framebuffer and announces each one over UART, so
 * the actual physical row/column mapping can be read back from what's
 * observed on the panel instead of guessed. Build/flash with `make
 * flash-diag`; restore the real firmware afterward with `make flash`
 * (main.hex is untouched by this).
 *
 * Two phases, each holding a pixel for ~700ms:
 *   Phase COL: lights (row=0, col=0..31) in order, left-to-right in
 *     logical coordinates — reveals column bit-order/direction.
 *   Phase ROW: lights (row=0..15, col=0) in order, top-to-bottom in
 *     logical coordinates — reveals row-group order, and whether
 *     logically-distinct rows actually land on distinct physical rows
 *     at all (vs. only 4 physical positions repeating, which was the
 *     suspected cause of the "repeated stripes" symptom).
 */
#include <avr/io.h>
#include <avr/interrupt.h>
#include <util/delay.h>
#include <stdint.h>
#include "hub12.h"

#define F_CPU_HZ 16000000UL
#define UART_BAUD 9600UL
#define UBRR_VALUE (F_CPU_HZ / 16 / UART_BAUD - 1)

static void uart_init(void) {
    UBRR0H = (uint8_t)(UBRR_VALUE >> 8);
    UBRR0L = (uint8_t)UBRR_VALUE;
    UCSR0B = (1 << TXEN0);
    UCSR0C = (1 << UCSZ01) | (1 << UCSZ00);
}

static void uart_putc(char c) {
    while (!(UCSR0A & (1 << UDRE0))) {}
    UDR0 = c;
}

static void uart_puts(const char *s) {
    while (*s) uart_putc(*s++);
}

static void uart_put_u8(uint8_t v) {
    char buf[4];
    int8_t i = 0;
    if (v == 0) {
        buf[i++] = '0';
    } else {
        char tmp[3];
        int8_t j = 0;
        while (v > 0) { tmp[j++] = (char)('0' + (v % 10)); v /= 10; }
        while (j > 0) buf[i++] = tmp[--j];
    }
    buf[i] = '\0';
    uart_puts(buf);
}

static void show(uint8_t row, uint8_t col) {
    uart_puts("PIXEL row=");
    uart_put_u8(row);
    uart_puts(" col=");
    uart_put_u8(col);
    uart_puts("\n");
    hub12_clear();
    hub12_set_pixel(col, row, 1);
    hub12_present(); /* required -- draw_buf/display_buf are different buffers (see hub12.c), nothing drawn is visible until presented */
    _delay_ms(700);
}

int main(void) {
    uart_init();
    hub12_init();
    sei();
    _delay_ms(500);

    for (;;) {
        uart_puts("=== PHASE COL (row=0, col 0..31 left to right) ===\n");
        for (uint8_t c = 0; c < HUB12_COLS; c++) show(0, c);

        uart_puts("=== PHASE ROW (col=0, row 0..15 top to bottom) ===\n");
        for (uint8_t r = 0; r < HUB12_ROWS; r++) show(r, 0);
    }
}
