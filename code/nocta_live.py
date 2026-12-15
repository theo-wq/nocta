#!/usr/bin/env python3
"""Nocta live : tout le materiel en temps reel, dans le terminal (via SSH).

Affiche en meme temps :
  - les 8 voies du MCP3008 (barres), avec le fader logique qui y est mappe
  - les 8 entrees boutons (GPA0..7) et la LED associee
  - les 2 encodeurs (crans, sens, poussoir)
  - un journal de ce qui vient de bouger

Touches :
  q  quitter
  m  assistant de mapping : tu bouges chaque fader / bouton / encodeur dans l'ordre logique,
     il enregistre ton cablage reel dans nocta_map.json (lu par nocta.py)
  l  mode des LEDs : suit le mapping / suit le bouton brut (GPAk -> GPBk) / chenillard / eteintes
  r  remet les compteurs des encodeurs a zero

Lancement sur le Pi : ~/nocta/venv/bin/python ~/nocta/nocta_live.py
Le service nocta est arrete pendant l'affichage (il bloque les GPIO) puis relance a la sortie.
"""
import curses
import json
import os
import select
import subprocess
import sys
import threading
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
MAP_PATH = os.path.join(HERE, "nocta_map.json")

NAMES = ["deck 1 FX1", "deck 1 FX2", "deck 1 ROLL", "deck 2 FX1", "deck 2 FX2", "deck 2 ROLL"]
BTN_NAMES = ["deck 1 FX1", "deck 1 FX2", "deck 1 FX3", "deck 2 FX1", "deck 2 FX2", "deck 2 FX3", "LOOP deck 1", "LOOP deck 2"]
ENC_NAMES = ["deck 1", "deck 2"]
PHYS_ENC = [(5, 6, 13), (25, 26, 27)]

MCP23017_ADDR = 0x20
IODIRA, IODIRB, GPPUA, GPIOA, OLATB = 0x00, 0x01, 0x0C, 0x12, 0x15

DEFAULT_MAP = {
    "fader_ch": [0, 1, 2, 3, 4, 5],
    "fader_invert": [False] * 6,
    "button_bit": [0, 1, 2, 3, 4, 5, 6, 7],
    "led_bit": [0, 1, 2, 3, 4, 5, 6, 7],
    "enc": [{"a": 5, "b": 6, "sw": 13}, {"a": 25, "b": 26, "sw": 27}],
}
LED_MODES = ["mapping", "brut", "chenillard", "eteintes"]
END_ZONE = 0.015


def fader_midi(m, i, raw):
    """Meme calcul que nocta_controls.py : brut -> 0..127 avec calibrage."""
    lo = m.get("fader_min", [None] * 6)[i]
    hi = m.get("fader_max", [None] * 6)[i]
    if lo is None or hi is None or abs(hi - lo) < 100:
        lo, hi = (1023, 0) if m["fader_invert"][i] else (0, 1023)
    x = (raw - lo) / (hi - lo)
    x = min(1.0, max(0.0, (x - END_ZONE) / (1 - 2 * END_ZONE)))
    return round(x * 127)


def load_map():
    m = json.loads(json.dumps(DEFAULT_MAP))
    try:
        with open(MAP_PATH) as f:
            m.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"nocta_map.json illisible ({e}), mapping par defaut")
    return m


def save_map(m):
    with open(MAP_PATH, "w") as f:
        json.dump(m, f, indent=2)


