/* 5x7 pixel font table for hub12.c's LED matrix text rendering. */
#ifndef FONT5X7_H
#define FONT5X7_H

#include <avr/pgmspace.h>
#include <stdint.h>

#define FONT_FIRST_CHAR 0x20 /* ' ' */
#define FONT_LAST_CHAR  0x5A /* 'Z' */
#define FONT_NUM_CHARS  (FONT_LAST_CHAR - FONT_FIRST_CHAR + 1)

/* One row per ASCII code FONT_FIRST_CHAR..FONT_LAST_CHAR (space through
 * 'Z' -- covers digits/uppercase/basic punctuation). Lowercase input is
 * folded to uppercase by hub12_draw_text(); anything outside this range
 * is not representable. Each row is 5 columns of bits, bit0=top pixel,
 * bit6=bottom pixel (7 rows tall). Glyphs are the Freetronics DMD
 * library's System5x7 font (github.com/freetronics/DMD), swapped in
 * 2026-07-17 for proven legibility -- same bit0-top encoding as the
 * previous throwaway-script-generated set, so no reordering was needed.
 */
extern const uint8_t font5x7[FONT_NUM_CHARS][5] PROGMEM;

#endif
