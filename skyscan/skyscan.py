#!/usr/bin/env python3
"""
Sky Scan — Pi Zero 2W companion firmware.  Phase 5.3/5.4.

Polls GoBox mesh-hub's Sky Scan API for active satellite target data,
reads BNO085 9-DoF IMU for absolute orientation (rotation vector),
and drives an SSD1306 OLED display with steer-to-target guidance.

Hardware:
  Pi Zero 2W
  Adafruit BNO085 9-DoF IMU (I2C, addr 0x4A)
  SSD1306 0.96" OLED 128x64 (I2C, addr 0x3C)

Network:
  Auto-connects to GoBox-AP (open SSID, captive portal network)
  Polls GET http://192.168.50.1/g/space/ops/skyscan every 5s
  Falls back to local time-only display when network is down

Usage:
  python3 skyscan.py [--gobox-url http://192.168.50.1]
"""
import argparse
import math
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta

# ── Hardware (lazy imports — fails gracefully if not on Pi Zero) ──

BOARD = None
BUSIO = None
BNO08X = None
SSD1306 = None
DIGITALIO = None

def _try_imports():
    global BOARD, BUSIO, BNO08X, SSD1306, DIGITALIO
    try:
        import board as _board
        BOARD = _board
    except (ImportError, NotImplementedError):
        pass
    try:
        import busio as _busio
        BUSIO = _busio
    except ImportError:
        pass
    try:
        from adafruit_bno08x.i2c import BNO08X_I2C as _BNO
        from adafruit_bno08x import BNO_REPORT_ROTATION_VECTOR
        BNO08X = (_BNO, BNO_REPORT_ROTATION_VECTOR)
    except ImportError:
        pass
    try:
        import adafruit_ssd1306 as _ssd
        SSD1306 = _ssd
    except ImportError:
        pass
    try:
        import digitalio as _dio
        DIGITALIO = _dio
    except ImportError:
        pass


I2C = None
IMU = None
OLED = None
HAVE_IMU = False
HAVE_OLED = False


def init_hardware():
    global I2C, IMU, OLED, HAVE_IMU, HAVE_OLED
    _try_imports()
    if not BOARD or not BUSIO:
        print("[HW] No Blinka — running in simulation mode")
        return

    try:
        I2C = BUSIO.I2C(BOARD.SCL, BOARD.SDA)
        print("[HW] I2C bus initialized")
    except Exception as e:
        print(f"[HW] I2C init failed: {e}")
        return

    # BNO085
    if BNO08X:
        try:
            BNO_CLS, BNO_RPT = BNO08X
            IMU = BNO_CLS(I2C, address=0x4A)
            time.sleep(0.5)
            IMU.enable_feature(BNO_RPT)
            time.sleep(0.3)
            HAVE_IMU = True
            print("[HW] BNO085 IMU ready")
        except Exception as e:
            print(f"[HW] BNO085 init failed: {e}")
    else:
        print("[HW] BNO085 library not available")

    # SSD1306 OLED
    if SSD1306:
        try:
            OLED = SSD1306.SSD1306_I2C(128, 64, I2C, addr=0x3C)
            OLED.fill(0)
            OLED.show()
            HAVE_OLED = True
            print("[HW] SSD1306 OLED ready")
        except Exception as e:
            print(f"[HW] SSD1306 init failed: {e}")
    else:
        print("[HW] SSD1306 library not available")


# ── IMU math ──

def get_attitude():
    """Returns (azimuth_deg, elevation_deg) from BNO085 rotation vector.
    Azimuth: 0=N, 90=E, 180=S, 270=W (magnetic/true heading).
    Elevation: 0=horizon, 90=zenith.
    Returns (None, None) on failure.
    """
    if not HAVE_IMU or not IMU:
        return None, None
    try:
        quat = IMU.quaternion  # (real, i, j, k)
        if quat is None:
            return None, None
        w, x, y, z = quat

        # Convert quaternion to Euler (ZYX convention — heading, pitch, roll)
        # Heading (azimuth) around Z
        siny_cosp = 2 * (w * z + x * y)
        cosy_cosp = 1 - 2 * (y * y + z * z)
        heading_rad = math.atan2(siny_cosp, cosy_cosp)
        heading_deg = math.degrees(heading_rad) % 360

        # Elevation from horizontal plane
        sinp = 2 * (w * y - z * x)
        if abs(sinp) >= 1:
            elev_rad = math.copysign(math.pi / 2, sinp)
        else:
            elev_rad = math.asin(sinp)
        elev_deg = 90.0 - abs(math.degrees(elev_rad))  # 0=horizon, 90=zenith

        return round(heading_deg, 1), round(elev_deg, 1)
    except Exception:
        return None, None


