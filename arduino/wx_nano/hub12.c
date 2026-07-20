#include "hub12.h"
#include <avr/io.h>
#include <avr/interrupt.h>
#include <avr/pgmspace.h>
#include <util/delay.h>
#include "font5x7.h" /* switched back from font4x6.h 2026-07-17 -- 4x6 was too small to read on the physical panel; 5x7 still fits an 8-row half with a 1px margin */

#define ROW_BYTES (HUB12_COLS / 8) /* 4 bytes per row */

/* Double-buffered: the refresh ISR only ever reads fb[display_buf], app
 * code (hub12_clear/set_pixel/draw_text/invert) only ever writes
 * fb[draw_buf]. Without this, a multi-step redraw (clear, draw glyph,
 * invert -- each touching many bytes over many microseconds) could be
 * read mid-update by the ISR, which runs continuously and asynchronously
 * in the background; that showed up as visible strobing/flicker once the
 * scroll loop started redrawing every ~80ms (a single one-shot static
 * draw never hit this, which is why earlier diagnostics didn't catch
 * it). hub12_present() atomically swaps which buffer is which.
 *
 * draw_buf/display_buf MUST start at different values (1 and 0) -- an
 * earlier version started both at 0, which made every hub12_present()
 * call swap 0 with 0: a permanent no-op that left every draw happening
 * directly in the buffer the ISR was reading, i.e. zero actual
 * protection despite the extra buffer-indexing overhead on every access
 * -- worse than the original single-buffer code, not better. Both
 * buffers are explicitly zeroed in hub12_init() below (not just
 * fb[draw_buf] via hub12_clear()) so the not-yet-presented buffer isn't
 * left showing uninitialized garbage before the first real frame. */
static volatile uint8_t fb[2][HUB12_ROWS][ROW_BYTES];
static volatile uint8_t display_buf = 0;
static uint8_t draw_buf = 1;
volatile uint16_t hub12_ms_ticks = 0;

/* Row-address lines */
#define ADDR_DDR   DDRD
#define ADDR_PORT  PORTD
#define ADDR_A_BIT 6 /* D6 */
#define ADDR_B_BIT 7 /* D7 */

/* Shift/latch/enable lines */
#define CTRL_DDR   DDRB
#define CTRL_PORT  PORTB
#define SCLK_BIT   0 /* D8  latch */
#define EN_BIT     1 /* D9  OE */
#define DATA_BIT   3 /* D11 data */
#define CLK_BIT    5 /* D13 shift clock */

#define HUB12_OE_ACTIVE_LOW 1 /* see hub12.h assumption note */

static inline void oe_disable(void) {
#if HUB12_OE_ACTIVE_LOW
    CTRL_PORT |= (1 << EN_BIT);
#else
    CTRL_PORT &= (uint8_t)~(1 << EN_BIT);
#endif
}

static inline void oe_enable(void) {
#if HUB12_OE_ACTIVE_LOW
    CTRL_PORT &= (uint8_t)~(1 << EN_BIT);
#else
    CTRL_PORT |= (1 << EN_BIT);
#endif
}

static inline void shift_byte(uint8_t b) {
    for (uint8_t i = 0; i < 8; i++) {
        if (b & 0x80) CTRL_PORT |= (1 << DATA_BIT);
        else CTRL_PORT &= (uint8_t)~(1 << DATA_BIT);
        CTRL_PORT |= (1 << CLK_BIT);
        CTRL_PORT &= (uint8_t)~(1 << CLK_BIT);
        b = (uint8_t)(b << 1);
    }
}

static inline void latch_pulse(void) {
    CTRL_PORT |= (1 << SCLK_BIT);
    CTRL_PORT &= (uint8_t)~(1 << SCLK_BIT);
}

/* Physical row for row-group g (0..3), slot i (0..3) within that group.
 * See the row-mapping assumption documented in hub12.h. */
static inline uint8_t row_of(uint8_t g, uint8_t i) {
    return (uint8_t)(g + i * 4);
}

#define HUB12_DEFAULT_BRIGHTNESS 100 /* percent -- boots at full brightness. 2026-07-17: was left at 1 (the dimmest hub12_set_brightness() allows), which meant every boot silently ran at the ~10% duty cycle the busy-wait path clamps up to -- the OPPOSITE of the 2026-07-16 finding that 100% (the only path that skips the busy-wait entirely) is the one confirmed-reliable mode. Nothing else in this firmware called hub12_set_brightness() again after init, so this was live on real hardware, not just a stale comment. */
#define HUB12_TICK_BUDGET_US 900 /* usable window within the ~1000us tick, leaving margin for shift/latch/overhead */

static volatile uint16_t brightness_on_us = 0; /* 0 means "leave OE on for the whole tick", set by hub12_set_brightness() */

