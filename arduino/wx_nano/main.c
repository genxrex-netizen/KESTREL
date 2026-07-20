/* wx_nano — Arduino Nano (ATmega328P) sensor-ingest + LED-matrix firmware
 * for Phase 4/6.
 *
 * Reads a BME280 (temp/humidity/pressure) and AS3935 (lightning) over I2C
 * and emits "WX,key=val,...\n" every 2s over the same UART/protocol the
 * earlier bring-up heartbeat used (Pi-side weather.py's
 * parse_arduino_line() needs no changes). The wind vane isn't wired yet, so
 * wind_dir/wind_speed/gust are never emitted here — per the existing
 * omit-not-fake convention, a missing key means "sensor not present," not 0.
 * If a sensor's init fails (e.g. wrong I2C address, not actually wired),
 * its fields are simply omitted and the other sensor keeps working
 * independently — falls all the way back to the old empty "WX,\n" heartbeat
 * if both fail, same degraded-but-legitimate reading as before.
 *
 * I2C addresses (BME280 0x76, AS3935 0x03) and the AS3935 IRQ pin (D2) are
 * documented assumptions in bme280.h/as3935.h — NOT verified against this
 * specific physical wiring. If a sensor never reports readings, check those
 * comments first before assuming a deeper wiring fault.
 *
 * Also drives a HUB12 P10 LED matrix (see hub12.h/.c for pinout and its
 * own documented assumptions) wired to this same Nano as of 2026-07-16.
 * The panel's refresh is entirely interrupt-driven (Timer1), so it keeps
 * running unattended through this loop's blocking I2C/UART/_delay_ms
 * calls. Display is split into two independently-scrolling lines (top:
 * rows 0-7, bottom: rows 8-15, native 5x7 font). UART RX is enabled
 * (previously TX-only) for three incoming commands: "MSG:<text>\n" (max
 * 48 chars) sets the top line to arbitrary text; "LINE2:<text>\n" (max
 * 120 chars) sets the bottom line (e.g. a horoscope) and, unlike the top
 * line, just sits at its last value with no auto-refresh competing for
 * it; "TIME:HH:MM:SS\n" sets this Nano's running clock (it has no RTC of
 * its own -- the Pi is expected to send this periodically off its system
 * clock; a one-off sync then drifts, since between syncs time is just
 * counted off hub12_ms_ticks). The top line defaults to (and returns to,
 * about 1s after any MSG: override) an auto-generated status line built
 * from the clock plus this Nano's own latest BME280 reading --
 * "HH:MM:SS TT.TF HH% PPPPMB" -- falling back to "NO WX" for the sensor
 * portion if the BME280 never initialized, and omitting the time portion
 * entirely until the first TIME: sync arrives. The bottom line is blank
 * until the first LINE2: arrives.
 *
 * "ALERT:<top>|<bottom>\n" (max 48 chars/line) and "NOALERT\n" (2026-07-17,
 * lightning safety alert) switch the whole panel into two independently-
 * scrolling lines (native 5x7, same layout as the normal MSG:/LINE2: split)
 * instead of the normal clock/weather content -- ALERT: turns this mode on
 * and sets both lines' text (a missing '|' puts the whole body on the top
 * line, bottom stays blank), NOALERT turns it back off. Unlike MSG:/LINE2:,
 * this fully replaces the display rather than composing alongside it, since
 * a safety message is meant to be unmissable. No blink -- an earlier
 * hard on/off blink (~400ms) was tried and live-rejected as too much;
 * steady scrolling text plus the full-panel takeover is unmissable enough
 * on its own. (A brightness pulse was never attempted: this panel's
 * brightness path is known-unreliable with sparse content below 100%.)
 *
 * Plain avr-libc, no Arduino core/libraries, matching this project's
 * dependency-free convention (see twi.c/bme280.c/as3935.c/hub12.c).
 */
#include <avr/io.h>
#include <avr/interrupt.h>
#include <util/delay.h>
#include <stdint.h>
#include <string.h>
#include "twi.h"
#include "bme280.h"
#include "as3935.h"
#include "hub12.h"

#define F_CPU_HZ 16000000UL
#define UART_BAUD 9600UL
#define UBRR_VALUE (F_CPU_HZ / 16 / UART_BAUD - 1)

