/* Throwaway diagnostic, round 6: isolating a brightness report --
 * "dimming is backwards, full bright at 1%" -- from the two-line real
 * content (auto status + horoscope, both now denser with the smaller
 * 4x6 font) that was on screen when it was reported. This draws ONE
 * static dot near center at 1% brightness (the same extreme-low value
 * HUB12_DEFAULT_BRIGHTNESS was just set to), with nothing else lit, to
 * see whether a single pixel's actual intensity is genuinely bright
 * (real bug in the busy-wait duty-cycle path at values this low, never
 * tested before -- prior validation only covered 10-100%) or dim (the
 * "full bright" report was about how much of the screen was lit by the
 * two lines of real text, not per-pixel intensity).
 */
#include <avr/interrupt.h>
#include <util/delay.h>
#include "hub12.h"

int main(void) {
    hub12_init();
    hub12_set_brightness(1);
    sei();

    hub12_clear();
    hub12_set_pixel(16, 8, 1);
    hub12_present();

    for (;;) { }
}
