#!/usr/bin/env python3
"""Nocta : diagnostic complet du materiel, composant par composant.

Teste dans l'ordre :
  1. systeme   : SPI / I2C actives, libs Python, alim du Pi (sous-tension)
  2. mcp3008   : presence du chip sur SPI0 CE0, lecture des 8 voies, bruit
  3. faders    : les 6 faders un par un (bonne voie, sens, course complete, bruit, voies croisees)
  4. mcp23017  : scan I2C, presence a 0x20, ecriture/relecture d'un registre
  5. boutons   : boutons coinces au repos, puis appui sur chacun des 8 (bon GPA, rebonds)
  6. leds      : chaque LED allumee seule (ULN2803 + 12 V)
  7. encodeurs : rotation (sens, crans), poussoir, broches A/B si rien ne bouge
  8. midi      : mido/rtmidi, port virtuel, rtpmidid lance et visible

Usage (sur le Pi, depuis le venv Nocta) :
  ~/nocta/venv/bin/python nocta_test.py            # tout, en interactif
  ~/nocta/venv/bin/python nocta_test.py --auto     # seulement les tests sans manip
  ~/nocta/venv/bin/python nocta_test.py --only faders,leds
  ~/nocta/venv/bin/python nocta_test.py --live     # vue en direct des 8 voies ADC + port A

Pendant un test interactif : Entree ou 's' = passer ce test.
Le service nocta est arrete pendant le test (il bloque les GPIO) puis relance a la fin.
Rapport ecrit dans ~/nocta_test_rapport.txt
"""
import argparse
import os
import select
import shutil
import statistics
import subprocess
import sys
import time

# ------------------------------------------------------------------ cablage (identique a nocta_controls.py)
SPI_BUS, SPI_DEV = 0, 0
MCP23017_ADDR = 0x20
IODIRA, IODIRB, GPPUA, GPPUB, GPIOA, OLATB = 0x00, 0x01, 0x0C, 0x0D, 0x12, 0x15
FADERS = ["FX1-1", "FX1-2", "FX1-3", "FX2-1", "FX2-2", "FX2-3"]
BUTTONS = FADERS + ["LOOP deck 1", "LOOP deck 2"]
ENCODERS = [("gauche", 5, 6, 13), ("droite", 25, 26, 27)]
# cablage reel enregistre par nocta_live.py (touche m), s'il existe
HW_MAP = {"fader_ch": list(range(6)), "fader_invert": [False] * 6, "button_bit": list(range(8)),
          "led_bit": list(range(8)), "enc": [{"a": 5, "b": 6, "sw": 13}, {"a": 25, "b": 26, "sw": 27}]}
try:
    import json
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "nocta_map.json")) as _f:
        HW_MAP.update(json.load(_f))
    ENCODERS = [(n, e["a"], e["b"], e["sw"]) for n, e in zip(["gauche", "droite"], HW_MAP["enc"])]
except FileNotFoundError:
    pass
ALL_TESTS = ["systeme", "mcp3008", "faders", "mcp23017", "boutons", "leds", "encodeurs", "midi"]

OK, WARN, FAIL, SKIP = "OK", "ATTENTION", "ECHEC", "PASSE"
COLORS = {OK: "\033[32m", WARN: "\033[33m", FAIL: "\033[31m", SKIP: "\033[90m"}
RESET = "\033[0m"
results = []
AUTO = False


# ------------------------------------------------------------------ outils
def report(comp, status, detail="", hint=""):
    results.append((comp, status, detail, hint))
    c = COLORS.get(status, "")
    print(f"  {c}[{status}]{RESET} {comp}" + (f" : {detail}" if detail else ""))
    if hint and status in (WARN, FAIL):
        for line in hint.split("\n"):
            print(f"        -> {line}")


def title(t):
    print(f"\n\033[1m=== {t} ===\033[0m")


def ask(prompt, choices=None):
    """Question bloquante. Retourne la reponse en minuscules ('' = Entree)."""
    if AUTO:
        return "s"
    while True:
        try:
            r = input(f"  {prompt} ").strip().lower()
        except EOFError:
            return "s"
        if choices is not None and r == "" and "s" in choices:
            return "s"
        if choices is None or r in choices:
            return r
        print(f"  reponds par : {' / '.join(c or 'Entree' for c in choices)}")


