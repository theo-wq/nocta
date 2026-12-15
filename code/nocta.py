#!/usr/bin/env python3
"""Nocta : commandes physiques du Pi -> Open Stage Control (Mac) -> Serato.

Le Pi envoie tout en OSC au Mac (10.0.0.1:8080). Le module nocta-module.js
d'Open Stage Control transforme ces messages en MIDI vers Serato (port "serato")
et renvoie au Pi l'etat des LEDs que Serato publie.

Commandes
  Boutons FX (6)        : FX ON / OFF. Seule la LED de cet effet change (elle suit l'etat de Serato).
  Faders 1, 2, 4, 5     : niveau des FX 1 et 2 de chaque deck.
  Faders 3 et 6         : DRUM ROLL du deck (fader en bas = coupe ;
                          plus haut = plus rapide et plus fort, cale sur le BPM).
  Encodeur, tourner     : choisit la taille de boucle (affichee a l'ecran).
                          Si la boucle tourne deja, la taille change en direct.
  Encodeur, appuyer + tourner : beats de l'unite FX.
  Encodeur, clic court  : revient a 4 temps.
  Bouton LOOP           : entre dans la boucle a la taille choisie / sort de la boucle.
                          La LED LOOP clignote sur le temps (Link) tant que la boucle tourne.
  Encodeur enfonce      : les 3 LEDs FX du deck clignotent (mode beats).

Cablage reel (ordre des boutons, des LEDs, des faders, calibrage) : nocta_map.json,
cree par nocta_live.py. Rien a recabler.
"""
import json
import os
import socket
import struct
import threading
import time

# ------------------------------------------------------------------ reseau
MAC = ("10.0.0.1", 8080)        # Open Stage Control
LISTEN_PORT = 9000              # retour LEDs depuis le Mac

# ------------------------------------------------------------------ MIDI (identique a l'ancienne session -> mapping Serato inchange)
CH = 16                                         # canal principal
FX_ON = [(16, 40), (16, 41), (16, 42), (16, 43), (16, 44), (16, 45)]   # (canal, note) FX1-1..FX2-3
# Tout Nocta sort sur le canal 16 : la DDJ-1000SRT utilise les canaux 1 a 7 (decks, FX, mixer),
# et sur le 16 seulement la note 9. Aucune note ou CC de Nocta ne peut donc etre confondu avec la DDJ.
FADER_CC = [20, 21, 22, 23, 24, 25]             # niveaux FX (canal 16)
ROLL_FADERS = {2: 0, 5: 1}                      # fader 3 -> deck 1, fader 6 -> deck 2
LOOP_LABELS = ["1/4", "1/2", "1", "2", "4", "8", "16", "32"]
LOOP_SIZE_NOTES = [[70, 71, 72, 73, 74, 75, 76, 77], [85, 86, 87, 88, 89, 90, 91, 92]]
LOOP_OFF_NOTE = [79, 94]
BEATS_NOTES = [(46, 47), (48, 49)]              # (moins, plus) par deck
ROLL_NOTE = [100, 101]                          # declenche le sample du sampler (a mapper dans Serato)
ROLL_VOL_CC = [30, 31]                          # volume du slot sampler (a mapper dans Serato)
DEFAULT_LOOP = 4                                # index dans LOOP_LABELS -> 4 temps

# ------------------------------------------------------------------ reglages
FADER_OVERSAMPLE = 8      # lectures par voie et par tour : moyenne sans le min et le max
FADER_SMOOTH_MIN = 0.12   # lissage au repos (petit = stable) ...
FADER_SMOOTH_SPEED = 40   # ... et plus le fader bouge vite, plus le filtre suit vite (pas de retard)
FADER_END_ZONE = 0.015    # 1,5 % de course en bas et en haut colles a 0 et 127 (toujours atteints)
FADER_HYST = 0.35         # hysteresis en pas MIDI : pas de va-et-vient entre deux valeurs voisines
FADER_INVERT = False      # inverse TOUS les faders (le sens par fader vient de nocta_map.json)
BLINK_LOOP_HZ = 2.0       # LED LOOP si Link absent (sinon elle clignote sur le temps)
BLINK_BEATS_HZ = 4.0      # LEDs FX pendant que l'encodeur est enfonce
POLL_S = 0.002
DEBOUNCE_S = 0.025
CLICK_MAX_S = 0.35
ROLL_OFF_BELOW = 60             # sur 0..1023 : en dessous, roll coupe
ROLL_STEPS = [(300, 1, "1/4"), (550, 2, "1/8"), (800, 4, "1/16"), (1024, 8, "1/32")]  # (seuil, coups par temps, nom)

