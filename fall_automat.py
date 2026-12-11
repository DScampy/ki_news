"""Fall-Automat (11.12.26, Plan Recherche-Faelle Schritt 2): ein grosser Fall ueber mehreren Zeitlinien.

Warum: Die Zeitlinien kommen aus den HuggingNews-Ketten und teilen einen grossen Fall nach Blickwinkel auf
(Kongress, Justiz, Megaspeed, Quartalsbericht, Gehalt). Der Nvidia/Huang-Fall lag am 10.12. in 13 Linien und
31 Register-Eintraegen. Ein Fall fasst sie wieder zusammen.

Eingaben (nur lesen):
- faelle.json            von Hand gepflegt, nur per PR (Name, Personen, Firmen, Stichwoerter, Straenge)
- news.json              Feld "linien" (aktuelle Linien mit Ereignissen)
- archive.json und archiv-monate/JJJJ-MM.json   aeltere Ereignisse (Meldungen mit "linie"), ab "seit"
- recherche/index.json   Register der Recherche-Artikel, dazu recherche/<slug>.html fuer og:image und Quellen
- personen.json, personen/cache.json   Beteiligte, Fotos (nur freigegebene, wie personen_automat.py)

Regeln (stehen auch in faelle.json unter _hinweis):
- Ein Ereignis passt, wenn sein Titel ein Stichwort UND eine Person, Umschreibung (Nvidia-Chef, Teter) oder
  Kern-Firma (Megaspeed) nennt, oder ein Fallwort (Affaere, Anhoerung, Ruecktritt) UND eine Firma des Falls.
  Eine breite Firma (firmen_breit, Nvidia) mit einem allgemeinen Stichwort (Exportkontrolle, Schmuggel)
  reicht seit dem 11.12. nicht mehr (FALLWOERTER_PFLICHT), sonst kam "Chinesische Tech-Unternehmen wollen
  an Nvidia-Chips, um Exportkontrollen zu umgehen" in den Fall.
- Eine Linie gehoert zum Fall, wenn mindestens LINIE_MIN_TREFFER Ereignisse passen. Dann zaehlen auch ihre
  Ereignisse mit Person, Umschreibung oder Fallwort allein. Ein allgemeines Stichwort allein reicht nicht,
  die Linien sind oft gemischt. Was das Dossier der Linie als abseits markiert hat, kommt nur ueber die
  strenge Regel.
- Passende Ereignisse aus anderen Linien kommen einzeln dazu (EINZELNE_EREIGNISSE).
- Ein veroeffentlichter Recherche-Artikel gehoert dazu, wenn sein Titel passt, oder wenn auf seiner Linie
  mindestens ein Ereignis passt und der Titel eine Person oder ein Stichwort mit einer Firma des Falls nennt,
  oder wenn er in "dazu" steht. Der Anriss zaehlt nicht: "Nvidia kuendigt Nemotron 4 an" nennt dort die
  Affaere und gehoert trotzdem nicht zum Fall.
- "ausschluss" in faelle.json schlaegt alles.
- Dieselbe Meldung mehrerer Medien am gleichen Tag wird eine Zeile mit "auch bei" (BUENDELN), Kacheln mit
  gleicher Zahl und Einheit erscheinen einmal (KACHEL_DOPPEL).

Ausgaben (einziger Schreiber, I5):
- fall/<kurz>.json   Gedaechtnis und Daten fuer die Startseite. news.json haelt nur die aktuellen Linien, darum
                     haengt der Automat neue Ereignisse an (doppelte per Link raus) und vergisst nichts, was noch
                     zu den Regeln passt.
- fall/<kurz>.html   Fall-Seite. Jeder Text kommt aus den Daten (Titel der Meldungen, geprueften Kapiteln,
                     faelle.json), nichts vom Sprachmodell dieses Schritts.
- fall/index.json    alle Faelle in Kurzform.
Geschrieben wird nur, wenn sich der Inhalt aendert.

Aufruf: python3 fall_automat.py [--basis ORDNER] [--jetzt 2026-12-11T01:15:00Z] [--bericht]
Kill-Switch FAELLE = False: der Schritt tut nichts, vorhandene Seiten bleiben stehen.
"""

import argparse
import html
import itertools
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import meldungsseiten as ms

try:
    import personen_automat as pa
except Exception:  # ohne Personen-Modul nur ohne Fotos
    pa = None

FAELLE = True                    # Kill-Switch fuer den ganzen Schritt
FALL_INDEX = False               # False = noindex, bis Daniel die Seite freigibt
LINIE_MIN_TREFFER = 2            # so viele passende Ereignisse, dann gehoert eine Linie zum Fall
EINZELNE_EREIGNISSE = True       # passende Ereignisse aus anderen Linien kommen einzeln dazu
ARCHIV_NACHLESEN = True          # aeltere Ereignisse aus archive.json und archiv-monate/ (ab "seit")
STRANG_RUHIG_TAGE = 3            # so viele Tage ohne Ereignis, dann heisst ein Strang "ruhig"
KACHELN_MAX = 8                  # Zahlen-Kacheln auf der Seite
KACHELN_JE_KAPITEL = 3
ZEITLEISTE_OFFEN_TAGE = 7        # so viele Tage stehen offen, aeltere liegen in einem Klappbereich
NEU_HEUTE_MAX = 5                # Eintraege im Kasten "Neu heute", der Rest steht in der Zeitleiste
DOPPEL_AEHNLICH = 0.5            # Wortanteil, ab dem zwei Titel desselben Mediums am selben Tag doppelt sind
# Nachbesserung 11.12.26 (Daniel: "Beide Stellen auch die doppelten"), je Punkt ein Schalter:
KACHEL_DOPPEL = True             # Kacheln mit gleicher Zahl und Einheit nur einmal ("fast 12 Stunden" = "rund 12 Stunden")
FALLWOERTER_PFLICHT = True       # eine breite Firma (Nvidia) reicht nur mit einem Fallwort, nicht mit jedem Stichwort
BUENDELN = True                  # gleiche Meldung verschiedener Medien am gleichen Tag: eine Zeile mit "auch bei"
BUENDEL_AEHNLICH = 0.40          # Aehnlichkeit von Titel und Kurztext (seltene Woerter zaehlen mehr), ab der zwei eins sind
BUENDEL_AEHNLICH_K = 0.28        # gilt, wenn HuggingNews beide demselben Ereignis zuordnet (gleiche Linie, gleiches k)

BASE = Path(__file__).resolve().parent
SITE = "https://ki-news.live"
ORDNER = "fall"
try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # Windows ohne tzdata (lokaler Test)
    BERLIN = timezone(timedelta(hours=1))

LOG = "[FALL]"


# ── Hilfen ───────────────────────────────────────────────────────────────────

def _lade(pfad, leer):
    try:
        return json.loads(Path(pfad).read_text(encoding="utf-8"))
    except Exception:
        return leer