# ── Network ──

def connect_wifi(ssid="GoBox-AP", timeout=30):
    """Ensure WiFi is connected to GoBox-AP (open network)."""
    # Check if already connected
    try:
        result = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=5)
        if result.stdout.strip() == ssid:
            print(f"[NET] Already connected to {ssid}")
            return True
    except Exception:
        pass

    # Try nmcli
    try:
        subprocess.run(
            ["nmcli", "dev", "wifi", "connect", ssid],
            capture_output=True, text=True, timeout=timeout,
        )
        time.sleep(2)
        result = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=5)
        if result.stdout.strip() == ssid:
            print(f"[NET] Connected to {ssid}")
            return True
    except Exception as e:
        print(f"[NET] nmcli connection failed: {e}")

    # Fallback: iwconfig + iw
    try:
        subprocess.run(["iwconfig", "wlan0", "essid", ssid, "key", "off"],
                       capture_output=True, timeout=10)
        time.sleep(3)
        subprocess.run(["dhclient", "-v", "wlan0"], capture_output=True, timeout=10)
        time.sleep(2)
        result = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=5)
        if result.stdout.strip() == ssid:
            print(f"[NET] Connected to {ssid} (fallback)")
            return True
    except Exception as e:
        print(f"[NET] Fallback connection failed: {e}")

    return False


def fetch_skyscan(gobox_url, mode="satellite"):
    endpoint = f"{gobox_url}/g/space/ops/"
    if mode == "celestial":
        endpoint += "astronomy/skyscan"
    else:
        endpoint += "skyscan"
    try:
        import requests
        r = requests.get(endpoint, timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"[API] Skyscan fetch failed: {e}")
        return None


# ── OLED display ──

def oled_text(lines, clear=True):
    """Write lines of text to OLED. Each line is (text, x, y)."""
    if not HAVE_OLED or not OLED:
        # Simulate to stdout
        if clear:
            print("\033[2J\033[H", end="")
        for text, x, y in lines:
            print(f"\033[{y+1};{x+1}H{text}", end="")
        sys.stdout.flush()
        return

    if clear:
        OLED.fill(0)
    for text, x, y in lines:
        # Simple 5x7 font — just render chars at positions
        for i, ch in enumerate(text):
            if x + i * 6 >= 128:
                break
            _draw_char(ch, x + i * 6, y)
    OLED.show()


