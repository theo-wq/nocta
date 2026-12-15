"""Nocta : pont Mac -> Pi (sans Ableton Link : le SYNC de Serato reste normal).
- Ecoute la DDJ-1000SRT en parallele de Serato (faders de tempo, PLAY, SYNC, volumes) pour connaitre le BPM reel.
- Lit le journal de Serato (~/Music/_Serato_/Logs) pour savoir quel morceau est sur quel deck et lequel joue.
- Lit le BPM, la tonalite, le titre dans ~/Music/_Serato_/Metadata.
- Cale le tempo Ableton Link sur le dernier morceau lance (si le tempo actuel n'est pas deja compatible), pour que LINK/SYNC dans Serato garde le bon tempo.
- Envoie au Pi le tempo et le temps (/nocta/link) et a l'ecran les infos des morceaux (/ui/...)."""
import asyncio, glob, html, os, re, socket, struct, time
import threading
try:
    import mido
except Exception:
    mido = None

PI = ("10.0.0.2", 9000)
OSC = ("127.0.0.1", 8080)
SER = os.path.expanduser("~/Music/_Serato_")
RE_LOAD = re.compile(r"resource for 'cache://streaming://soundcloud/(\d+):deck_(\d)")
RE_LOADF = re.compile(r"resource for 'cache://file://([^']+?):deck_(\d)")
RE_BEACON = re.compile(r"tracks%3A(\d+)/beacon\?.*?action=([a-z]+)")


def pad(b): return b + b"\0" * (4 - len(b) % 4)


def osc(addr, *args):
    tags, data = ",", b""
    for a in args:
        if isinstance(a, float): tags += "f"; data += struct.pack(">f", a)
        elif isinstance(a, int): tags += "i"; data += struct.pack(">i", a)
        else: tags += "s"; data += pad(str(a).encode())
    return pad(addr.encode()) + pad(tags.encode()) + data


CAMELOT = {"Abm": "1A", "G#m": "1A", "Ebm": "2A", "D#m": "2A", "Bbm": "3A", "A#m": "3A", "Fm": "4A", "Cm": "5A", "Gm": "6A",
           "Dm": "7A", "Am": "8A", "Em": "9A", "Bm": "10A", "F#m": "11A", "Gbm": "11A", "Dbm": "12A", "C#m": "12A",
           "B": "1B", "Cb": "1B", "F#": "2B", "Gb": "2B", "Db": "3B", "C#": "3B", "Ab": "4B", "G#": "4B", "Eb": "5B", "D#": "5B",
           "Bb": "6B", "A#": "6B", "F": "7B", "C": "8B", "G": "9B", "D": "10B", "A": "11B", "E": "12B"}
CAMELOT["Abm"] = "1A"


def camelot(k):
    k = (k or "").strip()
    if re.fullmatch(r"\d{1,2}[AB]", k):
        return k
    return CAMELOT.get(k, k)


SCROLL = {}


SEP = "\u2003\u2022\u2003"


def scroll(key, text, width):
    """Texte trop long : envoye en double (texte SEP texte SEP), l'ecran le fait defiler en continu (CSS)."""
    if len(text) <= width:
        return text
    return text + SEP + text + SEP


def meta(tid):
    p = os.path.join(SER, "Metadata", "SoundCloud", "%s.xml" % tid)
    out = {"name": "SoundCloud %s" % tid, "artist": "", "bpm": None, "key": ""}
    try:
        x = open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return out
    for k, tag in (("name", "Name"), ("artist", "Artist"), ("key", "Key")):
        m = re.search(r"<%s>(.*?)</%s>" % (tag, tag), x, re.S)
        if m: out[k] = html.unescape(html.unescape(m.group(1).strip()))
    if out["artist"].lower() in ("placeholder", "unknown"):
        out["artist"] = ""
    out["key"] = camelot(out["key"])
    m = re.findall(r"<BPM>([\d.]+)</BPM>", x)
    if m: out["bpm"] = float(m[-1])
    return out