MCP23017_ADDR = 0x20
IODIRA, IODIRB, GPPUA, GPIOA, OLATB = 0x00, 0x01, 0x0C, 0x12, 0x15
LED_LOOP = [6, 7]          # index logiques des boutons/LEDs LOOP (deck 1, deck 2)

# ------------------------------------------------------------------ cablage reel (nocta_map.json)
MAP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nocta_map.json")
HW_MAP = {
    "fader_ch": [0, 1, 2, 3, 4, 5],              # fader logique i -> voie MCP3008
    "fader_invert": [False] * 6,
    "button_bit": [0, 1, 2, 3, 4, 5, 6, 7],       # bouton logique i -> GPAx
    "led_bit": [0, 1, 2, 3, 4, 5, 6, 7],          # LED du bouton logique i -> GPBx
    "enc": [{"a": 5, "b": 6, "sw": 13}, {"a": 25, "b": 26, "sw": 27}],
}
try:
    with open(MAP_PATH) as _f:
        HW_MAP.update(json.load(_f))
except FileNotFoundError:
    pass
except Exception as e:
    print("nocta_map.json illisible, cablage par defaut :", e)


# ------------------------------------------------------------------ OSC minimal (pas de dependance)
def _pad(b):
    return b + b"\0" * (4 - len(b) % 4)


def osc_msg(address, *args):
    tags, data = ",", b""
    for a in args:
        if isinstance(a, bool) or isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", int(a))
        elif isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        else:
            tags += "s"
            data += _pad(str(a).encode())
    return _pad(address.encode()) + _pad(tags.encode()) + data


def osc_parse(pkt):
    def rstr(p, i):
        j = p.index(b"\0", i)
        s = p[i:j].decode(errors="replace")
        return s, (j + 4) & ~3
    addr, i = rstr(pkt, 0)
    tags, i = rstr(pkt, i)
    args = []
    for t in tags[1:]:
        if t == "i":
            args.append(struct.unpack(">i", pkt[i:i + 4])[0]); i += 4
        elif t == "f":
            args.append(struct.unpack(">f", pkt[i:i + 4])[0]); i += 4
        elif t == "s":
            s, i = rstr(pkt, i); args.append(s)
    return addr, args


class Link:
    """Tempo et position de temps via Ableton Link (optionnel : paquet aalink)."""

    def __init__(self):
        self.ok = False
        self.link = None
        try:
            import asyncio
            from aalink import Link as AL
            self._loop = asyncio.new_event_loop()

            def run():
                asyncio.set_event_loop(self._loop)
                self.link = AL(120, self._loop)
                self.link.enabled = True
                self.ok = True
                self._loop.run_forever()
            threading.Thread(target=run, daemon=True).start()
            time.sleep(0.5)
        except Exception as e:  # pas de Link : le roll reste coupe
            print("Ableton Link indisponible :", e)

    def peers(self):
        try:
            return int(getattr(self.link, "num_peers", 0)) if self.ok else 0
        except Exception:
            return 0

    def tempo(self):
        return self.link.tempo if self.ok else None

    def beat(self):
        return self.link.beat if self.ok else None


class Net:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.lock = threading.Lock()
        self.ui_last = {}

    def send(self, address, *args):
        with self.lock:
            try:
                self.sock.sendto(osc_msg(address, *args), MAC)
            except OSError:
                pass

    def note(self, ch, n, vel=127, hold=False):
        self.send("/nocta/note", ch, n, vel)
        if not hold and vel:
            self.send("/nocta/note", ch, n, 0)

    def cc(self, c, v, ch=CH):
        self.send("/nocta/cc", ch, c, v)

    def ui(self, key, value, force=False):
        if force or self.ui_last.get(key) != value:
            self.ui_last[key] = value
            self.send("/ui/" + key, value)


def fader_bounds(i):
    """Valeurs brutes (bas, haut) du fader logique i : calibrage de nocta_map.json, sinon 0..1023."""
    lo = HW_MAP.get("fader_min", [None] * 6)[i]
    hi = HW_MAP.get("fader_max", [None] * 6)[i]
    if lo is None or hi is None or abs(hi - lo) < 100:
        lo, hi = (1023, 0) if HW_MAP["fader_invert"][i] else (0, 1023)
    return lo, hi


