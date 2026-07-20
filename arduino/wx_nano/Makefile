# PORT/BAUD: this board has Optiboot (confirmed 2026-07-08, signature
# 0x1e950f/m328p) and enumerates over its FT232R chip — but which /dev/ttyUSBn
# that lands on shifts across reboots depending on what else is plugged in
# (confirmed 2026-07-16: was ttyUSB0, is now ttyUSB1). Check
# `udevadm info -q property -n /dev/ttyUSB*` for ID_MODEL=FT232R_USB_UART
# before flashing if this doesn't match.
MCU     = atmega328p
F_CPU   = 16000000UL
PORT    = /dev/ttyUSB1
BAUD    = 115200

CC      = avr-gcc
OBJCOPY = avr-objcopy
CFLAGS  = -mmcu=$(MCU) -DF_CPU=$(F_CPU) -Os -std=gnu11 -Wall

SRCS = main.c twi.c bme280.c as3935.c hub12.c font5x7.c
OBJS = $(SRCS:.c=.o)

all: main.hex

%.o: %.c
	$(CC) $(CFLAGS) -c -o $@ $<

main.elf: $(OBJS)
	$(CC) $(CFLAGS) -o main.elf $(OBJS)

main.hex: main.elf
	$(OBJCOPY) -O ihex -R .eeprom main.elf main.hex

flash: main.hex
	avrdude -p $(MCU) -c arduino -P $(PORT) -b $(BAUD) -D -U flash:w:main.hex:i

# Throwaway HUB12 wiring diagnostic (diag_main.c) — not part of the real
# firmware. `make flash-diag` to try it, `make flash` to go back to main.c.
DIAG_OBJS = diag_main.o hub12.o font5x7.o

diag.elf: $(DIAG_OBJS)
	$(CC) $(CFLAGS) -o diag.elf $(DIAG_OBJS)

diag.hex: diag.elf
	$(OBJCOPY) -O ihex -R .eeprom diag.elf diag.hex

flash-diag: diag.hex
	avrdude -p $(MCU) -c arduino -P $(PORT) -b $(BAUD) -D -U flash:w:diag.hex:i

# Static single-glyph diagnostic (text_diag_main.c) -- isolates
# hub12_draw_text()/font correctness from the scroll loop and low
# brightness. `make flash` afterward to restore the real firmware.
TEXTDIAG_OBJS = text_diag_main.o hub12.o font5x7.o

text_diag.elf: $(TEXTDIAG_OBJS)
	$(CC) $(CFLAGS) -o text_diag.elf $(TEXTDIAG_OBJS)

text_diag.hex: text_diag.elf
	$(OBJCOPY) -O ihex -R .eeprom text_diag.elf text_diag.hex

flash-text-diag: text_diag.hex
	avrdude -p $(MCU) -c arduino -P $(PORT) -b $(BAUD) -D -U flash:w:text_diag.hex:i

clean:
	rm -f main.elf main.hex diag.elf diag.hex text_diag.elf text_diag.hex *.o