#define MSG_MAX_LEN 48
#define LINE2_MAX_LEN 220 /* room for a real horoscope-length snippet, not just a short status line */
#define ALERT_LINE_MAX_LEN 48 /* per line, same budget as MSG_MAX_LEN -- safety messages are short by nature */
#define RX_LINE_MAX 230 /* covers "LINE2:" + LINE2_MAX_LEN, the longest of the commands */
#define LED_FONT_SCALE 1 /* native size -- a 2x glyph (14 rows) doesn't fit an 8-row half. 2026-07-17: font switched back from 4x6 to 5x7 (font5x7.h) for legibility -- 7px tall leaves only a 1px margin in each 8-row half, still fits at scale 1 */

static volatile uint8_t msg_dirty = 0;
static char msg_staging[MSG_MAX_LEN + 1];
static uint8_t msg_staging_len = 0;
static char msg_active[MSG_MAX_LEN + 1] = "GOBOX READY";

static volatile uint8_t line2_dirty = 0;
static char line2_staging[LINE2_MAX_LEN + 1];
static uint8_t line2_staging_len = 0;
static char line2_active[LINE2_MAX_LEN + 1] = "";

static volatile uint8_t alert_dirty = 0;
static volatile uint8_t alert_active = 0; /* full-panel mode switch -- set/cleared directly from the RX ISR, read from led_task() in the main loop */
static char alert_top_staging[ALERT_LINE_MAX_LEN + 1];
static uint8_t alert_top_staging_len = 0;
static char alert_top_text[ALERT_LINE_MAX_LEN + 1] = "";
static char alert_bottom_staging[ALERT_LINE_MAX_LEN + 1];
static uint8_t alert_bottom_staging_len = 0;
static char alert_bottom_text[ALERT_LINE_MAX_LEN + 1] = "";

static char rx_line[RX_LINE_MAX + 1];
static uint8_t rx_len = 0;

/* Running clock, set by "TIME:HH:MM:SS" and advanced off hub12_ms_ticks
 * between syncs (see get_current_time()). volatile: written by the RX
 * ISR, read from the main loop. */
static volatile uint8_t clock_h = 0, clock_m = 0, clock_s = 0;
static volatile uint16_t clock_sync_tick = 0;
static volatile uint8_t clock_synced = 0;

/* Latest BME280 reading, stashed here (in addition to being sent over
 * UART as before) so the LED status line can use it without a second
 * I2C read. Plain (non-volatile) statics -- both written and read only
 * from normal main-loop code, no ISR involved. */
static int16_t last_temp_f_c100 = 0;
static uint16_t last_humidity_c100 = 0;
static uint32_t last_pressure_c100 = 0;
static uint8_t have_reading = 0;

static void uart_init(void) {
    UBRR0H = (uint8_t)(UBRR_VALUE >> 8);
    UBRR0L = (uint8_t)UBRR_VALUE;
    UCSR0B = (1 << TXEN0) | (1 << RXEN0) | (1 << RXCIE0); // now RX too, for LED text commands
    UCSR0C = (1 << UCSZ01) | (1 << UCSZ00); // 8N1
}

/* Accumulates incoming bytes into rx_line; on a line terminator, handles
 * four prefixes: "MSG:<text>" stages <text> as the top line (msg_active
 * itself is only written by led_task() in the main loop, under a brief
 * cli()/sei() section, so there's no torn read between this ISR and the
 * render path); "LINE2:<text>" stages <text> as the bottom line the same
 * way; "TIME:HH:MM:SS" sets clock_h/m/s and records hub12_ms_ticks as
 * the sync point; "BRIGHT:<0-100>" calls hub12_set_brightness() directly
 * (safe from here -- AVR ISRs don't nest, so this can't race the Timer1
 * refresh ISR that reads brightness_on_us). No bounds/digit validation
 * on the TIME: fields beyond length -- it's a trusted local serial link
 * from the Pi, not an untrusted input surface. */