class State:
    def __init__(self):
        self.deck = {0: None, 1: None}      # id du morceau charge
        self.info = {}                      # id -> meta
        self.playing = {}                   # id -> heure de debut de lecture (None = arrete)
        self.events = []                    # (id, "play") pour caler le tempo

    def feed(self, line):
        m = RE_LOAD.search(line)
        if m:
            tid, d = m.group(1), int(m.group(2))
            if d in (0, 1) and self.deck[d] != tid:
                self.deck[d] = tid
                self.info[tid] = meta(tid)
            return
        m = RE_LOADF.search(line)
        if m:
            d = int(m.group(2))
            if d in (0, 1):
                key = "file:" + m.group(1)
                self.deck[d] = key
                self.info[key] = {"name": os.path.splitext(os.path.basename(m.group(1)))[0], "artist": "", "bpm": None, "key": ""}
            return
        m = RE_BEACON.search(line)
        if m:
            tid, act = m.group(1), m.group(2)
            if act in ("play", "checkpoint", "resume"):
                if not self.playing.get(tid):
                    self.playing[tid] = time.time()
                    self.events.append(tid)
            elif act in ("pause", "stop", "finish", "skip"):
                self.playing[tid] = None
            if tid not in self.info:
                self.info[tid] = meta(tid)

    def master(self):
        live = [(t, tid) for tid, t in self.playing.items() if t and tid in self.deck.values()]
        return max(live)[1] if live else None


PITCH_RANGE = 0.08          # plage du fader de tempo dans Serato (+-8 %)
PITCH_SIGN = 1              # 1 : fader vers soi = plus rapide


class DDJ:
    """Lit la DDJ-1000SRT (CoreMIDI accepte plusieurs logiciels sur le meme controleur)."""

    def __init__(self):
        self.tempo = [None, None]        # 0..16383
        self._msb = [None, None]
        self.vol = [16383, 16383]
        self._vmsb = [127, 127]
        self.play = [False, False]
        self.play_t = [None, None]       # heure du dernier PLAY (sert de depart pour compter les temps)
        self.sync = [False, False]
        self.sync_order = []
        self.frozen = [None, None]       # BPM garde apres SYNC off tant que le fader n'a pas bouge
        self.frozen_fader = [None, None]
        self.ok = False
        self.lock = threading.Lock()
        self.load()
        threading.Thread(target=self.run, daemon=True).start()
        threading.Thread(target=self.run_serato, daemon=True).start()

    STATE = os.path.expanduser("~/pixelfx/nocta_ddj.json")

    def load(self):
        """Reprend la derniere position connue des faders (la DDJ n'envoie une valeur que quand on bouge)."""
        try:
            import json
            j = json.load(open(self.STATE))
            self.tempo = j.get("tempo", self.tempo)
            self.vol = j.get("vol", self.vol)
        except Exception:
            pass

    def save(self):
        try:
            import json
            json.dump({"tempo": self.tempo, "vol": self.vol}, open(self.STATE, "w"))
        except Exception:
            pass

    def run(self):
        while True:
            try:
                names = [n for n in mido.get_input_names() if "DDJ" in n.upper()] if mido else []
                if not names:
                    self.ok = False
                    time.sleep(3)
                    continue
                with mido.open_input(names[0]) as port:
                    self.ok = True
                    print("DDJ connectee :", names[0], flush=True)
                    for m in port:
                        self.feed(m)
            except Exception as e:
                self.ok = False
                print("DDJ :", e, flush=True)
                time.sleep(3)

    def run_serato(self):
        """Etat SYNC renvoye par Serato lui-meme (notes 120 / 121, canal 16) : plus fiable que compter les appuis."""
        while True:
            try:
                names = [n for n in mido.get_input_names() if n.lower().startswith("serato-out")] if mido else []
                if not names:
                    time.sleep(3)
                    continue
                with mido.open_input(names[0]) as port:
                    for m in port:
                        if m.type in ("note_on", "note_off") and m.channel == 15 and m.note in (120, 121):
                            d = m.note - 120
                            on = m.type == "note_on" and m.velocity > 0
                            with self.lock:
                                if on and not self.sync[d]:
                                    self.sync[d] = True
                                    self.frozen[d] = None
                                    if d in self.sync_order: self.sync_order.remove(d)
                                    self.sync_order.append(d)
                                elif not on and self.sync[d]:
                                    self.sync[d] = False
                                    if d in self.sync_order: self.sync_order.remove(d)
                                    self.frozen[d] = "pending"
                                    self.frozen_fader[d] = self.tempo[d]
            except Exception as e:
                print("serato-out :", e, flush=True)
                time.sleep(3)

    def feed(self, m):
        ch = getattr(m, "channel", 99)
        if ch not in (0, 1):
            return
        with self.lock:
            if m.type == "control_change":
                if m.control == 0:
                    self._msb[ch] = m.value
                elif m.control == 32 and self._msb[ch] is not None:
                    self.tempo[ch] = self._msb[ch] * 128 + m.value
                    if self.frozen[ch] is not None and self.frozen_fader[ch] is not None and abs(self.tempo[ch] - self.frozen_fader[ch]) > 150:
                        self.frozen[ch] = None
                elif m.control == 19:
                    self._vmsb[ch] = m.value
                elif m.control == 51:
                    self.vol[ch] = self._vmsb[ch] * 128 + m.value
            elif m.type == "note_on" and m.velocity > 0:
                if m.note == 11:
                    self.play[ch] = not self.play[ch]
                    if self.play[ch]:
                        self.play_t[ch] = time.time()
                # l'etat SYNC vient uniquement de Serato (run_serato), plus fiable que les appuis

    def pitch(self, d):
        t = self.tempo[d]
        if t is None:
            return 0.0
        return PITCH_SIGN * (t - 8192) / 8192.0 * PITCH_RANGE