def fader_pos(i, raw):
    """Brut ADC -> position 0..1, calibree, avec zones mortes aux extremites."""
    lo, hi = fader_bounds(i)
    x = (raw - lo) / (hi - lo)
    x = min(1.0, max(0.0, (x - FADER_END_ZONE) / (1 - 2 * FADER_END_ZONE)))
    return 1.0 - x if FADER_INVERT else x


class Faders:
    """Sur-echantillonnage, filtre adaptatif, calibrage, hysteresis : 128 pas propres et stables."""

    def __init__(self, net, roll):
        import spidev
        self.net, self.roll = net, roll
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = 500_000           # plus lent : le condensateur d'echantillonnage a le temps de se charger
        self.filt = [None] * 6
        self.sent = [None] * 6

    def read(self, ch):
        r = self.spi.xfer2([1, (8 + ch) << 4, 0])
        return ((r[1] & 3) << 8) | r[2]

    def read_os(self, ch):
        self.read(ch)                                # lecture jetee : evite que la voie precedente "deteigne"
        self.read(ch)
        vals = sorted(self.read(ch) for _ in range(FADER_OVERSAMPLE))
        core = vals[1:-1]
        return sum(core) / len(core)

    def poll(self):
        for i in range(6):                                   # i = fader logique (1 a 6 sur la facade)
            v = self.read_os(HW_MAP["fader_ch"][i])
            f = self.filt[i]
            if f is None:
                f = v
            else:
                a = min(1.0, max(FADER_SMOOTH_MIN, abs(v - f) / FADER_SMOOTH_SPEED))
                f += a * (v - f)
            self.filt[i] = f
            pos = fader_pos(i, f)
            if i in ROLL_FADERS:
                self.roll.set_fader(ROLL_FADERS[i], pos * 1023)   # meme echelle 0..1023 qu'avant
                continue
            x = pos * 127
            s = self.sent[i]
            if (s is None or x > s + 0.5 + FADER_HYST or x < s - 0.5 - FADER_HYST
                    or (x <= 0 and s != 0) or (x >= 127 and s != 127)):
                val = int(round(x))
                if val != s:
                    self.net.cc(FADER_CC[i], val)
                    self.net.ui("lvl%d" % (i + 1), val)
                    self.sent[i] = val


class Roll:
    """Drum roll cale sur le temps Link : le fader regle la vitesse et le volume."""

    def __init__(self, net, link):
        self.net, self.link = net, link
        self.fader = [0.0, 0.0]
        self.div = [0, 0]
        self.vol = [-1, -1]
        self.last_step = [None, None]
        threading.Thread(target=self.run, daemon=True).start()

    def set_fader(self, deck, f):
        self.fader[deck] = f

    def run(self):
        while True:
            beat = self.link.beat() if self.link.peers() else None
            for d in (0, 1):
                f = self.fader[d]
                if f < ROLL_OFF_BELOW or beat is None:
                    if self.div[d]:
                        self.div[d] = 0
                        self.net.cc(ROLL_VOL_CC[d], 0)
                        self.vol[d] = 0
                        self.net.ui("d%d_roll" % (d + 1), "OFF" if beat is not None else "LINK ?")
                        self.net.ui("d%d_rollvol" % (d + 1), 0)
                    self.last_step[d] = None
                    continue
                div, name = next((n, nm) for th, n, nm in ROLL_STEPS if f < th)
                vol = max(0, min(127, round(50 + 77 * (f - ROLL_OFF_BELOW) / (1023 - ROLL_OFF_BELOW))))
                if abs(vol - self.vol[d]) >= 2:
                    self.net.cc(ROLL_VOL_CC[d], vol)
                    self.vol[d] = vol
                    self.net.ui("d%d_rollvol" % (d + 1), vol)
                if div != self.div[d]:
                    self.div[d] = div
                    self.net.ui("d%d_roll" % (d + 1), name)
                step = int(beat * div)
                if step != self.last_step[d]:
                    if self.last_step[d] is not None or abs(beat * div - step) < 0.1:
                        self.net.note(CH, ROLL_NOTE[d], 127)
                    self.last_step[d] = step
            time.sleep(0.001)