ISR(USART_RX_vect) {
    uint8_t c = UDR0;
    if (c == '\n' || c == '\r') {
        if (rx_len >= 4 && rx_line[0] == 'M' && rx_line[1] == 'S' && rx_line[2] == 'G' && rx_line[3] == ':') {
            uint8_t n = (uint8_t)(rx_len - 4);
            if (n > MSG_MAX_LEN) n = MSG_MAX_LEN;
            for (uint8_t i = 0; i < n; i++) msg_staging[i] = rx_line[4 + i];
            msg_staging_len = n;
            msg_dirty = 1;
        } else if (rx_len >= 6 && rx_line[0] == 'L' && rx_line[1] == 'I' && rx_line[2] == 'N' && rx_line[3] == 'E' && rx_line[4] == '2' && rx_line[5] == ':') {
            uint8_t n = (uint8_t)(rx_len - 6);
            if (n > LINE2_MAX_LEN) n = LINE2_MAX_LEN;
            for (uint8_t i = 0; i < n; i++) line2_staging[i] = rx_line[6 + i];
            line2_staging_len = n;
            line2_dirty = 1;
        } else if (rx_len >= 13 && rx_line[0] == 'T' && rx_line[1] == 'I' && rx_line[2] == 'M' && rx_line[3] == 'E' && rx_line[4] == ':') {
            clock_h = (uint8_t)((rx_line[5] - '0') * 10 + (rx_line[6] - '0'));
            clock_m = (uint8_t)((rx_line[8] - '0') * 10 + (rx_line[9] - '0'));
            clock_s = (uint8_t)((rx_line[11] - '0') * 10 + (rx_line[12] - '0'));
            clock_sync_tick = hub12_ms_ticks;
            clock_synced = 1;
        } else if (rx_len >= 7 && rx_line[0] == 'B' && rx_line[1] == 'R' && rx_line[2] == 'I' && rx_line[3] == 'G' && rx_line[4] == 'H' && rx_line[5] == 'T' && rx_line[6] == ':') {
            uint8_t v = 0;
            for (uint8_t i = 7; i < rx_len && rx_line[i] >= '0' && rx_line[i] <= '9'; i++)
                v = (uint8_t)(v * 10 + (uint8_t)(rx_line[i] - '0'));
            hub12_set_brightness(v);
        } else if (rx_len >= 6 && rx_line[0] == 'A' && rx_line[1] == 'L' && rx_line[2] == 'E' && rx_line[3] == 'R' && rx_line[4] == 'T' && rx_line[5] == ':') {
            /* Body is "<top>|<bottom>" -- find the '|' first, defaulting to
             * "whole body is the top line, bottom stays blank" if there
             * isn't one (a malformed/short send shouldn't crash the parse). */
            uint8_t body_len = (uint8_t)(rx_len - 6);
            uint8_t pipe_at = body_len;
            for (uint8_t i = 0; i < body_len; i++) {
                if (rx_line[6 + i] == '|') { pipe_at = i; break; }
            }
            uint8_t top_n = pipe_at;
            if (top_n > ALERT_LINE_MAX_LEN) top_n = ALERT_LINE_MAX_LEN;
            for (uint8_t i = 0; i < top_n; i++) alert_top_staging[i] = rx_line[6 + i];
            alert_top_staging_len = top_n;

            uint8_t bot_n = 0;
            if (pipe_at < body_len) {
                bot_n = (uint8_t)(body_len - pipe_at - 1);
                if (bot_n > ALERT_LINE_MAX_LEN) bot_n = ALERT_LINE_MAX_LEN;
                for (uint8_t i = 0; i < bot_n; i++) alert_bottom_staging[i] = rx_line[6 + pipe_at + 1 + i];
            }
            alert_bottom_staging_len = bot_n;

            alert_dirty = 1;
            alert_active = 1;
        } else if (rx_len == 7 && rx_line[0] == 'N' && rx_line[1] == 'O' && rx_line[2] == 'A' && rx_line[3] == 'L' && rx_line[4] == 'E' && rx_line[5] == 'R' && rx_line[6] == 'T') {
            alert_active = 0;
        }
        rx_len = 0;
    } else if (rx_len < RX_LINE_MAX) {
        rx_line[rx_len++] = (char)c;
    } /* else: line too long — extra bytes dropped until the next terminator */
}

/* Computes the current wall-clock time from the last TIME: sync plus
 * elapsed hub12_ms_ticks. h=99 signals "never synced yet" to callers.
 * Reads clock_h/m/s/clock_sync_tick under a brief critical section since
 * the RX ISR can update all four together and they need to be read as a
 * consistent group, not torn mid-update. */