# Minimal 5x7 font (ASCII 32-90: space through Z)
_FONT = {
    32: [0x00,0x00,0x00,0x00,0x00],  # space
    33: [0x00,0x00,0x5F,0x00,0x00],  # !
    34: [0x00,0x07,0x00,0x07,0x00],  # "
    35: [0x14,0x7F,0x14,0x7F,0x14],  # #
    36: [0x24,0x2A,0x7F,0x2A,0x12],  # $
    37: [0x23,0x13,0x08,0x64,0x62],  # %
    38: [0x36,0x49,0x55,0x22,0x50],  # &
    39: [0x00,0x05,0x03,0x00,0x00],  # '
    40: [0x00,0x1C,0x22,0x41,0x00],  # (
    41: [0x00,0x41,0x22,0x1C,0x00],  # )
    42: [0x08,0x2A,0x1C,0x2A,0x08],  # *
    43: [0x08,0x08,0x3E,0x08,0x08],  # +
    44: [0x00,0x50,0x30,0x00,0x00],  # ,
    45: [0x08,0x08,0x08,0x08,0x08],  # -
    46: [0x00,0x60,0x60,0x00,0x00],  # .
    47: [0x20,0x10,0x08,0x04,0x02],  # /
    48: [0x3E,0x51,0x49,0x45,0x3E],  # 0
    49: [0x00,0x42,0x7F,0x40,0x00],  # 1
    50: [0x42,0x61,0x51,0x49,0x46],  # 2
    51: [0x21,0x41,0x45,0x4B,0x31],  # 3
    52: [0x18,0x14,0x12,0x7F,0x10],  # 4
    53: [0x27,0x45,0x45,0x45,0x39],  # 5
    54: [0x3C,0x4A,0x49,0x49,0x30],  # 6
    55: [0x01,0x71,0x09,0x05,0x03],  # 7
    56: [0x36,0x49,0x49,0x49,0x36],  # 8
    57: [0x06,0x49,0x49,0x29,0x1E],  # 9
    58: [0x00,0x36,0x36,0x00,0x00],  # :
    59: [0x00,0x56,0x36,0x00,0x00],  # ;
    60: [0x00,0x08,0x14,0x22,0x41],  # <
    61: [0x14,0x14,0x14,0x14,0x14],  # =
    62: [0x41,0x22,0x14,0x08,0x00],  # >
    63: [0x02,0x01,0x51,0x09,0x06],  # ?
    64: [0x32,0x49,0x79,0x41,0x3E],  # @
    65: [0x7E,0x11,0x11,0x11,0x7E],  # A
    66: [0x7F,0x49,0x49,0x49,0x36],  # B
    67: [0x3E,0x41,0x41,0x41,0x22],  # C
    68: [0x7F,0x41,0x41,0x22,0x1C],  # D
    69: [0x7F,0x49,0x49,0x49,0x41],  # E
    70: [0x7F,0x09,0x09,0x01,0x01],  # F
    71: [0x3E,0x41,0x41,0x51,0x32],  # G
    72: [0x7F,0x08,0x08,0x08,0x7F],  # H
    73: [0x00,0x41,0x7F,0x41,0x00],  # I
    74: [0x20,0x40,0x41,0x3F,0x01],  # J
    75: [0x7F,0x08,0x14,0x22,0x41],  # K
    76: [0x7F,0x40,0x40,0x40,0x40],  # L
    77: [0x7F,0x02,0x04,0x02,0x7F],  # M
    78: [0x7F,0x04,0x08,0x10,0x7F],  # N
    79: [0x3E,0x41,0x41,0x41,0x3E],  # O
    80: [0x7F,0x09,0x09,0x09,0x06],  # P
    81: [0x3E,0x41,0x51,0x21,0x5E],  # Q
    82: [0x7F,0x09,0x19,0x29,0x46],  # R
    83: [0x46,0x49,0x49,0x49,0x31],  # S
    84: [0x01,0x01,0x7F,0x01,0x01],  # T
    85: [0x3F,0x40,0x40,0x40,0x3F],  # U
    86: [0x1F,0x20,0x40,0x20,0x1F],  # V
    87: [0x7F,0x20,0x18,0x20,0x7F],  # W
    88: [0x63,0x14,0x08,0x14,0x63],  # X
    89: [0x03,0x04,0x78,0x04,0x03],  # Y
    90: [0x61,0x51,0x49,0x45,0x43],  # Z
    # Symbols
    94: [0x08,0x14,0x22,0x00,0x00],  # ^ (up arrow)
    126:[0x00,0x08,0x04,0x08,0x00],  # ~
    176:[0x00,0x02,0x05,0x02,0x00],  # °
    8593:[0x04,0x02,0x7F,0x02,0x04], # ↑
    8595:[0x20,0x40,0x7F,0x40,0x20], # ↓
    8594:[0x08,0x04,0x7E,0x04,0x08], # →
    8592:[0x10,0x20,0x7E,0x20,0x10], # ←
    9670:[0x08,0x14,0x22,0x14,0x08], # ◆ (diamond)
}


def _draw_char(ch, x, y):
    if not HAVE_OLED or not OLED:
        return
    code = ord(ch)
    glyph = _FONT.get(code)
    if glyph is None:
        # Fallback: try uppercase
        glyph = _FONT.get(ord(ch.upper())) if ch.isalpha() else None
    if glyph is None:
        return
    width = 6
    for col in range(min(5, 128 - x)):
        bits = glyph[col]
        for row in range(7):
            if row + y >= 64:
                break
            if bits & (1 << row):
                OLED.pixel(x + col, y + row, 1)


def _fill_rect(x, y, w, h, on=True):
    if HAVE_OLED and OLED:
        OLED.fill_rect(x, y, w, h, 1 if on else 0)