def fold(bpm, ref):
    """Ramene bpm a l'octave de ref (Serato synchronise en demi / double tempo)."""
    if not bpm or not ref:
        return bpm
    while bpm > ref * 1.5: bpm /= 2.0
    while bpm < ref / 1.5: bpm *= 2.0
    return bpm


def sync_master_of(ddj, d):
    """Deck suivi par d quand d est en SYNC : l'autre deck, sauf s'il s'est synchronise apres d."""
    o = 1 - d
    if not ddj.sync[o]:
        return o
    order = ddj.sync_order
    if o in order and d in order and order.index(o) < order.index(d):
        return o                 # o etait deja synchro avant : il suit... on remonte quand meme vers o
    return None


OCR = None


def deck_bpm(st, ddj, d, depth=0):
    if OCR is not None:
        v = OCR.get(d)
        if v:
            return v
    tid = st.deck[d]
    base = st.info.get(tid, {}).get("bpm") if tid else None
    if not base:
        return None
    if ddj.sync[d] and depth < 1:
        m = sync_master_of(ddj, d)
        if m is not None and st.deck[m]:
            ob = deck_bpm(st, ddj, m, depth + 1)
            if ob:
                return fold(ob, base)
    if isinstance(ddj.frozen[d], float):
        return ddj.frozen[d]
    return base * (1.0 + ddj.pitch(d))