static void get_current_time(uint8_t *h, uint8_t *m, uint8_t *s) {
    uint8_t sh, sm, ss, synced;
    uint16_t sync_tick;
    cli();
    sh = clock_h; sm = clock_m; ss = clock_s; sync_tick = clock_sync_tick; synced = clock_synced;
    sei();
    if (!synced) { *h = 99; *m = 99; *s = 99; return; }
    uint16_t elapsed_ms = (uint16_t)(hub12_ms_ticks - sync_tick); /* correct even across a tick wrap, as long as TIME: syncs happen well under every 65s */
    uint32_t elapsed_s = elapsed_ms / 1000UL;
    uint32_t total = (uint32_t)sh * 3600UL + (uint32_t)sm * 60UL + ss + elapsed_s;
    total %= 86400UL;
    *h = (uint8_t)(total / 3600UL);
    *m = (uint8_t)((total % 3600UL) / 60UL);
    *s = (uint8_t)(total % 60UL);
}

/* Builds "HH:MM:SS TT.TF HH% PPPPMB" (time portion omitted until the
 * first TIME: sync) into out, NUL-terminated, never exceeding maxlen. */
static void build_status_line(char *out, uint8_t maxlen) {
    uint8_t pos = 0;
    uint8_t h, m, s;
    get_current_time(&h, &m, &s);
    if (h != 99) {
        out[pos++] = (char)('0' + h / 10); out[pos++] = (char)('0' + h % 10); out[pos++] = ':';
        out[pos++] = (char)('0' + m / 10); out[pos++] = (char)('0' + m % 10); out[pos++] = ':';
        out[pos++] = (char)('0' + s / 10); out[pos++] = (char)('0' + s % 10);
        out[pos++] = ' ';
    }
    if (have_reading) {
        int32_t t = last_temp_f_c100;
        if (t < 0) { out[pos++] = '-'; t = -t; }
        int32_t whole = t / 100;
        int32_t frac_tenths = (t % 100) / 10; /* one decimal place, not two -- keeps the line short enough to scroll cleanly */
        if (whole >= 100) out[pos++] = (char)('0' + (whole / 100) % 10);
        if (whole >= 10) out[pos++] = (char)('0' + (whole / 10) % 10);
        out[pos++] = (char)('0' + whole % 10);
        out[pos++] = '.'; out[pos++] = (char)('0' + frac_tenths); out[pos++] = 'F'; out[pos++] = ' ';

        uint16_t hum = (uint16_t)(last_humidity_c100 / 100);
        if (hum >= 10) out[pos++] = (char)('0' + (hum / 10) % 10);
        out[pos++] = (char)('0' + hum % 10);
        out[pos++] = '%'; out[pos++] = ' ';

        uint32_t pr = last_pressure_c100 / 100;
        if (pr >= 1000) out[pos++] = (char)('0' + (pr / 1000) % 10);
        out[pos++] = (char)('0' + (pr / 100) % 10);
        out[pos++] = (char)('0' + (pr / 10) % 10);
        out[pos++] = (char)('0' + pr % 10);
        out[pos++] = 'M'; out[pos++] = 'B';
    } else {
        out[pos++] = 'N'; out[pos++] = 'O'; out[pos++] = ' '; out[pos++] = 'W'; out[pos++] = 'X';
    }
    if (pos > maxlen) pos = maxlen;
    out[pos] = '\0';
}

/* Called frequently from the main loop (not from an ISR — it calls
 * hub12_draw_text(), which walks PROGMEM and re-renders the whole
 * framebuffer, too much work to do at interrupt priority). Drives a
 * two-line split display: top line (rows 0-7) is the auto status line
 * (clock + weather, regenerated ~1x/sec), bottom line (rows 8-15) is
 * externally-supplied content (LINE2:, e.g. a horoscope) with no
 * auto-generation of its own -- it just sits at its last-received text,
 * or blank until the first LINE2: arrives. Both scroll independently. A
 * manually-sent MSG: only sticks for up to ~1s before the next
 * auto-refresh overwrites the top line -- fine for this session's scope,
 * revisit priority/duration if a manual message needs to persist longer.
 * LINE2: has no such auto-refresh competing with it, so it persists
 * until replaced. */