class Panel:
    """MCP23017 : port A = 8 boutons, port B = 8 LEDs (via ULN2803A)."""

    def __init__(self, net, loops):
        try:
            from smbus2 import SMBus
        except ImportError:
            from smbus import SMBus
        self.net, self.loops = net, loops
        self.bus = SMBus(1)
        self.addr = None
        for a in range(0x20, 0x28):                      # MCP23017 : 0x20 a 0x27 selon A0-A2
            try:
                self.bus.read_byte_data(a, IODIRA)
                self.addr = a
                break
            except OSError:
                pass
        if self.addr is None:
            raise OSError("MCP23017 introuvable (0x20-0x27)")
        print("MCP23017 trouve en", hex(self.addr))
        self.bus.write_byte_data(self.addr, IODIRA, 0xFF)
        self.bus.write_byte_data(self.addr, GPPUA, 0xFF)
        self.bus.write_byte_data(self.addr, IODIRB, 0x00)
        self.leds = 0
        self.lock = threading.Lock()
        self.write()
        self.state = 0xFF
        self.changed_at = [0.0] * 8
        self.fx = [False] * 6
        self.bit2btn = {bit: i for i, bit in enumerate(HW_MAP["button_bit"])}
        self.enc_held = [False, False]                   # encodeur enfonce -> LEDs FX du deck clignotent
        self.link = None

    def write(self):
        with self.lock:
            self.bus.write_byte_data(self.addr, OLATB, self.leds)

    def set_fx(self, i, on):
        """Etat d'UN effet. La LED est mise a jour par refresh(), seule la sienne change."""
        self.fx[i] = on
        self.net.ui("fx%d" % (i + 1), 1 if on else 0)

    def refresh(self, now):
        """Calcule les 8 LEDs (index logiques) et n'ecrit le port B que si quelque chose change."""
        lit = [False] * 8
        blink_fx = int(now * BLINK_BEATS_HZ * 2) % 2 == 0
        for i in range(6):
            deck = i // 3
            lit[i] = blink_fx if self.enc_held[deck] else self.fx[i]
        beat = self.link.beat() if self.link is not None and self.link.peers() else None
        on_beat = (beat % 1.0) < 0.5 if beat is not None else int(now * BLINK_LOOP_HZ * 2) % 2 == 0
        for d in (0, 1):
            lit[LED_LOOP[d]] = self.loops.active[d] and on_beat
        v = 0
        for i, on in enumerate(lit):
            if on:
                v |= 1 << HW_MAP["led_bit"][i]
        if v != self.leds:
            self.leds = v
            self.write()

    def poll(self):
        now = time.monotonic()
        with self.lock:
            v = self.bus.read_byte_data(self.addr, GPIOA)
        diff = v ^ self.state
        for bit in range(8):
            if diff & (1 << bit) and now - self.changed_at[bit] > DEBOUNCE_S:
                self.changed_at[bit] = now
                self.state ^= (1 << bit)
                i = self.bit2btn.get(bit)                # bit physique -> bouton logique
                if i is not None and not (v & (1 << bit)):
                    self.press(i)

    def press(self, i):
        if i < 6:
            ch, n = FX_ON[i]
            self.net.note(ch, n)
            self.set_fx(i, not self.fx[i])          # corrige ensuite par le retour Serato
        else:
            self.loops.toggle(i - 6)


class Loops:
    def __init__(self, net):
        self.net = net
        self.panel = None
        self.size = [DEFAULT_LOOP, DEFAULT_LOOP]
        self.active = [False, False]

    def show(self, d):
        self.net.ui("d%d_size" % (d + 1), LOOP_LABELS[self.size[d]])
        self.net.ui("d%d_loop" % (d + 1), 1 if self.active[d] else 0)

    def toggle(self, d):
        if self.active[d]:
            # Serato : re-appuyer sur la taille active coupe la boucle (pas de note "off" a mapper)
            self.net.note(CH, LOOP_SIZE_NOTES[d][self.size[d]])
            self.active[d] = False
        else:
            self.net.note(CH, LOOP_SIZE_NOTES[d][self.size[d]])
            self.active[d] = True
        self.show(d)

    def step(self, d, delta):
        s = max(0, min(len(LOOP_LABELS) - 1, self.size[d] + delta))
        if s != self.size[d]:
            self.size[d] = s
            if self.active[d]:
                self.net.note(CH, LOOP_SIZE_NOTES[d][s])
        self.show(d)

    def reset(self, d):
        self.size[d] = DEFAULT_LOOP
        if self.active[d]:
            self.net.note(CH, LOOP_SIZE_NOTES[d][DEFAULT_LOOP])
        self.show(d)


