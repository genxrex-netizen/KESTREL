/* Compact 4x6 pixel font -- smaller alternative to font5x7.h, generated
 * the same way (ASCII-art glyph definitions run through a throwaway
 * Python script, not hand-transcribed, to avoid bit-level errors). Only
 * covers what this firmware's actual content needs: space, digits,
 * uppercase, and . , : % - (status line + horoscope text). Characters
 * in 0x20-0x5A not in that set render as a filled placeholder box
 * rather than being omitted, keeping the table dense/contiguous for
 * simple array indexing in hub12_draw_text().
 */
#ifndef FONT4X6_H
#define FONT4X6_H

#include <avr/pgmspace.h>
#include <stdint.h>

#define FONT4X6_FIRST_CHAR 0x20 /* ' ' */
#define FONT4X6_LAST_CHAR  0x5A /* 'Z' */
#define FONT4X6_NUM_CHARS  (FONT4X6_LAST_CHAR - FONT4X6_FIRST_CHAR + 1)

/* One row per ASCII code, 4 columns of bits, bit0=top pixel..bit5=bottom
 * pixel (6 rows tall). */
extern const uint8_t font4x6[FONT4X6_NUM_CHARS][4] PROGMEM;

#endif