def display_reticle(target_name, target_az, target_el, az_error, el_error, freq_mhz, aos_str, locked):
    """Draw the steer-to-target reticle on OLED.
    az_error > 0 → target is to your RIGHT → point RIGHT
    el_error > 0 → target is ABOVE you   → point UP
    locked = True when both errors < 2.5°
    """
    lines = []

    # Line 1: Target name (top)
    name = target_name[:21] if target_name else "NO TARGET"
    lines.append((name, 0, 0))

    # Line 2-4: Direction arrows + errors
    dir_up = "▲" if el_error > 2.5 else ("◆" if locked else " ")
    dir_down = "▼" if el_error < -2.5 else ("◆" if locked else " ")
    dir_right = "►" if az_error > 2.5 else ("◆" if locked else " ")
    dir_left = "◄" if az_error < -2.5 else ("◆" if locked else " ")

    if locked:
        lines.append(("◆ BORESIGHT LOCK ◆", 16, 16))
    else:
        if el_error > 0.5:
            lines.append((f"▲ UP {abs(el_error):.0f}°", 32, 12))
        elif el_error < -0.5:
            lines.append((f"▼ DN {abs(el_error):.0f}°", 32, 12))
        else:
            lines.append(("─ LEVEL ─", 40, 12))

        if az_error > 0.5:
            lines.append((f"► RT {abs(az_error):.0f}°", 32, 24))
        elif az_error < -0.5:
            lines.append((f"◄ LT {abs(az_error):.0f}°", 32, 24))

    # Crosshair bar
    bar_x = 20
    bar_w = 88
    bar_y = 36
    _fill_rect(bar_x, bar_y, bar_w, 2, True)
    if not locked and target_az is not None:
        # Position indicator
        marker = int(bar_x + bar_w / 2 + az_error * (bar_w / 2) / 90)
        marker = max(bar_x, min(bar_x + bar_w - 4, marker))
        _fill_rect(marker, bar_y - 4, 4, 10, True)

    # Line 5-6: Frequency + time
    if freq_mhz:
        lines.append((f"FREQ: {freq_mhz} MHz", 6, 44))
    if aos_str:
        lines.append((aos_str, 6, 54))

    # Render
    if HAVE_OLED and OLED:
        OLED.fill(0)
        # Draw reticle borders
        for (text, x, y) in lines:
            for i, ch in enumerate(text):
                _draw_char(ch, x + i * 6, y)
        OLED.show()
    else:
        # Terminal simulation
        print("\033[2J\033[H", end="")
        print(f"  SKY SCAN — {target_name}")
        print(f"  {'BORESIGHT LOCK' if locked else f'Elev={el_error:+.0f}°  Az={az_error:+.0f}°'}")
        print(f"  {'[---*---]' if locked else '[--o--]'}")
        if freq_mhz:
            print(f"  FREQ: {freq_mhz} MHz")
        if aos_str:
            print(f"  {aos_str}")
        sys.stdout.flush()