def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------ materiel
class Hw:
    def __init__(self):
        self.errors = []
        self.lock = threading.Lock()
        self.raw = [0.0] * 8
        self.porta = 0xFF
        self.leds = 0
        self.led_mode = 0
        self.adc = self.bus = None
        self.encs, self.sws = [], []
        try:
            import spidev
            self.adc = spidev.SpiDev()
            self.adc.open(0, 0)
            self.adc.max_speed_hz = 1_000_000
        except Exception as e:
            self.adc = None
            self.errors.append(f"MCP3008 : {e}")
        try:
            from smbus2 import SMBus
            self.bus = SMBus(1)
            self.bus.write_byte_data(MCP23017_ADDR, IODIRA, 0xFF)
            self.bus.write_byte_data(MCP23017_ADDR, GPPUA, 0xFF)
            self.bus.write_byte_data(MCP23017_ADDR, IODIRB, 0x00)
            self.bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)
        except Exception as e:
            self.bus = None
            self.errors.append(f"MCP23017 : {e}")
        try:
            from gpiozero import RotaryEncoder, Button
            for a, b, sw in PHYS_ENC:
                self.encs.append(RotaryEncoder(a, b, max_steps=0, bounce_time=None))
                self.sws.append(Button(sw, pull_up=True, bounce_time=0.01))
        except Exception as e:
            self.errors.append(f"Encodeurs : {e} (service nocta encore lance ?)")

    def read_adc(self, ch):
        r = self.adc.xfer2([1, (8 + ch) << 4, 0])
        return ((r[1] & 3) << 8) | r[2]

    def adc_avg(self, ch, n=4):
        return sum(self.read_adc(ch) for _ in range(n)) / n

    def snap(self, n=40):
        return [self.adc_avg(ch, n) for ch in range(8)]

    def read_porta(self):
        with self.lock:
            return self.bus.read_byte_data(MCP23017_ADDR, GPIOA)

    def set_leds(self, v):
        if self.bus and v != self.leds:
            with self.lock:
                self.bus.write_byte_data(MCP23017_ADDR, OLATB, v)
            self.leds = v

    def close(self):
        try:
            self.set_leds(0)
        except Exception:
            pass
        for d in self.encs + self.sws:
            d.close()
        if self.adc:
            self.adc.close()
        if self.bus:
            self.bus.close()


# ------------------------------------------------------------------ boucle de lecture (thread)
class Monitor:
    def __init__(self, hw, mapping):
        self.hw, self.map = hw, mapping
        self.log = deque(maxlen=12)
        self.moved_at = [0.0] * 8
        self.anchor = [None] * 8
        self.btn_at = [0.0] * 8
        self.enc_last = [0, 0]
        self.enc_at = [0.0, 0.0]
        self.enc_dir = [0, 0]
        self.sw_state = [False, False]
        self.running = True
        self.paused = False
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def event(self, msg):
        self.log.appendleft(f"{time.strftime('%H:%M:%S')}  {msg}")

    def fader_of_ch(self, ch):
        return self.map["fader_ch"].index(ch) if ch in self.map["fader_ch"] else None

    def btn_of_bit(self, bit):
        return self.map["button_bit"].index(bit) if bit in self.map["button_bit"] else None

    def loop(self):
        hw, k = self.hw, 0
        while self.running:
            if self.paused:
                time.sleep(0.05)
                continue
            now = time.monotonic()
            try:
                if hw.adc and k % 3 == 0:
                    for ch in range(8):
                        v = hw.adc_avg(ch)
                        if self.anchor[ch] is None:
                            hw.raw[ch] = self.anchor[ch] = v
                        hw.raw[ch] += 0.4 * (v - hw.raw[ch])
                        if abs(hw.raw[ch] - self.anchor[ch]) > 40:
                            if now - self.moved_at[ch] > 0.8:
                                f = self.fader_of_ch(ch)
                                self.event(f"CH{ch} bouge" + (f"  -> fader {NAMES[f]}" if f is not None else "  (non mappe)"))
                            self.moved_at[ch] = now
                            self.anchor[ch] = hw.raw[ch]
                if hw.bus:
                    v = hw.read_porta()
                    for bit in range(8):
                        was = not (hw.porta >> bit) & 1
                        is_ = not (v >> bit) & 1
                        if is_ and not was:
                            b = self.btn_of_bit(bit)
                            self.btn_at[bit] = now
                            self.event(f"GPA{bit} appuye" + (f"  -> bouton {BTN_NAMES[b]}" if b is not None else "  (non mappe)"))
                    hw.porta = v
                    self.update_leds(now)
                for i, enc in enumerate(hw.encs):
                    s = enc.steps
                    if s != self.enc_last[i]:
                        d = 1 if s > self.enc_last[i] else -1
                        self.enc_last[i], self.enc_at[i], self.enc_dir[i] = s, now, d
                        a, b, _ = PHYS_ENC[i]
                        lg = self.logical_enc(i)
                        self.event(f"Encodeur GPIO{a}/{b} {'+' if d > 0 else '-'}1" +
                                   (f"  -> {ENC_NAMES[lg[0]]} {'horaire' if d * lg[1] > 0 else 'anti-horaire'}" if lg else ""))
                for i, sw in enumerate(hw.sws):
                    p = sw.is_pressed
                    if p and not self.sw_state[i]:
                        lg = self.logical_sw(i)
                        self.event(f"Poussoir GPIO{PHYS_ENC[i][2]} appuye" + (f"  -> encodeur {ENC_NAMES[lg]}" if lg is not None else ""))
                    self.sw_state[i] = p
            except Exception as e:
                self.event(f"erreur lecture : {e}")
                time.sleep(0.5)
            k += 1
            time.sleep(0.003)

    def logical_enc(self, phys):
        """(index logique, signe) de l'encodeur physique phys d'apres le mapping."""
        a, b, _ = PHYS_ENC[phys]
        for j, e in enumerate(self.map["enc"]):
            if (e["a"], e["b"]) == (a, b):
                return (j, 1)
            if (e["a"], e["b"]) == (b, a):
                return (j, -1)
        return None

    def logical_sw(self, phys):
        sw = PHYS_ENC[phys][2]
        for j, e in enumerate(self.map["enc"]):
            if e["sw"] == sw:
                return j
        return None

    def update_leds(self, now):
        hw = self.hw
        mode = LED_MODES[hw.led_mode]
        pressed = [bit for bit in range(8) if not (hw.porta >> bit) & 1]
        if mode == "mapping":
            v = 0
            for bit in pressed:
                b = self.btn_of_bit(bit)
                if b is not None:
                    v |= 1 << self.map["led_bit"][b]
        elif mode == "brut":
            v = sum(1 << bit for bit in pressed)
        elif mode == "chenillard":
            v = 1 << int(now * 4) % 8
        else:
            v = 0
        hw.set_leds(v)