def enter_pressed():
    """True si l'utilisateur a tape Entree (non bloquant)."""
    if select.select([sys.stdin], [], [], 0)[0]:
        sys.stdin.readline()
        return True
    return False


def run(cmd):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as e:
        return 1, str(e)


# ------------------------------------------------------------------ 1. systeme
def test_systeme():
    title("1. Systeme")
    rc, model = run("tr -d '\\0' < /proc/device-tree/model")
    report("Modele", OK if rc == 0 else WARN, model if rc == 0 else "inconnu (pas un Pi ?)")

    report("SPI", OK if os.path.exists("/dev/spidev0.0") else FAIL, "/dev/spidev0.0",
           "SPI desactive : sudo raspi-config -> Interface Options -> SPI, puis reboot")
    report("I2C", OK if os.path.exists("/dev/i2c-1") else FAIL, "/dev/i2c-1",
           "I2C desactive : sudo raspi-config -> Interface Options -> I2C, puis reboot")

    missing = []
    for mod in ["spidev", "smbus2", "gpiozero", "mido", "rtmidi"]:
        try:
            __import__(mod)
        except Exception:
            missing.append(mod)
    report("Libs Python", FAIL if missing else OK, ("manquantes : " + ", ".join(missing)) if missing else "toutes presentes",
           "lance le script avec ~/nocta/venv/bin/python, ou relance code/install.sh")

    if shutil.which("vcgencmd"):
        rc, out = run("vcgencmd get_throttled")
        try:
            v = int(out.split("=")[1], 16)
            if v & 0x1:
                report("Alim du Pi", FAIL, f"sous-tension EN CE MOMENT ({out})",
                       "alim USB-C trop faible ou cable trop fin : il faut 5 V / 5 A sur le Pi 5")
            elif v & 0x10000:
                report("Alim du Pi", WARN, f"sous-tension detectee depuis le boot ({out})",
                       "chute de tension pendant un pic de conso : verifie l'alim et ce qui tire sur le 5 V du Pi")
            else:
                report("Alim du Pi", OK, out)
        except Exception:
            report("Alim du Pi", WARN, f"lecture impossible : {out}")
        rc, out = run("vcgencmd pmic_read_adc EXT5V_V")
        if rc == 0 and "=" in out:
            try:
                volts = float(out.split("=")[1].rstrip("V"))
                report("Tension d'entree 5 V", OK if volts >= 4.85 else WARN, f"{volts:.2f} V",
                       "en dessous de 4,85 V : alim ou cable USB-C a changer")
            except Exception:
                pass


# ------------------------------------------------------------------ 2-3. MCP3008 + faders
class Adc:
    def __init__(self):
        import spidev
        self.spi = spidev.SpiDev()
        self.spi.open(SPI_BUS, SPI_DEV)
        self.spi.max_speed_hz = 1_000_000

    def raw(self, ch):
        return self.spi.xfer2([1, (8 + ch) << 4, 0])

    def read(self, ch):
        r = self.raw(ch)
        return ((r[1] & 3) << 8) | r[2]

    def avg(self, ch, n=40):
        vals = [self.read(ch) for _ in range(n)]
        return statistics.mean(vals), statistics.pstdev(vals)

    def snap(self):
        return [self.avg(ch) for ch in range(8)]

    def close(self):
        self.spi.close()


ADC_HINT = ("MCP3008 : broche 16 VDD et 15 VREF au 3,3 V, 14 AGND et 9 DGND a la masse,\n"
            "13 CLK -> GPIO11, 12 DOUT -> GPIO9 (MISO), 11 DIN -> GPIO10 (MOSI), 10 CS -> GPIO8 (CE0).\n"
            "Verifie aussi le sens du chip (encoche = cote broches 1 et 16).")