def _sauber(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:-1] if s.endswith(".") and not s.endswith("..") else s


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zeit(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _tag(s):
    return str(s or "")[:10]


def _tage(von, bis):
    try:
        return (datetime.strptime(_tag(bis), "%Y-%m-%d") - datetime.strptime(_tag(von), "%Y-%m-%d")).days
    except ValueError:
        return 0


def _de(iso):
    return ms._datum_de(iso)


def _zuletzt_neu(ereignisse):
    """Wann zuletzt eine frische Meldung dazukam (fuer Band und Dossier-Uebersicht): das juengste "gesehen" einer
    Meldung, die hoechstens einen Tag aelter ist als der Tag, an dem der Automat sie sah. Alte Meldungen, die erst
    eine Regel-Aenderung in den Fall holt, zaehlen nicht. "" ohne solche Meldung."""
    beste = ""
    for e in ereignisse:
        try:
            tag = datetime.fromisoformat(str(e["gesehen"]).replace("Z", "+00:00")).astimezone(BERLIN)
        except (KeyError, ValueError):
            continue
        if e.get("d") and _tage(e["d"], tag.strftime("%Y-%m-%d")) <= 1 and e["gesehen"] > beste:
            beste = e["gesehen"]
    return beste


def _de_kurz(iso):
    """10.12. statt 10.12.2026, fuer Strang-Zeilen und Kacheln."""
    d = ms._datum_de(iso)
    return d[:6] if len(d) == 10 else d


def _norm(s):
    s = str(s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("‑", "-"), ("‐", "-")):
        s = s.replace(a, b)
    return s


# ── Regeln ───────────────────────────────────────────────────────────────────

class _Person:
    """Gleiche Regeln wie personen_automat.Abgleich und assets/ki-layout.js."""

    def __init__(self, p):
        self.muster = [re.compile(x) for x in p.get("muster") or []]
        self.kurz = [re.compile(x) for x in p.get("kurz") or []]
        self.kontext = re.compile(p["kontext"]) if p.get("kontext") else None
        self.aus = [re.compile(x) for x in p.get("ausschluss") or []]

    def trifft(self, text, umfeld=None):
        """umfeld: Text, in dem der Kontext stehen darf (Titel plus Anriss). "Huang gibt vor dem Kongress ..."
        nennt Nvidia erst im Anriss. Der Name selbst muss im Text stehen."""
        for r in self.aus:
            text = r.sub(" ", text)
        if any(r.search(text) for r in self.muster):
            return True
        if any(r.search(text) for r in self.kurz):
            return self.kontext is None or bool(self.kontext.search(text if umfeld is None else umfeld))
        return False


def _wort(w):
    """Stichwort -> Pruefung. Nur Grossbuchstaben/Ziffern (SEC, 10-Q): ganzes Wort, genaue Schreibung.
    Sonst Wortteil, Gross- und Kleinschreibung egal, ä gleich ae."""
    w = str(w or "").strip()
    if not w:
        return None
    if re.fullmatch(r"[A-Z0-9][A-Z0-9\-]*", w) and re.search(r"[A-Z]", w):
        rx = re.compile(r"(?<![\w-])" + re.escape(w) + r"(?![\w-])")
        return lambda text, n: bool(rx.search(text))
    nw = _norm(w)
    return lambda text, n: nw in n


class Regeln:
    def __init__(self, fall, personen):
        nach_id = {p.get("id"): p for p in personen}
        self.personen = []                      # (id, eintrag, abgleich)
        for pid in fall.get("personen") or []:
            p = nach_id.get(pid)
            if p and p.get("schutz") != "gesperrt":
                self.personen.append((pid, p, _Person(p)))
        self.firmen = [(f, _norm(f)) for f in fall.get("firmen") or [] if str(f).strip()]
        self.breit = {_norm(f) for f in fall.get("firmen_breit") or [] if str(f).strip()}
        self.fallwoerter = [x for x in (_wort(w) for w in dict.fromkeys(fall.get("fallwoerter") or [])) if x]
        self.umschreibungen = [x for x in (_wort(w) for w in dict.fromkeys(fall.get("umschreibungen") or [])) if x]
        woerter = list(fall.get("stichwoerter") or []) + list(fall.get("fallwoerter") or [])
        self.straenge = []
        for s in fall.get("straenge") or []:
            pr = [x for x in (_wort(w) for w in s.get("stichwoerter") or []) if x]
            ohne = [re.compile(re.escape(v), re.I) for w in s.get("ausschluss") or [] if str(w).strip()
                    for v in dict.fromkeys([str(w).strip(), _norm(w)])]
            if s.get("name") and pr:
                self.straenge.append((s["name"], pr, ohne))
            woerter += list(s.get("stichwoerter") or [])
        self.stich = [x for x in (_wort(w) for w in dict.fromkeys(woerter)) if x]
        self.dazu = set(fall.get("dazu") or [])
        self.aus = set(fall.get("ausschluss") or [])

    def personen_in(self, text, umfeld=None):
        return [pid for pid, _, a in self.personen if a.trifft(text, umfeld)]

    def firmen_in(self, text):
        n = _norm(text)
        return [f for f, nf in self.firmen if nf in n]

    def kern_firmen_in(self, text):
        """Firmen, die nur zu diesem Fall gehoeren (Megaspeed). Breite Firmen (Nvidia) zaehlen hier nicht."""
        n = _norm(text)
        return [f for f, nf in self.firmen if nf in n and nf not in self.breit]

    @staticmethod
    def _hat(pruefer, text):
        n = _norm(text)
        return any(p(text, n) for p in pruefer)

    def hat_stichwort(self, text):
        return self._hat(self.stich, text)

    def hat_fallwort(self, text):
        return self._hat(self.fallwoerter, text)

    def wer(self, text, umfeld=None):
        """Person des Falls, Umschreibung einer Person (Nvidia-Chef, Teter) oder Kern-Firma."""
        return bool(self.personen_in(text, umfeld) or self._hat(self.umschreibungen, text)
                    or self.kern_firmen_in(text))

    def straenge_in(self, text):
        """Straenge, deren Woerter im Text stehen. "ausschluss" eines Strangs wird vorher entfernt
        ("Nvidia-Affäre" ist der ganze Fall, nicht die Affaere)."""
        out = []
        for name, pr, ohne in self.straenge:
            t = text
            for r in ohne:
                t = r.sub(" ", t)
            n = _norm(t)
            if any(p(t, n) for p in pr):
                out.append(name)
        return out

    def passt(self, text, umfeld=None):
        """Streng: Stichwort UND (Person, Umschreibung oder Kern-Firma), oder Fallwort UND breite Firma.
        "Chinesische Tech-Unternehmen wollen an Nvidia-Chips, um Exportkontrollen zu umgehen" passt nicht mehr:
        Nvidia plus allgemeines Stichwort reicht nicht. Ohne FALLWOERTER_PFLICHT: Stichwort UND (Person oder Firma)."""
        if not FALLWOERTER_PFLICHT:
            return self.hat_stichwort(text) and bool(self.personen_in(text, umfeld) or self.firmen_in(text))
        if self.hat_stichwort(text) and self.wer(text, umfeld):
            return True
        return self.hat_fallwort(text) and bool(self.firmen_in(text))

    def lose(self, text, umfeld=None):
        """Fuer Ereignisse aus Linien des Falls: Person, Umschreibung oder Fallwort, eine Firma nur mit Stichwort.
        Ein allgemeines Stichwort allein reicht nicht, die Linien sind oft gemischt (US-China-Chips).
        Ohne FALLWOERTER_PFLICHT: Stichwort oder Person."""
        if not FALLWOERTER_PFLICHT:
            return self.hat_stichwort(text) or bool(self.personen_in(text, umfeld))
        return bool(self.personen_in(text, umfeld) or self._hat(self.umschreibungen, text) or self.hat_fallwort(text)
                    or (self.hat_stichwort(text) and self.kern_firmen_in(text)))


# ── Quellen ──────────────────────────────────────────────────────────────────

def _monate(seit, bis):
    """['2026-11', '2026-12'] von seit bis bis."""
    try:
        j, m = int(seit[:4]), int(seit[5:7])
        bj, bm = int(bis[:4]), int(bis[5:7])
    except (TypeError, ValueError):
        return []
    out = []
    while (j, m) <= (bj, bm) and len(out) < 36:
        out.append(f"{j:04d}-{m:02d}")
        j, m = (j + 1, 1) if m == 12 else (j, m + 1)
    return out


def ereignisse_sammeln(basis, news, seit, heute):
    """Alle Linien-Ereignisse ab seit, je Link einmal. news.json zuerst (aktuelle Linien, eigene Titel),
    dann archive.json und archiv-monate/. Meldungen mit dub_von sind Doppel einer sichtbaren und fallen weg.
    Rueckgabe: (ereignisse nach Link, abseits = {(linie, k)})."""
    out, abseits = {}, set()
    for lid, l in (news.get("linien") or {}).items():
        if not isinstance(l, dict):
            continue
        dossier = l.get("dossier") if isinstance(l.get("dossier"), dict) else {}
        for k in dossier.get("abseits") or []:
            abseits.add((lid, k))
        for e in l.get("e") or []:
            link, d = e.get("l") or "", _tag(e.get("d"))
            if not link or not e.get("t") or d < seit or link in out:
                continue
            out[link] = {"l": link, "t": _sauber(e["t"]), "q": _sauber(e.get("q")), "d": d, "linie": lid,
                         "k": e.get("k") or "", "b": e.get("b") or "", "z": _sauber(e.get("z"))[:400]}
    if not ARCHIV_NACHLESEN:
        return out, abseits
    quellen = [basis / "archive.json"] + [basis / "archiv-monate" / f"{m}.json" for m in _monate(seit, heute)]
    for pfad in quellen:
        daten = _lade(pfad, [])
        if isinstance(daten, dict):
            daten = daten.get("news") or []
        for n in daten if isinstance(daten, list) else []:
            if not isinstance(n, dict) or not n.get("linie") or n.get("dub_von"):
                continue
            link, d = n.get("link") or "", _tag(n.get("first_seen") or n.get("date"))
            t = _sauber(n.get("schlagzeile") or n.get("title"))
            if not link or not t or d < seit or link in out:
                continue
            out[link] = {"l": link, "t": t, "q": _sauber(n.get("source")), "d": d, "linie": n["linie"],
                         "k": n.get("linie_k") or "", "b": n.get("image_local_gross") or n.get("image_local") or "",
                         "z": _sauber(n.get("anriss") or n.get("summary"))[:400]}
    return out, abseits


_OG_BILD = re.compile(r'<meta property="og:image" content="([^"]+)"')
_QUELLE_LI = re.compile(r'<li id="q(\d+)">(.*?)</li>', re.S)
_HREF = re.compile(r'href="([^"]+)"')


def _seite_lesen(basis, pfad):
    """og:image und Quellenliste [n] -> (Medium, Link) aus der fertigen Recherche-Seite."""
    try:
        s = (basis / pfad.lstrip("/")).read_text(encoding="utf-8")
    except Exception:
        return "", {}
    m = _OG_BILD.search(s)
    bild = html.unescape(m.group(1)) if m else ""
    # Vorschau: das 640er-Bild der Seite (bleibt dauerhaft, der 1600er wird nach einigen Tagen geloescht)
    f = re.search(r'<figure><img src="([^"]+)"', s)
    klein = html.unescape(f.group(1)) if f else ""
    quellen = {}
    ol = re.search(r'<ol class="quellen[^"]*">(.*?)</ol>', s, re.S)
    for nr, inhalt in _QUELLE_LI.findall(ol.group(1) if ol else ""):
        a = re.search(r'<a [^>]*>(.*?)</a>', inhalt, re.S)
        h = _HREF.search(inhalt)
        if not a or not h:
            continue
        name = html.unescape(re.sub(r"<[^>]+>", "", a.group(1))).strip()
        if 'class="quellen kompakt"' not in (ol.group(0) if ol else "") and ":" in inhalt.split("<a", 1)[0]:
            name = html.unescape(inhalt.split("<a", 1)[0]).strip().rstrip(":").strip() or name
        quellen[int(nr)] = {"medium": name, "link": html.unescape(h.group(1))}
    return (bild if bild.startswith("https://") else "", klein if klein.startswith("https://") else ""), quellen


# ── Zuordnung ────────────────────────────────────────────────────────────────

def _umfeld(e):
    return f'{e["t"]} {e.get("z") or ""}'


def zuordnen(fall, regeln, pool, abseits, register):
    """pool: Link -> Ereignis (Gedaechtnis und Quellen). Rueckgabe: dict mit linien, ereignisse, artikel und
    den Grenzfaellen fuer den Bericht."""
    seit = fall.get("seit") or "0000"
    aus = regeln.aus
    treffer = {}
    for e in pool.values():
        if e["l"] in aus or e["linie"] in aus or e["d"] < seit:
            continue
        if regeln.passt(e["t"], _umfeld(e)):
            treffer.setdefault(e["linie"], []).append(e)
    linien = {lid for lid, es in treffer.items() if len(es) >= LINIE_MIN_TREFFER}
    # fuer eigene Artikel reicht eine Linie mit einem passenden Ereignis ("Nvidia verpasst Frist fuer den
    # Quartalsbericht" liegt auf einer Linie, deren einziges Ereignis Huangs Aussage zu Megaspeed ist)
    artikel_linien = linien | (set(treffer) if FALLWOERTER_PFLICHT else set())
    grenz_linien = {lid: es for lid, es in treffer.items() if len(es) < LINIE_MIN_TREFFER}

    artikel, abgelehnt = [], []
    for slug, r in (register or {}).items():
        if not isinstance(r, dict) or r.get("status") != "veroeffentlicht" or not r.get("pfad"):
            continue
        datum = _tag(r.get("datum"))
        if datum < seit or r["pfad"] in aus:
            continue
        titel = _sauber(r.get("titel"))
        umfeld = f'{titel} {_sauber(r.get("anriss"))}'
        grund = ""
        if r["pfad"] in regeln.dazu:
            grund = "dazu"
        elif regeln.passt(titel, umfeld):
            grund = "Titel"
        elif r.get("linie") in artikel_linien and r.get("linie") not in aus and (
                regeln.personen_in(titel, umfeld) if not FALLWOERTER_PFLICHT
                else (regeln.personen_in(titel, umfeld) or regeln._hat(regeln.umschreibungen, titel)
                      or (regeln.hat_stichwort(titel) and regeln.firmen_in(titel)))):
            # eigener Artikel auf einer Linie mit Fall-Ereignis: Person reicht, oder Stichwort plus Firma
            # ("Nvidia richtet Vorstandsgremium fuer Exportkontrollen ein" liegt auf einer Fall-Linie)
            grund = "Linie"
        if grund:
            artikel.append((r, grund))
        elif regeln.personen_in(titel, umfeld) or regeln.firmen_in(titel) or r.get("linie") in linien:
            abgelehnt.append(r)
    for r, _ in artikel:
        if r.get("linie") and r["linie"] not in aus:
            linien.add(r["linie"])

    ereignisse = {}
    for e in pool.values():
        if e["l"] in aus or e["linie"] in aus or e["d"] < seit:
            continue
        in_linie = (e["linie"] in linien and (e["linie"], e.get("k")) not in abseits
                    and regeln.lose(e["t"], _umfeld(e)))
        if in_linie or (regeln.passt(e["t"], _umfeld(e)) and (EINZELNE_EREIGNISSE or e["linie"] in linien)):
            ereignisse[e["l"]] = e
    return {"linien": linien, "ereignisse": ereignisse, "artikel": artikel, "abgelehnt": abgelehnt,
            "grenz_linien": grenz_linien}


def _woerter(t):
    return {w for w in re.findall(r"\w+", _norm(t)) if len(w) > 3}


def _ohne_doppel(ereignisse, gemerkt=()):
    """Gleiches Medium, gleicher Tag, fast gleicher Titel (zwei Links zu einer Meldung, z. B. NYT "wird" und
    "soll vor dem Geheimdienstausschuss aussagen"): nur eine bleibt. Vorrang hat die schon gemerkte
    (aelteres "gesehen"), sonst wechselt die Auswahl von Lauf zu Lauf. Reihenfolge der Liste bleibt."""
    behalten, je = set(), {}
    for e in sorted(ereignisse, key=lambda e: (e["l"] not in gemerkt, e["gesehen"], e["l"])):
        w = _woerter(e["t"])
        schon = je.setdefault((e["d"], e["q"].lower()), [])
        if w and any(len(w & x) / len(w | x) >= DOPPEL_AEHNLICH for x in schon):
            continue
        schon.append(w)
        behalten.add(e["l"])
    return [e for e in ereignisse if e["l"] in behalten]


_STOPP = set("""der die das den dem des ein eine einen einem einer eines und oder aber als auch auf aus bei bis durch fuer
gegen hat haben ist sind war wird werden wurde nach nicht noch nur ueber unter vom von vor zum zur mit sich sein seine seiner
seinen ihre ihren dass wie wenn weil laut sagt sagen sagte soll sollen will wollen kann koennte mehr wieder waehrend damit
diese dieser dieses einem zufolge bericht berichten berichte beim""".split())


def _merkmale(e):
    """Wortstaemme aus Titel (doppelt) und Kurztext, Fuellwoerter raus, Zahlen bleiben."""
    t, z = _norm(e["t"]), _norm(e.get("z") or "")
    return [w[:6] for w in re.findall(r"[a-z0-9]+", f"{t} {t} {z}") if (len(w) > 2 or w.isdigit()) and w not in _STOPP]


def _buendeln(ereignisse):
    """Gleiche Meldung, mehrere Medien, gleicher Tag -> eine Zeile. Aehnlichkeit: Kosinus ueber Wortstaemme, seltene
    Woerter im Fall zaehlen mehr (SEC, DOJ, Commerce mehr als Kongress). Gemessen am 10.12. (147 Meldungen,
    560 Paare am gleichen Tag): ohne gemeinsames HuggingNews-Ereignis hoechstes falsches Paar 0,33 ("Huangs
    Affaere gefaehrdet China-Ambitionen" gegen "Spion bot Nvidia-Chef Deals an"), niedrigstes gebuendeltes 0,41.
    Mit gleichem Ereignis (Linie und k) hoechstes falsches 0,24, niedrigstes gebuendeltes 0,29.
    Setzt "buendel" (Link der fuehrenden Meldung) auf den anderen Meldungen. Rueckgabe: Zahl der gebuendelten."""
    for e in ereignisse:
        e.pop("buendel", None)
    if not BUENDELN or len(ereignisse) < 2:
        return 0
    docs = [_merkmale(e) for e in ereignisse]
    df = Counter(w for d in docs for w in set(d))
    n = len(docs)
    vek = []
    for d in docs:
        v = {w: k * math.log(n / df[w]) for w, k in Counter(d).items()}
        vek.append((v, math.sqrt(sum(x * x for x in v.values())) or 1.0))
    eltern = list(range(n))

    def wurzel(i):
        while eltern[i] != i:
            eltern[i] = eltern[eltern[i]]
            i = eltern[i]
        return i

    je_tag = {}
    for i, e in enumerate(ereignisse):
        je_tag.setdefault(e["d"], []).append(i)
    for idx in je_tag.values():
        for a, b in itertools.combinations(idx, 2):
            (va, la), (vb, lb) = vek[a], vek[b]
            s = sum(x * vb.get(w, 0.0) for w, x in va.items()) / (la * lb)
            ea, eb = ereignisse[a], ereignisse[b]
            gleich_k = bool(ea["k"]) and (ea["linie"], ea["k"]) == (eb["linie"], eb["k"])
            if s >= BUENDEL_AEHNLICH or (gleich_k and s >= BUENDEL_AEHNLICH_K):
                eltern[wurzel(a)] = wurzel(b)
    gruppen = {}
    for i in range(n):
        gruppen.setdefault(wurzel(i), []).append(i)
    zahl = 0
    for g in gruppen.values():
        if len(g) < 2:
            continue
        kopf = min(g, key=lambda i: (-len(ereignisse[i]["straenge"]), ereignisse[i]["gesehen"], ereignisse[i]["l"]))
        for i in g:
            if i != kopf:
                ereignisse[i]["buendel"] = ereignisse[kopf]["l"]
                zahl += 1
    return zahl


def _auch(e, mitglieder):
    """Weitere Medien zu einer Zeile, je Medium einmal, das eigene nicht."""
    out, schon = [], {e["q"].lower()}
    for m in mitglieder.get(e["l"], []):
        if m["q"] and m["q"].lower() not in schon:
            schon.add(m["q"].lower())
            out.append({"q": m["q"], "l": m["l"]})
    return out


def _kapitel(basis, r, grund, regeln):
    (bild, bild_klein), quellen = _seite_lesen(basis, r["pfad"])
    a = r.get("artikel") or {}
    blick = [x for x in a.get("blick") or [] if isinstance(x, dict) and _sauber(x.get("text"))]
    stand = r.get("stand_aktualisiert") or r.get("stand") or ""
    titel = _sauber(r.get("titel"))
    return {"titel": titel, "pfad": r["pfad"], "datum": _tag(r.get("datum")),
            "aktualisiert": _tag(r.get("aktualisiert")), "stand": stand, "quellen": r.get("quellen") or 0,
            "anriss": _sauber(r.get("anriss")), "bild": bild, "bild_klein": bild_klein, "linie": r.get("linie") or "",
            "straenge": regeln.straenge_in(f'{titel} {_sauber(r.get("anriss"))}'), "grund": grund,
            "blick": [{"text": _sauber(x["text"]), "quellen": [q for q in x.get("quellen") or []
                                                            if isinstance(q, int)]} for x in blick],
            "_quellen": quellen}


_VORSATZ = re.compile(r"\b(?:fast|rund|etwa|knapp|mehr als|weniger als|über|ueber|gut|ungefähr|ungefaehr|circa|ca\.|"
                      r"nahezu|beinahe|annähernd|annaehernd|bis zu)\s+", re.I)
_GROESSE = {"tausend", "millionen", "million", "milliarden", "milliarde", "mio", "mrd", "billionen"}


def _zahl_kern(wert):
    """Zahl und Einheit eines Kachel-Werts ohne Vorsatz: "fast 12 Stunden" und "rund 12 Stunden" -> 12 stunden,
    "25 Millionen Dollar" -> 25 millionen dollar, "12. November" -> 12 november. Ohne Einheit zaehlt das Wort
    davor ("Juni 2025"). Kein Ergebnis ohne Ziffer."""
    w = _VORSATZ.sub("", _norm(wert))
    m = re.search(r"(\d+(?:[.,]\d+)*)\.?\s*(%|prozent\b|[a-z]+)?(?:\s+([a-z]+))?", w)
    if not m:
        return None
    zahl = m.group(1).replace(".", "").replace(",", ".") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", m.group(1)) \
        else m.group(1).replace(",", ".")
    einheit = (m.group(2) or "").replace("%", "prozent")
    if einheit in _GROESSE and m.group(3):
        einheit += " " + m.group(3)
    if not einheit:
        vor = re.findall(r"[a-z]+", w[:m.start()])
        einheit = "vor:" + (vor[-1] if vor else "")
    return zahl, einheit


def _zahlen(kapitel):
    """Kacheln nur aus den geprueften "Auf einen Blick"-Punkten, neueste Kapitel zuerst, nur mit Ziffer.
    KACHEL_DOPPEL: gleiche Zahl mit gleicher Einheit (Vorsatz wie fast, rund, etwa egal) nur einmal, die Kachel
    aus dem neueren Kapitel bleibt."""
    out, gesehen, kerne = [], set(), set()
    for k in sorted(kapitel, key=lambda k: (k["datum"], k["stand"]), reverse=True):
        n = 0
        for b in k["blick"]:
            t = b["text"]
            if not re.search(r"\d", t) or _norm(t) in gesehen:
                continue
            label, wert = (t.split(": ", 1) + [""])[:2] if ": " in t else ("", t)
            kern = _zahl_kern(wert) if KACHEL_DOPPEL else None
            if kern and kern in kerne:
                continue
            gesehen.add(_norm(t))
            if kern:
                kerne.add(kern)
            herkunft = [dict(nr=q, **k["_quellen"][q]) for q in b["quellen"] if q in k["_quellen"]]
            out.append({"text": t, "label": label.strip(), "wert": wert.strip(), "kapitel": k["pfad"],
                        "kapitel_titel": k["titel"], "datum": k["datum"], "herkunft": herkunft})
            n += 1
            if n >= KACHELN_JE_KAPITEL or len(out) >= KACHELN_MAX:
                break
        if len(out) >= KACHELN_MAX:
            break
    return out


def _beteiligte(basis, regeln, ereignisse):
    cache = _lade(basis / "personen" / "cache.json", {})
    fotos = cache.get("fotos") or {}
    lizenz_rx = getattr(pa, "FOTO_LIZENZ_RX", None)
    fotos_an = bool(pa and getattr(pa, "FOTOS_AKTIV", False) and lizenz_rx)
    out = []
    for pid, p, abgl in regeln.personen:
        if not p.get("freigabe"):
            continue                       # ohne Freigabe kein Chip (personen.json, _hinweis)
        n = len({e.get("buendel") or e["l"] for e in ereignisse if abgl.trifft(e["t"], _umfeld(e))})
        eintrag = {"id": pid, "name": p.get("name") or pid, "nennungen": n, "seite": "", "foto": None}
        oeffentlich = (p.get("schutz") or "oeffentlich") == "oeffentlich"
        if oeffentlich and (basis / "personen" / f"{pid}.html").exists():
            eintrag["seite"] = f"/personen/{pid}.html"
        f = fotos.get(pid) or {}
        if (fotos_an and oeffentlich and p.get("foto") is not False and f.get("pfad") and f.get("urheber")
                and lizenz_rx.match(f.get("lizenz") or "") and (basis / f["pfad"].lstrip("/")).exists()):
            eintrag["foto"] = {k: f.get(k) or "" for k in ("pfad", "v", "urheber", "lizenz", "lizenz_url", "seite")}
            eintrag["foto"]["ausschnitt"] = p.get("foto_ausschnitt") or ""
        out.append(eintrag)
    firmen = [{"name": f, "nennungen": len({e.get("buendel") or e["l"] for e in ereignisse if nf in _norm(e["t"])})}
              for f, nf in regeln.firmen]
    return out, firmen


def _straenge(regeln, ereignisse, kapitel, heute):
    out = []
    for name, _, _ in regeln.straenge:
        daten = [e["d"] for e in ereignisse if name in e["straenge"]]
        daten += [k["datum"] for k in kapitel if name in k["straenge"]]
        zuletzt = max(daten) if daten else ""
        ruhig = not zuletzt or _tage(zuletzt, heute) > STRANG_RUHIG_TAGE
        out.append({"name": name, "zuletzt": zuletzt, "status": "ruhig" if ruhig else "aktiv",
                    "anzahl": len({e.get("buendel") or e["l"] for e in ereignisse if name in e["straenge"]})})
    return out


# ── Lauf je Fall ─────────────────────────────────────────────────────────────

def fall_bauen(basis, fall, personen, news, register, jetzt, bericht=False):
    kurz = re.sub(r"[^a-z0-9-]", "", str(fall.get("kurz") or "").lower())
    if not kurz or not fall.get("name"):
        print(f"{LOG} Fall ohne kurz/name übersprungen")
        return None
    heute = jetzt.astimezone(BERLIN).strftime("%Y-%m-%d")
    seit = _tag(fall.get("seit")) or "0000-00-00"
    ziel = basis / ORDNER
    alt = _lade(ziel / f"{kurz}.json", {})
    alt_ev = {e["l"]: e for e in alt.get("ereignisse") or [] if isinstance(e, dict) and e.get("l")}
    regeln = Regeln(fall, personen)

    if fall.get("aktiv") is False:
        print(f"{LOG} {kurz}: aktiv = false, Seite bleibt wie sie ist")
        return None

    quellen, abseits = ereignisse_sammeln(basis, news, seit, heute)
    pool = dict(alt_ev)
    for link, e in quellen.items():      # frische Daten gewinnen, "gesehen" bleibt
        pool[link] = dict(e, gesehen=(alt_ev.get(link) or {}).get("gesehen"))
    z = zuordnen(fall, regeln, pool, abseits, register)

    stand = _iso(jetzt)
    ereignisse = []
    for e in z["ereignisse"].values():
        e = {k: e.get(k) or "" for k in ("l", "t", "q", "d", "linie", "k", "b", "z")} | {"gesehen": e.get("gesehen") or stand}
        e["straenge"] = regeln.straenge_in(_umfeld(e))
        ereignisse.append(e)
    ereignisse.sort(key=lambda e: (e["d"], e["gesehen"], e["q"].lower(), e["t"]), reverse=True)
    ereignisse = _ohne_doppel(ereignisse, alt_ev)
    neu = [e for e in ereignisse if e["l"] not in alt_ev]
    gebuendelt = _buendeln(ereignisse)
    zeilen = [e for e in ereignisse if not e.get("buendel")]
    mitglieder = {}
    for e in ereignisse:
        if e.get("buendel"):
            mitglieder.setdefault(e["buendel"], []).append(e)

    kapitel = [_kapitel(basis, r, g, regeln) for r, g in z["artikel"]]
    kapitel.sort(key=lambda k: (k["datum"], k["stand"]))
    for i, k in enumerate(kapitel, 1):
        k["nr"] = i
    zahlen = _zahlen(kapitel)
    beteiligte, firmen = _beteiligte(basis, regeln, ereignisse)
    straenge = _straenge(regeln, ereignisse, kapitel, heute)
    neu_heute = ([{"art": "kapitel", "t": k["titel"], "pfad": k["pfad"], "d": k["aktualisiert"] or k["datum"],
                   "q": f'{k["quellen"]} Quellen', "straenge": k["straenge"],
                   "z": k["anriss"]} for k in reversed(kapitel) if heute in (k["datum"], k["aktualisiert"])]
                 + [{"art": "ereignis", "t": e["t"], "l": e["l"], "d": e["d"], "q": e["q"],
                     "straenge": e["straenge"], "z": e["z"], "auch": _auch(e, mitglieder)}
                    for e in sorted((e for e in zeilen if e["d"] == heute),
                                    key=lambda e: (len(e["straenge"]) > 0, e["gesehen"]), reverse=True)])

    # aktualisiert = letzter neuer Inhalt (neues Ereignis oder neue Kapitel-Fassung), nicht jeder Lauf
    inhalt = [e["gesehen"] for e in ereignisse] + [k["stand"] for k in kapitel if k["stand"]]
    aktualisiert = alt.get("aktualisiert") or ""
    alte_kap = {(k.get("pfad"), k.get("stand")) for k in alt.get("kapitel") or [] if isinstance(k, dict)}
    if neu or {(k["pfad"], k["stand"]) for k in kapitel} != alte_kap or not aktualisiert:
        aktualisiert = max(inhalt + [aktualisiert]) if inhalt else stand
    pfad_seite = f"/{ORDNER}/{kurz}.html"
    daten = {
        "_hinweis": "Erzeugt von fall_automat.py, nicht von Hand ändern. Regeln stehen in faelle.json.",
        "kurz": kurz, "name": fall["name"], "beschreibung": fall.get("beschreibung") or "", "seit": seit,
        "seite": pfad_seite, "angelegt": alt.get("angelegt") or stand, "aktualisiert": aktualisiert,
        "heute": heute, "zuletzt_neu": _zuletzt_neu(ereignisse),
        "anzahl_ereignisse": len(zeilen), "anzahl_meldungen": len(ereignisse),
        "anzahl_kapitel": len(kapitel),
        "anzahl_linien": len({e["linie"] for e in ereignisse}), "linien": sorted({e["linie"] for e in ereignisse}),
        "neu_heute": neu_heute, "straenge": straenge,
        "kapitel": [{k: v for k, v in kap.items() if k not in ("_quellen", "blick", "grund", "linie")}
                    for kap in reversed(kapitel)],
        "zahlen": zahlen, "beteiligte": beteiligte, "firmen": firmen, "ereignisse": ereignisse,
    }
    ziel.mkdir(parents=True, exist_ok=True)
    j = ms._schreiben_wenn_neu(ziel / f"{kurz}.json", json.dumps(daten, ensure_ascii=False, indent=1) + "\n")
    h = ms._schreiben_wenn_neu(ziel / f"{kurz}.html", seite(daten, kapitel, jetzt))
    print(f"{LOG} {kurz}: {len(zeilen)} Ereignisse aus {len(ereignisse)} Meldungen ({len(neu)} neu, "
          f"{gebuendelt} gebündelt) aus {daten['anzahl_linien']} Linien, "
          f"{len(kapitel)} Kapitel, neu heute {len(neu_heute)}, Kacheln {len(zahlen)}, "
          + ", ".join(f'{s["name"]} {s["status"]} {_de_kurz(s["zuletzt"])}' for s in straenge)
          + f" · geschrieben: json {'ja' if j else 'nein'}, html {'ja' if h else 'nein'}")
    if bericht:
        _bericht(z, kapitel, ereignisse)
    return daten


def _bericht(z, kapitel, ereignisse):
    print(f"{LOG} Bericht: Linien des Falls ({len(z['linien'])}):")
    je = {}
    for e in ereignisse:
        je.setdefault(e["linie"], []).append(e)
    for lid in sorted(z["linien"], key=lambda x: -len(je.get(x, []))):
        es = je.get(lid, [])
        print(f"  {lid}: {len(es)} Ereignisse, {min((e['d'] for e in es), default='-')} bis "
              f"{max((e['d'] for e in es), default='-')}")
    print(f"{LOG} Bericht: Grenzfälle, Linien mit nur einem passenden Ereignis (nur einzeln übernommen):")
    for lid, es in sorted(z["grenz_linien"].items()):
        print(f"  {lid}: {es[0]['d']} {es[0]['t'][:110]}")
    print(f"{LOG} Bericht: Kapitel ({len(kapitel)}):")
    for k in kapitel:
        print(f"  {k['nr']:>2}. {k['datum']} [{k['grund']}] {k['titel'][:100]}")
    print(f"{LOG} Bericht: abgelehnte Artikel mit Person, Firma oder Fall-Linie ({len(z['abgelehnt'])}):")
    for r in sorted(z["abgelehnt"], key=lambda r: r.get("datum") or ""):
        print(f"  {_tag(r.get('datum'))} L={r.get('linie')} {_sauber(r.get('titel'))[:100]}")


# ── Seite ────────────────────────────────────────────────────────────────────

_CSS_FALL = """
:root{--hell:#7c838c;--kapitel:#e6f2f5;--kapitel-rand:#b7d9e2;--strich:#c9d3dc}
html.dark{--hell:#858b93;--kapitel:#14262b;--kapitel-rand:#24505b;--strich:#3a4046}
main.fall{max-width:78rem;background:none;padding:0 16px 24px;margin-top:76px}
.fall-kopf{background:var(--papier);border:1px solid var(--linie);border-radius:8px;padding:22px 20px 18px}
.kicker{font-size:.8125rem;color:var(--akzent);text-transform:uppercase;letter-spacing:.06em;font-weight:600;margin:0}
.fall-kopf h1{margin:.35rem 0 .6rem}
.fall-kopf .anriss{max-width:52rem;margin-bottom:.6rem}
.stand{font-size:.875rem;color:var(--grau);margin:0}
.kasten{background:var(--papier);border:1px solid var(--linie);border-radius:8px;padding:18px 18px 16px;min-width:0}
.ueber{font:600 .8125rem var(--sans);text-transform:uppercase;letter-spacing:.08em;margin:0 0 .75rem}
.fall h2.gross{font:600 1.375rem var(--serif);margin:0 0 .25rem}
.klein{font-size:.8125rem;color:var(--grau);margin:.75rem 0 0;line-height:1.45}
.raster-oben,.raster-unten{display:flex;flex-direction:column;gap:16px;margin-top:16px}
.rechts{display:contents}
.rechts .straenge{order:-1}
.neu-liste{list-style:none;margin:0;padding:0}
.neu-liste li{border-top:1px solid var(--linie);padding:.6rem 0}
.neu-liste li:first-child{border-top:0;padding-top:0}
.neu-liste .wo{display:block;font-size:.8125rem;color:var(--grau)}
.neu-liste a{color:var(--tinte);text-decoration:none}
.neu-liste a:hover{color:var(--akzent)}
.neu-liste .z{display:block;font-size:.9375rem;color:var(--grau);margin-top:.15rem;line-height:1.45}
.punkt{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--akzent);margin-right:.45rem;vertical-align:.08em}
.kacheln{display:grid;grid-template-columns:repeat(auto-fill,minmax(10.5rem,1fr));gap:10px}
.kachel{background:var(--papier);border:1px solid var(--linie);border-radius:8px;padding:12px 12px 10px;display:flex;flex-direction:column;gap:4px;min-width:0}
.kachel .wert{font:600 1.3125rem/1.15 var(--serif);color:var(--akzent);overflow-wrap:anywhere}
.kachel .wert.mittel{font-size:1.0625rem;line-height:1.25}
.kachel .wert.lang{font-size:.9375rem;line-height:1.35;color:var(--tinte);font-family:var(--sans);font-weight:500}
.kachel .label{font-size:.875rem;line-height:1.35}
.kachel .her{font-size:.75rem;color:var(--grau);line-height:1.4;margin-top:auto;padding-top:4px}
.kachel .her a{color:var(--grau)}
.zeit-kopf{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:4px 16px;margin-bottom:14px}
.zeit-kopf p{margin:0;font-size:.8125rem;color:var(--grau)}
.tag{display:grid;grid-template-columns:5.5rem minmax(0,1fr);gap:0 14px}
.tag>time{font-size:.875rem;font-weight:600;padding-top:1px}
.tag>ol{list-style:none;margin:0;padding:0 0 18px 20px;border-left:2px solid var(--strich);display:flex;flex-direction:column;gap:12px;min-width:0}
.ev{position:relative;font-size:.9375rem;line-height:1.4}
.ev::before{content:"";position:absolute;left:calc(-20px - 6px);top:.3rem;width:10px;height:10px;border-radius:50%;background:var(--hell);box-shadow:0 0 0 2px var(--papier)}
.ev.heute::before{background:var(--akzent)}
.ev .wo{display:block;font-size:.75rem;color:var(--grau)}
.auch{display:block;font-size:.75rem;color:var(--grau);margin-top:.1rem}
.auch a{color:var(--grau)!important;text-decoration:underline!important}
.ev a{color:var(--tinte);text-decoration:none}
.ev a:hover{color:var(--akzent);text-decoration:underline}
.kap{display:flex;gap:12px;background:var(--kapitel);border:1px solid var(--kapitel-rand);border-radius:8px;padding:12px 14px;text-decoration:none;color:var(--tinte)}
.kap:hover{border-color:var(--akzent)}
.kap .txt{display:flex;flex-direction:column;gap:4px;min-width:0}
.kap .k{font-size:.75rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase;color:var(--akzent)}
.kap .t{font:600 1.0625rem/1.25 var(--serif)}
.kap .a{font-size:.875rem;line-height:1.45;color:var(--grau)}
.kap img{flex:none;width:96px;height:64px;object-fit:cover;border-radius:4px;background:var(--linie)}
details.frueher{margin-top:6px}
details.frueher summary{cursor:pointer;font-weight:600;color:var(--akzent);padding:10px 0;font-size:.9375rem}
details.frueher[open] summary{margin-bottom:12px}
.strang{display:flex;gap:10px;align-items:flex-start;padding:.45rem 0;border-top:1px solid var(--linie)}
.strang:first-of-type{border-top:0;padding-top:0}
.strang .ring{flex:none;width:10px;height:10px;border-radius:50%;margin-top:.45rem;background:var(--akzent)}
.strang.ruhig .ring{background:none;border:2px solid var(--hell)}
.strang .n{display:block;font-weight:500;line-height:1.35}
.strang .s{display:block;font-size:.8125rem;color:var(--grau)}
.leute{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:10px}
.leute li{display:flex;gap:12px;align-items:center}
.leute a{color:var(--tinte);text-decoration:none;display:flex;gap:12px;align-items:center;min-width:0}
.leute a:hover .nm{color:var(--akzent)}
.ini,.leute img,.leute .rahmen{flex:none;width:44px;height:44px;border-radius:50%;object-fit:cover;object-position:50% 22%;background:var(--grund)}
.ini{display:flex;align-items:center;justify-content:center;font-size:.875rem;font-weight:600;color:var(--akzent);border:1px solid var(--linie)}
.ini.firma{border-radius:8px}
.leute .rahmen{overflow:hidden;display:inline-block}
.leute .rahmen img{width:100%;height:100%}
.leute .nm{display:block;font-weight:500;line-height:1.3}
.leute .s{display:block;font-size:.8125rem;color:var(--grau)}
.kapitel-liste{list-style:none;margin:0;padding:0}
.kapitel-liste li{border-top:1px solid var(--linie);padding:.5rem 0;font-size:.9375rem;line-height:1.35}
.kapitel-liste li:first-child{border-top:0;padding-top:0}
.kapitel-liste a{color:var(--tinte);text-decoration:none}
.kapitel-liste a:hover{color:var(--akzent)}
.kapitel-liste time{color:var(--grau);margin-right:.35rem;font-size:.875rem}
.pruefung{background:var(--papier);border:1px solid var(--linie);border-radius:8px;padding:.65rem 1rem;font-size:.8125rem;color:var(--grau);margin:16px 0 0}
@media (max-width:480px){.tag{grid-template-columns:minmax(0,1fr)}.tag>time{margin:0 0 6px}.kap img{display:none}
.kacheln{grid-template-columns:repeat(2,minmax(0,1fr))}.neu-liste li+li .z{display:none}
.fall-kopf,.kasten{padding-left:14px;padding-right:14px}main.fall{padding-left:10px;padding-right:10px}}
@media (min-width:1024px){
.raster-oben{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:20px;align-items:start}
.raster-unten{display:grid;grid-template-columns:minmax(0,8fr) minmax(0,4fr);gap:20px;align-items:start}
.rechts{display:flex;flex-direction:column;gap:16px}
.rechts .straenge{order:0}
.fall-kopf{padding:28px 28px 22px}.kasten{padding:20px 22px}}
""".strip()


def _ini(name):
    teile = [t for t in re.split(r"[\s/-]+", name) if t]
    return "".join(t[0] for t in (teile[:1] + teile[-1:] if len(teile) > 1 else teile[:1])).upper()[:2]


def _fuegt_hinzu(n):
    """Kurztext nur, wenn er mehr sagt als der Titel (oft ist er nur der Titel in anderen Worten)."""
    z = n.get("z") or ""
    if n["art"] == "kapitel":
        return bool(z)
    neu = _woerter(z) - _woerter(n["t"])
    return len(z) > len(n["t"]) + 30 and len(neu) >= 5


def _mal(n):
    return f"in {n} Ereignis genannt" if n == 1 else f"in {n} Ereignissen genannt"


def _wert_klasse(w):
    return "wert" if len(w) <= 16 else ("wert mittel" if len(w) <= 34 else "wert lang")


def _ev_link(e):
    esc = html.escape
    t = esc(e["t"])
    return f'<a href="{esc(e["l"])}" rel="noopener" target="_blank">{t}</a>' if e["l"].startswith("https://") else t


def _auch_html(auch):
    if not auch:
        return ""
    return ('<span class="auch">auch bei: ' + ", ".join(
        f'<a href="{html.escape(a["l"])}" rel="noopener" target="_blank">{html.escape(a["q"])}</a>'
        if a["l"].startswith("https://") else html.escape(a["q"]) for a in auch) + "</span>")


def _foto(b):
    f = b.get("foto")
    if not f:
        return f'<span class="ini" aria-hidden="true">{html.escape(_ini(b["name"]))}</span>'
    attr = 'alt="" decoding="async" loading="lazy"'
    if pa and hasattr(pa, "_foto_tag"):
        try:
            return pa._foto_tag({"foto_ausschnitt": f.get("ausschnitt")}, f, "bild", 44, attr)
        except Exception:
            pass
    return f'<img src="{html.escape(f["pfad"])}?v={html.escape(f.get("v") or "")}" {attr} width="44" height="44"/>'


def seite(d, kapitel, jetzt):
    esc = html.escape
    pfad = d["seite"]
    url = SITE + pfad
    heute = d["heute"]
    titel = f'{d["name"]}: der Fall im Überblick'
    beschreibung = d["beschreibung"][:200]
    robots = "index, follow, max-image-preview:large" if FALL_INDEX else "noindex, follow"
    bild = next((k["bild"] for k in reversed(kapitel) if k["bild"]), "")
    akt = _zeit(d["aktualisiert"])
    akt_txt = akt.astimezone(BERLIN).strftime("%d.%m.%Y, %H:%M Uhr") if akt else ""
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "name": d["name"],
          "description": beschreibung, "inLanguage": "de", "url": url, "dateModified": d["aktualisiert"],
          "hasPart": [{"@type": "NewsArticle", "headline": k["titel"][:110], "url": SITE + k["pfad"],
                       "datePublished": k["datum"]} for k in reversed(kapitel)]}
    ld_txt = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    t = ["<!DOCTYPE html>", '<html lang="de">', "<head>", '<meta charset="utf-8"/>',
         '<meta name="viewport" content="width=device-width, initial-scale=1"/>',
         f"<title>{esc(titel)} · KI News</title>",
         f'<meta name="description" content="{esc(beschreibung)}"/>',
         f'<meta name="robots" content="{robots}"/>']
    if FALL_INDEX:
        t.append(f'<link rel="canonical" href="{url}"/>')
    t += ['<link rel="icon" type="image/png" href="/s-logo.png"/>',
          '<meta property="og:type" content="website"/>',
          f'<meta property="og:title" content="{esc(titel)}"/>',
          f'<meta property="og:description" content="{esc(beschreibung)}"/>',
          f'<meta property="og:url" content="{url}"/>', '<meta property="og:locale" content="de_DE"/>']
    if bild:
        t += [f'<meta property="og:image" content="{esc(bild)}"/>',
              '<meta name="twitter:card" content="summary_large_image"/>']
    t += ['<meta name="twitter:site" content="@ScampyKI"/>',
          '<link rel="preload" href="/assets/fonts/Fraunces-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
          '<link rel="preload" href="/assets/fonts/WorkSans-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
          '<link rel="stylesheet" href="/assets/ki-fonts.css"/>', ms._ICONS, f"<script>{ms._THEME_JS}</script>",
          f"<style>{ms._CSS}\n{_CSS_FALL}</style>",
          f'<script type="application/ld+json">{ld_txt}</script>',
          "</head>", "<body>", ms._KOPF, '<main class="fall">']

    # Kopf
    zahl = [f'{d["anzahl_ereignisse"]} Ereignisse aus {d["anzahl_linien"]} Zeitlinien',
            f'{d["anzahl_kapitel"]} eigene Recherchen']
    t += ['<header class="fall-kopf">',
          f'<p class="kicker">Laufender Fall · seit <time datetime="{esc(d["seit"])}">{_de(d["seit"])}</time></p>',
          f'<h1>{esc(d["name"])}</h1>']
    if d["beschreibung"]:
        t.append(f'<p class="anriss">{esc(d["beschreibung"])}</p>')
    t.append(f'<p class="stand">' + (f'Aktualisiert <time datetime="{esc(d["aktualisiert"])}">{esc(akt_txt)}</time> · '
                                     if akt_txt else "") + " · ".join(zahl) + "</p>")
    t.append("</header>")

    # Neu heute + Zahlen
    t.append('<div class="raster-oben">')
    t.append('<section class="kasten neu" aria-labelledby="h-neu">'
             '<h2 class="ueber" id="h-neu"><span class="punkt" aria-hidden="true"></span>Neu heute</h2>')
    if d["neu_heute"]:
        t.append('<ul class="neu-liste">')
        for i, n in enumerate(d["neu_heute"][:NEU_HEUTE_MAX]):
            wo = " · ".join(x for x in ([("Eigene Recherche · " + n["q"]) if n["art"] == "kapitel" else n["q"]]
                                        + n["straenge"][:2]) if x)
            if n["art"] == "kapitel":
                link = f'<a href="{esc(n["pfad"])}">{esc(n["t"])}</a>'
            else:
                link = _ev_link(n)
            t.append(f'<li><span class="wo">{esc(wo)}</span>{link}' + _auch_html(n.get("auch"))
                     + (f'<span class="z">{esc(n["z"])}</span>' if i < 2 and _fuegt_hinzu(n) else "")
                     + "</li>")
        t.append("</ul>")
        if len(d["neu_heute"]) > NEU_HEUTE_MAX:
            rest = len(d["neu_heute"]) - NEU_HEUTE_MAX
            t.append(f'<p class="klein">Dazu {rest} {"weiterer" if rest == 1 else "weitere"} '
                     f'in der <a href="#h-zeit">Zeitleiste</a>.</p>')
    else:
        letztes = next((e for e in d["ereignisse"] if not e.get("buendel")), None)
        t.append("<p>Heute bisher nichts Neues.</p>")
        if letztes:
            t.append(f'<p class="klein">Zuletzt am {_de(letztes["d"])}: {_ev_link(letztes)}</p>')
    t.append("</section>")

    t.append('<section class="zahlen" aria-labelledby="h-zahlen"><h2 class="ueber" id="h-zahlen">Der Fall in Zahlen</h2>')
    if d["zahlen"]:
        t.append('<div class="kacheln">')
        for z in d["zahlen"]:
            her = (f'<a href="{esc(z["kapitel"])}" title="{esc(z["kapitel_titel"])}">Recherche vom {_de_kurz(z["datum"])}</a>'
                   + "".join(f' · <a href="{esc(h["link"])}" rel="noopener" target="_blank">{esc(h["medium"])}</a>'
                             for h in z["herkunft"] if h.get("link", "").startswith("https://")))
            if z["label"]:
                t.append(f'<div class="kachel"><span class="{_wert_klasse(z["wert"])}">{esc(z["wert"])}</span>'
                         f'<span class="label">{esc(z["label"])}</span><span class="her">{her}</span></div>')
            else:
                t.append(f'<div class="kachel"><span class="wert lang">{esc(z["wert"])}</span>'
                         f'<span class="her">{her}</span></div>')
        t.append("</div>")
        t.append('<p class="klein">Nur Zahlen aus den geprüften „Auf einen Blick“-Punkten der Kapitel, '
                 'je mit Herkunft.</p>')
    else:
        t.append('<p class="klein">Noch keine geprüften Zahlen aus den Kapiteln.</p>')
    t.append("</section></div>")

    # Zeitleiste + rechte Spalte
    t.append('<div class="raster-unten">')
    t.append('<section class="kasten zeitleiste" aria-labelledby="h-zeit"><div class="zeit-kopf">'
             '<h2 class="gross" id="h-zeit">Zeitleiste des Falls</h2>'
             f'<p>{d["anzahl_linien"]} Zeitlinien in einer, eigene Recherchen hervorgehoben</p></div>')
    tage, mitglieder = {}, {}
    for e in d["ereignisse"]:
        if e.get("buendel"):
            mitglieder.setdefault(e["buendel"], []).append(e)
        else:
            tage.setdefault(e["d"], {"k": [], "e": []})["e"].append(e)
    for k in kapitel:
        tage.setdefault(k["datum"], {"k": [], "e": []})["k"].append(k)
    reihe = sorted(tage, reverse=True)
    offen, zu = reihe[:ZEITLEISTE_OFFEN_TAGE], reihe[ZEITLEISTE_OFFEN_TAGE:]

    def _tag_html(tag):
        x = tage[tag]
        z = [f'<div class="tag"><time datetime="{esc(tag)}">{_de(tag)}</time><ol>']
        for k in sorted(x["k"], key=lambda k: k["stand"], reverse=True):
            kick = f'Eigene Recherche · {k["quellen"]} Quellen · Kapitel {k["nr"]}'
            if k["aktualisiert"] and k["aktualisiert"] != k["datum"]:
                kick += f' · aktualisiert {_de_kurz(k["aktualisiert"])}'
            img = (f'<img src="{esc(k["bild_klein"])}" alt="" loading="lazy" width="96" height="64"/>'
                   if k["bild_klein"] else "")
            z.append(f'<li><a class="kap" href="{esc(k["pfad"])}"><span class="txt"><span class="k">{esc(kick)}</span>'
                     f'<span class="t">{esc(k["titel"])}</span>'
                     + (f'<span class="a">{esc(k["anriss"])}</span>' if k["anriss"] else "")
                     + f"</span>{img}</a></li>")
        for e in sorted(x["e"], key=lambda e: (-len(e["straenge"]), e["q"].lower(), e["t"])):
            wo = " · ".join(x for x in [e["q"]] + e["straenge"][:2] if x)
            z.append(f'<li class="ev{" heute" if tag == heute else ""}"><span class="wo">{esc(wo)}</span>'
                     f"{_ev_link(e)}{_auch_html(_auch(e, mitglieder))}</li>")
        z.append("</ol></div>")
        return "".join(z)

    t += [_tag_html(x) for x in offen]
    if zu:
        n_zu = sum(len(tage[x]["e"]) + len(tage[x]["k"]) for x in zu)
        t.append(f'<details class="frueher"><summary>Ältere Ereignisse bis {_de(zu[-1])} anzeigen ({n_zu})</summary>')
        t += [_tag_html(x) for x in zu]
        t.append("</details>")
    t.append("</section>")

    t.append('<div class="rechts">')
    # Straenge
    t.append('<section class="kasten straenge" aria-labelledby="h-str"><h2 class="ueber" id="h-str">Stränge</h2>')
    for s in d["straenge"]:
        if not s["zuletzt"]:
            info = "ruhig · noch kein Ereignis"
        elif s["status"] == "aktiv":
            info = f'aktiv · zuletzt {_de(s["zuletzt"])} · {s["anzahl"]} Ereignisse'
        else:
            info = f'ruhig · seit {_de(s["zuletzt"])} nichts Neues · {s["anzahl"]} Ereignisse'
        t.append(f'<div class="strang {s["status"]}"><span class="ring" aria-hidden="true"></span><span>'
                 f'<span class="n">{esc(s["name"])}</span><span class="s">{esc(info)}</span></span></div>')
    t.append(f'<p class="klein">Ruhig heißt: seit mehr als {STRANG_RUHIG_TAGE} Tagen kein Ereignis. '
             "Ruhige Stränge bleiben sichtbar.</p></section>")

    # Beteiligte
    if d["beteiligte"] or d["firmen"]:
        t.append('<section class="kasten beteiligte" aria-labelledby="h-bet"><h2 class="ueber" id="h-bet">Beteiligte</h2>'
                 '<ul class="leute">')
        for b in d["beteiligte"]:
            inner = (f'{_foto(b)}<span><span class="nm">{esc(b["name"])}</span>'
                     f'<span class="s">{_mal(b["nennungen"])}</span></span>')
            t.append(f'<li><a href="{esc(b["seite"])}">{inner}</a></li>' if b["seite"] else f"<li>{inner}</li>")
        for f in d["firmen"]:
            t.append(f'<li><span class="ini firma" aria-hidden="true">{esc(_ini(f["name"]))}</span><span>'
                     f'<span class="nm">{esc(f["name"])}</span>'
                     f'<span class="s">{_mal(f["nennungen"])}</span></span></li>')
        t.append("</ul>")
        mit_foto = [b for b in d["beteiligte"] if b.get("foto")]
        if mit_foto:
            t.append('<p class="klein">Fotos: ' + ", ".join(
                f'{esc(b["name"])}: {esc(b["foto"]["urheber"])}, '
                + (f'<a href="{esc(b["foto"]["lizenz_url"])}" rel="noopener license">{esc(b["foto"]["lizenz"])}</a>'
                   if b["foto"].get("lizenz_url") else esc(b["foto"]["lizenz"]))
                + (f', über <a href="{esc(b["foto"]["seite"])}" rel="noopener">Wikimedia Commons</a>'
                   if b["foto"].get("seite") else "")
                for b in mit_foto) + "</p>")
        t.append("</section>")

    # Alle Kapitel
    t.append('<section class="kasten kapitel" aria-labelledby="h-kap"><h2 class="ueber" id="h-kap">Alle Kapitel</h2>')
    if kapitel:
        t.append('<ol class="kapitel-liste" reversed>' + "".join(
            f'<li><time datetime="{esc(k["datum"])}">{_de_kurz(k["datum"])}</time>'
            f'<a href="{esc(k["pfad"])}">{esc(k["titel"])}</a></li>' for k in reversed(kapitel)) + "</ol>")
    else:
        t.append("<p>Noch keine eigene Recherche zu diesem Fall.</p>")
    t.append("</section>")
    t.append("</div></div>")

    t.append('<p class="pruefung">So entsteht diese Seite: Die Automatik ordnet bei jedem Lauf Meldungen aus den '
             'Zeitlinien und eigene Recherchen dem Fall zu, über Personen, Firmen und Stichwörter. Die Titel der '
             'Meldungen sind unsere Übersetzungen, die Zahlen stammen aus den geprüften Kapiteln. Maßgeblich sind '
             'die Originalquellen.</p>')
    t += ["</main>", ms._FUSS, "</body>", "</html>", ""]
    return "\n".join(t)


