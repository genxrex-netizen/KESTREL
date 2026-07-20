#include "bme280.h"
#include "twi.h"
#include <util/delay.h>

#define REG_CALIB00   0x88 /* 26 bytes: dig_T1..T3, dig_P1..P9, then dig_H1 at 0xA1 */
#define REG_ID        0xD0
#define REG_CALIB26   0xE1 /* 7 bytes: dig_H2..H6, packed per datasheet */
#define REG_CTRL_HUM  0xF2
#define REG_STATUS    0xF3
#define REG_CTRL_MEAS 0xF4
#define REG_PRESS_MSB 0xF7 /* burst: press(3) temp(3) hum(2) = 8 bytes */

static uint16_t dig_T1;
static int16_t  dig_T2, dig_T3;
static uint16_t dig_P1;
static int16_t  dig_P2, dig_P3, dig_P4, dig_P5, dig_P6, dig_P7, dig_P8, dig_P9;
static uint8_t  dig_H1, dig_H3;
static int16_t  dig_H2, dig_H4, dig_H5;
static int8_t   dig_H6;
static int32_t  t_fine;

static uint8_t write_reg(uint8_t reg, uint8_t val) {
    if (twi_start(BME280_I2C_ADDR, 0)) return 1;
    uint8_t err = twi_write(reg) || twi_write(val);
    twi_stop();
    return err;
}

static uint8_t read_bytes(uint8_t reg, uint8_t *buf, uint8_t len) {
    if (twi_start(BME280_I2C_ADDR, 0)) return 1;
    if (twi_write(reg)) { twi_stop(); return 1; }
    if (twi_start(BME280_I2C_ADDR, 1)) return 1;
    for (uint8_t i = 0; i < len; i++) {
        uint8_t err = (i == (uint8_t)(len - 1)) ? twi_read_nack(&buf[i]) : twi_read_ack(&buf[i]);
        if (err) { twi_stop(); return 1; }
    }
    twi_stop();
    return 0;
}

static uint16_t le16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

uint8_t bme280_init(void) {
    uint8_t id;
    if (read_bytes(REG_ID, &id, 1)) return 1;
    if (id != 0x60) return 1;

    uint8_t c[26];
    if (read_bytes(REG_CALIB00, c, 26)) return 1;
    dig_T1 = le16(&c[0]);
    dig_T2 = (int16_t)le16(&c[2]);
    dig_T3 = (int16_t)le16(&c[4]);
    dig_P1 = le16(&c[6]);
    dig_P2 = (int16_t)le16(&c[8]);
    dig_P3 = (int16_t)le16(&c[10]);
    dig_P4 = (int16_t)le16(&c[12]);
    dig_P5 = (int16_t)le16(&c[14]);
    dig_P6 = (int16_t)le16(&c[16]);
    dig_P7 = (int16_t)le16(&c[18]);
    dig_P8 = (int16_t)le16(&c[20]);
    dig_P9 = (int16_t)le16(&c[22]);
    dig_H1 = c[25];

    uint8_t h[7];
    if (read_bytes(REG_CALIB26, h, 7)) return 1;
    dig_H2 = (int16_t)le16(&h[0]);
    dig_H3 = h[2];
    dig_H4 = (int16_t)(((int8_t)h[3] << 4) | (h[4] & 0x0F));
    dig_H5 = (int16_t)(((int8_t)h[5] << 4) | (h[4] >> 4));
    dig_H6 = (int8_t)h[6];

    return 0;
}

/* Bosch's published fixed-point reference formulas (BME280 datasheet
 * §4.2.3) — reproduced with local variable names, not copy-pasted from any
 * particular vendor library. */

static int32_t compensate_T(int32_t adc_T) {
    int32_t var1, var2;
    var1 = ((((adc_T >> 3) - ((int32_t)dig_T1 << 1))) * (int32_t)dig_T2) >> 11;
    var2 = (((((adc_T >> 4) - (int32_t)dig_T1) * ((adc_T >> 4) - (int32_t)dig_T1)) >> 12) * (int32_t)dig_T3) >> 14;
    t_fine = var1 + var2;
    return (t_fine * 5 + 128) >> 8; /* hundredths of degC */
}