def test_mcp3008():
    title("2. MCP3008 (ADC des faders)")
    try:
        adc = Adc()
    except Exception as e:
        report("MCP3008", FAIL, f"ouverture SPI impossible : {e}", "SPI desactive ou spidev absent")
        return None
    nulls = [adc.raw(ch)[1] & 0x04 for ch in range(8) for _ in range(5)]
    snap = adc.snap()
    means = [m for m, _ in snap]
    print("  voies au repos : " + "  ".join(f"CH{i}={m:6.1f}" for i, m in enumerate(means)))
    if all(m >= 1022.5 for m in means) and any(nulls):
        report("MCP3008", FAIL, "aucune reponse (MISO tire en haut, toutes les voies a 1023)", ADC_HINT)
    elif all(m >= 1022.5 for m in means):
        report("MCP3008", FAIL, "toutes les voies a 1023 : VREF (broche 15) pas au 3,3 V ou masse absente", ADC_HINT)
    elif all(m <= 0.5 for m in means):
        report("MCP3008", FAIL, "toutes les voies a 0 : chip non alimente, MISO a la masse ou CLK/CS mal branches", ADC_HINT)
    else:
        report("MCP3008", OK, "repond sur SPI0 CE0")
        noisy = [f"CH{i} (+/-{s:.1f})" for i, (m, s) in enumerate(snap[:6]) if s > 4]
        if noisy:
            report("Bruit ADC", WARN, "voies bruyantes : " + ", ".join(noisy),
                   "curseur mal enfonce dans le breadboard, fils longs, ou masse commune douteuse")
    return adc


def test_faders(adc):
    title("3. Faders (6x B10K)")
    if adc is None:
        report("Faders", SKIP, "MCP3008 indisponible")
        return
    if AUTO:
        report("Faders", SKIP, "test interactif (lance sans --auto)")
        return
    print("  Pour chaque fader : tout EN BAS (cote toi) puis Entree, puis tout EN HAUT puis Entree. 's' = passer.")
    for fi, name in enumerate(FADERS):
        i = HW_MAP["fader_ch"][fi]
        comp = f"Fader {name} (CH{i})"
        if ask(f"{comp} : mets-le tout EN BAS puis Entree") == "s":
            report(comp, SKIP)
            continue
        low = adc.snap()
        if ask(f"{comp} : mets-le tout EN HAUT puis Entree") == "s":
            report(comp, SKIP)
            continue
        high = adc.snap()
        diffs = [high[c][0] - low[c][0] for c in range(8)]
        moved = max(range(8), key=lambda c: abs(diffs[c]))
        lo, hi = low[moved][0], high[moved][0]
        noise = max(low[moved][1], high[moved][1])
        others = [f"CH{c}" for c in range(8) if c != moved and abs(diffs[c]) > 60]

        if abs(diffs[moved]) < 100:
            if lo > 1000 and hi > 1000:
                why = "bloque vers 1023 : la masse du fader n'est pas reliee"
            elif lo < 20 and hi < 20:
                why = "bloque vers 0 : pas de 3,3 V sur le fader, ou curseur (broche 1) pas relie a CH"
            else:
                why = f"ne bouge pas (reste vers {lo:.0f})"
            report(comp, FAIL, why,
                   f"au multimetre, entre curseur et masse : 0 V en bas, 3,3 V en haut.\n"
                   f"Curseur -> CH{i} = broche {i + 1} du MCP3008.")
            continue
        if moved != i:
            report(comp, FAIL, f"c'est CH{moved} qui bouge, pas CH{i}",
                   f"deplace le fil du curseur sur la broche {i + 1} du MCP3008 (ou inverse dans le code)")
            continue
        status, notes, hints = OK, [f"{lo:.0f} -> {hi:.0f}"], []
        if (diffs[moved] < 0) != bool(HW_MAP["fader_invert"][fi]):
            status = WARN
            notes.append("INVERSE")
            hints.append("permute les fils 3,3 V et masse sur ce fader, ou FADER_INVERT = True")
        if min(lo, hi) > 40 or max(lo, hi) < 980:
            status = WARN
            notes.append("course incomplete")
            hints.append("attendu ~0 et ~1023 : mauvais contact sur une extremite ou VREF pas a 3,3 V")
        if noise > 4:
            status = WARN
            notes.append(f"bruit +/-{noise:.1f}")
            hints.append("piste du fader sale ou contact breadboard qui bouge")
        if others:
            status = WARN
            notes.append("bouge aussi : " + ", ".join(others))
            hints.append("deux curseurs se touchent (meme rangee de breadboard ?)")
        report(comp, status, ", ".join(notes), "\n".join(hints))