class Encoder:
    def __init__(self, net, loops, holder, deck, a, b, sw):
        from gpiozero import RotaryEncoder, Button
        self.net, self.loops, self.holder, self.d = net, loops, holder, deck
        self.enc = RotaryEncoder(a, b, max_steps=0, bounce_time=None)
        self.btn = Button(sw, pull_up=True, bounce_time=0.01)
        self.turned = False
        self.t0 = 0.0
        self.enc.when_rotated_clockwise = lambda: self.turn(+1)
        self.enc.when_rotated_counter_clockwise = lambda: self.turn(-1)
        self.btn.when_pressed = self.down
        self.btn.when_released = self.up

    def turn(self, d):
        if self.btn.is_pressed:
            self.turned = True
            self.net.note(CH, BEATS_NOTES[self.d][1 if d > 0 else 0])
        else:
            self.loops.step(self.d, d)

    def held(self, on):
        if self.holder.panel:
            self.holder.panel.enc_held[self.d] = on

    def down(self):
        self.turned = False
        self.t0 = time.monotonic()
        self.held(True)

    def up(self):
        self.held(False)
        if not self.turned and time.monotonic() - self.t0 < CLICK_MAX_S:
            self.loops.reset(self.d)


class Holder:
    panel = None


def listen(holder, loops):
    """Retour de Serato (via le module du Mac) : etat reel des FX et des boucles."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", LISTEN_PORT))
    while True:
        try:
            addr, args = osc_parse(s.recv(2048))
        except Exception:
            continue
        if addr != "/serato/note" or len(args) < 3:
            continue
        ch, n, vel = int(args[0]), int(args[1]), int(args[2])
        if (ch, n) in FX_ON and holder.panel:
            try:
                holder.panel.set_fx(FX_ON.index((ch, n)), vel > 0)
            except OSError:
                pass
        elif ch == CH:
            for d in (0, 1):
                if n in LOOP_SIZE_NOTES[d] and vel > 0:
                    loops.active[d] = True
                    loops.size[d] = LOOP_SIZE_NOTES[d].index(n)
                    loops.show(d)
                elif vel == 0 and (n == LOOP_OFF_NOTE[d] or n == LOOP_SIZE_NOTES[d][loops.size[d]]):
                    loops.active[d] = False
                    loops.show(d)


def main():
    net = Net()
    link = Link()
    roll = Roll(net, link)
    loops = Loops(net)
    holder = Holder()
    faders = Faders(net, roll)
    encs = [Encoder(net, loops, holder, d, e["a"], e["b"], e["sw"]) for d, e in enumerate(HW_MAP["enc"])]
    threading.Thread(target=listen, args=(holder, loops), daemon=True).start()
    t_mcp = -10.0
    for d in (0, 1):
        loops.show(d)
    for i in range(6):
        net.ui("fx%d" % (i + 1), 0, force=True)
    for d in (0, 1):
        net.ui("d%d_roll" % (d + 1), "OFF", force=True)
        net.ui("d%d_rollvol" % (d + 1), 0, force=True)
    print("Nocta pret ->", MAC)
    t_ui = 0.0
    try:
        while True:
            faders.poll()
            now = time.monotonic()
            if holder.panel is None and now - t_mcp > 3:
                t_mcp = now
                try:
                    holder.panel = Panel(net, loops)
                    holder.panel.link = link
                    loops.panel = holder.panel
                except OSError as e:
                    print("Boutons/LEDs indisponibles :", e)
            if holder.panel is not None:
                try:
                    holder.panel.poll()
                    holder.panel.refresh(now)
                except OSError as e:
                    print("MCP23017 perdu :", e)
                    holder.panel = loops.panel = None
            if now - t_ui > 0.5:
                t_ui = now
                tempo = link.tempo()
                net.ui("bpm", "%.1f" % tempo if tempo and link.peers() else "--")
                net.ui("link", "LINK %d" % link.peers() if link.ok else "LINK OFF")
                for d in (0, 1):
                    loops.show(d)
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass
    finally:
        if holder.panel:
            try:
                holder.panel.leds = 0
                holder.panel.write()
            except OSError:
                pass
        del encs


if __name__ == "__main__":
    main()
