/* AS3935 Franklin lightning sensor driver — raw I2C register access. */
#ifndef AS3935_H
#define AS3935_H

#include <stdint.h>

/* I2C 7-bit address. The datasheet allows 0x01/0x02/0x03 depending on how
 * the board's address-select pins (A0/A1) are strapped; most breakout
 * boards (SparkFun, DFRobot, generic modules) tie both high by default,
 * giving 0x03. NOT VERIFIED against this physical board — if
 * as3935_init() fails, try 0x01/0x02 before assuming a wiring fault. */
#ifndef AS3935_I2C_ADDR
#define AS3935_I2C_ADDR 0x03
#endif

/* IRQ pin: the chip drives this high when an interrupt is pending. Polled
 * here (not edge-interrupt-driven) since it's only checked once per 2s
 * reporting cycle. Wired to Nano digital pin D2 (PD2) — change these if
 * wired elsewhere. NOT VERIFIED against this physical board's wiring. */
#define AS3935_IRQ_DDR  DDRD
#define AS3935_IRQ_PIN  PIND
#define AS3935_IRQ_BIT  PD2

/* Antenna tuning (register 0x08's TUN_CAP field) is left at the chip's
 * power-on default. Proper tuning requires measuring the LCO resonant
 * frequency on the IRQ pin with a frequency counter/scope per datasheet
 * §3.3, which isn't done here — this only wires up the digital protocol.
 * Distance-estimate accuracy will be degraded until tuning is done by hand. */

/* Resets to factory defaults and runs the internal RC-oscillator
 * calibration. Returns 0 on success, nonzero if the chip didn't respond or
 * calibration didn't complete. */
uint8_t as3935_init(void);

/* Checks the IRQ pin and, if asserted, reads the interrupt-source register.
 * Returns 1 and fills in distance_km (0-40, or 63 == "out of range") only
 * for a genuine lightning event; disturber/noise-floor events are detected
 * but not reported (the Pi-side schema has no field for them) — returns 0
 * in that case, same as when IRQ is idle. At most one event is reported
 * per call: the chip doesn't queue multiple pending interrupts, so calling
 * this at least once per ~2s reporting cycle is required to not miss one. */
uint8_t as3935_poll(uint8_t *distance_km);

#endif