# ------------------------------------------------------------------ 4-6. MCP23017, boutons, LEDs
MCP_HINT = ("module MCP23017 : VCC au 3,3 V, GND, SDA -> GPIO2, SCL -> GPIO3,\n"
            "A0/A1/A2 a la masse (adresse 0x20) et RESET au 3,3 V (sinon le chip reste muet).")


def open_bus():
    from smbus2 import SMBus
    return SMBus(1)


def test_mcp23017():
    title("4. MCP23017 (boutons + LEDs)")
    try:
        bus = open_bus()
    except Exception as e:
        report("Bus I2C", FAIL, str(e), "I2C desactive ou smbus2 absent")
        return None
    found = []
    for addr in range(0x03, 0x78):
        try:
            bus.read_byte(addr)
            found.append(addr)
        except Exception:
            pass
    print("  adresses I2C trouvees : " + (", ".join(f"0x{a:02X}" for a in found) or "aucune"))
    if MCP23017_ADDR not in found:
        others = [a for a in found if 0x20 <= a <= 0x27]
        if others:
            report("MCP23017", FAIL, f"vu a 0x{others[0]:02X} au lieu de 0x20",
                   "A0/A1/A2 pas tous a la masse (ou change MCP23017_ADDR dans le code)")
        else:
            report("MCP23017", FAIL, "rien a 0x20", MCP_HINT)
        bus.close()
        return None
    try:
        old = bus.read_byte_data(MCP23017_ADDR, GPPUB)
        bus.write_byte_data(MCP23017_ADDR, GPPUB, 0xA5)
        back = bus.read_byte_data(MCP23017_ADDR, GPPUB)
        bus.write_byte_data(MCP23017_ADDR, GPPUB, old)
        if back == 0xA5:
            report("MCP23017", OK, "present a 0x20, ecriture/relecture OK")
        else:
            report("MCP23017", FAIL, f"relecture 0x{back:02X} au lieu de 0xA5", "liaison I2C instable : fils SDA/SCL trop longs ou mauvais contact")
    except Exception as e:
        report("MCP23017", FAIL, f"erreur I2C : {e}", MCP_HINT)
        bus.close()
        return None
    bus.write_byte_data(MCP23017_ADDR, IODIRA, 0xFF)
    bus.write_byte_data(MCP23017_ADDR, GPPUA, 0xFF)
    bus.write_byte_data(MCP23017_ADDR, IODIRB, 0x00)
    bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)
    return bus


def test_boutons(bus):
    title("5. Boutons (port A)")
    if bus is None:
        report("Boutons", SKIP, "MCP23017 indisponible")
        return
    reads = [bus.read_byte_data(MCP23017_ADDR, GPIOA) for _ in range(20)]
    stuck = [i for i in range(8) if any(not (v >> i) & 1 for v in reads)]
    if stuck:
        report("Boutons au repos", FAIL, "a 0 sans appui : " + ", ".join(f"GPA{i}" for i in stuck),
               "fil du bouton sur la masse, contact NO/NC inverse (prends les bornes NO), ou bouton coince")
    else:
        report("Boutons au repos", OK, "les 8 entrees sont a 1")
    if AUTO:
        report("Appui boutons", SKIP, "test interactif (lance sans --auto)")
        return
    print("  Appuie sur le bouton demande (10 s max, Entree = passer).")
    for bi, name in enumerate(BUTTONS):
        i = HW_MAP["button_bit"][bi]
        comp = f"Bouton {name} (GPA{i})"
        print(f"  -> appuie sur {name}...", end="", flush=True)
        base = bus.read_byte_data(MCP23017_ADDR, GPIOA)
        t0, hit = time.monotonic(), None
        while time.monotonic() - t0 < 10:
            if enter_pressed():
                break
            v = bus.read_byte_data(MCP23017_ADDR, GPIOA)
            pressed = [b for b in range(8) if (base >> b) & 1 and not (v >> b) & 1]
            if pressed:
                hit = pressed[0]
                break
            time.sleep(0.002)
        print()
        if hit is None:
            report(comp, SKIP if time.monotonic() - t0 < 10 else FAIL, "" if time.monotonic() - t0 < 10 else "aucun appui detecte",
                   f"un fil du bouton sur GPA{i}, l'autre a la masse (bornes NO du bouton)")
            continue
        # compte les rebonds pendant 60 ms
        edges, last, t1 = 0, 0, time.monotonic()
        while time.monotonic() - t1 < 0.06:
            bit = (bus.read_byte_data(MCP23017_ADDR, GPIOA) >> hit) & 1
            if bit != last:
                edges += 1
                last = bit
        while not (bus.read_byte_data(MCP23017_ADDR, GPIOA) >> hit) & 1:
            time.sleep(0.005)
        if hit != i:
            report(comp, FAIL, f"c'est GPA{hit} qui a reagi", f"fil a deplacer sur GPA{i}, ou refais le mapping (nocta_live.py, touche m)")
        elif edges > 4:
            report(comp, WARN, f"{edges} rebonds en 60 ms", "pas grave (le code filtre 25 ms), mais verifie le contact")
        else:
            report(comp, OK)