static void led_task(void) {
    static int16_t scroll_x1 = HUB12_COLS;
    static int16_t scroll_x2 = HUB12_COLS;
    static int16_t scroll_xa_top = HUB12_COLS;
    static int16_t scroll_xa_bot = HUB12_COLS;
    static uint8_t scroll2_accum = 0; /* fixed-point accumulator (fifths) -- line2 moves at 6/5 = 1.2x line1's per-tick pixel rate. A plain shorter time interval can't do this: led_task() itself is only called every 100ms from main()'s loop, which already exceeds both lines' old 80ms threshold, so the real bottleneck is the outer call cadence, not the interval number. */
    static uint16_t last_scroll_tick = 0;
    static uint16_t last_status_tick = 0;

    if (alert_dirty) {
        cli();
        uint8_t top_len = alert_top_staging_len;
        for (uint8_t i = 0; i < top_len; i++) alert_top_text[i] = alert_top_staging[i];
        alert_top_text[top_len] = '\0';
        uint8_t bot_len = alert_bottom_staging_len;
        for (uint8_t i = 0; i < bot_len; i++) alert_bottom_text[i] = alert_bottom_staging[i];
        alert_bottom_text[bot_len] = '\0';
        alert_dirty = 0;
        sei();
        scroll_xa_top = HUB12_COLS;
        scroll_xa_bot = HUB12_COLS;
    }

    if (msg_dirty) {
        cli();
        uint8_t len = msg_staging_len;
        for (uint8_t i = 0; i < len; i++) msg_active[i] = msg_staging[i];
        msg_active[len] = '\0';
        msg_dirty = 0;
        sei();
        scroll_x1 = HUB12_COLS;
    }

    if (line2_dirty) {
        cli();
        uint8_t len = line2_staging_len;
        for (uint8_t i = 0; i < len; i++) line2_active[i] = line2_staging[i];
        line2_active[len] = '\0';
        line2_dirty = 0;
        sei();
        scroll_x2 = HUB12_COLS;
        scroll2_accum = 0;
    }

    uint16_t now = hub12_ms_ticks;
    if ((uint16_t)(now - last_status_tick) >= 1000) { /* ~1x/sec -- ticking clock without needless redraw churn */
        last_status_tick = now;
        build_status_line(msg_active, MSG_MAX_LEN);
        /* deliberately not resetting scroll_x1 here -- letting the scroll
         * position free-run means the line keeps moving smoothly even as
         * its content refreshes every second, instead of jumping back to
         * the right edge each time */
    }

    if ((uint16_t)(now - last_scroll_tick) >= 80) { /* ~12.5 scroll steps/sec */
        last_scroll_tick = now;

        if (alert_active) {
            scroll_xa_top--;
            int16_t text_wa_top = (int16_t)(strlen(alert_top_text) * 6 * LED_FONT_SCALE);
            if (scroll_xa_top < -text_wa_top) scroll_xa_top = HUB12_COLS;

            scroll_xa_bot--;
            int16_t text_wa_bot = (int16_t)(strlen(alert_bottom_text) * 6 * LED_FONT_SCALE);
            if (scroll_xa_bot < -text_wa_bot) scroll_xa_bot = HUB12_COLS;

            hub12_clear();
            hub12_draw_text(scroll_xa_top, 0, alert_top_text, LED_FONT_SCALE);
            hub12_draw_text(scroll_xa_bot, 9, alert_bottom_text, LED_FONT_SCALE); /* row9 not row8, same reasoning as the normal-mode split below */
            hub12_invert();
            hub12_present();
        } else {
            scroll_x1--;
            int16_t text_w1 = (int16_t)(strlen(msg_active) * 6 * LED_FONT_SCALE) /* 5px glyph + 1px spacing at scale 1, per hub12_draw_text()'s x-advance */;
            if (scroll_x1 < -text_w1) scroll_x1 = HUB12_COLS;

            scroll2_accum = (uint8_t)(scroll2_accum + 6); /* 20% faster than line1: 6/5 = 1.2px/tick on average */
            while (scroll2_accum >= 5) {
                scroll2_accum = (uint8_t)(scroll2_accum - 5);
                scroll_x2--;
            }
            int16_t text_w2 = (int16_t)(strlen(line2_active) * 6 * LED_FONT_SCALE) /* 5px glyph + 1px spacing at scale 1, per hub12_draw_text()'s x-advance */;
            if (scroll_x2 < -text_w2) scroll_x2 = HUB12_COLS;

            hub12_clear(); /* once per frame -- hub12_draw_text() no longer clears, so both lines compose onto this */
            hub12_draw_text(scroll_x1, 0, msg_active, LED_FONT_SCALE);
            hub12_draw_text(scroll_x2, 9, line2_active, LED_FONT_SCALE); /* 9 not 8: a 7-row glyph in an 8-row half always leaves 1px dark; this puts that gap at row8 (the seam between the two lines) instead of row15 (the panel's physical bottom edge), so the full 16-row panel actually gets used */
            hub12_invert(); /* 2026-07-16: this panel visually shows hub12_draw_text()'s "on" bits dark and "off" bits lit -- inverting here matches the intended dark-background/lit-text look. See hub12_invert()'s doc comment. */
            hub12_present(); /* atomic swap -- without this, the refresh ISR can read a half-drawn/half-inverted frame mid-update, seen as strobing/flicker on real hardware */
        }
    }
}