def countdown_text(aos_iso):
    """Human-readable countdown to AOS."""
    if not aos_iso:
        return ""
    try:
        aos_dt = datetime.fromisoformat(aos_iso.replace("Z", "+00:00"))
        now = datetime.now(aos_dt.tzinfo)
        delta = aos_dt - now
        if delta.total_seconds() < 0:
            return "IN PASS"
        h = int(delta.total_seconds() // 3600)
        m = int((delta.total_seconds() % 3600) // 60)
        s = int(delta.total_seconds() % 60)
        if h > 0:
            return f"AOS in {h}h{m:02d}m"
        elif m > 0:
            return f"AOS in {m}m{s:02d}s"
        else:
            return f"AOS in {s}s"
    except Exception:
        return ""


# ── Main loop ──

def main():
    parser = argparse.ArgumentParser(description="Sky Scan companion firmware")
    parser.add_argument("--gobox-url", default="http://192.168.50.1",
                        help="GoBox mesh-hub base URL (default: http://192.168.50.1)")
    parser.add_argument("--interval", type=float, default=5.0,
                        help="API poll interval in seconds (default: 5)")
    parser.add_argument("--mode", default="satellite",
                        choices=["satellite", "celestial"],
                        help="Tracking mode: satellite or celestial (default: satellite)")
    parser.add_argument("--sim", action="store_true",
                        help="Run in simulation mode (no hardware required)")
    args = parser.parse_args()

    print("[INIT] Sky Scan starting...")
    print(f"[INIT] GoBox URL: {args.gobox_url}")
    print(f"[INIT] Mode: {args.mode}")

    if not args.sim:
        init_hardware()
    else:
        print("[INIT] Simulation mode — no hardware init")

    # Boot splash
    if HAVE_OLED and OLED:
        OLED.fill(0)
        lines_boot = [
            ("SKY SCAN", 28, 10),
            ("GoBox Comp.", 22, 28),
            ("INIT...", 40, 48),
        ]
        for text, x, y in lines_boot:
            for i, ch in enumerate(text):
                _draw_char(ch, x + i * 6, y)
        OLED.show()

    # Initial WiFi connection
    connected = connect_wifi()
    if not connected:
        print("[NET] No WiFi — will retry in loop")

    last_data = None
    last_fetch = 0
    last_display = 0
    run_start = time.monotonic()
    consecutive_failures = 0

    while True:
        now_t = time.monotonic()

        # Periodic API poll
        if connected and now_t - last_fetch >= args.interval:
            last_fetch = now_t
            data = fetch_skyscan(args.gobox_url, args.mode)
            if data:
                last_data = data
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                if consecutive_failures >= 3:
                    connected = False
                    print("[NET] Lost connection to GoBox")

        # Retry WiFi if down
        if not connected and now_t - last_fetch >= 10:
            last_fetch = now_t
            connected = connect_wifi()

        # Update display at 5Hz
        if now_t - last_display >= 0.2:
            last_display = now_t

            az, el = get_attitude()
            target_data = last_data

            if target_data and target_data.get("active_target"):
                t = target_data["active_target"]
                is_celestial = target_data.get("mode") == "celestial"

                if is_celestial:
                    target_name = t.get("name", "?")
                    target_az = t.get("az")
                    target_el = t.get("el")
                    freq_str = None
                    aos_str = None
                    if t.get("type") == "planet":
                        target_name = f"{t['name']} (planet)"
                    elif t.get("type") == "star":
                        bayer = t.get("bayer", "")
                        target_name = f"{t['name']} {bayer}".strip()
                else:
                    t = target_data["active_target"]
                    target_name = t.get("satellite_name", "?")
                    target_az = t.get("aos_az")
                    target_el = t.get("max_el")
                    xponders = t.get("transponders", [])
                    freq = xponders[0]["downlink_mhz"] if xponders else None
                    freq_str = f"{freq:.3f}" if freq else None
                    aos_str = countdown_text(t.get("aos"))

                # Compute errors
                if az is not None and target_az is not None:
                    az_error = (target_az - az + 180) % 360 - 180  # shortest path
                else:
                    az_error = 0

                if el is not None and target_el is not None:
                    el_error = target_el - el
                else:
                    el_error = 0

                locked = abs(az_error) < 2.5 and abs(el_error) < 2.5

                display_reticle(target_name, target_az, target_el,
                                round(az_error, 1), round(el_error, 1),
                                freq_str, aos_str, locked)
            else:
                # No target — show compass + time
                compass = "?"
                if az is not None:
                    dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
                    compass = dirs[int(az / 45) % 8]
                now_str = datetime.now().strftime("%H:%M:%S")
                if HAVE_OLED and OLED:
                    OLED.fill(0)
                    lines = [
                        ("SKY SCAN", 28, 0),
                        (f"Mode: {args.mode[:10]}", 28, 10),
                        ("No target", 28, 18),
                        (f"HDG: {az:.0f}° {compass}" if az else "IMU: --", 10, 32),
                        (now_str, 38, 44),
                        ("GoBox-AP" if connected else "OFFLINE", 20, 56),
                    ]
                    for text, x, y in lines:
                        for i, ch in enumerate(text):
                            _draw_char(ch, x + i * 6, y)
                    OLED.show()
                else:
                    print(f"\r[{'*' if connected else ' '}] {now_str}  HDG: {az}° {compass}  {'CONNECTED' if connected else 'OFFLINE':8s}", end="")

        time.sleep(0.05)  # ~20Hz inner loop


if __name__ == "__main__":
    main()