def test_leds(bus):
    title("6. LEDs (port B -> ULN2803 -> 12 V)")
    if bus is None:
        report("LEDs", SKIP, "MCP23017 indisponible")
        return
    if AUTO:
        report("LEDs", SKIP, "test interactif (lance sans --auto)")
        return
    led_hint = ("ULN2803 : broche 9 a la masse commune, broche 10 (COM) au +12 V,\n"
                "entree {inp} <- GPB{i}, sortie {out} -> cathode (-) de la LED, anode (+) au +12 V.\n"
                "Mesure la sortie du boost (OUT+ / OUT-) au multimetre : 12 V attendus.")
    try:
        bus.write_byte_data(MCP23017_ADDR, OLATB, 0xFF)
        r = ask("Toutes les LEDs sont allumees ? [o/n/s]", ["o", "n", "s"])
        bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)
        if r == "n":
            r2 = ask("Aucune ne s'allume ? [o = aucune / n = certaines oui]", ["o", "n"])
            if r2 == "o":
                report("LEDs (toutes)", FAIL, "aucune LED",
                       "pas de 12 V (boost : entree, reglage du potard, sortie) ou ULN2803 sans masse / a l'envers")
                return
        for bi, name in enumerate(BUTTONS):
            i = HW_MAP["led_bit"][bi]
            bus.write_byte_data(MCP23017_ADDR, OLATB, 1 << i)
            r = ask(f"Seule la LED {name} est allumee ? [o/n/s]", ["o", "n", "s"])
            bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)
            comp = f"LED {name} (GPB{i})"
            if r == "s":
                report(comp, SKIP)
            elif r == "o":
                report(comp, OK)
            else:
                report(comp, FAIL, "ne s'allume pas (ou pas la bonne)",
                       led_hint.format(i=i, inp=i + 1, out=18 - i))
    finally:
        bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)