# ------------------------------------------------------------------ affichage curses
def draw(scr, mon):
    hw, m = mon.hw, mon.map
    curses.curs_set(0)
    scr.nodelay(True)
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_GREEN, -1)
    curses.init_pair(2, curses.COLOR_YELLOW, -1)
    curses.init_pair(3, curses.COLOR_RED, -1)
    curses.init_pair(4, curses.COLOR_CYAN, -1)
    G, Y, R, C = (curses.color_pair(i) for i in range(1, 5))
    B = curses.A_BOLD

    def put(y, x, s, attr=0):
        try:
            scr.addstr(y, x, s, attr)
        except curses.error:
            pass

    while True:
        ch = scr.getch()
        if ch in (ord("q"), ord("Q")):
            return "quit"
        if ch in (ord("m"), ord("M")):
            return "map"
        if ch in (ord("l"), ord("L")):
            hw.led_mode = (hw.led_mode + 1) % len(LED_MODES)
            mon.event(f"LEDs : mode {LED_MODES[hw.led_mode]}")
        if ch in (ord("r"), ord("R")):
            for e in hw.encs:
                e.steps = 0
            mon.enc_last = [0, 0]
        now = time.monotonic()
        scr.erase()
        h, w = scr.getmaxyx()
        barw = max(10, min(40, w - 52))
        put(0, 0, "NOCTA LIVE", B | C)
        put(0, 12, f"q quitter | m mapping | l LEDs ({LED_MODES[hw.led_mode]}) | r zero encodeurs")
        y = 1
        for e in hw.errors:
            put(y, 0, "! " + e, R)
            y += 1

        y += 1
        put(y, 0, "FADERS  (voie MCP3008 brute -> fader logique)", B)
        y += 1
        for c in range(8):
            v = hw.raw[c]
            f = mon.fader_of_ch(c)
            inv = f is not None and m["fader_invert"][f]
            fill = int(barw * max(0, min(1023, v)) / 1023)
            hot = now - mon.moved_at[c] < 0.8
            attr = (Y | B) if hot else 0
            put(y, 0, f"CH{c}", attr)
            put(y, 5, "[" + "#" * fill + "." * (barw - fill) + "]", (Y if hot else G) if hw.adc else R)
            put(y, barw + 8, f"{v:6.0f}", attr)
            if f is not None:
                cal = "fader_min" in m and m["fader_min"][f] is not None
                put(y, barw + 16, f"-> {NAMES[f]:<11} MIDI {fader_midi(m, f, v):3d}" + ("  inverse" if inv else "") + ("  calibre" if cal else ""), attr)
            else:
                put(y, barw + 16, "   libre", curses.A_DIM)
            y += 1

        y += 1
        put(y, 0, "BOUTONS  (entree GPA -> bouton logique -> LED GPB)", B)
        y += 1
        for bit in range(8):
            pressed = hw.bus is not None and not (hw.porta >> bit) & 1
            b = mon.btn_of_bit(bit)
            hot = pressed or now - mon.btn_at[bit] < 0.5
            attr = (G | B | curses.A_REVERSE) if pressed else ((Y | B) if hot else 0)
            put(y, 0, f"GPA{bit}", attr)
            put(y, 6, " APPUYE " if pressed else "   .    ", attr)
            if b is not None:
                lb = m["led_bit"][b]
                lit = (hw.leds >> lb) & 1
                put(y, 16, f"-> {BTN_NAMES[b]:<12} LED GPB{lb}", attr if hot else 0)
                put(y, 41, "ON" if lit else "  ", Y | B)
            else:
                put(y, 16, "   non mappe", curses.A_DIM)
            y += 1

        y += 1
        put(y, 0, "ENCODEURS", B)
        y += 1
        for i, (a, b, sw) in enumerate(PHYS_ENC):
            if i >= len(hw.encs):
                put(y, 0, f"GPIO{a}/{b}  indisponible", R)
                y += 1
                continue
            lg = mon.logical_enc(i)
            hot = now - mon.enc_at[i] < 0.4
            arrow = (">>>" if mon.enc_dir[i] > 0 else "<<<") if hot else "   "
            pressed = mon.sw_state[i]
            name = f"{ENC_NAMES[lg[0]]}{' (A/B inverses)' if lg[1] < 0 else ''}" if lg else "non mappe"
            put(y, 0, f"GPIO{a}/{b}", (Y | B) if hot else 0)
            put(y, 11, f"crans {hw.encs[i].steps:+5d} {arrow}", (Y | B) if hot else 0)
            put(y, 31, f"poussoir GPIO{sw} {'ENFONCE' if pressed else '  .    '}", (G | B | curses.A_REVERSE) if pressed else 0)
            put(y, 58, f"-> {name}")
            y += 1

        y += 1
        put(y, 0, "CE QUI VIENT DE BOUGER", B)
        y += 1
        for line in list(mon.log)[: max(0, h - y - 1)]:
            put(y, 0, line[: w - 1])
            y += 1
        scr.refresh()
        time.sleep(0.04)


