/* Minimal polling I2C (TWI) master driver for ATmega328P, avr-libc only. */
#ifndef TWI_H
#define TWI_H

#include <stdint.h>

void twi_init(void);

/* Sends (repeated-)START + 7-bit address + R/W bit. Returns 0 if the device
 * ACKed, nonzero on NACK or bus timeout — callers must check this, since a
 * NACK on init usually means the wrong I2C address (see bme280.h/as3935.h
 * comments — those addresses are documented assumptions, not verified
 * against this specific board's strapping). */
uint8_t twi_start(uint8_t addr7, uint8_t read);
void twi_stop(void);

/* Returns 0 on ACK, nonzero on NACK/timeout. */
uint8_t twi_write(uint8_t data);

/* Reads one byte, ACKing (more bytes to follow) or NACKing (last byte).
 * Returns 0 on the expected handshake, nonzero on bus timeout. */
uint8_t twi_read_ack(uint8_t *out);
uint8_t twi_read_nack(uint8_t *out);

#endif