# ------------------------------------------------------------------ 7. encodeurs
def test_encodeurs():
    title("7. Encodeurs EC11")
    try:
        from gpiozero import RotaryEncoder, Button, DigitalInputDevice
    except Exception as e:
        report("Encodeurs", FAIL, f"gpiozero absent : {e}")
        return
    for name, a, b, sw in ENCODERS:
        comp = f"Encodeur {name} (A=GPIO{a} B=GPIO{b} SW=GPIO{sw})"
        try:
            enc = RotaryEncoder(a, b, max_steps=0, bounce_time=None)
            btn = Button(sw, pull_up=True, bounce_time=0.01)
        except Exception as e:
            report(comp, FAIL, f"GPIO occupe ou inaccessible : {e}", "le service nocta tourne encore ? sudo systemctl stop nocta")
            continue
        try:
            if btn.is_pressed:
                report(f"{comp} poussoir au repos", FAIL, "lu enfonce sans appui",
                       "poussoir : une broche sur GPIO, l'autre a la masse (pas sur A/B/C)")
            if AUTO:
                report(comp, SKIP, "test interactif (lance sans --auto)")
                continue
            print(f"  -> tourne l'encodeur {name.upper()} de 4 crans dans le sens HORAIRE (10 s, Entree = passer)")
            t0, skipped = time.monotonic(), False
            while time.monotonic() - t0 < 10 and abs(enc.steps) < 4:
                if enter_pressed():
                    skipped = True
                    break
                time.sleep(0.01)
            steps = enc.steps
            if skipped and steps == 0:
                report(f"{comp} rotation", SKIP)
            elif steps > 0:
                report(f"{comp} rotation", OK, f"{steps} crans dans le bon sens")
            elif steps < 0:
                report(f"{comp} rotation", WARN, f"{steps} crans : sens inverse",
                       f"permute les fils A (GPIO{a}) et B (GPIO{b})")
            else:
                enc.close()
                enc = None
                pa, pb = DigitalInputDevice(a, pull_up=True), DigitalInputDevice(b, pull_up=True)
                print(f"  -> rien de detecte. Tourne-le encore quelques crans (6 s)...")
                ta, tb, la, lb, t0 = 0, 0, pa.value, pb.value, time.monotonic()
                while time.monotonic() - t0 < 6:
                    va, vb = pa.value, pb.value
                    ta += va != la
                    tb += vb != lb
                    la, lb = va, vb
                    time.sleep(0.0005)
                pa.close()
                pb.close()
                if ta == 0 and tb == 0:
                    why, hint = "ni A ni B ne bougent", "broche du milieu (C) de l'encodeur pas a la masse, ou encodeur pas alimente cote masse"
                elif ta == 0:
                    why, hint = "A ne bouge pas", f"fil A -> GPIO{a} coupe ou mal enfonce"
                elif tb == 0:
                    why, hint = "B ne bouge pas", f"fil B -> GPIO{b} coupe ou mal enfonce"
                else:
                    why, hint = f"A et B bougent ({ta}/{tb} fronts) mais pas de quadrature", "A et B sur le meme fil ? verifie le cablage"
                report(f"{comp} rotation", FAIL, why, hint)

            print(f"  -> appuie sur le poussoir de l'encodeur {name.upper()} (10 s, Entree = passer)")
            t0, got, skipped = time.monotonic(), False, False
            while time.monotonic() - t0 < 10:
                if enter_pressed():
                    skipped = True
                    break
                if btn.is_pressed:
                    got = True
                    break
                time.sleep(0.01)
            if got:
                report(f"{comp} poussoir", OK)
            else:
                report(f"{comp} poussoir", SKIP if skipped else FAIL, "" if skipped else "aucun appui detecte",
                       f"poussoir : broche -> GPIO{sw}, l'autre broche du poussoir a la masse")
        finally:
            if enc is not None:
                enc.close()
            btn.close()


# ------------------------------------------------------------------ 8. MIDI
def test_midi():
    title("8. MIDI reseau")
    try:
        import mido
        out = mido.open_output("Nocta-test", virtual=True)
        out.close()
        report("Port MIDI virtuel", OK, "creation OK (mido + rtmidi)")
    except Exception as e:
        report("Port MIDI virtuel", FAIL, str(e), "libasound2-dev / python-rtmidi manquant : relance install.sh")
    rc, out = run("systemctl is-active rtpmidid")
    report("Service rtpmidid", OK if out == "active" else FAIL, out,
           "installe le .deb de rtpmidid puis : sudo systemctl enable --now rtpmidid")
    rc, out = run("aconnect -l")
    report("Port reseau rtpmidid", OK if "rtpmidid" in out else WARN,
           "visible dans aconnect" if "rtpmidid" in out else "absent de aconnect -l",
           "rtpmidid ne tourne pas, ou alsa-utils manquant")


