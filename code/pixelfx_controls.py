#!/usr/bin/env python3
"""Pixel FX: lit les commandes physiques et envoie du MIDI a Serato (Mac) par le reseau.

Materiel (v8, 6/12/2026)
  - 6 faders B10K  -> MCP3008 CH0..CH5 (SPI0, CE0)
  - 8 boutons LED  -> MCP23017 0x20 : port A = boutons (pull-up), port B = LEDs via ULN2803
                      GPA0..5 = ON FX1-1..FX2-3, GPA6 = LOOP deck 1, GPA7 = LOOP deck 2
  - 2 encodeurs a poussoir EC11 (direct GPIO, pull-up internes)
        gauche (deck 1 / FX1) : A=GPIO5  B=GPIO6  poussoir=GPIO13
        droite (deck 2 / FX2) : A=GPIO25 B=GPIO26 poussoir=GPIO27

Gestes
  - tourner l'encodeur              : taille de boucle (note "halve" / "double" du deck)
  - encodeur ENFONCE + tourner      : beats de l'unite FX de ce cote (note "beats -" / "beats +")
  - clic court sur l'encodeur       : note libre (ex. reloop), sans rotation
  - bouton LOOP                     : note "auto loop" du deck (et rien d'autre)
  - bouton ON FX                    : note "FX on" ; la LED suit l'etat local

Sortie : port MIDI virtuel ALSA "PixelFX", relie au port reseau de rtpmidid (Mac : Configuration audio et MIDI > Reseau).
Canal MIDI 1. Table complete : MIDI_MAP ci-dessous (a reprendre dans le mapping MIDI de Serato).
"""
import time
import threading

import mido
import spidev
from smbus2 import SMBus
from gpiozero import RotaryEncoder, Button

# ---------------------------------------------------------------- MIDI map
CH = 0  # canal 1
MIDI_MAP = {
    "fader_cc": [20, 21, 22, 23, 24, 25],          # FX1-1, FX1-2, FX1-3, FX2-1, FX2-2, FX2-3 (niveau / depth)
    "fx_on_note": [36, 37, 38, 39, 40, 41],        # meme ordre
    "loop_note": [42, 43],                          # auto loop deck 1, deck 2
    "enc": [  # gauche, droite
        {"halve": 50, "double": 51, "beats_down": 52, "beats_up": 53, "click": 54},
        {"halve": 60, "double": 61, "beats_down": 62, "beats_up": 63, "click": 64},
    ],
}

# ---------------------------------------------------------------- reglages
FADER_DEADBAND = 6        # sur 0..1023, evite le jitter
FADER_SMOOTH = 0.35       # filtre passe-bas (0..1, plus petit = plus lisse)
FADER_INVERT = False      # True si les faders montent "a l'envers" (ou inverser 3,3 V / GND sur le fader)
POLL_S = 0.002            # boucle principale 500 Hz
DEBOUNCE_S = 0.025
CLICK_MAX_S = 0.35        # un clic plus long ne compte pas comme clic

MCP23017_ADDR = 0x20
IODIRA, IODIRB, GPPUA, GPIOA, OLATB = 0x00, 0x01, 0x0C, 0x12, 0x15


class Midi:
    def __init__(self):
        self.out = mido.open_output("PixelFX", virtual=True)
        self.lock = threading.Lock()

    def note(self, n):
        with self.lock:
            self.out.send(mido.Message("note_on", channel=CH, note=n, velocity=127))
            self.out.send(mido.Message("note_off", channel=CH, note=n, velocity=0))

    def cc(self, c, v):
        with self.lock:
            self.out.send(mido.Message("control_change", channel=CH, control=c, value=v))