class SeratoOCR:
    """Lit le BPM affiche par Serato sur chaque platine (texte a l'ecran, OCR Vision de macOS).
    C'est exactement ce que Serato affiche : pitch, SYNC, demi-tempo, fichiers locaux compris.
    Demande l'autorisation 'Enregistrement de l'ecran' une seule fois."""

    def __init__(self):
        self.bpm = [None, None]
        self.t = [0.0, 0.0]
        self.hist = [[], []]                 # dernieres lectures : la mediane elimine une lecture fausse isolee
        self.ok = False
        self.perm = None
        try:
            import Quartz, Vision
            from Foundation import NSDictionary
            self.Q, self.V, self.ND = Quartz, Vision, NSDictionary
        except Exception as e:
            print("OCR indisponible :", e, flush=True)
            return
        threading.Thread(target=self.run, daemon=True).start()

    def window(self):
        Q = self.Q
        best = None
        for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID) or []:
            if str(w.get("kCGWindowOwnerName", "")).startswith("Serato") and w.get("kCGWindowLayer", 1) == 0:
                b = w["kCGWindowBounds"]
                a = b["Width"] * b["Height"]
                if best is None or a > best[0]:
                    best = (a, w["kCGWindowNumber"])
        return best[1] if best else None

    def read_once(self):
        Q, V = self.Q, self.V
        wid = self.window()
        if wid is None:
            self.why = "pas de fenetre Serato"
            return None
        img = Q.CGWindowListCreateImage(Q.CGRectNull, Q.kCGWindowListOptionIncludingWindow, wid,
                                        Q.kCGWindowImageBoundsIgnoreFraming | Q.kCGWindowImageNominalResolution)
        if img is None or Q.CGImageGetWidth(img) == 0:
            self.why = "capture refusee (autorisation)"
            return None
        self.why = "ok"
        W, H = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img)
        top = int(H * 0.18)                  # zone des platines seulement (pas les numeros de mesure des waveforms)
        crop = Q.CGImageCreateWithImageInRect(img, Q.CGRectMake(0, 0, W, top))
        req = V.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(1)          # rapide
        req.setUsesLanguageCorrection_(False)
        h = V.VNImageRequestHandler.alloc().initWithCGImage_options_(crop, self.ND.dictionary())
        h.performRequests_error_([req], None)
        items = []
        for o in (req.results() or []):
            c = o.topCandidates_(1)[0]
            bb = o.boundingBox()
            items.append((str(c.string()), bb.origin.x, bb.origin.y, bb.size.width, bb.size.height))
        return parse_bpm(items)

    def run(self):
        Q = self.Q
        try:
            self.perm = bool(Q.CGPreflightScreenCaptureAccess())
            if not self.perm:
                Q.CGRequestScreenCaptureAccess()
                print("OCR : autoriser 'Enregistrement de l'ecran' pour python3 dans Reglages Systeme", flush=True)
        except Exception:
            pass
        while True:
            try:
                r = self.read_once()
                now = time.time()
                if r is None:
                    self.ok = False
                else:
                    self.ok = True
                    for d in (0, 1):
                        if r[d] is not None:
                            h = self.hist[d]
                            h.append(r[d])
                            del h[:-5]
                            self.bpm[d], self.t[d] = sorted(h)[len(h) // 2], now
            except Exception as e:
                self.ok = False
                print("OCR :", e, flush=True)
                time.sleep(2)
            time.sleep(0.15)

    def get(self, d):
        return self.bpm[d] if time.time() - self.t[d] < 2.0 else None


def parse_bpm(items):
    """items : (texte, x, y, w, h) normalises (y depuis le bas). Le BPM de la platine est le plus gros
    nombre de chaque moitie ; sa decimale (.6) est souvent un petit texte colle a droite."""
    out = [None, None]
    for d in (0, 1):
        half = [it for it in items if (it[1] + it[3] / 2 < 0.5) == (d == 0)]
        nums = []
        for t, x, y, w, h in half:
            m = re.fullmatch(r"\s*(\d{2,3})(?:[.,](\d))?\s*", t)
            if m and 40 <= int(m.group(1)) <= 250:
                nums.append((h, x, y, w, m))
        if not nums:
            continue
        h, x, y, w, m = max(nums, key=lambda n: n[0])
        val = float(m.group(1))
        if m.group(2):
            val += int(m.group(2)) / 10.0
        else:
            for t, x2, y2, w2, h2 in half:     # petite decimale a droite : ".6" ou "6"
                dm = re.fullmatch(r"\s*[.,]?(\d)\s*", t)
                if dm and 0 <= x2 - (x + w) < 0.03 and abs(y2 - y) < h and h2 < h:
                    val += int(dm.group(1)) / 10.0
                    break
        out[d] = val
    return out


class Tail:
    def __init__(self):
        self.path, self.f = None, None

    def lines(self):
        logs = sorted(glob.glob(os.path.join(SER, "Logs", "*.log")), key=os.path.getmtime)
        if not logs:
            return []
        if logs[-1] != self.path:
            self.new_session = self.path is not None
            self.path = logs[-1]
            self.f = open(self.path, encoding="utf-8", errors="replace")   # relu depuis le debut : retrouve l'etat
        out = []
        while True:
            l = self.f.readline()
            if not l:
                break
            out.append(l)
        return out


async def main():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    global OCR
    st, tail, ddj = State(), Tail(), DDJ()
    OCR = SeratoOCR()
    t_ui = 0
    beat, t_last, tempo = 0.0, time.time(), 120.0
    phase = [0.0, 0.0]
    seen_play = [None, None]
    last_beat_ui = None
    master = None
    while True:
        try:
            lines = tail.lines()
            if getattr(tail, "new_session", False):
                tail.new_session = False
                st.__init__()                       # Serato relance : decks vides, pas de SYNC
                with ddj.lock:
                    ddj.sync = [False, False]; ddj.sync_order = []; ddj.frozen = [None, None]
                    ddj.play = [False, False]
            for l in lines:
                st.feed(l)
        except OSError:
            pass
        now = time.time()
        # deck qui donne le tempo : celui qui joue avec le volume le plus haut
        playing = [d for d in (0, 1) if st.deck[d] and st.playing.get(st.deck[d])]
        if playing:
            best = max(playing, key=lambda d: ddj.vol[d])
            # on ne change de deck principal que si l'autre est nettement plus fort (evite les bascules)
            if master not in playing or ddj.vol[best] > ddj.vol[master] * 1.3 + 800:
                master = best
        elif master is None and st.deck[0]:
            master = 0
        # BPM gele au moment du SYNC off (le tempo reste celui du sync tant que le fader ne bouge pas)
        for d in (0, 1):
            if ddj.frozen[d] == "pending":
                ddj.sync[d] = True
                v = deck_bpm(st, ddj, d)
                ddj.sync[d] = False
                ddj.frozen[d] = float(v) if v else None
        bpm = deck_bpm(st, ddj, master) if master is not None else None
        if bpm and 40 < bpm < 250:
            tempo = bpm
        dt = now - t_last
        t_last = now
        # temps de chaque deck : part de 0 au PLAY (on lance en general sur un temps), aligne sur l'autre deck en SYNC
        for d in (0, 1):
            if ddj.play_t[d] != seen_play[d]:
                seen_play[d] = ddj.play_t[d]
                phase[d] = (now - ddj.play_t[d]) * (deck_bpm(st, ddj, d) or tempo) / 60.0 if ddj.play_t[d] else 0.0
            else:
                phase[d] += dt * (deck_bpm(st, ddj, d) or tempo) / 60.0
        for d in (0, 1):
            if ddj.sync[d]:
                m = sync_master_of(ddj, d)
                if m is not None:
                    phase[d] = phase[m]          # Serato cale les temps du deck synchro sur l'autre
        beat = phase[master] if master is not None else beat + dt * tempo / 60.0
        bu = (int(beat % 4), int(beat // 4) % 8 + 1)
        if bu != last_beat_ui:
            last_beat_ui = bu
            try:
                s.sendto(osc("/ui/beat", " ".join("\u25cf" if i == bu[0] else "\u25cb" for i in range(4))), OSC)
                s.sendto(osc("/ui/phrase", "BAR %d / 8" % bu[1]), OSC)
            except OSError:
                pass
        try:
            s.sendto(osc("/nocta/link", float(tempo), float(beat), 1 if ddj.ok else 0), PI)
            if now - getattr(ddj, "_t_cv", 0) > 0.05:
                ddj._t_cv = now
                cv = [(ddj.vol[d] / 16383.0) ** 1.5 for d in (0, 1)]     # courbe proche de celle d'un fader de voie
                s.sendto(osc("/nocta/chvol", float(cv[0]), float(cv[1])), PI)
                bd = [deck_bpm(st, ddj, d) or 0.0 for d in (0, 1)]
                s.sendto(osc("/nocta/bpm", float(bd[0]), float(bd[1])), PI)
        except OSError:
            pass
        if now - t_ui > 0.5:
            t_ui = now
            for d in (0, 1):
                tid = st.deck[d]
                inf = st.info.get(tid, {}) if tid else {}
                play = bool(tid and st.playing.get(tid))
                live = (inf.get("bpm") if inf.get("bpm") else deck_bpm(st, ddj, d))   # BPM du morceau lui-meme (pas celui du SYNC)
                meta_txt = "   ".join(x for x in (("%.1f BPM" % live) if live else "", inf.get("key", ""), "\u25b6" if play else ("\u275a\u275a" if tid else "")) if x)
                for k, v in (("d%d_track" % (d + 1), scroll("t%d" % d, inf.get("name", "--") if tid else "--", 26)),
                             ("d%d_artist" % (d + 1), scroll("a%d" % d, inf.get("artist", ""), 32)),
                             ("d%d_meta" % (d + 1), meta_txt)):
                    try: s.sendto(osc("/ui/" + k, v), OSC)
                    except OSError: pass
            txt = ("TEMPO: DECK %d" % (master + 1)) if master is not None and playing else ""
            mk = st.info.get(st.deck[master], {}).get("key", "") if master is not None and st.deck[master] else ""
            sync_txt = " ".join("S%d" % (d + 1) for d in (0, 1) if ddj.sync[d])
            for k, v in (("master", txt), ("clock", time.strftime("%H:%M")), ("mkey", mk),
                         ("link", ("SYNC " + sync_txt) if (ddj.ok and sync_txt) else (" " if ddj.ok else "DDJ ?"))):
                try: s.sendto(osc("/ui/" + k, v), OSC)
                except OSError: pass
            ddj.save()
            dbg = ("ocr=%s %s %s | " % (OCR.ok if OCR else None, OCR.bpm if OCR else None, getattr(OCR, "why", ""))) + "master=%s tempo=%.2f faders=%s pitch=%s sync=%s vol=%s play=%s" % (master, tempo, ddj.tempo, ["%.2f%%" % (100 * ddj.pitch(d)) for d in (0, 1)], ddj.sync, ddj.vol, playing)
            try:
                open(os.path.expanduser("~/pixelfx/nocta_bpm.txt"), "w").write(dbg + "\n")
            except OSError:
                pass
        await asyncio.sleep(0.02)

asyncio.run(main())