# ------------------------------------------------------------------ assistant de mapping
def wait_key(prompt):
    """Entree = continuer, 's' = passer. Retourne True si on continue."""
    try:
        return input(f"  {prompt} ").strip().lower() != "s"
    except EOFError:
        return False


def enter_pressed():
    if select.select([sys.stdin], [], [], 0)[0]:
        sys.stdin.readline()
        return True
    return False


def wizard(hw, mon, preset=None):
    m = json.loads(json.dumps(mon.map))
    print("\n\033[1m=== Assistant de mapping ===\033[0m")
    print("On suit l'ORDRE LOGIQUE (comme sur la facade). Tu bouges le controle demande, je note ou il est cable.")
    print("'s' + Entree = garder la valeur actuelle pour ce controle.\n")
    if preset:
        what = preset
    else:
        try:
            what = input("  Quoi ? [t]out / [f]aders / [b]outons et LEDs / [e]ncodeurs (Entree = tout) ").strip().lower() or "t"
        except EOFError:
            what = "t"
    do_f, do_b, do_e = ("t" in what or "f" in what), ("t" in what or "b" in what), ("t" in what or "e" in what)

    # --- faders
    if hw.adc and do_f:
        m.setdefault("fader_min", [None] * 6)
        m.setdefault("fader_max", [None] * 6)
        print("\033[1mFaders\033[0m (bas et haut bien en butee : ca sert aussi de calibrage)")
        used = {}
        for i, name in enumerate(NAMES):
            if not wait_key(f"Fader {name} : mets-le tout EN BAS (cote toi), Entree"):
                continue
            low = hw.snap()
            if not wait_key(f"Fader {name} : tout EN HAUT, Entree"):
                continue
            high = hw.snap()
            d = [high[c] - low[c] for c in range(8)]
            c = max(range(8), key=lambda x: abs(d[x]))
            if abs(d[c]) < 300:
                print(f"    rien de net (max {d[c]:+.0f} sur CH{c}), je garde CH{m['fader_ch'][i]}")
                continue
            m["fader_ch"][i], m["fader_invert"][i] = c, d[c] < 0
            m["fader_min"][i], m["fader_max"][i] = round(low[c], 1), round(high[c], 1)
            print(f"    -> {name} = CH{c}" + ("  (inverse)" if d[c] < 0 else "") + f"   [{low[c]:.0f} -> {high[c]:.0f}]")
            if c in used:
                print(f"    \033[33mATTENTION : CH{c} etait deja pris par {used[c]}\033[0m")
            used[c] = name

    # --- boutons + LEDs
    if hw.bus and do_b:
        print("\n\033[1mBoutons et LEDs\033[0m")
        for i, name in enumerate(BTN_NAMES):
            print(f"  Appuie sur le bouton {name} (15 s, Entree = garder)...", flush=True)
            base, hit, t0 = hw.read_porta(), None, time.monotonic()
            while time.monotonic() - t0 < 15 and hit is None:
                if enter_pressed():
                    break
                v = hw.read_porta()
                p = [b for b in range(8) if (base >> b) & 1 and not (v >> b) & 1]
                hit = p[0] if p else None
                time.sleep(0.003)
            if hit is not None:
                m["button_bit"][i] = hit
                print(f"    -> {name} = GPA{hit}")
                while not (hw.read_porta() >> hit) & 1:
                    time.sleep(0.01)
            # LED : on essaie d'abord le GPB de meme numero, puis les autres
            guess = m["button_bit"][i]
            order = [guess] + [b for b in range(8) if b != guess]
            for lb in order:
                hw.set_leds(1 << lb)
                try:
                    r = input(f"    La LED du bouton {name} est allumee ? (test GPB{lb}) [o/n/s] ").strip().lower()
                except EOFError:
                    r = "s"
                hw.set_leds(0)
                if r == "o":
                    m["led_bit"][i] = lb
                    print(f"    -> LED {name} = GPB{lb}")
                    break
                if r != "n":
                    break
            else:
                print(f"    aucune LED ne s'allume pour {name} : probleme de cablage (ULN2803 / 12 V), je garde GPB{m['led_bit'][i]}")

    # --- encodeurs
    if hw.encs and do_e:
        print("\n\033[1mEncodeurs\033[0m")
        for j, name in enumerate(ENC_NAMES):
            for e in hw.encs:
                e.steps = 0
            print(f"  Tourne l'encodeur {name.upper()} de 3-4 crans dans le sens HORAIRE (15 s, Entree = garder)...", flush=True)
            t0, hit = time.monotonic(), None
            while time.monotonic() - t0 < 15:
                if enter_pressed():
                    break
                s = [e.steps for e in hw.encs]
                k = max(range(len(s)), key=lambda x: abs(s[x]))
                if abs(s[k]) >= 3:
                    hit = (k, 1 if s[k] > 0 else -1)
                    break
                time.sleep(0.01)
            if hit:
                a, b, _ = PHYS_ENC[hit[0]]
                m["enc"][j]["a"], m["enc"][j]["b"] = (a, b) if hit[1] > 0 else (b, a)
                print(f"    -> {name} = GPIO{a}/{b}" + ("  (A/B inverses)" if hit[1] < 0 else ""))
            print(f"  Appuie sur le poussoir de l'encodeur {name.upper()} (15 s, Entree = garder)...", flush=True)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 15:
                if enter_pressed():
                    break
                p = [k for k, sw in enumerate(hw.sws) if sw.is_pressed]
                if p:
                    m["enc"][j]["sw"] = PHYS_ENC[p[0]][2]
                    print(f"    -> poussoir {name} = GPIO{PHYS_ENC[p[0]][2]}")
                    while hw.sws[p[0]].is_pressed:
                        time.sleep(0.01)
                    break
                time.sleep(0.01)

    # --- bilan
    print("\n\033[1mNouveau mapping\033[0m")
    for i, n in enumerate(NAMES):
        cal = f"  calibre {m['fader_min'][i]:.0f} -> {m['fader_max'][i]:.0f}" if m.get("fader_min") and m["fader_min"][i] is not None else ""
        print(f"  Fader {n:<6} CH{m['fader_ch'][i]}" + ("  inverse" if m["fader_invert"][i] else "") + cal)
    for i, n in enumerate(BTN_NAMES):
        print(f"  Bouton {n:<12} GPA{m['button_bit'][i]}   LED GPB{m['led_bit'][i]}")
    for j, n in enumerate(ENC_NAMES):
        e = m["enc"][j]
        print(f"  Encodeur {n:<7} A=GPIO{e['a']} B=GPIO{e['b']} poussoir=GPIO{e['sw']}")
    dup = []
    for key in ("fader_ch", "button_bit", "led_bit"):
        vals = m[key]
        if len(set(vals)) != len(vals):
            dup.append(key)
    if dup:
        print(f"  \033[33mATTENTION : doublons dans {', '.join(dup)} (deux controles sur la meme broche)\033[0m")
    try:
        ok = input("\n  Enregistrer dans nocta_map.json ? [o/n] ").strip().lower() in ("o", "")
    except EOFError:
        ok = False
    if ok:
        save_map(m)
        mon.map.clear()
        mon.map.update(m)
        print(f"  Enregistre : {MAP_PATH}")
        print("  Pour l'appliquer au service : sudo systemctl restart nocta (fait automatiquement en quittant)")
    else:
        print("  Rien d'enregistre.")
    if not preset:
        input("  Entree pour revenir a la vue live...")


