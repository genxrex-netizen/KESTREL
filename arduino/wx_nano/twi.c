#include "twi.h"
#include <avr/io.h>
#include <util/twi.h>

#ifndef F_CPU
#define F_CPU 16000000UL
#endif

#define TWI_SCL_HZ 100000UL
#define TWI_TIMEOUT_LOOPS 20000UL

void twi_init(void) {
    TWSR = 0; /* prescaler = 1 */
    TWBR = (uint8_t)(((F_CPU / TWI_SCL_HZ) - 16) / 2);
    TWCR = (1 << TWEN);
}

static uint8_t twi_wait(void) {
    uint32_t loops = TWI_TIMEOUT_LOOPS;
    while (!(TWCR & (1 << TWINT))) {
        if (--loops == 0) return 1; /* bus stuck / device not wired */
    }
    return 0;
}

uint8_t twi_start(uint8_t addr7, uint8_t read) {
    TWCR = (1 << TWINT) | (1 << TWSTA) | (1 << TWEN);
    if (twi_wait()) return 1;
    uint8_t status = TW_STATUS;
    if (status != TW_START && status != TW_REP_START) return 1;

    TWDR = (uint8_t)((addr7 << 1) | (read ? 1 : 0));
    TWCR = (1 << TWINT) | (1 << TWEN);
    if (twi_wait()) return 1;
    status = TW_STATUS;
    if (read) {
        if (status != TW_MR_SLA_ACK) return 1;
    } else {
        if (status != TW_MT_SLA_ACK) return 1;
    }
    return 0;
}

void twi_stop(void) {
    TWCR = (1 << TWINT) | (1 << TWSTO) | (1 << TWEN);
    while (TWCR & (1 << TWSTO)) {} /* hardware clears TWSTO when STOP completes */
}

uint8_t twi_write(uint8_t data) {
    TWDR = data;
    TWCR = (1 << TWINT) | (1 << TWEN);
    if (twi_wait()) return 1;
    return (TW_STATUS != TW_MT_DATA_ACK);
}

uint8_t twi_read_ack(uint8_t *out) {
    TWCR = (1 << TWINT) | (1 << TWEN) | (1 << TWEA);
    if (twi_wait()) return 1;
    *out = TWDR;
    return (TW_STATUS != TW_MR_DATA_ACK);
}

uint8_t twi_read_nack(uint8_t *out) {
    TWCR = (1 << TWINT) | (1 << TWEN);
    if (twi_wait()) return 1;
    *out = TWDR;
    return (TW_STATUS != TW_MR_DATA_NACK);
}
