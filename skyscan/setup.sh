#!/bin/bash
# Sky Scan Pi Zero 2W — setup script.
# Run on the Pi Zero after first boot to install dependencies and enable the service.
set -e

echo "=== Sky Scan Pi Zero Setup ==="

# Enable I2C
if ! grep -q "^dtparam=i2c_arm=on" /boot/firmware/config.txt 2>/dev/null; then
    echo "[CONFIG] Enabling I2C in /boot/firmware/config.txt"
    echo "dtparam=i2c_arm=on" | sudo tee -a /boot/firmware/config.txt
fi

# Load I2C module now (without reboot)
sudo modprobe i2c-dev 2>/dev/null || true

# Install system packages
echo "[APT] Installing dependencies..."
sudo apt update -qq
sudo apt install -y python3-pip python3-venv i2c-tools

# Create venv
if [ ! -d /opt/skyscan/venv ]; then
    echo "[VENV] Creating virtualenv at /opt/skyscan/venv"
    sudo mkdir -p /opt/skyscan
    sudo python3 -m venv /opt/skyscan/venv
    sudo chown -R pi:pi /opt/skyscan
fi

# Install Python packages
echo "[PIP] Installing Python packages..."
/opt/skyscan/venv/bin/pip install --upgrade pip
/opt/skyscan/venv/bin/pip install \
    adafruit-circuitpython-bno08x \
    adafruit-circuitpython-ssd1306 \
    adafruit-blinka \
    requests

# Copy firmware
echo "[COPY] Installing skyscan.py..."
cp skyscan.py /opt/skyscan/

# Install systemd service
echo "[SYSTEMD] Installing skyscan.service..."
sudo tee /etc/systemd/system/skyscan.service > /dev/null << 'UNIT'
[Unit]
Description=Sky Scan companion — steer-to-target guidance
After=network.target
Wants=network.target

[Service]
Type=simple
User=pi
WorkingDirectory=/opt/skyscan
ExecStart=/opt/skyscan/venv/bin/python3 /opt/skyscan/skyscan.py --gobox-url http://192.168.50.1
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable skyscan

# Detect I2C devices
echo "[I2C] Scanning bus..."
sudo i2cdetect -y 1

echo ""
echo "=== Setup complete ==="
echo "I2C devices should show at: 0x3C (OLED), 0x4A (BNO085)"
echo "Service will auto-start on boot: sudo systemctl start skyscan"
echo "Check status: sudo systemctl status skyscan"
echo "View logs: journalctl -u skyscan -f"
