/* Driver for a single-color P10 HUB12 LED matrix (32 cols x 16 rows,
 * 1/4 scan), sharing this Nano with the Phase 4 BME280/AS3935 weather
 * sensors. Plain avr-libc, no Arduino core/libraries, matching this
 * project's dependency-free convention (see twi.c/bme280.c/as3935.c).
 *
 * Refresh is entirely interrupt-driven (Timer1 CTC, ~1ms tick, one
 * row-group per tick), so it keeps running even during the weather
 * code's blocking I2C/UART calls and _delay_ms() waits -- none of
 * twi.c/uart_putc/_delay_ms ever clears the global interrupt flag, so
 * this ISR is never starved by the sensor loop. main() just needs to
 * call sei() once after hub12_init().
 *
 * Pins as wired 2026-07-16 (Nano digital -> AVR port/bit):
 *   D6  (PD6) -> A    (row address bit 0)
 *   D7  (PD7) -> B    (row address bit 1)
 *   D8  (PB0) -> SCLK (latch/STB, pulsed to transfer shift reg -> output)
 *   D9  (PB1) -> EN   (OE, ASSUMED active-low: LOW = display on. If the
 *                       panel stays dark or always fully lit regardless
 *                       of data, flip HUB12_OE_ACTIVE_LOW in hub12.c first.)
 *   D11 (PB3) -> DATA (R, serial column data, MSB shifted first)
 *   D13 (PB5) -> CLK  (shift clock, data latched on rising edge -- note
 *                       D13 is also the Nano's onboard "L" LED pin, so it
 *                       will flicker/glow during refresh; that's cosmetic,
 *                       not a fault)
 *
 * Row-group mapping: a 1/4-scan panel with only A/B (2 address lines) +
 * one DATA line lights 4 physical rows at once per address state (16
 * rows / 4 states = 4 rows/state), requiring 4 rows' worth of columns
 * (128 bits) shifted per state. Row-group g (g=0..3) covers physical
 * rows {g, g+4, g+8, g+12}. This board is a P10(1R)-V701C (confirmed via
 * its silkscreen: 16x 74HC595 = 128-bit shift chain, 74HC138 row
 * decoder, 74HC245 buffer) -- the shift order (per column-byte position,
 * highest row of the group to lowest: g+12, g+8, g+4, g) was confirmed
 * 2026-07-16 against Freetronics DMD's scanDisplayBySPI(), the reference
 * implementation for this exact A/B/CLK/SCLK/nOE/R pin scheme, after an
 * earlier ascending/row-block-order attempt produced scrambled/repeated
 * stripes on this physical panel. Re-verify with the walking-pixel
 * diagnostic (diag_main.c) before trusting this comment over the code.
 */
#ifndef HUB12_H
#define HUB12_H

#include <stdint.h>

#define HUB12_COLS 32
#define HUB12_ROWS 16

/* Incremented every ~1ms by the refresh ISR; main.c uses this for
 * scroll-timing without needing a second hardware timer. */
extern volatile uint16_t hub12_ms_ticks;

void hub12_init(void);
void hub12_clear(void);

/* Flips every pixel in the current framebuffer (lit<->dark). Call after
 * hub12_draw_text() to swap which pixels are lit. */
void hub12_invert(void);

/* Double-buffered display: hub12_clear/set_pixel/draw_text/invert all
 * draw into an off-screen buffer that the refresh ISR never reads.
 * ALWAYS call this once a frame is fully drawn, even for a single
 * one-shot static draw -- draw_buf and display_buf start on genuinely
 * different buffers (required for this function's own swap to work at
 * all), so nothing drawn is visible until presented. */
void hub12_present(void);

/* Display brightness as a percentage (1-100) of full duty cycle, applied
 * via a bounded busy-wait inside the refresh ISR itself (an earlier
 * OCR1B/second-interrupt approach made the display get BRIGHTER as the
 * requested percentage went down, an anomaly that didn't hold up under
 * review -- see hub12.c). hub12_init() sets a default (see
 * HUB12_DEFAULT_BRIGHTNESS in hub12.c); call this afterward to change
 * it. */
void hub12_set_brightness(uint8_t percent);

/* col: 0-31 (left to right), row: 0-15 (top to bottom). Out-of-range
 * coordinates are silently ignored (used for clipping scrolled text). */
void hub12_set_pixel(uint8_t col, uint8_t row, uint8_t on);

/* Renders text starting at pixel column x_offset (may be negative or
 * beyond HUB12_COLS -- used for scrolling) and top row y_offset, with
 * each font pixel drawn as a scale x scale block (scale=1 is the native
 * 5x7 glyph size). Does NOT clear the framebuffer -- call hub12_clear()
 * once per frame yourself before drawing one or more lines (e.g. a
 * top/bottom split display), so multiple hub12_draw_text() calls can
 * compose onto the same frame instead of each erasing the last. */
void hub12_draw_text(int16_t x_offset, uint8_t y_offset, const char *text, uint8_t scale);

#endif