void hub12_init(void) {
    ADDR_DDR |= (1 << ADDR_A_BIT) | (1 << ADDR_B_BIT);
    CTRL_DDR |= (1 << SCLK_BIT) | (1 << EN_BIT) | (1 << DATA_BIT) | (1 << CLK_BIT);
    oe_disable();
    ADDR_PORT &= (uint8_t)~((1 << ADDR_A_BIT) | (1 << ADDR_B_BIT));

    for (uint8_t buf = 0; buf < 2; buf++)
        for (uint8_t r = 0; r < HUB12_ROWS; r++)
            for (uint8_t b = 0; b < ROW_BYTES; b++)
                fb[buf][r][b] = 0; /* both buffers, not just draw_buf -- see the fb[]/display_buf/draw_buf comment above */
    hub12_set_brightness(HUB12_DEFAULT_BRIGHTNESS);

    /* Timer1 CTC, 1ms tick @ 16MHz / prescaler 1 (OCR1A=15999 -> 16000
     * counts). One row-group refreshed per tick -> full 4-group frame
     * every 4ms (~250Hz), well above the flicker threshold. */
    TCCR1A = 0;
    OCR1A = 15999;
    TIMSK1 = (1 << OCIE1A);
    TCCR1B = (uint8_t)((1 << WGM12) | (1 << CS10)); /* starts the clock -- set OCR1A/TIMSK1 first */
}

/* Brightness is a bounded busy-wait inside TIMER1_COMPA_vect itself (see
 * below) rather than a second timer/interrupt (OCR1B/COMPB) -- an earlier
 * version used OCR1B to cut OE off early and instead made the display
 * MUCH BRIGHTER on real hardware for reasons that didn't hold up under
 * review; this version's on/off timing is fully contained in one already-
 * verified ISR invocation, so it's straightforward to reason about and
 * matched observed behavior when tested. */
void hub12_set_brightness(uint8_t percent) {
    if (percent < 1) percent = 1;
    if (percent >= 100) { brightness_on_us = 0; return; }
    brightness_on_us = (uint16_t)(((uint32_t)HUB12_TICK_BUDGET_US * percent) / 100);
    /* Floor raised from 20 to 90us 2026-07-16: a live test at the old
     * floor (a single isolated dot, brightness_on_us=20) showed the
     * ENTIRE panel at max brightness instead of one dim dot -- a real
     * hardware limit, not a logic bug (this ISR's on/off sequencing was
     * already verified correct across 10-100%). A pulse this short
     * likely doesn't cleanly charge/discharge the row-driver circuit,
     * so it stops behaving like a short pulse at all. 90us matches the
     * dimmest setting actually confirmed working cleanly (10%,
     * HUB12_TICK_BUDGET_US*10/100=90) -- below that, this clamps rather
     * than re-attempting values known to misbehave on this panel. */
    if (brightness_on_us < 90) brightness_on_us = 90;
}

ISR(TIMER1_COMPA_vect) {
    static uint8_t group = 0;
    hub12_ms_ticks++;

    oe_disable(); /* blank while shifting/latching to avoid ghosting */

    /* This board's real (A,B) -> physical-row-group mapping doesn't
     * reduce to a clean formula derived from a couple of isolated data
     * points -- two earlier attempts (a same-direction offset, then a
     * negation) each matched 2-3 of 4 groups but not all 4, and even
     * contradicted each other on addr_group=0's physical target between
     * separate test sessions. This table comes from a single test that
     * measured all 4 groups together in one pass (2026-07-16, real
     * hardware): sending addr_group=0/1/2/3 physically lit rows
     * belonging to group 1/2/3/0 respectively (physical = (addr_group+1)
     * mod 4). Inverting that so physical == group (the row-group
     * row_of() below actually shifted) gives this lookup table -- if
     * this ever needs re-deriving, prefer one coherent multi-group test
     * over stitching together separate single-value tests. */
    static const uint8_t addr_group_for[4] = {3, 0, 1, 2};
    uint8_t addr_group = addr_group_for[group];
    ADDR_PORT = (uint8_t)((ADDR_PORT & (uint8_t)~((1 << ADDR_A_BIT) | (1 << ADDR_B_BIT)))
                | ((addr_group & 0x01) ? (1 << ADDR_A_BIT) : 0)
                | ((addr_group & 0x02) ? (1 << ADDR_B_BIT) : 0));

    /* Experiment 2026-07-16: real text still looks low-contrast/ghosted
     * even with position/addressing now verified correct -- trying a
     * short settling delay here in case the row-decoder/driver
     * transistors need time to fully switch off the previous group
     * before the next group's data gets shifted in and latched. Cheap
     * and easily reverted if it doesn't help. */
    _delay_us(10);

    /* Order confirmed against Freetronics DMD's scanDisplayBySPI() (same
     * A/B/CLK/SCLK/nOE/R pin scheme) 2026-07-16: per column-byte position,
     * shift the group's 4 rows highest-to-lowest (g+12, g+8, g+4, g) --
     * NOT row-block-at-a-time ascending, which is what this driver
     * originally did and produced scrambled/repeated-stripe output on
     * real hardware. */
    uint8_t d = display_buf;
    for (uint8_t b = 0; b < ROW_BYTES; b++) {
        shift_byte(fb[d][row_of(group, 3)][b]);
        shift_byte(fb[d][row_of(group, 2)][b]);
        shift_byte(fb[d][row_of(group, 1)][b]);
        shift_byte(fb[d][row_of(group, 0)][b]);
    }
    latch_pulse();
    oe_enable();

    if (brightness_on_us > 0) {
        uint16_t us = brightness_on_us;
        while (us--) _delay_us(1); /* bounded busy-wait, deliberately not _delay_us(brightness_on_us) -- that macro requires a compile-time constant */
        oe_disable();
    } /* else: leave enabled for the rest of the tick (full brightness) */

    group = (uint8_t)((group + 1) & 0x03);
}