# ------------------------------------------------------------------ vue live
def live():
    adc, bus = None, None
    try:
        adc = Adc()
    except Exception as e:
        print(f"ADC indisponible : {e}")
    try:
        bus = open_bus()
        bus.write_byte_data(MCP23017_ADDR, IODIRA, 0xFF)
        bus.write_byte_data(MCP23017_ADDR, GPPUA, 0xFF)
    except Exception as e:
        print(f"MCP23017 indisponible : {e}")
        bus = None
    print("Vue live (Ctrl+C pour quitter). Boutons : 1 = relache, 0 = appuye\n")
    try:
        while True:
            parts = []
            if adc:
                parts.append(" ".join(f"CH{c}:{adc.read(c):4d}" for c in range(8)))
            if bus:
                try:
                    parts.append("GPA7..0:" + format(bus.read_byte_data(MCP23017_ADDR, GPIOA), "08b"))
                except Exception:
                    parts.append("GPA: erreur I2C")
            print("\r" + "  |  ".join(parts), end="", flush=True)
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()


# ------------------------------------------------------------------ main
def main():
    global AUTO
    p = argparse.ArgumentParser(description="Diagnostic materiel Nocta")
    p.add_argument("--auto", action="store_true", help="tests automatiques seulement, aucune manip")
    p.add_argument("--only", default="", help="liste : " + ",".join(ALL_TESTS))
    p.add_argument("--live", action="store_true", help="affiche en direct les voies ADC et le port A")
    p.add_argument("--keep-service", action="store_true", help="ne pas arreter le service nocta")
    args = p.parse_args()
    AUTO = args.auto
    todo = [t.strip() for t in args.only.split(",") if t.strip()] or ALL_TESTS
    bad = [t for t in todo if t not in ALL_TESTS]
    if bad:
        sys.exit(f"tests inconnus : {bad}. Choix : {ALL_TESTS}")

    service_was_active = False
    if not args.keep_service and run("systemctl is-active nocta")[1] == "active":
        service_was_active = True
        print("Le service nocta tourne (il bloque les GPIO) : je l'arrete pendant le test.")
        run("sudo systemctl stop nocta")

    adc, bus = None, None
    try:
        if args.live:
            live()
            return
        print("\033[1mNocta : diagnostic materiel\033[0m" + ("  (mode --auto)" if AUTO else ""))
        if "systeme" in todo:
            test_systeme()
        if "mcp3008" in todo or "faders" in todo:
            adc = test_mcp3008() if "mcp3008" in todo else (Adc() if os.path.exists("/dev/spidev0.0") else None)
        if "faders" in todo:
            test_faders(adc)
        if any(t in todo for t in ("mcp23017", "boutons", "leds")):
            bus = test_mcp23017()
        if "boutons" in todo:
            test_boutons(bus)
        if "leds" in todo:
            test_leds(bus)
        if "encodeurs" in todo:
            test_encodeurs()
        if "midi" in todo:
            test_midi()
    except KeyboardInterrupt:
        print("\n  interrompu.")
    finally:
        if adc:
            adc.close()
        if bus:
            try:
                bus.write_byte_data(MCP23017_ADDR, OLATB, 0x00)
            except Exception:
                pass
            bus.close()
        if service_was_active:
            run("sudo systemctl start nocta")
            print("\nService nocta relance.")

    if args.live:
        return
    counts = {s: sum(1 for r in results if r[1] == s) for s in (OK, WARN, FAIL, SKIP)}
    title("Bilan")
    print(f"  {COLORS[OK]}{counts[OK]} OK{RESET}   {COLORS[WARN]}{counts[WARN]} attention{RESET}   "
          f"{COLORS[FAIL]}{counts[FAIL]} echec{RESET}   {COLORS[SKIP]}{counts[SKIP]} passes{RESET}")
    for comp, status, detail, hint in results:
        if status in (FAIL, WARN):
            print(f"  {COLORS[status]}[{status}]{RESET} {comp}" + (f" : {detail}" if detail else ""))
    path = os.path.expanduser("~/nocta_test_rapport.txt")
    with open(path, "w") as f:
        f.write(f"Nocta diagnostic {time.strftime('%Y-%m-%d %H:%M')}\n")
        for comp, status, detail, hint in results:
            f.write(f"[{status}] {comp}" + (f" : {detail}" if detail else "") + "\n")
            if hint and status in (WARN, FAIL):
                f.write("    -> " + hint.replace("\n", "\n    -> ") + "\n")
    print(f"\n  Rapport : {path}")
    sys.exit(1 if counts[FAIL] else 0)


if __name__ == "__main__":
    main()