class Faders:
    def __init__(self, midi):
        self.midi = midi
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = 1_000_000
        self.filt = [None] * 6
        self.sent = [-1] * 6
        self.raw_sent = [-100] * 6

    def read(self, ch):
        r = self.spi.xfer2([1, (8 + ch) << 4, 0])
        return ((r[1] & 3) << 8) | r[2]

    def poll(self):
        for ch in range(6):
            v = self.read(ch)
            if FADER_INVERT:
                v = 1023 - v
            f = self.filt[ch]
            f = v if f is None else f + FADER_SMOOTH * (v - f)
            self.filt[ch] = f
            if abs(f - self.raw_sent[ch]) >= FADER_DEADBAND or (f < 3 and self.sent[ch] != 0) or (f > 1020 and self.sent[ch] != 127):
                val = max(0, min(127, round(f * 127 / 1023)))
                if val != self.sent[ch]:
                    self.midi.cc(MIDI_MAP["fader_cc"][ch], val)
                    self.sent[ch] = val
                self.raw_sent[ch] = f


class ButtonsLeds:
    """MCP23017 : port A = 8 boutons (actifs a 0), port B = 8 LEDs (1 = allumee, via ULN2803)."""

    def __init__(self, midi):
        self.midi = midi
        self.bus = SMBus(1)
        self.bus.write_byte_data(MCP23017_ADDR, IODIRA, 0xFF)   # A en entrees
        self.bus.write_byte_data(MCP23017_ADDR, GPPUA, 0xFF)    # pull-up
        self.bus.write_byte_data(MCP23017_ADDR, IODIRB, 0x00)   # B en sorties
        self.leds = 0
        self.write_leds()
        self.state = 0xFF
        self.changed_at = [0.0] * 8

    def write_leds(self):
        self.bus.write_byte_data(MCP23017_ADDR, OLATB, self.leds)

    def set_led(self, i, on):
        self.leds = (self.leds | (1 << i)) if on else (self.leds & ~(1 << i))
        self.write_leds()

    def poll(self):
        now = time.monotonic()
        v = self.bus.read_byte_data(MCP23017_ADDR, GPIOA)
        diff = v ^ self.state
        for i in range(8):
            if diff & (1 << i) and now - self.changed_at[i] > DEBOUNCE_S:
                self.changed_at[i] = now
                pressed = not (v & (1 << i))
                self.state ^= (1 << i)
                if pressed:
                    self.on_press(i)

    def on_press(self, i):
        if i < 6:
            self.midi.note(MIDI_MAP["fx_on_note"][i])
            self.set_led(i, not (self.leds & (1 << i)))      # la LED suit l'etat (bascule)
        else:
            deck = i - 6
            self.midi.note(MIDI_MAP["loop_note"][deck])
            self.set_led(i, not (self.leds & (1 << i)))


class PushEncoder:
    """Tourner = taille de boucle ; enfonce + tourner = beats FX ; clic court = note libre."""

    def __init__(self, midi, side, a, b, sw):
        self.midi, self.m = midi, MIDI_MAP["enc"][side]
        self.enc = RotaryEncoder(a, b, max_steps=0, bounce_time=None)
        self.btn = Button(sw, pull_up=True, bounce_time=0.01)
        self.turned_while_pressed = False
        self.pressed_at = 0.0
        self.enc.when_rotated_clockwise = lambda: self.turn(+1)
        self.enc.when_rotated_counter_clockwise = lambda: self.turn(-1)
        self.btn.when_pressed = self.down
        self.btn.when_released = self.up

    def turn(self, d):
        if self.btn.is_pressed:
            self.turned_while_pressed = True
            self.midi.note(self.m["beats_up"] if d > 0 else self.m["beats_down"])
        else:
            self.midi.note(self.m["double"] if d > 0 else self.m["halve"])

    def down(self):
        self.turned_while_pressed = False
        self.pressed_at = time.monotonic()

    def up(self):
        if not self.turned_while_pressed and time.monotonic() - self.pressed_at < CLICK_MAX_S:
            self.midi.note(self.m["click"])


def main():
    midi = Midi()
    faders = Faders(midi)
    io = ButtonsLeds(midi)
    encs = [PushEncoder(midi, 0, 5, 6, 13), PushEncoder(midi, 1, 25, 26, 27)]  # garde les references
    print("Pixel FX pret : port MIDI 'PixelFX'")
    try:
        while True:
            faders.poll()
            io.poll()
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass
    finally:
        io.leds = 0
        io.write_leds()
        del encs


if __name__ == "__main__":
    main()
