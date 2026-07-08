/* wx_nano — Arduino Nano (ATmega328P) bring-up firmware for Phase 4/6 sensor ingest.
 *
 * Purpose right now: prove the serial pipe Nano -> Pi (/dev/ttyUSB0, weather.py's
 * parse_arduino_line()) works end to end, before the BME280/AS3935/wind-vane
 * hardware physically arrives and gets wired to the I2C bus. Emits an empty-field
 * "WX," heartbeat every 2s — the Pi-side parser already treats missing fields as
 * "sensor not present" (see weather.py's _ARDUINO_FIELDS comment), so this is a
 * legitimate degraded reading, not a fake one.
 *
 * Plain avr-libc, no Arduino core/libraries — kept dependency-free since the real
 * sensor drivers (BME280/AS3935 over I2C/TWI) will be added as raw register-level
 * code too once those chips are wired, matching this project's no-speculative-
 * abstraction convention (I2C driver code isn't stubbed in here ahead of having
 * hardware to test it against).
 *
 * Build: see Makefile. Flash target assumes a genuine/FTDI Nano with the classic
 * ATmegaBOOT bootloader at 57600 baud (matches this board's FT232R USB-serial
 * chip, confirmed via lsusb/udevadm before wiring any of this up) — if avrdude
 * reports a sync/signature mismatch, the board likely has Optiboot instead; retry
 * with `make flash BAUD=115200`.
 */
#include <avr/io.h>
#include <util/delay.h>

#define F_CPU_HZ 16000000UL
#define UART_BAUD 9600UL
#define UBRR_VALUE (F_CPU_HZ / 16 / UART_BAUD - 1)

static void uart_init(void) {
    UBRR0H = (uint8_t)(UBRR_VALUE >> 8);
    UBRR0L = (uint8_t)UBRR_VALUE;
    UCSR0B = (1 << TXEN0);                 // transmit only, no need to receive yet
    UCSR0C = (1 << UCSZ01) | (1 << UCSZ00); // 8N1
}

static void uart_putc(char c) {
    while (!(UCSR0A & (1 << UDRE0))) {}
    UDR0 = c;
}

static void uart_puts(const char *s) {
    while (*s) uart_putc(*s++);
}

int main(void) {
    uart_init();
    while (1) {
        uart_puts("WX,\n");
        _delay_ms(2000);
    }
}
