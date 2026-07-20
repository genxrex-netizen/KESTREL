#include "as3935.h"
#include "twi.h"
#include <avr/io.h>
#include <util/delay.h>

#define REG_INT            0x03
#define REG_DISTANCE       0x07
#define REG_TRCO_CALIB     0x3A
#define REG_PRESET_DEFAULT 0x3C
#define REG_CALIB_RCO      0x3D

#define INT_LIGHTNING 0x08

static uint8_t read_reg(uint8_t reg, uint8_t *val) {
    if (twi_start(AS3935_I2C_ADDR, 0)) return 1;
    if (twi_write(reg)) { twi_stop(); return 1; }
    if (twi_start(AS3935_I2C_ADDR, 1)) return 1;
    if (twi_read_nack(val)) { twi_stop(); return 1; }
    twi_stop();
    return 0;
}

static uint8_t write_reg(uint8_t reg, uint8_t val) {
    if (twi_start(AS3935_I2C_ADDR, 0)) return 1;
    uint8_t err = twi_write(reg) || twi_write(val);
    twi_stop();
    return err;
}

uint8_t as3935_init(void) {
    AS3935_IRQ_DDR &= (uint8_t)~(1 << AS3935_IRQ_BIT); /* input; board should supply its own pull per datasheet */

    if (write_reg(REG_PRESET_DEFAULT, 0x96)) return 1; /* reset to factory defaults */
    _delay_ms(2);
    if (write_reg(REG_CALIB_RCO, 0x96)) return 1;      /* auto-calibrate internal RC oscillators */
    _delay_ms(2);

    uint8_t calib;
    if (read_reg(REG_TRCO_CALIB, &calib)) return 1;
    if (!(calib & 0x80)) return 1; /* TRCO_CALIB_DONE not set -> calibration failed */

    /* Indoor gain + minimum-lightning-count=1 (chip defaults out of reset)
     * is a reasonable bring-up starting point given no enclosure/antenna
     * details are known here. */
    return 0;
}

uint8_t as3935_poll(uint8_t *distance_km) {
    if (!(AS3935_IRQ_PIN & (1 << AS3935_IRQ_BIT))) return 0; /* IRQ idle */

    _delay_ms(2); /* datasheet: wait >=2ms after IRQ asserts before reading INT register */
    uint8_t int_src;
    if (read_reg(REG_INT, &int_src)) return 0;
    int_src &= 0x0F;

    if (int_src != INT_LIGHTNING) return 0; /* ignore disturber/noise-floor events */

    uint8_t dist;
    if (read_reg(REG_DISTANCE, &dist)) return 0;
    *distance_km = dist & 0x3F;
    return 1;
}
