/* BME280 temp/humidity/pressure driver — raw I2C register access, Bosch's
 * published integer compensation formulas (no floating point, no vendor
 * library). */
#ifndef BME280_H
#define BME280_H

#include <stdint.h>

/* I2C 7-bit address. Cheap BME280 breakout boards default to 0x76 when the
 * SDO pin is grounded (the common case on generic/eBay modules — SDO is
 * pulled low on the PCB); Adafruit's/Bosch's own breakout ties SDO to VDDIO
 * instead, giving 0x77. NOT VERIFIED against this physical board — if
 * bme280_init() returns nonzero, try 0x77 before assuming a wiring fault. */
#ifndef BME280_I2C_ADDR
#define BME280_I2C_ADDR 0x76
#endif

/* Reads chip ID (expects 0x60) and calibration data. Returns 0 on success,
 * nonzero if the chip didn't respond or reported an unexpected ID. */
uint8_t bme280_init(void);

/* Triggers one forced-mode conversion (1x oversampling on all three
 * measurements), blocks until it completes (~10ms), and returns compensated
 * readings. Values are hundredths (e.g. 7234 == 72.34) to avoid needing
 * software floating point / printf float support. Returns 0 on success. */
uint8_t bme280_read(int16_t *temp_f_c100, uint16_t *humidity_pct_c100, uint32_t *pressure_mb_c100);

#endif