def index_schreiben(basis, faelle_daten):
    # Bestehende Felder wie in PR 209. Seit 11.12. dazu fuer die Verknuepfung (PR 211), die nur diese Datei liest:
    # beschreibung, linien (Linien-IDs), kapitel (Artikel-Pfade, neueste zuerst), anzahl_meldungen, zuletzt_neu.
    liste = [{k: d[k] for k in ("kurz", "name", "seite", "seit", "aktualisiert", "heute", "anzahl_ereignisse",
                                "anzahl_kapitel", "anzahl_linien")}
             | {"neu_heute": len(d["neu_heute"]), "neuestes_kapitel": (d["kapitel"][0] if d["kapitel"] else None)}
             | {"beschreibung": d["beschreibung"], "linien": d["linien"], "kapitel": [k["pfad"] for k in d["kapitel"]],
                "anzahl_meldungen": d["anzahl_meldungen"], "zuletzt_neu": d["zuletzt_neu"]}
             for d in faelle_daten]
    text = json.dumps({"_hinweis": "Erzeugt von fall_automat.py", "faelle": liste}, ensure_ascii=False, indent=1) + "\n"
    return ms._schreiben_wenn_neu(basis / ORDNER / "index.json", text)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fall-Seiten aus faelle.json")
    ap.add_argument("--basis", default=str(BASE), help="Ordner mit news.json, faelle.json usw.")
    ap.add_argument("--jetzt", default="", help="Zeitpunkt fuer Tests, ISO in UTC")
    ap.add_argument("--bericht", action="store_true", help="Zuordnung ausfuehrlich ausgeben")
    a = ap.parse_args(argv)
    if not FAELLE:
        print(f"{LOG} FAELLE = False, nichts zu tun")
        return 0
    basis = Path(a.basis)
    jetzt = _zeit(a.jetzt) if a.jetzt else datetime.now(timezone.utc)
    faelle = (_lade(basis / "faelle.json", {}) or {}).get("faelle") or []
    if not faelle:
        print(f"{LOG} keine Fälle in faelle.json")
        return 0
    news = _lade(basis / "news.json", {})
    register = _lade(basis / "recherche" / "index.json", {})
    personen = (_lade(basis / "personen.json", {}) or {}).get("personen") or []
    fertig = []
    for fall in faelle:
        try:
            d = fall_bauen(basis, fall, personen, news, register, jetzt, bericht=a.bericht)
            if d:
                fertig.append(d)
        except Exception as e:  # ein kaputter Fall darf die anderen und den Lauf nicht stoppen
            print(f"{LOG} {fall.get('kurz')}: Fehler {type(e).__name__}: {e}")
    if fertig:
        index_schreiben(basis, fertig)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"{LOG} Fehler {type(e).__name__}: {e}")
        sys.exit(0)