# ------------------------------------------------------------------ main
def main():
    stopped = False
    if run("systemctl is-active nocta") == "active":
        print("Arret du service nocta pendant la vue live...")
        subprocess.run("sudo systemctl stop nocta", shell=True)
        stopped = True
    hw = Hw()
    mon = Monitor(hw, load_map())
    preset = None
    for arg in sys.argv[1:]:
        if arg.startswith("--calibrer"):
            preset = arg.split("=", 1)[1] if "=" in arg else "fe"
    if preset:
        mon.paused = True
        try:
            wizard(hw, mon, preset)
        finally:
            mon.running = False
            hw.close()
            subprocess.run("sudo systemctl restart nocta", shell=True)
            print("Service nocta relance avec le nouveau mapping.")
        return
    try:
        while True:
            action = curses.wrapper(draw, mon)
            if action == "map":
                mon.paused = True
                time.sleep(0.1)
                wizard(hw, mon)
                mon.paused = False
            else:
                break
    except KeyboardInterrupt:
        pass
    finally:
        mon.running = False
        time.sleep(0.05)
        hw.close()
        if stopped or run("systemctl is-enabled nocta") == "enabled":
            subprocess.run("sudo systemctl restart nocta", shell=True)
            print("Service nocta relance avec le mapping (nocta_map.json).")


if __name__ == "__main__":
    main()