void hub12_clear(void) {
    for (uint8_t r = 0; r < HUB12_ROWS; r++)
        for (uint8_t b = 0; b < ROW_BYTES; b++)
            fb[draw_buf][r][b] = 0;
}

void hub12_invert(void) {
    for (uint8_t r = 0; r < HUB12_ROWS; r++)
        for (uint8_t b = 0; b < ROW_BYTES; b++)
            fb[draw_buf][r][b] = (uint8_t)~fb[draw_buf][r][b];
}

void hub12_present(void) {
    uint8_t old_display;
    cli();
    old_display = display_buf;
    display_buf = draw_buf;
    sei();
    draw_buf = old_display;
}

void hub12_set_pixel(uint8_t col, uint8_t row, uint8_t on) {
    if (col >= HUB12_COLS || row >= HUB12_ROWS) return;
    /* 2026-07-16 diagnostic on real hardware: this panel's physical
     * col 0/row 0 is the bottom-right corner relative to the group/shift
     * order above (which is otherwise confirmed correct, both against
     * the DMD reference implementation and a live walking-pixel test).
     * Flipping both axes here, at the single entry point, keeps that
     * confirmed shift logic untouched and gives callers (hub12_draw_text
     * etc.) a normal top-left-origin, left-to-right/top-to-bottom
     * coordinate system. */
    col = (uint8_t)(HUB12_COLS - 1 - col);
    row = (uint8_t)(HUB12_ROWS - 1 - row);
    uint8_t byte_idx = col / 8;
    uint8_t bit_idx = (uint8_t)(7 - (col % 8)); /* MSB-first = leftmost col shifted first */
    if (on) fb[draw_buf][row][byte_idx] |= (1 << bit_idx);
    else fb[draw_buf][row][byte_idx] &= (uint8_t)~(1 << bit_idx);
}

void hub12_draw_text(int16_t x_offset, uint8_t y_offset, const char *text, uint8_t scale) {
    if (scale < 1) scale = 1;
    /* Each source font pixel becomes a scale x scale block -- reuses the
     * already-verified 5x7 glyph data as-is. Caller clears the frame
     * (see hub12.h) -- this only ever sets "on" pixels, so multiple
     * calls at different y_offsets compose onto one frame. */
    int16_t x = x_offset;
    for (const char *p = text; *p; p++) {
        uint8_t ch = (uint8_t)*p;
        if (ch >= 'a' && ch <= 'z') ch = (uint8_t)(ch - 32); /* fold lowercase to upper */
        if (ch < FONT_FIRST_CHAR || ch > FONT_LAST_CHAR) ch = '?';
        const uint8_t *glyph = font5x7[ch - FONT_FIRST_CHAR];
        for (uint8_t col = 0; col < 5; col++) {
            uint8_t colbits = pgm_read_byte(&glyph[col]);
            for (uint8_t row = 0; row < 7; row++) {
                if (!(colbits & (1 << row))) continue; /* nothing to do for off pixels -- caller already cleared */
                for (uint8_t sy = 0; sy < scale; sy++) {
                    uint8_t py = (uint8_t)(y_offset + row * scale + sy);
                    for (uint8_t sx = 0; sx < scale; sx++) {
                        int16_t px = (int16_t)(x + col * scale + sx);
                        if (px >= 0 && px < HUB12_COLS && py < HUB12_ROWS) hub12_set_pixel((uint8_t)px, py, 1);
                    }
                }
            }
        }
        x = (int16_t)(x + 6 * scale); /* 5px glyph + 1px spacing, both scaled */
    }
}