static void uart_putc(char c) {
    while (!(UCSR0A & (1 << UDRE0))) {}
    UDR0 = c;
}

static void uart_puts(const char *s) {
    while (*s) uart_putc(*s++);
}

/* Prints a signed fixed-point value stored as hundredths (7234 -> "72.34",
 * -150 -> "-1.50") without pulling in avr-libc's float printf support. */
static void uart_put_fixed2(int32_t hundredths) {
    if (hundredths < 0) {
        uart_putc('-');
        hundredths = -hundredths;
    }
    int32_t whole = hundredths / 100;
    int32_t frac = hundredths % 100;

    char buf[12];
    int8_t i = 0;
    if (whole == 0) {
        buf[i++] = '0';
    } else {
        char tmp[10];
        int8_t j = 0;
        while (whole > 0) { tmp[j++] = (char)('0' + (whole % 10)); whole /= 10; }
        while (j > 0) buf[i++] = tmp[--j];
    }
    buf[i++] = '.';
    buf[i++] = (char)('0' + (frac / 10));
    buf[i++] = (char)('0' + (frac % 10));
    buf[i] = '\0';
    uart_puts(buf);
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

int main(void) {
    uart_init();
    twi_init();
    hub12_init(); /* starts the Timer1 refresh ISR's registers, but it won't fire until sei() below */
    _delay_ms(50); // let sensors finish power-on reset before the first I2C transaction

    uint8_t bme_ok = (bme280_init() == 0);
    uint8_t as_ok = (as3935_init() == 0);

    sei(); /* first use of interrupts in this firmware: HUB12 refresh (Timer1) + UART RX */

    for (;;) {
        uart_puts("WX,");

        if (bme_ok) {
            int16_t temp_f_c100;
            uint16_t humidity_c100;
            uint32_t pressure_c100;
            if (bme280_read(&temp_f_c100, &humidity_c100, &pressure_c100) == 0) {
                last_temp_f_c100 = temp_f_c100;
                last_humidity_c100 = humidity_c100;
                last_pressure_c100 = pressure_c100;
                have_reading = 1;
                uart_puts("temp_f=");
                uart_put_fixed2(temp_f_c100);
                uart_puts(",humidity=");
                uart_put_fixed2((int32_t)humidity_c100);
                uart_puts(",pressure_mb=");
                uart_put_fixed2((int32_t)pressure_c100);
                uart_putc(',');
            }
        }

        if (as_ok) {
            uint8_t distance_km;
            if (as3935_poll(&distance_km)) {
                uart_puts("lightning_dist_km=");
                uart_put_u8(distance_km);
                uart_puts(",lightning_strikes=1,");
            }
        }

        uart_puts("\n");

        /* Same ~2s cadence as before, just broken into 100ms slices so the
         * LED scroller (needs ~80ms-granularity updates) isn't stalled by
         * one long blocking delay -- the HUB12 refresh ISR itself doesn't
         * need this (it fires on its own via Timer1 regardless of what the
         * main loop is doing), but led_task()'s scroll-position advance and
         * text-to-framebuffer render happen here in normal code, not in an
         * ISR, so they need the main loop to actually reach them. */
        for (uint8_t i = 0; i < 20; i++) {
            led_task();
            _delay_ms(100);
        }
    }
}