static uint32_t compensate_P(int32_t adc_P) {
    int64_t var1, var2, p;
    var1 = (int64_t)t_fine - 128000;
    var2 = var1 * var1 * (int64_t)dig_P6;
    var2 += (var1 * (int64_t)dig_P5) << 17;
    var2 += ((int64_t)dig_P4) << 35;
    var1 = ((var1 * var1 * (int64_t)dig_P3) >> 8) + ((var1 * (int64_t)dig_P2) << 12);
    var1 = (((((int64_t)1) << 47) + var1) * (int64_t)dig_P1) >> 33;
    if (var1 == 0) return 0; /* avoid div-by-zero if calibration data is garbage */
    p = 1048576 - adc_P;
    p = (((p << 31) - var2) * 3125) / var1;
    var1 = ((int64_t)dig_P9 * (p >> 13) * (p >> 13)) >> 25;
    var2 = ((int64_t)dig_P8 * p) >> 19;
    p = ((p + var1 + var2) >> 8) + ((int64_t)dig_P7 << 4);
    return (uint32_t)p; /* Pa, Q24.8 */
}

static uint32_t compensate_H(int32_t adc_H) {
    int32_t v = t_fine - 76800;

    /* Broken into named steps (rather than one deeply-nested expression) so a
     * missing/misplaced paren can't silently change which term a
     * multiplication binds to. */
    int32_t factor1 = ((((adc_H << 14) - ((int32_t)dig_H4 << 20) - ((int32_t)dig_H5 * v)) + 16384) >> 15);

    int32_t term_a = (v * (int32_t)dig_H6) >> 10;
    int32_t term_b = ((v * (int32_t)dig_H3) >> 11) + 32768;
    int32_t term_c = ((term_a * term_b) >> 10) + 2097152;
    int32_t factor2 = ((term_c * (int32_t)dig_H2) + 8192) >> 14;

    v = factor1 * factor2;
    v -= (((v >> 15) * (v >> 15)) >> 7) * (int32_t)dig_H1 >> 4;
    if (v < 0) v = 0;
    if (v > 419430400) v = 419430400;
    return (uint32_t)(v >> 12); /* Q22.10 */
}

uint8_t bme280_read(int16_t *temp_f_c100, uint16_t *humidity_pct_c100, uint32_t *pressure_mb_c100) {
    if (write_reg(REG_CTRL_HUM, 0x01)) return 1;  /* humidity oversample x1 (must precede ctrl_meas) */
    if (write_reg(REG_CTRL_MEAS, 0x25)) return 1; /* temp x1, press x1, forced mode */

    uint16_t guard = 2000;
    uint8_t status;
    do {
        if (read_bytes(REG_STATUS, &status, 1)) return 1;
        if (!(status & 0x08)) break; /* measuring bit cleared */
        _delay_ms(1);
    } while (--guard);
    if (guard == 0) return 1; /* conversion never finished */

    uint8_t raw[8];
    if (read_bytes(REG_PRESS_MSB, raw, 8)) return 1;

    int32_t adc_P = ((int32_t)raw[0] << 12) | ((int32_t)raw[1] << 4) | (raw[2] >> 4);
    int32_t adc_T = ((int32_t)raw[3] << 12) | ((int32_t)raw[4] << 4) | (raw[5] >> 4);
    int32_t adc_H = ((int32_t)raw[6] << 8) | raw[7];

    int32_t t_c100 = compensate_T(adc_T);
    uint32_t p_pa_q24_8 = compensate_P(adc_P);
    uint32_t h_q22_10 = compensate_H(adc_H);

    int32_t f_c100 = (t_c100 * 9 + (t_c100 >= 0 ? 2 : -2)) / 5 + 3200;
    *temp_f_c100 = (int16_t)f_c100;

    *pressure_mb_c100 = (uint32_t)(((uint64_t)p_pa_q24_8 * 100ULL + 12800ULL) / 25600ULL);
    *humidity_pct_c100 = (uint16_t)(((uint32_t)h_q22_10 * 100UL + 512UL) / 1024UL);

    return 0;
}
