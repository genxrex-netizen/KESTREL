#!/usr/bin/env python3
"""Sends TIME:HH:MM:SS to the wx_nano over serial periodically, since the
Nano has no RTC of its own -- see main.c's ISR handling of the TIME:
prefix. Standalone script, not yet wired into mesh-hub/weather.py as a
background thread (that's real Pi-side integration work, not done this
session -- this is just enough to drive the LED clock live)."""
import serial
import time
import sys
import datetime

PORT = "/dev/ttyUSB1"
BAUD = 9600
INTERVAL_S = 30  # comfortably under the Nano's 65s tick-wrap safety margin

def main():
    port = sys.argv[1] if len(sys.argv) > 1 else PORT
    s = serial.Serial(port, BAUD, timeout=1)
    time.sleep(2)  # let the Nano's UART settle after opening the port
    try:
        while True:
            now = datetime.datetime.now()
            line = f"TIME:{now:%H:%M:%S}\n"
            s.write(line.encode())
            s.flush()
            print(f"sent {line.strip()}")
            time.sleep(INTERVAL_S)
    finally:
        s.close()

if __name__ == "__main__":
    main()
