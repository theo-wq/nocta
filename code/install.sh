#!/bin/sh
# Nocta : installation sur le Raspberry Pi 5 (Raspberry Pi OS 64 bits)
# Avant : sudo raspi-config -> Interface Options -> activer SPI et I2C, puis redemarrer.
set -e
U=$(whoami)
D=/home/$U/nocta
sudo apt update
sudo apt install -y python3-venv python3-dev i2c-tools python3-lgpio
mkdir -p $D
cp nocta.py nocta_live.py nocta_test.py nocta_map.json $D/
python3 -m venv --system-site-packages $D/venv
$D/venv/bin/pip install spidev smbus2 gpiozero aalink mido
sed "s#/home/pi#/home/$U#g; s#User=pi#User=$U#" nocta.service | sudo tee /etc/systemd/system/nocta.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now nocta
echo "OK. Verifier : i2cdetect -y 1 (doit montrer 20) et systemctl is-active nocta."
