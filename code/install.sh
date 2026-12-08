#!/bin/sh
# Nocta : installation sur le Raspberry Pi 5 (Raspberry Pi OS 64 bits)
# Avant : sudo raspi-config -> Interface Options -> activer SPI et I2C, puis redemarrer.
# rtpmidid : installer le paquet .deb des releases GitHub du projet (davidmoreno/rtpmidid), puis :
#   sudo systemctl enable --now rtpmidid
set -e
U=$(whoami)            # ton nom d'utilisateur sur le Pi
D=/home/$U/nocta
sudo apt update
sudo apt install -y python3-venv python3-dev libasound2-dev i2c-tools alsa-utils python3-lgpio
mkdir -p $D
cp nocta_controls.py $D/
python3 -m venv --system-site-packages $D/venv
$D/venv/bin/pip install mido python-rtmidi spidev smbus2 gpiozero
sed "s#/home/pi#/home/$U#g; s#User=pi#User=$U#" nocta.service | sudo tee /etc/systemd/system/nocta.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now nocta
echo "OK. Verifier : i2cdetect -y 1 (doit montrer 20) et aconnect -l (port Nocta relie a rtpmidid)."
