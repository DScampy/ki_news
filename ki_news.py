import re
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import json
import os
import logging
import difflib
import webbrowser
from collections import Counter
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep
from urllib.error import URLError, HTTPError
import html as _html

# ──────────────────────────────────────────────────────────────────────────
# SSR / Pre-Rendering für index.html
# ──────────────────────────────────────────────────────────────────────────
# Crawler & KI-Bots (GPTBot, ClaudeBot, PerplexityBot …) führen kein JavaScript
# aus. Diese Funktion schreibt die aktuellen News bei jedem Lauf als ECHTES HTML
# in index.html – in zwei markierte Bereiche. Das JS-Frontend bleibt unverändert;
# es ersetzt diese Bereiche im Browser wie bisher.
#   <!-- SSR:HERO:START --> … <!-- SSR:HERO:END -->
#   <!-- SSR:NEWS:START --> … <!-- SSR:NEWS:END -->
SSR_MAX = 24  # max. News-Karten im vorgerenderten HTML

# Morgenlage / Tagesueberblick (09.09.26): Der ERSTE Lauf eines Tages friert die
# damalige Top-Lage ein, spaetere Laeufe ruehren sie nicht mehr an. Damit steht auf
# der Startseite nebeneinander: "so sah der Morgen aus" (unveraenderlich) und die
# Karten, die sich ueber den Tag weiterdrehen. Ohne diese Ablage laesst sich der
# Tagesverlauf nicht zeigen - news.json kennt immer nur den aktuellen Stand.
BRIEFING_MAX = 5
# Morgenlage nur Neues (20.10.26, Daniel, fuer die Morgenlage zum Hoeren): was gestern schon
# in der Morgenlage stand oder vor gestern zuerst gesehen wurde, rueckt nach hinten. Kill-Switch:
# MORGENLAGE_NUR_NEUES = False -> wieder die besten fuenf, egal wie alt.
MORGENLAGE_NUR_NEUES = True
MORGENLAGE_NUR_NEUES_MIN = 3   # so viele Plaetze werden notfalls mit Bekanntem aufgefuellt
# Morgenlage Jev-Dublettencheck (21.10.26, Daniel): Am 21.10. stand die US-Sperre gegen DeepSeek
# zweimal in der Morgenlage (CNBC + The Decoder) und schon am 20.10. (DHS-Meldung). Das Clustering
# hatte die Geschichte in 4 Cluster zerlegt, Titelfilter und Schlagwoerter teilen nur "deepseek".
# Jetzt: teilt ein Kandidat mindestens einen Eigennamen (entities.json) mit einer schon gewaehlten
# Meldung oder mit der Morgenlage von gestern, fragt Jev "dasselbe konkrete Ereignis?" (gleiche
# Frage wie JEV-VETO). p >= Schwelle: gegen Gewaehlte -> raus, gegen gestern -> nach hinten wie
# "bekannt". Fail-open: ohne Key, bei Fehler oder Deckel zaehlt das Paar als verschieden.
# Kill-Switch: MORGENLAGE_JEV_AKTIV = False.
MORGENLAGE_JEV_AKTIV = True
MORGENLAGE_JEV_SCHWELLE = 0.7
MORGENLAGE_JEV_MAX = 25        # Jev-Aufrufe je Morgenlage (einmal am Tag). Test 21.10.: 12 reichten
                               # nicht, 13 Fassungen der DeepSeek-Sperre fragten einzeln.

# Deutsche Signalwoerter (14.08.26, portiert aus generate_news_cards.py'
# GERMAN_MARKERS/_looks_german() - dort seit 08.07.26 im Einsatz, um
# unuebersetzte Karten-Headlines abzufangen). Gleicher Fund hier: title_de
# ist bei fehlgeschlagener Uebersetzung schlicht der englische Original-
# Titel (Platzhalter aus summarize_news() wurde nie ueberschrieben) - das
# ging bisher UNGEPRUEFT in news.json und damit in Hero + Grid-Karten der
# Website (Fund 14.08.26: Lauf 05:01 UTC, "OpenAI is losing its second
# executive this week" lief englisch auf ki-news.live). Bewusst keine harte
# Sprach-ID-Bibliothek - reicht als Fangnetz gegen unuebersetzten Text.
# FIX 18.08.26: Die urspruengliche Liste stammt aus generate_news_cards.py, wo
# sie auf langen FLIESSTEXT laeuft. Am 14.08. wurde sie auf den kurzen title_de
# portiert - deutsche Nachrichtentitel sind telegrammartig und enthalten oft
# keinen einzigen Artikel. Ergebnis: 81 korrekt uebersetzte Titel wurden ueber
# Tage hinweg in JEDEM Lauf verworfen (438 Verwerfungen im Log vom 16.-18.08.).
# Marker-Heuristik skaliert nicht nach unten -> Liste erweitert + Entscheidung
# auf englische NEGATIV-Marker umgestellt (s. _looks_german unten).
GERMAN_MARKERS = [
    " der ", " die ", " das ", " und ", " ist ", " nicht ", " eine ",
    " einen ", " für ", " mit ", " auf ", " dass ", " wird ", " sich ",
    " kein ", " keine ", " ein ", " im ", " den ",
    # 18.08.26 ergaenzt - haeufig in verkuerzten Titeln, alle NICHT auch englisch:
    " von ", " zu ", " durch ", " über ", " nach ", " bei ", " als ",
    " auch ", " wie ", " werden ", " wurde ", " hat ", " sind ", " sein ",
    " seine ", " ihre ", " ihr ", " mehr ", " neue ", " neuen ", " neuer ",
    " gegen ", " ohne ", " vor ", " stellt ", " bringt ", " plant ",
    " laut ", " nun ", " uns ", " bis ", " dem ", " des ", " zur ", " zum ",
    # 26.08.26 ergaenzt - deutsche Schlagzeilen haben fast immer ein finites
    # Verb in der 3. Person, aber oft keinen Artikel ("Anthropic startet
    # Claude for Healthcare"). Genau diese Titel fielen bisher durch: kein
    # Marker griff, und im englischen Eigennamen stand ein ENGLISH_MARKER.
    # Alle folgenden sind KEINE englischen Woerter (geprueft).
    " startet ", " findet ", " statt ", " kommt ", " gibt ", " macht ",
    " zeigt ", " kauft ", " baut ", " nutzt ", " setzt ", " testet ",
    " meldet ", " warnt ", " liefert ", " bekommt ", " steigt ", " sinkt ",
    " senkt ", " oeffnet ", " schliesst ", " kostet ", " heisst ",
    " sowie ", " jetzt ", " schon ", " noch ", " damit ", " dabei ",
    " weil ", " wenn ", " aber ", " oder ", " diese ", " dieser ",
    " dieses ", " einem ", " eines ", " keinen ", " beim ", " vom ",
    " ins ", " zwei ", " drei ", " viele ", " eigene ", " eigenen ",
]

# Eindeutig ENGLISCHE Funktionswoerter. Bewusst NICHT enthalten: " in ", " an ",
# " so ", " was ", " will ", " man ", " wer " - die sind auch deutsch und haben
# in der Erprobung deutsche Titel faelschlich als englisch markiert.
ENGLISH_MARKERS = [
    " the ", " of ", " this ", " that ", " with ", " from ", " and ",
    " is ", " are ", " says ", " has ", " have ", " for ", " its ",
    " it ", " may ", " not ", " to ", " on ", " as ", " by ", " at ",
    " be ", " you ", " your ", " how ", " why ", " a ", " an ", " but ",
    " they ", " their ", " we ", " our ", " more ", " new ", " into ",
    " about ", " after ", " over ", " up ", " out ",
]

GERMAN_CHARS = frozenset("äöüÄÖÜß")

# Encoding-Bug (Fund 18.08.26): einzelne Modelle liefern LaTeX-Escapes statt
# Umlauten ('OpenAI l{"o}scht ...' statt 'loescht'). 25 Vorkommen im Log.
# Zentral beim Einlesen der Modell-Antwort reparieren, s. summarize_news().
_LATEX_UMLAUTS = {
    '{"o}': "ö", '{"O}': "Ö", '{"u}': "ü", '{"U}': "Ü",
    '{"a}': "ä", '{"A}': "Ä", '{\\ss}': "ß", "\\ss ": "ß ",
}


# Klammerlose Variante (Fund 19.08.26): 'ungesch"uzt' statt 'ungesch{"u}tzt'.
# Bewusst eng: nur zwischen zwei Kleinbuchstaben, sonst wuerden legitime
# Anfuehrungszeichen zerstoert (der "Ultrafast"-Modus bleibt unangetastet).
_LATEX_INLINE = re.compile(r'(?<=[a-zäöüß])"([oua])(?=[a-zäöüß])')
_INLINE_MAP = {"o": "ö", "u": "ü", "a": "ä"}


# ── Zentraler Artefakt-Filter (26.08.26) ─────────────────────────────────
# Aus der ox-Schleife (Lauf 240826_0435_en, Runde 12), von Hand nachgehaertet.
# 61/61 Testfaelle, 0 Fehlverwerfungen auf 16.578 echten Texten.
# Fallback bewusst permissiv: fehlt sanitize.py im Repo, laesst der Filter
# alles durch statt den Lauf mit ImportError zu killen -- derselbe Fehler wie
# beim registry_bau-Import am 21.08. soll sich nicht wiederholen.
try:
    from sanitize import ist_brauchbar as _sanitize_llm_output
except ImportError:            # pragma: no cover
    logging.getLogger(__name__).warning(
        "sanitize.py nicht gefunden - Artefakt-Filter inaktiv, Lauf geht weiter")
    def _sanitize_llm_output(text, original=None):
        return True


# 19.10.26: ae/oe/ue-Umschrift in LLM-Ausgaben reparieren. Seit dem Uebersetzer-Schalter
# (UEBERSETZUNG_NVIDIA_OHNE_DENKEN, 18.10.) traegt nemotron-ultra fast alle Batches und schreibt
# oft "fuer"/"koennte": Meldungen mit Umschrift 0-10 % (14.-18.10.) -> 29 % (19.10.), vorher
# 3,9 % im ganzen summary-cache. Nur belegte Wortstaemme (aus summary-cache.json), damit
# "neue", "Quelle", "aktuell", "Steuer" usw. unberuehrt bleiben; englische Originaltitel
# veraendert die Liste nachweislich nicht (0 Treffer in 3737 title_orig). Kill-Switch: False.
UMLAUT_REPARATUR = True
_UMLAUT_STAEMME = [
    ("ueber", "über"), ("fuer", "für"), ("koenn", "könn"), ("moeg", "mög"), ("moech", "möch"),
    ("waehr", "währ"), ("fuehr", "führ"), ("fueg", "füg"), ("staerk", "stärk"), ("oeffentlich", "öffentlich"),
    ("gruend", "gründ"), ("kuenstlich", "künstlich"), ("geraet", "gerät"), ("faehig", "fähig"),
    ("erhaelt", "erhält"), ("muess", "müss"), ("wuerd", "würd"), ("haett", "hätt"), ("laeuft", "läuft"),
    ("schlaeg", "schläg"), ("stuetz", "stütz"), ("loes", "lös"), ("hoeh", "höh"), ("hoer", "hör"),
    ("natuerlich", "natürlich"), ("guenstig", "günstig"), ("persoenlich", "persönlich"),
    ("abhaengig", "abhängig"), ("gespraech", "gespräch"), ("erklaer", "erklär"), ("oekosystem", "ökosystem"),
    ("militaer", "militär"), ("juengst", "jüngst"), ("kaeuf", "käuf"), ("vorwuerf", "vorwürf"),
    ("luecke", "lücke"), ("rueck", "rück"), ("aender", "änder"), ("naechst", "nächst"), ("spaet", "spät"),
    ("frueh", "früh"), ("groess", "größ"), ("saetz", "sätz"), ("laend", "länd"), ("taeglich", "täglich"),
    ("waehl", "wähl"), ("schaetz", "schätz"), ("gefaehr", "gefähr"), ("aehnlich", "ähnlich"),
    ("faelsch", "fälsch"), ("maenn", "männ"), ("kuendig", "kündig"), ("pruef", "prüf"), ("fuenf", "fünf"),
    ("zaehl", "zähl"), ("traeg", "träg"), ("waere", "wäre"), ("haelt", "hält"), ("faellt", "fällt"),
    ("laesst", "lässt"), ("koerper", "körper"), ("duerf", "dürf"), ("wuensch", "wünsch"), ("huerde", "hürde"),
    ("buerger", "bürger"), ("muench", "münch"), ("duesseldorf", "düsseldorf"), ("zuerich", "zürich"),
    ("uebung", "übung"), ("uebrig", "übrig"), ("taet", "tät"), ("ueblich", "üblich"), ("verguet", "vergüt"), ("kraeft", "kräft"),
]
# 18.11.26: Erweiterung der Umlaut-Reparatur. Pruefung 18.11. ueber 927 Uebersetzungen aus 7 Tagen:
# 6,8 % hatten noch ae/oe/ue oder ss ("Affaere", "Boersengang", "grosse"), 1,5 % gar keinen Umlaut
# ("fur", "Ruckkehr"). Im ganzen summary-cache standen nach der alten Liste noch 170 Woerter mit
# 403 Vorkommen. Alle Staemme unten sind dort belegt und aendern keinen der englischen
# Originaltitel (title_orig). ss wird nur bei sicheren Staemmen zu ß, weil "Masse" und "Maße"
# verschiedene Woerter sind. Kill-Switch: UMLAUT_REPARATUR_ERWEITERT = False (alte Liste bleibt aktiv).
UMLAUT_REPARATUR_ERWEITERT = True
_UMLAUT_STAEMME_NEU = [
    ("affaer", "affär"), ("boers", "börs"), ("europaeisch", "europäisch"), ("oeffn", "öffn"),
    ("maerkt", "märkt"), ("schraenk", "schränk"), ("schuetz", "schütz"), ("knuepf", "knüpf"),
    ("laeng", "läng"), ("ergaenz", "ergänz"), ("stoer", "stör"), ("geschaeft", "geschäft"),
    ("aengst", "ängst"), ("souveraen", "souverän"), ("schueler", "schüler"), ("schuer", "schür"),
    ("haelfte", "hälfte"), ("naeh", "näh"), ("kaempf", "kämpf"), ("saech", "säch"), ("zugaeng", "zugäng"),
    ("ruestet", "rüstet"), ("ruestung", "rüstung"), ("aelter", "älter"), ("schwaech", "schwäch"),
    ("noetig", "nötig"), ("praes", "präs"), ("praez", "präz"), ("faell", "fäll"), ("staend", "ständ"),
    ("buero", "büro"), ("waechs", "wächs"), ("enthuell", "enthüll"), ("geruecht", "gerücht"),
    ("jaehr", "jähr"), ("haeuf", "häuf"), ("fuehl", "fühl"), ("ansaess", "ansäss"), ("stuendig", "stündig"),
    ("raetsel", "rätsel"), ("hoech", "höch"), ("plaen", "plän"), ("draeng", "dräng"), ("haefen", "häfen"),
    ("bruech", "brüch"), ("bruessel", "brüssel"), ("taeusch", "täusch"), ("schaeftig", "schäftig"),
    ("schluessel", "schlüssel"), ("plaetz", "plätz"), ("kuerz", "kürz"),
    ("fuellt", "füllt"), ("fuellen", "füllen"), ("fuellung", "füllung"), ("erfuell", "erfüll"),
    ("oekonom", "ökonom"), ("erschuett", "erschütt"), ("ploetzlich", "plötzlich"), ("raeder", "räder"),
    ("trueb", "trüb"), ("praeg", "präg"), ("flueg", "flüg"), ("stuerz", "stürz"), ("foerder", "förder"),
    ("kuehl", "kühl"), ("debuet", "debüt"), ("milliardaer", "milliardär"), ("zukuenft", "zukünft"),
    ("laedt", "lädt"), ("haeng", "häng"), ("gaeng", "gäng"), ("anwaelt", "anwält"), ("stueck", "stück"),
    ("gewoehn", "gewöhn"), ("franzoes", "französ"), ("haendler", "händler"), ("zueg", "züg"),
    ("raeum", "räum"), ("gebuehr", "gebühr"), ("schaerf", "schärf"), ("flaech", "fläch"),
    ("primaer", "primär"), ("schaed", "schäd"), ("gueltig", "gültig"),
    ("verzoeger", "verzöger"), ("nuetz", "nütz"), ("erwaehn", "erwähn"), ("gedaechtnis", "gedächtnis"),
    ("urspruen", "ursprün"), ("waeg", "wäg"), ("verbuend", "verbünd"), ("herkoemm", "herkömm"),
    ("waerts", "wärts"),
    # ss -> ß nur bei sicheren Staemmen ("gross" steht unten mit Schutz fuer Namen)
    ("gröss", "größ"), ("mutmass", "mutmaß"), ("stoss", "stoß"), ("massnahm", "maßnahm"),
    ("massstab", "maßstab"), ("ausser", "außer"), ("schliess", "schließ"), ("liess", "ließ"), ("heiss", "heiß"),
]
# Regeln mit Bedingung, sie laufen nach den Staemmen. Zuerst Woerter ganz ohne Umlaut ("fur", "Ruckkehr"):
# nur Formen, die es ohne Umlaut nicht gibt. "fur" und "uber" nur klein und als ganzes Wort, damit "Uber"
# (die Firma) bleibt. Danach Staemme, die sonst Namen oder falsche Woerter treffen: "Daniel Gross" und
# "Grossman" bleiben, "KI-gestuerte" wird nicht zu "gestürte", "Nervoesität" nicht zu "Nervösität".
_OHNE_UMLAUT = [
    (r"\bfur\b", "für", 0), (r"\buber\b", "über", 0), (r"ruckk", "rückk", re.I), (r"zuruck", "zurück", re.I),
    (r"pruf", "prüf", re.I), (r"erklar", "erklär", re.I), (r"verstark", "verstärk", re.I),
    (r"standig", "ständig", re.I), (r"behord", "behörd", re.I), (r"(?<=-)gestutzt", "gestützt", re.I),
    (r"\bnachst(?=(e|en|er|es)\b)", "nächst", re.I), (r"\bgrunder(?=(in|innen|n|s)?\b)", "gründer", re.I),
    (r"gebuhr", "gebühr", re.I), (r"betruger", "betrüger", re.I),
    (r"(?-i:(?!Gross\b))gross(?!man)", "groß", re.I), (r"großt(?=(e|en|er|es|em)\b)", "größt", re.I),
    (r"tuer(?=(en)?\b)", "tür", re.I), (r"nervoes(?!it)", "nervös", re.I),
]
if UMLAUT_REPARATUR_ERWEITERT:
    _UMLAUT_STAEMME = _UMLAUT_STAEMME + _UMLAUT_STAEMME_NEU
_UMLAUT_RE = re.compile("|".join(sorted((s for s, _ in _UMLAUT_STAEMME), key=len, reverse=True)), re.I)
_UMLAUT_MAP = dict(_UMLAUT_STAEMME)
# Suedkorea, Suedostasien, sueden ...; englisch "sued"/"suede" bleibt
_SUED_RE = re.compile(r"\b([Ss])ued(?=(?:kor|ost|west|afr|ame|deut|tirol|europ|asien|see|pol|en\b|lich|seite))")
_OHNE_UMLAUT_RE = [(re.compile(m, f), e) for m, e, f in _OHNE_UMLAUT]


def _umlaute_reparieren(text: str) -> str:
    if not UMLAUT_REPARATUR or not text:
        return text

    def _ersetze(m, u=None):
        t = m.group(0)
        u = u or _UMLAUT_MAP[t.lower()]
        if t.isupper() and len(t) > 1:
            return u.upper()          # Versalien: KOENNEN -> KÖNNEN
        return u[0].upper() + u[1:] if t[0].isupper() else u
    if re.search(r"ae|oe|ue|ss", text, re.I):
        text = _UMLAUT_RE.sub(_ersetze, text)
        text = _SUED_RE.sub(lambda m: m.group(1) + "üd", text)
    # Die Regeln mit Bedingung nur in Texten, die schon deutsch aussehen (Umlaut oder deutsches
    # Signalwort). Ein englischer Titel wie "Nvidia gross margin" bleibt so unveraendert, und die
    # Sprachpruefung _looks_german() urteilt genau wie vor der Erweiterung.
    if UMLAUT_REPARATUR_ERWEITERT and (any(c in GERMAN_CHARS for c in text)
                                       or any(w in f" {text.lower()} " for w in GERMAN_MARKERS)):
        for muster, ersatz in _OHNE_UMLAUT_RE:
            text = muster.sub(lambda m, e=ersatz: _ersetze(m, e), text)
    return text

def _fix_latex_escapes(text: str) -> str:
    """LaTeX-Umlaut-Escapes durch echte Umlaute ersetzen. No-op wenn keine da.
    19.10.26: danach auch ae/oe/ue-Umschrift belegter Wortstaemme (_umlaute_reparieren)."""
    t = text or ""
    if '"' in t:
        t = _LATEX_INLINE.sub(lambda m: _INLINE_MAP[m.group(1)], t)
    if "{" in t or "\\ss" in t:
        for esc, ch in _LATEX_UMLAUTS.items():
            t = t.replace(esc, ch)
    return _umlaute_reparieren(t)


# ── Statistische Sprach-ID (26.08.26) ────────────────────────────────────
# Warum ueberhaupt: das hier ist der VIERTE Anlauf auf dasselbe Problem
# (08.07., 14.08., 18.08., jetzt). Die drei vorherigen waren alle Wortlisten,
# und Wortlisten erkennen keine Sprache, sondern Funktionswoerter -- genau die
# fehlen in Tech-Schlagzeilen. Gemessen am 26.08. gegen die echte Funktion:
#   'Hack the North gibt Studenten 36 Stunden, um ambitionierte Ideen in
#    Demos umzusetzen.'                       -> verworfen, obwohl Deutsch
#   'Anthropic startet Claude for Healthcare' -> verworfen, obwohl Deutsch
#   'NVIDIA DLSS 4.5 Ray Reconstruction Tech Brings 2nd Gen Transformer'
#                                             -> durchgelassen, obwohl Englisch
# Also in BEIDE Richtungen falsch. py3langid ist eine reine Python-Portierung
# von langid.py: offline, kein API-Call, kein Modell-Download, rund 0.4 ms pro
# Titel. Auf 'de'/'en' eingeschraenkt, weil nur diese Unterscheidung zaehlt.
#
# Fehlt das Paket (lokaler Lauf ohne pip install), faellt die Funktion auf die
# alte Marker-Heuristik zurueck -- schlechter, aber der Lauf kippt nicht.
try:
    from py3langid.langid import LanguageIdentifier, MODEL_FILE as _LANGID_MODEL
    _LANGID = LanguageIdentifier.from_pickled_model(_LANGID_MODEL, norm_probs=True)
    _LANGID.set_languages(["de", "en"])
except Exception:          # pragma: no cover - nur ohne installiertes Paket
    _LANGID = None

# Schwelle offline kalibriert (26.08.26) gegen alle 3514 title_de aus
# summary-cache.json. Umlaut- und Marker-Regel fangen 3460 davon ab, nur 54
# erreichen langid ueberhaupt. Von diesen 54 werden bei >= 0.99 genau zwei
# verworfen ('The Progress Guest Chef Dinner', 'The Village Pub Winter
# Winemaker Dinner') - beide tatsaechlich unuebersetzt, also 0 Fehlverwerfungen.
# Bei 0.90 kaemen zwei ECHTE deutsche Titel dazu ('Google rollt Nano Banana AI
# in Earth aus' 0.939, 'KI-Experimentalprojekte Osaka September Meetup' 0.903).
# Deshalb 0.99 und nicht tiefer: ein faelschlich verworfener Artikel ist teurer
# als eine haessliche Kachel, und Regel 0 faengt den Hauptfall ohnehin exakt.
_LANGID_EN_SCHWELLE = 0.99


# Deutschsprachige Quellen: dort ist ein Titel ohne Marker kein Zeichen fehlender Uebersetzung
# (Heise '#heiseshow: EU Kids Act, ...', Golem 'Eviltokens zerschlagen: ...').
_DEUTSCHE_QUELLEN = {"Heise", "Golem", "Caschy Blog", "The Decoder", "Sächsische Zeitung KI", "t3n"}


def _hat_deutsches_signal(text: str) -> bool:
    """Umlaut/ss oder deutsches Signalwort (Regeln 1+2 aus _looks_german, ohne Sprach-ID)."""
    t = _fix_latex_escapes(text or "").strip()
    lower = f" {t.lower()} "
    return any(c in GERMAN_CHARS for c in t) or any(m in lower for m in GERMAN_MARKERS)


def _looks_german(text: str, original: str = None) -> bool:
    """True wenn der Text als Deutsch durchgehen darf.

    Reihenfolge (erste Regel gewinnt):
      1. Umlaut/ss vorhanden             -> deutsch
      2. deutsches Signalwort            -> deutsch
      3. py3langid sagt 'en' mit >= 0.99 -> nicht deutsch
      4. sonst                           -> deutsch (Zweifel zugunsten des
         Artikels); ohne py3langid greift hier die alte Marker-Heuristik

    `original` wird nur noch entgegengenommen, damit die Aufrufstelle nicht
    erneut angefasst werden muss, und BEWUSST nicht mehr ausgewertet:

    ZURUECKGEBAUT 26.08.26 abends, wenige Stunden nach dem Einbau. Die Idee war
    "title_de == unveraenderter Originaltitel heisst: nie uebersetzt worden" --
    exakt statt heuristisch, und der Test gegen 13 englische Titel gab 13/13.
    Der Test hatte nur eine Luecke: er enthielt keinen einzigen Artikel aus
    einer DEUTSCHEN Quelle. Bei heise, golem und t3n ist title_de == Original
    der Normalfall, weil da nichts zu uebersetzen ist. Ergebnis im Live-Lauf
    vom 26.08. 18:11 -- die Regel lief VOR der Umlaut-Pruefung und verwarf
    69 Artikel, davon 19 von 26 eindeutig deutschen Titeln nachgemessen
    ("Bosch baut humanoiden Roboter in Deutschland.", "KI aus Deutschland: Ein
    Foerdersystem, das Innovationen hemmt"). Alle 19 haetten Regel 1 oder 2
    bestanden.

    Lehre, damit das niemand neu erfindet: Identitaet sagt nichts ueber
    Sprache. Sie ist nur dann ein Hinweis auf eine fehlgeschlagene
    Uebersetzung, wenn das Original englisch ist -- und ob es das ist, muss
    ohnehin die Sprach-ID entscheiden. Die Regel war also im besten Fall
    ueberfluessig und im schlechtesten genau der Schaden, den sie verhindern
    sollte. Nachgemessen bringt sie an den Log-Daten vom 25./26.08. auch keinen
    Gewinn: die 7 tatsaechlich englischen Titel liegen alle bei langid-Wahr-
    scheinlichkeit 1.00 und fallen ohne sie genauso durch.
    """
    t = _fix_latex_escapes(text or "").strip()
    if not t:
        return True
    if any(c in GERMAN_CHARS for c in t):
        return True
    lower = f" {t.lower()} "
    if any(marker in lower for marker in GERMAN_MARKERS):
        return True
    if _LANGID is not None:
        try:
            lang, prob = _LANGID.classify(t)
        except Exception:
            return not any(marker in lower for marker in ENGLISH_MARKERS)
        return not (lang == "en" and prob >= _LANGID_EN_SCHWELLE)
    return not any(marker in lower for marker in ENGLISH_MARKERS)


def _ssr_fmt_date(d):
    """'2026-05-28' -> '28.05.2026'"""
    if not d:
        return ""
    p = str(d)[:10].split("-")
    return f"{p[2]}.{p[1]}.{p[0]}" if len(p) == 3 else _html.escape(str(d))


# Karten-/Flaggen-Symbol je Region. welt/sachsen sind Karten (mit Stadt-
# Punkten im SVG-Symbol selbst), alle anderen sind Flaggen (card-bg--flag).
_REGION_SYMBOL = {
    "welt":         ("map-welt", False),
    "sachsen":      ("map-sachsen", False),
    "europa":       ("flag-europa", True),
    "deutschland":  ("flag-deutschland", True),
    "oesterreich":  ("flag-oesterreich", True),
    "schweiz":      ("flag-schweiz", True),
}


def _card_bg_svg(n):
    """SVG-Hintergrund (Karte oder Flagge) fuer eine News-Kachel, je nach
    n['region']. Kein Feld/unbekannte Region -> keine Deko (leerer String),
    damit ein fehlendes region-Feld nie zu einem kaputten <use> fuehrt."""
    region = n.get("region")
    sym = _REGION_SYMBOL.get(region)
    if not sym:
        return ""
    symbol_id, is_flag = sym
    cls = "card-bg card-bg--flag" if is_flag else "card-bg"
    return f'<svg class="{cls}"><use href="assets/ki-maps.svg#{symbol_id}" width="100%" height="100%"/></svg>'


def _ssr_auch_bei(n):
    """Zeile "auch bei: Bloomberg, WSJ" unter der Zusammenfassung -- nur wenn
    mindestens _GRID_HINWEIS_AB andere Quellen dieselbe Meldung hatten. Bei
    einer einzelnen Zweitquelle waere die Zeile mehr Rauschen als Information.
    Pendant in index.html renderCard() - immer zusammen aendern."""
    quellen = [q for q in (n.get("dub_quellen") or []) if q]
    if len(quellen) < _GRID_HINWEIS_AB:
        return ""
    text = ", ".join(quellen[:_GRID_HINWEIS_MAX])
    if len(quellen) > _GRID_HINWEIS_MAX:
        text += f" +{len(quellen) - _GRID_HINWEIS_MAX}"
    return (f'<p class="text-[11px] font-mono ki-faint mb-4" style="margin-top:-16px">'
            f'auch bei: {_html.escape(text)}</p>')


ARTIKEL_AUF_STARTSEITE = 3

# Recherche-Band (11.12.26, Daniel: "1 dann 2", Plan Recherche-Faelle Schritt 1): Bereich "Recherche" direkt unter
# dem Aufmacher, im HTML (SSR:RECHERCHE). Links die neueste Recherche gross, rechts die drei davor, "Neu" oder
# "Aktualisiert" in den ersten 24 Stunden. Daten: recherche/startseite.json von recherche_artikel.py. Das laeuft
# nach diesem Skript, das HTML zeigt darum den Stand des Vorlaufs, index.html laedt die Datei beim Oeffnen neu.
# False = Kill-Switch: Der Bereich verschwindet beim naechsten Lauf. Sofort: RECHERCHE_BAND in index.html.
RECHERCHE_BAND = True
_RB_ANZAHL = 4
_RB_BILD = "https://dscampy.github.io/ki_news_media/"
# Die 1600er loescht medien_aufraeumen.py nach BILDER_GROSS_TAGE (60). Rueckt eine alte, erweiterte Recherche nach
# vorn, faellt das Bild auf das 640er zurueck, fehlt auch das, verschwindet der Bildkasten. Gleicher Text im Skript.
_RB_FEHLER = "if(this.srcset){this.removeAttribute('srcset')}else{this.parentNode.hidden=true}"
# Fall-Kasten (11.12.26, Plan Recherche-Faelle, Verknuepfung): Laeuft ein Fall (fall/index.json von fall_automat.py,
# juengste Meldung hoechstens _RB_FALL_TAGE alt), zeigt die grosse Karte des Bands den Fall statt der neuesten
# Recherche und fuehrt zur Fall-Seite. Rechts stehen dann die Recherchen ohne das neueste Kapitel. fall_automat.py
# laeuft nach diesem Skript, das HTML zeigt darum den Fall-Stand des Vorlaufs, index.html laedt die Datei neu.
# False = Kill-Switch, das Band zeigt wieder die neueste Recherche gross. Sofort: FALL_KASTEN in index.html.
RECHERCHE_FALL = True
_RB_FALL_TAGE = 7
_RB_FALL_SEITE = re.compile(r"/fall/[a-z0-9-]+\.html")


def _rb_zeit(iso):
    try:
        d = datetime.fromisoformat(str(iso or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _rb_aktualisiert(a):
    erst, letzt = _rb_zeit(a.get("erst")), _rb_zeit(a.get("letzt"))
    return bool(erst and letzt and letzt - erst > timedelta(minutes=30))


def _rb_marke(a, jetzt):
    """Pendant: marke() im Recherche-Band-Skript in index.html."""
    letzt = _rb_zeit(a.get("letzt"))
    if not letzt or not (timedelta(hours=-1) <= jetzt - letzt < timedelta(hours=24)):
        return ""
    return "Aktualisiert" if _rb_aktualisiert(a) else "Neu"


def _rb_zeittext(a):
    """Pendant: zeittext() im Recherche-Band-Skript in index.html."""
    letzt = _rb_zeit(a.get("letzt"))
    if not letzt:
        return ""
    t = letzt.astimezone(BERLIN).strftime("%d.%m.%Y, %H:%M")
    return ("aktualisiert " + t) if _rb_aktualisiert(a) else t


def _rb_fall_zuletzt(f):
    """Juengste Meldung des Falls, sonst Stand des neuesten Kapitels. Pendant: fallZuletzt() im Skript."""
    k = f.get("neuestes_kapitel") if isinstance(f.get("neuestes_kapitel"), dict) else {}
    return _rb_zeit(f.get("zuletzt_neu")) or _rb_zeit(k.get("stand"))


def _rb_fall(base_dir, jetzt):
    """Der Fall mit der juengsten Meldung aus fall/index.json, wenn die hoechstens _RB_FALL_TAGE alt ist, sonst None.
    Pendant: fall() im Recherche-Band-Skript in index.html."""
    if not RECHERCHE_FALL:
        return None
    try:
        daten = json.loads((Path(base_dir) / "fall" / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    beste, beste_zeit = None, None
    for f in (daten.get("faelle") or []) if isinstance(daten, dict) else []:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not f["name"].strip():
            continue
        if not _RB_FALL_SEITE.fullmatch(str(f.get("seite") or "")):
            continue
        z = _rb_fall_zuletzt(f)
        if not z or jetzt - z >= timedelta(days=_RB_FALL_TAGE):
            continue
        if beste_zeit is None or z > beste_zeit:
            beste, beste_zeit = f, z
    return beste


def _rb_zahl(v):
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _ssr_recherche_block(base_dir, jetzt=None):
    """Recherche-Band (RECHERCHE_BAND). Pendant: bauen() im Recherche-Band-Skript in index.html,
    immer zusammen aendern. Ohne Daten bleibt ein leerer, versteckter Bereich stehen, den das Skript fuellt."""
    kopf, fuss = "<!-- SSR:RECHERCHE:START -->\n", "\n    <!-- SSR:RECHERCHE:END -->"
    if not RECHERCHE_BAND:
        return kopf + "    <!-- Recherche-Band aus (RECHERCHE_BAND in ki_news.py) -->" + fuss
    jetzt = jetzt or datetime.now(timezone.utc)
    try:
        daten = json.loads((Path(base_dir) / "recherche" / "startseite.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        daten = {}
    artikel = []
    for a in (daten.get("artikel") or []) if isinstance(daten, dict) else []:
        if not isinstance(a, dict):
            continue
        pfad, bild = str(a.get("pfad") or ""), str(a.get("bild") or "")
        if pfad.startswith("/recherche/") and pfad.endswith(".html") and a.get("titel"):
            artikel.append(dict(a, pfad=pfad, bild=bild if bild.startswith(_RB_BILD) else ""))
    artikel = artikel[:_RB_ANZAHL]
    fall = _rb_fall(base_dir, jetzt)
    leer = '    <section id="kn-recherche" class="rb" aria-labelledby="rb-titel" hidden></section>'
    if not artikel and not fall:
        return kopf + leer + fuss
    e = lambda t: _html.escape(str(t or ""), quote=True)

    def meta(a, wort):
        m = _rb_marke(a, jetzt)
        q = int(a.get("quellen") or 0)
        return ('<span class="rb-meta">'
                + (f'<span class="rb-marke{" rb-marke-akt" if m == "Aktualisiert" else ""}">{m}</span>' if m else "")
                + f'<span>{e(wort)} · {q} {"Quelle" if q == 1 else "Quellen"}</span></span>')

    def grossbild(b):
        return (f'<span class="rb-bild"><img src="{e(b.replace("/bilder/1600/", "/bilder/640/"))}" '
                f'srcset="{e(b.replace("/bilder/1600/", "/bilder/640/"))} 640w, {e(b)} 1600w" '
                'sizes="(max-width: 1099px) 100vw, 58vw" alt="" loading="lazy" decoding="async" '
                f'onerror="{_RB_FEHLER}"></span>' if b else "")

    if fall:
        # Pendant: fallKarte() im Skript
        k = fall.get("neuestes_kapitel") if isinstance(fall.get("neuestes_kapitel"), dict) else {}
        b = str(k.get("bild") or "")
        b = b if b.startswith(_RB_BILD) else ""
        z = _rb_fall_zuletzt(fall)
        m = "Aktualisiert" if z and timedelta(hours=-1) <= jetzt - z < timedelta(hours=24) else ""
        n_kap = _rb_zahl(fall.get("anzahl_kapitel"))
        # alle Meldungen, auch die mit "auch bei" gebuendelten (PR 212), aeltere Dateien kennen nur anzahl_ereignisse
        n_ev = _rb_zahl(fall.get("anzahl_meldungen") or fall.get("anzahl_ereignisse"))
        zuletzt = _rb_zeit(fall.get("zuletzt_neu"))
        fuss_teile = ([f"{n_ev} {'Meldung' if n_ev == 1 else 'Meldungen'}"] if n_ev else []) + (
            ["zuletzt neu " + zuletzt.astimezone(BERLIN).strftime("%d.%m.%Y, %H:%M")] if zuletzt else [])
        beschreibung = fall.get("beschreibung") if isinstance(fall.get("beschreibung"), str) else ""
        kap_titel = k.get("titel") if isinstance(k.get("titel"), str) else ""
        gross = (f'<a class="rb-gross rb-fall" href="{e(fall["seite"])}">' + grossbild(b)
                 + '<span class="rb-gross-text"><span class="rb-meta">'
                 + (f'<span class="rb-marke rb-marke-akt">{m}</span>' if m else "")
                 + '<span>Laufender Fall' + (f' · {n_kap} Kapitel' if n_kap else "") + '</span></span>'
                 + f'<h3 class="rb-h">{e(fall["name"].strip())}</h3>'
                 + (f'<span class="rb-anriss">{e(beschreibung)}</span>' if beschreibung else "")
                 + (f'<span class="rb-kapitel"><b>Neuestes Kapitel:</b> {e(kap_titel)}</span>' if kap_titel else "")
                 + f'<span class="rb-fuss"><span class="rb-zeit">{e(" · ".join(fuss_teile))}</span>'
                 + '<span class="rb-knopf">Zum Fall ›</span></span></span></a>')
        rest = [a for a in artikel if a["pfad"] != k.get("pfad")][:_RB_ANZAHL - 1]
    else:
        g = artikel[0]
        gross = (f'<a class="rb-gross" href="{e(g["pfad"])}">' + grossbild(g["bild"])
                 + '<span class="rb-gross-text">' + meta(g, "Eigene Recherche")
                 + f'<h3 class="rb-h">{e(g["titel"])}</h3>'
                 + (f'<span class="rb-anriss">{e(g.get("anriss"))}</span>' if g.get("anriss") else "")
                 + f'<span class="rb-fuss"><span class="rb-zeit">{e(_rb_zeittext(g))}</span>'
                 + '<span class="rb-knopf">Zur Recherche ›</span></span></span></a>')
        rest = artikel[1:]
    karten = []
    for a in rest:
        b = a["bild"]
        karten.append(
            f'<a class="rb-karte" href="{e(a["pfad"])}">'
            + (f'<span class="rb-mini"><img src="{e(b.replace("/bilder/1600/", "/bilder/640/"))}" alt="" '
               f'loading="lazy" decoding="async" onerror="{_RB_FEHLER}"></span>' if b else "")
            + '<span class="rb-karte-text">' + meta(a, "Recherche")
            + f'<h3 class="rb-h">{e(a["titel"])}</h3>'
            + f'<span class="rb-zeit">{e(_rb_zeittext(a))}</span></span></a>')
    stand = daten.get("stand") if isinstance(daten, dict) else ""
    return (kopf
            + f'    <section id="kn-recherche" class="rb" aria-labelledby="rb-titel" data-rb-stand="{e(stand)}">'
            + '<div class="rb-kopf"><div><p class="rb-kicker">Recherche</p>'
            + '<h2 class="rb-titel" id="rb-titel">Was wir nachrecherchiert haben</h2>'
            + '<p class="rb-text">Hintergrund zu Nachrichten, über die mehrere Medien berichten. '
            + 'Jeder Text nennt seine Quellen.</p></div>'
            + '<a class="rb-alle" href="/recherche/">Alle Recherchen ›</a></div>'
            + '<div class="rb-raster">' + gross
            + ('<div class="rb-liste">' + "".join(karten) + '</div>' if karten else "")
            + '</div></section>' + fuss)


def _ssr_artikel_block(base_dir):
    """Rubrik "Neueste Analysen" (25.09.26, F1): die jüngsten eigenen Artikel aus
    artikel/artikel-index.json als Kacheln auf der Startseite - bis heute verlinkte
    index.html keinen einzigen eigenen Artikel. Bild = og:image des Artikels."""
    base = Path(base_dir)
    idx = json.loads((base / "artikel" / "artikel-index.json").read_text(encoding="utf-8"))
    idx = sorted([a for a in idx if isinstance(a, dict) and a.get("slug")],
                 key=lambda a: a.get("datum", ""), reverse=True)[:ARTIKEL_AUF_STARTSEITE]
    kacheln = []
    for a in idx:
        pfad = base / "artikel" / (a["slug"] + ".html")
        if not pfad.exists():
            continue
        kopf = pfad.read_text(encoding="utf-8")[:20000]
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', kopf)
        bild = m.group(1) if m else ""
        if bild.startswith("https://ki-news.live/"):
            bild = bild[len("https://ki-news.live/"):]
        try:
            datum = datetime.strptime(a.get("datum", ""), "%Y-%m-%d").strftime("%d.%m.%Y")
        except ValueError:
            datum = ""
        tag = (a.get("tags") or ["Analyse"])[0]
        e = lambda t: _html.escape(str(t or ""), quote=True)
        kacheln.append(
            f'<a href="artikel/{e(a["slug"])}.html" class="ki-card ki-border border flex flex-col h-full" '
            'style="overflow:hidden;text-decoration:none;border-radius:12px">'
            + (f'<div style="position:relative;padding-top:52.5%;overflow:hidden;border-bottom:1px solid var(--hairline,#2f3336)">'
               f'<img src="{e(bild)}" alt="" loading="lazy" style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover"></div>'
               if bild else "")
            + '<div style="padding:16px;display:flex;flex-direction:column;gap:8px;flex:1">'
            f'<span style="font-family:monospace;font-size:10px;letter-spacing:.14em;text-transform:uppercase;color:var(--accent,#00d4ff)">{e(tag)}</span>'
            f'<h4 class="ki-main" style="font-family:\'Space Grotesk\',sans-serif;font-size:18px;font-weight:700;line-height:1.25;margin:0">{e(a.get("titel"))}</h4>'
            f'<p class="ki-muted" style="font-size:13px;line-height:1.5;margin:0;flex:1">{e(a.get("desc"))}</p>'
            f'<span class="ki-faint" style="font-family:monospace;font-size:11px">{e(datum)}'
            + (f' · {int(a["lesezeit"])} Min.' if str(a.get("lesezeit", "")).isdigit() else "")
            + '</span></div></a>')
    if not kacheln:
        return ""
    return ("<!-- SSR:ARTIKEL:START -->\n"
            '    <section class="mt-12" aria-labelledby="neueste-analysen">\n'
            '      <div class="mb-6 flex items-center justify-between gap-3 flex-wrap">\n'
            '        <h3 id="neueste-analysen" class="ki-main font-bold" style="font-family:\'Space Grotesk\',sans-serif;font-size:24px">Neueste Analysen</h3>\n'
            '        <a href="artikel.html" class="text-xs font-mono" style="color:var(--accent,#00d4ff);text-decoration:none">alle Artikel &rarr;</a>\n'
            '      </div>\n'
            '      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-gutter">\n        '
            + "\n        ".join(kacheln) +
            "\n      </div>\n    </section>\n    <!-- SSR:ARTIKEL:END -->")


_PH_COUNT = 29      # Pendant: PH_COUNT in index.html


def _ssr_thumb(n):
    """Vorschaubild der Kachel wie cardThumb() in index.html (25.09.26, D6).
    Bisher fehlte es in der vorgerenderten Kachel ganz - beim ersten Paint war
    oben eine leere Zone, das Bild kam erst mit JS. Gleicher Platzhalter-Hash
    wie phFor() (djb2-xor ueber UTF-16-Einheiten), damit das Bild beim
    JS-Rendern nicht wechselt. Immer zusammen mit cardThumb() aendern!"""
    key = str(n.get("link") or n.get("title") or "")
    h = 5381
    b = key.encode("utf-16-le")
    for i in range(0, len(b), 2):
        h = ((h * 33) ^ (b[i] | (b[i + 1] << 8))) & 0xFFFFFFFF
    ph = "assets/ph/ph-%02d.jpg" % (h % _PH_COUNT + 1)
    bild = n.get("image") or ""
    src = _html.escape(bild or ph, quote=True)
    onerr = ("this.onerror=function(){this.parentNode.style.display='none'};this.src='%s'" % ph
             if bild else "this.parentNode.style.display='none'")
    return ('<div class="ki-card-thumb" style="margin:-16px -16px 14px;position:relative;padding-top:52%;'
            'overflow:hidden;border-bottom:1px solid var(--hairline,#2f3336)">'
            f'<img src="{src}" alt="" loading="lazy" referrerpolicy="no-referrer" '
            f'onerror="{_html.escape(onerr, quote=True)}" '
            'style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover"></div>')


def _ssr_card(n):
    c = _html.escape(n.get("color") or "#1d9bf0", quote=True)
    src = _html.escape(n.get("source") or "")
    date = _ssr_fmt_date(n.get("date") or n.get("first_seen") or "")
    date_html = (
        f'<span class="text-[11px] font-mono ki-faint">· {date}</span>' if date else ""
    )
    score = n.get("score")
    score_html = (
        f'<span class="text-[10px] font-mono ki-faint" title="Score">{round(score)}</span>'
        if score else ""
    )
    return (
        # noreferrer am 22.08.26 ergaenzt, damit diese Kachel exakt dasselbe rel
        # setzt wie renderCard() in index.html -- die beiden erzeugen dieselbe
        # Kachel, einmal vorgerendert und einmal im Browser.
        # Meldungsseite (28.10.26): mit "seite" bleibt der Leser auf ki-news.live,
        # sonst wie bisher die Originalquelle im neuen Tab. renderCard() macht dasselbe.
        (f'<a href="{_html.escape(n["seite"], quote=True)}" ' if n.get("seite") else
         f'<a href="{_html.escape(n.get("link") or "#", quote=True)}" target="_blank" rel="noopener noreferrer" ')
        + f'class="ki-card ki-border border p-4 flex flex-col h-full transition-all">'
        f'{_card_bg_svg(n)}'
        f'<div class="card-scrim"></div>'
        f'<div class="card-content flex flex-col h-full">'
        f'{_ssr_thumb(n)}'
        f'<div class="flex items-center justify-between mb-4">'
        f'<span class="text-white px-2 py-0.5 font-source-tag text-source-tag rounded-sm uppercase" '
        f'style="background:{c}">{src}</span>'
        f'</div>'
        # Bottom-Anchor (04.07.26): margin-top:auto schiebt Titel+Text+Footer an
        # den Kachel-Boden, oben bleibt freie Zone fuer die Karten-/Flaggen-Deko
        # (Kacheln einer Grid-Reihe sind gleich hoch, Inhalte unterschiedlich).
        # flex-grow am <p> musste dafuer weg (frisst sonst den freien Raum).
        # Pendant in index.html renderCard() - immer zusammen aendern!
        f'<h4 class="font-headline-md ki-main mb-2 leading-snug" '
        f"style=\"font-family:'Space Grotesk',sans-serif;margin-top:auto\">{_html.escape(n.get('title') or '')}</h4>"
        f'<p class="text-on-surface-variant font-body-sm text-body-sm mb-6">'
        f"{_html.escape(n.get('summary') or '')}</p>"
        f"{_ssr_auch_bei(n)}"
        f'<div class="pt-4 ki-border border-t flex items-center justify-between">'
        f'<span class="text-[11px] font-mono uppercase" style="color:{c}">{src}</span>'
        f'<div style="display:flex;align-items:center;gap:6px">{date_html}{score_html}</div>'
        f'</div>'
        f'</div>'
        f'</a>'
    )


def _morgenlage_jev_gleich(titel, vergleich, jev, art):
    """Erster Titel aus `vergleich`, den Jev als dasselbe Ereignis wie `titel` sieht, sonst None.
    Gefragt wird nur bei mindestens einem gemeinsamen Eigennamen (entities.json, ohne
    Entitaet seltene grossgeschriebene Woerter, s. _jev_namen)."""
    if not MORGENLAGE_JEV_AKTIV or not jev["key"] or not vergleich:
        return None
    ent = _jev_namen(titel)
    if not ent:
        return None
    for v in vergleich:
        if not (ent & _jev_namen(v)):
            continue
        if jev["aufrufe"] >= MORGENLAGE_JEV_MAX:
            return None
        jev["aufrufe"] += 1
        try:
            p = _jev_gleich(titel, v, jev["key"])
        except Exception as e:
            logger.info("Morgenlage Jev: Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
            continue
        if p >= MORGENLAGE_JEV_SCHWELLE:
            jev["treffer"] += 1
            print(f"[MORGENLAGE-JEV {art} p={p:.2f}] {titel[:60]!r} ~ {v[:60]!r}")
            logger.info("Morgenlage Jev %s p=%.2f: %r ~ %r", art, p, titel[:80], v[:80])
            return v
    return None


def _tagesbriefing(news_list, base_dir, heute, stand):
    """Morgenlage des Tages: einmal pro Tag gesetzt, danach unveraendert.

    Liest die news.json des VORIGEN Laufs. Steht dort schon ein Briefing mit dem
    heutigen Datum, wird es unveraendert durchgereicht - sonst wuerde jeder der
    vier Tageslaeufe die Morgenlage ueberschreiben und der Sinn waere weg.
    """
    alt = {}
    try:
        p = Path(base_dir) / "news.json"
        if p.exists():
            alt = (json.loads(p.read_text(encoding="utf-8")) or {}).get("briefing") or {}
            if alt.get("datum") == heute and alt.get("stories"):
                return alt
    except Exception as e:
        logger.debug("Morgenlage: alte news.json nicht lesbar (%s)", e)

    # Nur Neues (20.10.26): "alt" ist hier die Morgenlage des Vortags. Bekannt ist eine
    # Meldung mit demselben Link, eine Titel-Dublette davon (gleiche Schranke wie unten)
    # oder eine, die vor gestern zuerst gesehen wurde. Bekannte kommen erst ganz hinten
    # dran und nur, solange weniger als MORGENLAGE_NUR_NEUES_MIN Plaetze belegt sind.
    # story_id taugt hier nicht: sie wird in jedem Lauf neu vergeben (s000, s001, ...).
    try:
        gestern = (datetime.strptime(heute, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    except Exception:
        gestern = ""
    alt_links = {s.get("link") for s in (alt.get("stories") or []) if s.get("link")}
    alt_titel = [s.get("title", "") for s in (alt.get("stories") or []) if s.get("title")]
    # Andere Fassungen derselben Geschichte: Clustergefaehrten (gleiche story_id IN DIESEM
    # Lauf) einer Meldung, deren Link gestern schon in der Morgenlage stand.
    alt_sids = {(n.get("story_id") or "").strip() for n in news_list
                if n.get("link") in alt_links} - {""}

    def _schon_bekannt(n):
        if not MORGENLAGE_NUR_NEUES:
            return False
        if n.get("link") in alt_links or (n.get("story_id") or "").strip() in alt_sids:
            return True
        fs = (n.get("first_seen") or "")[:10]
        if gestern and fs and fs < gestern:
            return True
        t = n.get("title", "") or ""
        return any(_ist_dublette(t, a, _BRIEFING_MIN_SIM) for a in alt_titel)

    # Entdopplung (10.09.26): vorher waren es stumpf die Top-5 nach Score - am
    # 10.09. standen dadurch VIER Meldungen desselben Clusters s001 (TechCrunch,
    # Bloomberg, WSJ, FT zum Anthropic-Ruecktritt) in der Morgenlage, am 09.09.
    # viermal dieselbe Meta-Agenten-Meldung. Zwei Stufen:
    #   1. story_id -- greift, wenn cluster_news() die Meldung erkannt hat
    #      (Fall 10.09.), es bleibt der bestbewertete Vertreter stehen.
    #   2. Titel-Schlagwoerter -- greift, wenn das Clustering die Verbindung
    #      verpasst hat (Fall 09.09.: s000 und s002 waren beide "Meta stellt
    #      KI-Agenten vor"). Dieselbe Schranke wie im Clustering (MIN_SHARED=2).
    # Die Morgenlage ist mit BRIEFING_MAX=5 der engste Platz der Seite - hier ist
    # eine zu strenge Entdopplung billiger als eine Zeile mit einer Meldung drin.
    top, gesehen_ids, gesehen_kw, gesehen_titel = [], set(), [], []
    jev = {"key": os.environ.get("TYPESAFE_API_KEY", "").strip(), "aufrufe": 0, "treffer": 0}
    spaeter = []   # per Jev als "gestern schon da" erkannt
    gestern_sids = set()   # deren story_id: Clustergefaehrten gelten ohne neue Abfrage auch als gestern
    sortiert = sorted(news_list, key=lambda n: -(n.get("score") or 0))
    bekannt = {id(n) for n in sortiert if _schon_bekannt(n)}
    for n in ([n for n in sortiert if id(n) not in bekannt]
              + [n for n in sortiert if id(n) in bekannt]):
        if id(n) in bekannt and len(top) >= MORGENLAGE_NUR_NEUES_MIN:
            continue
        sid = (n.get("story_id") or "").strip()
        if sid and sid in gesehen_ids:
            continue
        if sid and sid in gestern_sids:
            spaeter.append(n)
            continue
        kw = _title_keywords(n.get("title", "") or "")
        if any(len(kw & frueher) >= 2 for frueher in gesehen_kw):
            continue
        # Stufe 3: Ereignis-Erkenner. Faengt die Faelle, in denen sich zwei
        # Fassungen nicht einmal zwei Schlagwoerter teilen -- am 10.09. etwa
        # "Anthropic-Forscher kuendigt und warnt ..." (TechCrunch) gegen
        # "Ruecktritt eines Anthropic-Forschers loest ... aus" (SiliconAngle):
        # gemeinsam ist nur "anthropic", weil "Forscher" und "Forschers" zwei
        # verschiedene Tokens sind.
        titel = n.get("title", "") or ""
        if any(_ist_dublette(titel, t, _BRIEFING_MIN_SIM) for t in gesehen_titel):
            continue
        # Stufe 4 (21.10.26): Jev, wenn ein Eigenname geteilt wird (s. MORGENLAGE_JEV_AKTIV)
        if _morgenlage_jev_gleich(titel, gesehen_titel, jev, "gewaehlt"):
            continue
        if (MORGENLAGE_NUR_NEUES and id(n) not in bekannt
                and _morgenlage_jev_gleich(titel, alt_titel, jev, "gestern")):
            spaeter.append(n)
            if sid:
                gestern_sids.add(sid)
            continue
        top.append(n)
        if sid:
            gesehen_ids.add(sid)
        gesehen_kw.append(kw)
        gesehen_titel.append(titel)
        if len(top) >= BRIEFING_MAX:
            break
    for n in spaeter:
        if len(top) >= MORGENLAGE_NUR_NEUES_MIN:
            break
        top.append(n)
    if MORGENLAGE_NUR_NEUES:
        logger.info("Morgenlage nur Neues: %d bekannte Meldungen zurueckgestellt, %d davon aufgefuellt",
                    len(bekannt), sum(id(n) in bekannt for n in top))
    if jev["aufrufe"]:
        print(f"Morgenlage Jev: {jev['aufrufe']} Abfragen, {jev['treffer']} gleiche Ereignisse, "
              f"{len(spaeter)} als 'gestern schon da' zurueckgestellt")
        logger.info("Morgenlage Jev: %d Abfragen, %d Treffer, %d zurueckgestellt",
                    jev["aufrufe"], jev["treffer"], len(spaeter))
    logger.info("Morgenlage fuer %s gesetzt: %d Storys aus %d Artikeln (Stand %s)",
                heute, len(top), len(news_list), stand)
    return {
        "datum": heute,
        "stand": stand,
        "stories": [
            {
                "title":    n.get("title", ""),
                "link":     n.get("link", ""),
                "source":   n.get("source", ""),
                "label":    n.get("label", ""),
                "score":    n.get("score", 0),
                "story_id": n.get("story_id", ""),
            }
            for n in top
        ],
    }


def _ssr_briefing_block(briefing):
    """Die Morgenlage als schmale Zeile ueber dem News-Grid."""
    stories = (briefing or {}).get("stories") or []
    if not stories:
        return ("<!-- SSR:BRIEFING:START -->\n"
                "      <!-- SSR:BRIEFING:END -->")
    uhrzeit = (briefing.get("stand") or "").split(" ")[-1]
    # INLINE-STYLES, keine Tailwind-Klassen (Fund 10.09.26): assets/ki-tw.css ist
    # ein ausgeduennter Build. overflow-x-auto, whitespace-nowrap, shrink-0 und
    # border-y stehen dort NICHT drin (nachgezaehlt: 0 Treffer je Klasse). Die
    # Zeile hat deshalb nicht in sich gescrollt, sondern die ganze Seite auf 623 px
    # aufgeblasen (Viewport 375 px). Auf dem Handy laesst sich die Seite seitlich
    # schieben, und alles mit position:fixed - Navigation und Artikel-Overlay -
    # steht dann verschoben und rechts abgeschnitten da. Der Rest des SSR-Codes
    # arbeitet aus genau diesem Grund ebenfalls mit style="...".
    # LAUFBAND statt statischer Zeile (10.09.26). Am 09.09. war das bewusst
    # anders entschieden ("ein bewegtes Band zeigt immer nur einen Eintrag").
    # Daniel hat es am 10.09. am fertigen Ergebnis gesehen und umentschieden:
    # von fuenf Eintraegen waren auf dem Handy zwei zu sehen, der Rest lag
    # hinter einer Wischgeste, die niemand vermutet. Sichtbar schlaegt statisch.
    #
    # Umsetzung ohne JavaScript: der Rahmen schneidet ab, das Band laeuft per
    # CSS-Transform. Die Eintraege stehen ZWEIMAL im Band, die zweite Haelfte
    # aria-hidden - so springt der Uebergang bei translateX(-50%) nicht.
    # Vorlesen und Suchmaschinen sehen die Eintraege trotzdem genau einmal.
    # Anhalten bei Maus und Tastatur-Fokus; wer im System "weniger Bewegung"
    # gesetzt hat, bekommt die alte, von Hand scrollbare Zeile.
    # Tempo: rund 55 Pixel je Sekunde. Bei 7 s je Eintrag waren es 82 - eine
    # Schlagzeile war dann in 6 s durchgelaufen, zu schnell zum Mitlesen.
    dauer = max(30, 10 * len(stories))
    style_rahmen = (
        "display:flex;align-items:center;gap:12px;margin-bottom:24px;padding:8px 0;"
        "border-top:1px solid var(--hairline,#2f3336);"
        "border-bottom:1px solid var(--hairline,#2f3336);"
        "overflow:hidden;white-space:nowrap;font-size:14px;"
    )
    style_label = ("flex:0 0 auto;font-family:monospace;font-size:11px;text-transform:uppercase;"
                   "letter-spacing:0.14em;color:var(--muted,#8b98a5);")
    eintraege = []
    for i, s in enumerate(stories, 1):
        titel = _html.escape((s.get("title") or "")[:90])
        ziel = _deep_link(s.get("link") or "") if s.get("link") else "#"
        link = _html.escape(ziel, quote=True)
        eintraege.append(
            f'<a href="{link}" style="flex:0 0 auto;text-decoration:none;color:inherit;">'
            f'<span style="color:var(--muted,#8b98a5);">{i}.</span> {titel}</a>'
        )
    band = "".join(eintraege)
    kopie = band.replace('<a href=', '<a aria-hidden="true" tabindex="-1" href=')
    teile = [
        "<!-- SSR:BRIEFING:START -->",
        "      <style>",
        "        @keyframes kiMorgenlage{from{transform:translateX(0)}to{transform:translateX(-50%)}}",
        "        .ki-morgenlage-band{display:flex;gap:12px;flex:0 0 auto;"
        f"animation:kiMorgenlage {dauer}s linear infinite;will-change:transform;}}",
        "        .ki-morgenlage-rahmen:hover .ki-morgenlage-band,",
        "        .ki-morgenlage-rahmen:focus-within .ki-morgenlage-band{animation-play-state:paused}",
        "        @media (prefers-reduced-motion:reduce){",
        "          .ki-morgenlage-band{animation:none}",
        "          .ki-morgenlage-rahmen{overflow-x:auto}",
        "          .ki-morgenlage-band a[aria-hidden]{display:none}",
        "        }",
        "      </style>",
        f'      <div class="ki-morgenlage-rahmen" style="{style_rahmen}" aria-label="Morgenlage">',
        f'        <span style="{style_label}">Morgenlage {_html.escape(uhrzeit)}</span>',
        f'        <div class="ki-morgenlage-band">{band}{kopie}</div>',
    ]
    teile.append("      </div>")
    teile.append("      <!-- SSR:BRIEFING:END -->")
    return "\n".join(teile)


SCHLAGZEILEN_LEISTE = 8
SCHLAGZEILEN_AB = 3   # die ersten drei Storys stehen schon als Aufmacher und Seitenkarten da

# Top-Plaetze der Startseite (16.11.26, Daniel): Die Nvidia-Huang-Affaere belegte am 16.11. um
# 06 UTC alle 5 Plaetze. Die Regel "eine Meldung je Linie" in index.html griff nicht, weil die
# Affaere auf sechs Linien verteilt ist und zwei der Meldungen gar keine Linie hatten.
# Neu: hoechstens TOP_JE_ANBIETER Top-Plaetze je Anbieter aus entities.json. Modelle und Produkte
# zaehlen fuer ihren Anbieter (Claude fuer Anthropic). Gepinnte Meldungen zaehlen mit und bleiben.
# ki_news.py schreibt je Meldung das Feld "anbieter" und die Grenze als "top_je_anbieter" in
# news.json, index.html waehlt danach aus. Im News-Raster darunter bleiben alle Meldungen stehen.
# Gemessen an 20 Laeufen (14.11. 09 UTC bis 16.11. 06 UTC): 14 Mal aendert sich die Auswahl,
# jedes Mal fallen 1 bis 3 Nvidia-Meldungen heraus. Kill-Switch: TOP_JE_ANBIETER = 0.
TOP_JE_ANBIETER = 2
TOP_PLAETZE = 5       # wie index.html (Aufmacher plus Karussell)

# Fokus-Abstand (23.11.26, Daniel: "#fokus 1 und 5 sind die selben meldungen"). Reuters und Digg
# meldeten beide den OpenAI-Chefwissenschaftler mit KI-Grenzen. Die Gruppenpruefung sah im Titel
# p=0,78 (gleich), im Kurztext 0,49. Im Modus "scharf" entscheidet der Kurztext, also blieben es
# zwei Storys, und beide standen oben. Der Titel allein reicht fuers Zusammenlegen nicht: Seit
# 17.11. gab es 7 solche Paare, 3 davon waren andere Ereignisse (Nasdaq-Futures zum Boersengang,
# Moskovitz, Asien-Aktien nach Nvidia). Neu: Bei solchen Paaren (Titel >= CLUSTER_JEV_SCHWELLE,
# Kurztext darunter) tragen beide Storys das Feld "fokus_nah" mit der story_id der anderen.
# _top_auswahl() und index.html nehmen dann nur die staerkere auf die Top-Plaetze, die naechste
# Story rueckt nach. Liste, Cluster und Karten bleiben unveraendert. Kill-Switch: FOKUS_NAH = False.
FOKUS_NAH = True
_FOKUS_NAH_PAARE = []   # (link_a, link_b) aus _jev_cluster_schatten(), je Lauf neu

# Scampy-Post fuer jeden Top-Platz (17.11.26). Posts entstanden nur fuer pick_top_news(). Die Top-Plaetze
# der Startseite waehlt aber _top_auswahl() erst am Ende, nach Cluster-Jev, Dubletten, Linien und
# Anbieter-Grenze. Gemessen 14.11. 16 UTC bis 17.11. 14 UTC: 25 von 145 Top-Plaetzen ohne Post (heute 10
# von 30). 14 davon hatten einen Post im Cache, der nur nicht exportiert wurde (Export nahm die 15
# Meldungen mit dem hoechsten Score, die Huang-Dubletten fuellten sie). 11 zeigten eine andere Meldung
# derselben Story als die, fuer die der Post geschrieben war. Neu: am Ende fehlende Posts fuer die
# Top-Plaetze nachschreiben (gleicher Prompt, gleiche Pruefungen) und alle Top-Plaetze exportieren.
# Telegram bleibt unveraendert (nur pick_top_news). Kill-Switch: POSTS_FUER_TOP_PLAETZE = False.
POSTS_FUER_TOP_PLAETZE = True

# Aufmacher-Wechsel (16.11.26, Daniel): Die China-Meldung "US-Labor ... Blackwell" stand am 15.11.
# acht Laeufe am Stueck als Aufmacher oben. Neu: Ist dieselbe Story seit AUFMACHER_WECHSEL_LAEUFE
# Laeufen der Aufmacher und hat die zweite Story mindestens AUFMACHER_WECHSEL_ANTEIL ihrer Punkte,
# tauschen die beiden den Platz. Die alte Story bleibt als erste Seitenkarte sichtbar. Punkte,
# Karten und News-Raster bleiben unveraendert. Gepinnte Meldungen gehen immer vor.
# "Dieselbe Story" heisst: mindestens ein gemeinsamer Link (story_id gilt nur fuer einen Lauf).
# Gemessen an 69 Laeufen (10.11. 01 UTC bis 16.11. 19 UTC): 5 Wechsel, davon 3 bei der China-Story.
# ki_news.py schreibt den Verlauf und den Link der pausierten Meldung in news.json, index.html
# tauscht danach. Kill-Switch: AUFMACHER_WECHSEL_LAEUFE = 0.
AUFMACHER_WECHSEL_LAEUFE = 3
AUFMACHER_WECHSEL_ANTEIL = 0.6
AUFMACHER_VERLAUF_MAX = 6

# Score-Fallschirm (17.11.26, Daniel): Grosse Storys stuerzten zwischen zwei Laeufen ab, weil ihr
# Cluster zerfiel oder das LLM sie neu und niedriger bewertete. "Jensen Huang tritt als NVIDIA-CEO
# zurueck" hatte 97 Punkte, im Lauf danach 29. Die 200-Blackwell-Regel hatte 69, dann 8, 54, 23.
# Gemessen an 72 Laeufen (10.11. 01 UTC bis 17.11. 04 UTC): 44 von 328 Top-5-Meldungen fielen im
# naechsten Lauf um 25 Punkte oder mehr. Neu: Der base_score einer Meldung (ohne Pin-Bonus) faellt
# je Lauf hoechstens um SCORE_FALLSCHIRM Punkte. Nach oben bleibt alles frei. Anders als die
# History-Heilung vor dem 13.07. friert nichts ein, der Wert sinkt weiter, nur langsamer.
# Der Wert gilt je Link und nicht je Story. Je Story wuerde eine lose angehaengte Meldung den Wert
# der grossen Story erben ("Hillary Clinton kritisiert US-Beamte" haette am 13.11. die 82 Punkte
# des Huang-Ruecktritts bekommen). ki_news.py merkt sich die Werte als "fallschirm" in news.json.
# Simuliert an denselben Laeufen: Abstuerze 46 -> 0, Aufmacher-Wechsel 47 -> 46.
# Kill-Switch: SCORE_FALLSCHIRM = 0.
SCORE_FALLSCHIRM = 15
_FALLSCHIRM_VOR = {}   # Link-Pruefsumme -> base_score ohne Pin-Bonus aus dem vorigen Lauf


def _fallschirm_schluessel(link):
    import hashlib
    return hashlib.sha1((link or "").encode("utf-8")).hexdigest()[:12]


def _fallschirm(link, wert):
    """Untergrenze aus dem vorigen Lauf, siehe SCORE_FALLSCHIRM. Ohne Vorwert bleibt der Wert."""
    if not SCORE_FALLSCHIRM or not link or not _FALLSCHIRM_VOR:
        return wert
    vor = _FALLSCHIRM_VOR.get(_fallschirm_schluessel(link))
    if vor is None:
        return wert
    return max(wert, vor - SCORE_FALLSCHIRM)


def _fallschirm_vor_laden(nj_pfad):
    """Liest die Werte des vorigen Laufs aus news.json. Nie blockierend."""
    _FALLSCHIRM_VOR.clear()
    if not SCORE_FALLSCHIRM:
        return
    try:
        if nj_pfad.exists():
            werte = (json.loads(nj_pfad.read_text(encoding="utf-8")) or {}).get("fallschirm") or {}
            _FALLSCHIRM_VOR.update({k: int(v) for k, v in werte.items()
                                    if isinstance(k, str) and isinstance(v, (int, float))})
        logger.info("Score-Fallschirm: %d Werte aus dem vorigen Lauf", len(_FALLSCHIRM_VOR))
    except Exception as e:
        _FALLSCHIRM_VOR.clear()
        logger.warning("Score-Fallschirm ohne Vorwerte (Pipeline unbeeinflusst): %s", e)


def _fallschirm_eintrag(link, base_score, scoring, gemerkt, gehalten, titel=""):
    """Score-Fallschirm fuer einen Eintrag in news.json, gibt den base_score zurueck.
    Den Repraesentanten einer Story haelt schon pick_top_news, die uebrigen Mitglieder erst hier.
    gemerkt bekommt den Wert ohne Pin-Bonus fuer den naechsten Lauf, gehalten die Meldungen,
    die der Fallschirm in diesem Lauf stuetzt (fuer das Log)."""
    if not SCORE_FALLSCHIRM:
        return base_score
    ist_rep = "score" in (scoring or {})
    pin = scoring.get("pin_bonus", 0) if ist_rep else 0
    ohne_pin = base_score - pin
    neu = _fallschirm(link, ohne_pin)
    hub = (scoring.get("fallschirm_hub", 0) if ist_rep else 0) + (neu - ohne_pin)
    if hub > 0:
        gehalten.append((hub, neu + pin, titel))
    if neu > SCORE_FALLSCHIRM:
        gemerkt[_fallschirm_schluessel(link)] = int(neu)
    return neu + pin


def _top_anbieter(titel, _cache={}):
    """Anbieter einer Meldung fuer die Top-Plaetze. Modelle und Produkte zaehlen fuer ihren
    Anbieter. Genitiv ("Nvidias") zaehlt mit, wie bei den Ersatz-Eigennamen."""
    if "eltern" not in _cache:
        eltern = {}
        try:
            p = Path(__file__).resolve().parent / "entities.json"
            for e in json.loads(p.read_text(encoding="utf-8")).get("entities", []):
                if e.get("typ") == "anbieter":
                    eltern[e["id"]] = e["id"]
                elif e.get("typ") in ("modell", "produkt") and e.get("gehoert_zu"):
                    eltern[e["id"]] = e["gehoert_zu"]
        except Exception as ex:
            logger.warning("Top-Anbieter: entities.json nicht lesbar (%s) - keine Grenze", ex)
        _cache["eltern"] = eltern
    eltern = _cache["eltern"]
    ids = set(_dub_entitaeten(titel)) | set(_dub_entitaeten(_GENITIV_S.sub(r"\1", titel or "")))
    return sorted({eltern[i] for i in ids if i in eltern})


def _top_auswahl(news, anzahl=TOP_PLAETZE):
    """Top-Plaetze wie index.html: je Story die staerkste sichtbare Meldung, eine je Linie,
    hoechstens TOP_JE_ANBIETER je Anbieter. Gepinnte Meldungen kennt nur index.html."""
    beste = {}
    for n in news:
        sid = n.get("story_id")
        if sid and (sid not in beste or (n.get("score") or 0) > (beste[sid].get("score") or 0)):
            beste[sid] = n
    sichtbar = [n for n in news if not n.get("dub_von")
                and (not n.get("story_id") or beste.get(n["story_id"]) is n)]
    top, linien, zahl, storys = [], set(), {}, set()
    for n in sorted(sichtbar, key=lambda x: x.get("score") or 0, reverse=True):
        if len(top) >= anzahl:
            break
        linie, anbieter = n.get("linie"), n.get("anbieter") or []
        if linie and linie in linien:
            continue
        if TOP_JE_ANBIETER and any(zahl.get(a, 0) >= TOP_JE_ANBIETER for a in anbieter):
            continue
        if FOKUS_NAH and storys.intersection(n.get("fokus_nah") or []):
            continue
        if linie:
            linien.add(linie)
        if n.get("story_id"):
            storys.add(n["story_id"])
        for a in anbieter:
            zahl[a] = zahl.get(a, 0) + 1
        top.append(n)
    return top


def _aufmacher_wechsel(news, verlauf_alt, gepinnt, zeit):
    """Aufmacher-Wechsel, siehe AUFMACHER_WECHSEL_LAEUFE. Gibt (pause, serie, verlauf) zurueck:
    pause ist der Link der Meldung, die den Aufmacher-Platz abgibt (sonst ""), serie die Zahl der
    Laeufe davor mit derselben Story oben, verlauf die neue Liste fuer news.json. Der Verlauf
    haelt den natuerlichen Aufmacher fest (ohne Tausch), damit die Pause anhaelt, solange die
    Story oben steht und der Abstand klein bleibt. Links stehen nur als kurze Pruefsumme drin."""
    import hashlib
    verlauf_alt = [v for v in (verlauf_alt or []) if isinstance(v, dict)]
    oben = _top_auswahl(news, 2)
    if not oben:
        return "", 0, verlauf_alt[-AUFMACHER_VERLAUF_MAX:]
    erster = oben[0]
    sid, link = erster.get("story_id"), erster.get("link")
    links = {link}
    for n in news:
        if (sid and n.get("story_id") == sid) or (link and n.get("dub_von") == link):
            links.add(n.get("link"))
    kurz = sorted(hashlib.sha1(l.encode("utf-8")).hexdigest()[:12] for l in links if l)
    serie = 0
    for v in reversed(verlauf_alt):
        if set(v.get("links") or []) & set(kurz):
            serie += 1
        else:
            break
    pause = ""
    if (AUFMACHER_WECHSEL_LAEUFE and not gepinnt and link and len(oben) > 1
            and serie >= AUFMACHER_WECHSEL_LAEUFE
            and (oben[1].get("score") or 0) >= AUFMACHER_WECHSEL_ANTEIL * (erster.get("score") or 0)):
        pause = link
    eintrag = {"zeit": zeit, "titel": (erster.get("title") or "")[:90],
               "score": erster.get("score"), "links": kurz}
    return pause, serie, (verlauf_alt + [eintrag])[-AUFMACHER_VERLAUF_MAX:]


def _ssr_schlagzeilen_block(news):
    """Schlagzeilen-Leiste unter dem Aufmacher (28.10.26): die naechsten Storys nach
    Aufmacher und Seitenkarten als Liste, verlinkt auf die Meldungsseiten. Nur vorgerendert (kein JS): Crawler sehen die
    Links, und der Stand ist derselbe wie news.json, weil beide im selben Lauf entstehen."""
    # 16.11.26: Aufmacher und Seitenkarten sind die ersten Plaetze aus _top_auswahl() (eine je
    # Linie, hoechstens TOP_JE_ANBIETER je Anbieter), nicht mehr einfach die drei staerksten.
    oben = {n.get("link") for n in _top_auswahl(news)[:SCHLAGZEILEN_AB]}
    zeilen, gesehen = [], set()
    for n in news:
        sid = n.get("story_id") or n.get("link")
        if sid in gesehen:
            continue
        gesehen.add(sid)
        titel = (n.get("schlagzeile") or n.get("title") or "").strip().rstrip(".")
        if not titel or n.get("link") in oben:
            continue
        if n.get("seite"):
            a = f'<a href="{_html.escape(n["seite"], quote=True)}">'
        else:
            a = (f'<a href="{_html.escape(n.get("link") or "#", quote=True)}" '
                 'target="_blank" rel="noopener noreferrer">')
        zeilen.append(f'<li>{a}{_html.escape(titel)}</a>'
                      f'<span class="px-sz-quelle">{_html.escape(n.get("source") or "")}</span></li>')
        if len(zeilen) >= SCHLAGZEILEN_LEISTE:
            break
    return ("<!-- SSR:SCHLAGZEILEN:START -->\n"
            '        <ol class="px-sz-liste" data-px-schlagzeilen>' + "".join(zeilen) + "</ol>\n"
            "        <!-- SSR:SCHLAGZEILEN:END -->")


def inject_ssr(base_dir, news_json_data):
    """Schreibt Hero + News-Grid + JSON-LD als statisches HTML in index.html."""
    base_dir = Path(base_dir)
    index_path = base_dir / "index.html"
    if not index_path.exists():
        return  # Kein index.html in diesem Verzeichnis (z.B. lokal) – nichts zu tun.

    # dub_von-Artikel raus (10.09.26): das Browser-Frontend filtert Cluster-
    # Dubletten laengst (index.html, "Pro Story nur den staerksten Artikel"),
    # das vorgerenderte HTML tat es nicht. Crawler und der erste Seitenaufbau
    # sahen damit eine andere, dublettenreichere Startseite als der Leser.
    news = sorted(
        [n for n in (news_json_data.get("news") or []) if not n.get("dub_von")],
        key=lambda n: n.get("score", 0),
        reverse=True,
    )[:SSR_MAX]
    if not news:
        return

    stand = news_json_data.get("stand", "")

    # ── Hero (Top-Story) ──
    top = news[0]
    # Aufmacher-Wechsel (16.11.26): dieselbe Meldung vorn wie index.html, sonst springt der
    # Aufmacher beim Laden von der pausierten auf die naechste Story.
    _pause = news_json_data.get("aufmacher_pause")
    if _pause and top.get("link") == _pause:
        _oben = _top_auswahl([n for n in (news_json_data.get("news") or []) if not n.get("dub_von")], 2)
        if len(_oben) > 1 and _oben[0].get("link") == _pause:
            top = _oben[1]
    hero = (
        "<!-- SSR:HERO:START -->\n"
        '            <div class="c-text">\n'
        f'              <h2 id="c-title">{_html.escape(top.get("title") or "")}</h2>\n'
        f'              <p id="c-desc">{_html.escape(top.get("summary") or "")}</p>\n'
        "            </div>\n"
        "            <!-- SSR:HERO:END -->"
    )

    # ── JSON-LD ItemList ──
    item_list = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "Aktuelle KI-News",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i + 1,
                "url": ("https://ki-news.live" + n["seite"]) if n.get("seite")
                       else (n.get("link") or "https://ki-news.live/"),
                "name": n.get("title") or "",
            }
            for i, n in enumerate(news)
        ],
    }
    json_ld = json.dumps(item_list, ensure_ascii=False, indent=2)

    # ── News-Grid ──
    cards = "\n".join("        " + _ssr_card(n) for n in news)
    news_block = (
        "<!-- SSR:NEWS:START -->\n"
        '      <script type="application/ld+json" id="ssr-newslist">\n'
        f"{json_ld}\n"
        "      </script>\n"
        '      <div id="news-grid" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-gutter">\n'
        f"{cards}\n"
        "      </div>\n"
        "      <!-- SSR:NEWS:END -->"
    )

    html_txt = index_path.read_text(encoding="utf-8")
    html_txt, n_hero = re.subn(
        r"<!-- SSR:HERO:START -->.*?<!-- SSR:HERO:END -->",
        lambda _m: hero, html_txt, flags=re.DOTALL,
    )
    html_txt, n_news = re.subn(
        r"<!-- SSR:NEWS:START -->.*?<!-- SSR:NEWS:END -->",
        lambda _m: news_block, html_txt, flags=re.DOTALL,
    )
    # Morgenlage: bewusst TOLERANT - fehlt der Marker (index.html noch nicht
    # nachgezogen), bleibt alles andere trotzdem korrekt. Deshalb geht n_brief
    # auch nicht in die Schreibbedingung unten ein.
    briefing_block = _ssr_briefing_block(news_json_data.get("briefing"))
    html_txt, n_brief = re.subn(
        r"<!-- SSR:BRIEFING:START -->.*?<!-- SSR:BRIEFING:END -->",
        lambda _m: briefing_block, html_txt, flags=re.DOTALL,
    )
    # Schlagzeilen-Leiste (28.10.26): tolerant wie die Morgenlage.
    html_txt = re.sub(r"<!-- SSR:SCHLAGZEILEN:START -->.*?<!-- SSR:SCHLAGZEILEN:END -->",
                      lambda _m: _ssr_schlagzeilen_block(news), html_txt, flags=re.DOTALL)
    # Recherche-Band (11.12.26): tolerant wie die Morgenlage, fehlt der Marker, passiert nichts.
    try:
        html_txt = re.sub(r"<!-- SSR:RECHERCHE:START -->.*?<!-- SSR:RECHERCHE:END -->",
                          lambda _m: _ssr_recherche_block(base_dir), html_txt, flags=re.DOTALL)
    except Exception as e:
        logger.info("SSR: Recherche-Band uebersprungen (%s)", e)
    # Neueste Analysen (25.09.26, F1): ebenfalls tolerant, fehlt der Marker, passiert nichts.
    try:
        artikel_block = _ssr_artikel_block(base_dir)
        if artikel_block:
            html_txt = re.sub(r"<!-- SSR:ARTIKEL:START -->.*?<!-- SSR:ARTIKEL:END -->",
                              lambda _m: artikel_block, html_txt, flags=re.DOTALL)
    except Exception as e:
        logger.info("SSR: Neueste Analysen uebersprungen (%s)", e)
    # Stand-Label-Default (vor JS-Hydration)
    html_txt = re.sub(
        r'(<span id="stand-label"[^>]*>)[^<]*(</span>)',
        lambda m: f"{m.group(1)}Stand: {_html.escape(stand)}{m.group(2)}",
        html_txt,
    )

    if n_hero and n_news:
        index_path.write_text(html_txt, encoding="utf-8")
        logger.info("SSR: index.html aktualisiert (%d News, Stand %s)", len(news), stand)
    else:
        logger.warning("SSR: Marker fehlen (hero=%d, news=%d) – index.html unveraendert", n_hero, n_news)

def inject_admin_posts(base_dir, news_json_data):
    """Aktualisiert den eingebetteten #news-data Block in admin-posts.html."""
    base_dir = Path(base_dir)
    admin_path = base_dir / "admin-posts.html"
    if not admin_path.exists():
        return
    payload = json.dumps(news_json_data, ensure_ascii=False, indent=2)
    html_txt = admin_path.read_text(encoding="utf-8")
    html_txt, n = re.subn(
        r'(<script type="application/json" id="news-data">).*?(</script>)',
        lambda m: f"{m.group(1)}\n{payload}\n{m.group(2)}",
        html_txt, flags=re.DOTALL,
    )
    if n:
        admin_path.write_text(html_txt, encoding="utf-8")
        logger.info("SSR: admin-posts.html aktualisiert (Stand %s)", news_json_data.get("stand",""))
    else:
        logger.warning("SSR: #news-data Marker in admin-posts.html fehlt – unveraendert")

# -------------------------
# Dashboard-Config + Post-Cache
# -------------------------
def load_dashboard_config(base_dir):
    """Lädt dashboard_config.json (featured_links + blocked_links)."""
    path = Path(base_dir) / "dashboard_config.json"
    if not path.exists():
        return {"featured_links": [], "blocked_links": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"featured_links": [], "blocked_links": []}

def load_post_cache(base_dir):
    """Lädt post-cache.json – gespeicherte LLM-Texte pro Artikel-Link."""
    path = Path(base_dir) / "post-cache.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

# Rahmen-/Blockzeichen (U+2500-U+259F) und das Ersatzzeichen U+FFFD kommen in deutschen Texten
# nie echt vor, wohl aber im Zeichensalat eines Modells (28.10.26: "schlie├¤t", "H├Čhere")
_ZEICHENSALAT = re.compile(r"[─-▟�]")

# 19.11.26: Buchstaben aus fremden Schriften in einer Uebersetzung. Am 19.11. stand live
# "Suedkoreas Ex" + Zeichen U+120B + "porte", ein aethiopisches Zeichen mitten im Wort
# (Bloomberg AI). Die alte Pruefung _has_foreign_script() kennt nur CJK, Kana, Hangul und
# Kyrillisch. In den Monatsarchiven seit Mai (19.723 Eintraege) stehen 21 Faelle, dazu auch
# Thai und Arabisch. Zwei davon stehen schon im Original ("Sierras τ-Stimmen-Team" und ein
# ukrainischer Quellenname) und bleiben darum erlaubt: gezaehlt wird nur, was nicht auch in
# der Quelle steht. Im Cache (5118 Eintraege) und in archive.json (2000) trifft die Regel nur
# den Fall vom 19.11. Wirkt an zwei Stellen in summarize_news(): eine neue Uebersetzung wird
# als kaputt aussortiert, ein Cache-Eintrag wird neu uebersetzt.
# Kill-Switch: FREMDE_BUCHSTABEN_PRUEFEN = False.
FREMDE_BUCHSTABEN_PRUEFEN = True
_FREMD_ERLAUBT = {"\u00b5", "\u00aa", "\u00ba"}   # Mikro-Zeichen und Ordinal-Zeichen


def _fremde_buchstaben(text, quelle=""):
    """Buchstaben ausserhalb der lateinischen Schrift, die nicht schon in quelle stehen.
    Gibt sie als Zeichenkette zurueck. Leer heisst: alles in Ordnung."""
    if not FREMDE_BUCHSTABEN_PRUEFEN or not text:
        return ""
    import unicodedata
    funde = []
    for z in text:
        if z.isascii() or z in _FREMD_ERLAUBT or z in funde or z in (quelle or ""):
            continue
        if unicodedata.category(z) in ("Lu", "Ll", "Lt", "Lo") and \
                not unicodedata.name(z, "").startswith("LATIN"):
            funde.append(z)
    return "".join(funde)


# 30.11.26: Vorbehalt aus dem Originaltitel erhalten. Gemessen im summary-cache (31.10. bis
# 30.11., 5126 Uebersetzungen): Steht im Original "reportedly", "sources say", "says report",
# ", Bloomberg reports" oder "offenbar", fehlte der Vorbehalt im deutschen Titel oft ganz.
# Beispiele: "NVIDIA Being Investigated By The SEC For Accounting Issues, Says Report" wurde zu
# "Die SEC untersucht NVIDIA wegen Rechnungslegungsfragen", "Heiliger Gral der Mathematik
# offenbar gefallen: ..." zu "Anthropic-Forscher löst Riemannsche Vermutung mit KI.". Eine
# Behauptung klingt dann wie eine bestätigte Tatsache. Wirkt nur auf neue Übersetzungen in
# summarize_news(): englisch kommt "Bericht: " oder "Insider: " vor den Titel, bei deutschen
# Quellen gilt der Originaltitel. Der Prompt verlangt den Vorbehalt außerdem selbst.
# Kill-Switch: TITEL_VORBEHALT = False.
TITEL_VORBEHALT = True
_VORBEHALT_INSIDER = re.compile(
    r"\b(?:sources? (?:say|says|said|tell|told)|people (?:familiar|with knowledge)|insiders? (?:say|says|said))\b",
    re.I)
_VORBEHALT_BERICHT = re.compile(
    r"\b(?:reportedly|allegedly|says? (?:a |new )?reports?|reports? (?:says?|claims?|finds?)|according to"
    r"|rumou?r(?:s|ed)?)\b", re.I)
# ", Bloomberg reports": nur bei Nachrichtenhäusern, deren Meldungen oft eigene Recherchen sind.
# ", SiliconANGLE reports" oder ", Ticker reports" steht meist nur als Quellenangabe vor
# Produktstarts und Kursmeldungen, dort wäre "Bericht: " Lärm.
_VORBEHALT_MEDIUM = re.compile(
    r",\s+(?:the\s+)?(?:Bloomberg(?: News)?|Reuters|WSJ|Wall Street Journal|FT|Financial Times|(?:The )?Information"
    r"|CNBC|NYT|New York Times|Nikkei(?: Asia)?|(?:The )?Telegraph|Axios|Semafor|Washington Post|Business Insider"
    r"|The Verge|Handelsblatt)\s+reports?\b")
_VORBEHALT_DE_ORIG = re.compile(r"\b(?:offenbar|angeblich|Berichten zufolge|laut)\b", re.I)
_VORBEHALT_DE = re.compile(
    r"(offenbar|angeblich|bericht|\blaut\b|\bsoll(?:en|te|ten)?\b|insider|quelle|zufolge|mutma[ßs]|gerücht"
    r"|geruecht|vermutlich|voraussichtlich|\bwohl\b|dürft|scheint|scheinen|könnt|möglicherweise|womöglich"
    r"|bestätigt|kreise|heißt es|informiert|\bmeld(?:et|en)\b)", re.I)


def _vorbehalt_art(orig):
    """Welcher Vorbehalt steht im Originaltitel? "" heisst: keiner."""
    orig = orig or ""
    if _VORBEHALT_DE_ORIG.search(orig):
        return "Original"
    if _VORBEHALT_INSIDER.search(orig):
        return "Insider"
    if _VORBEHALT_BERICHT.search(orig) or _VORBEHALT_MEDIUM.search(orig):
        return "Bericht"
    return ""


def _vorbehalt_ergaenzen(title_de, orig, quelle=""):
    """Gibt (Titel, Art) zurueck. Art "" heisst: nichts geaendert."""
    if not TITEL_VORBEHALT or not title_de or not orig:
        return title_de, ""
    art = _vorbehalt_art(orig)
    if not art or _VORBEHALT_DE.search(title_de):
        return title_de, ""
    if art == "Original":
        if quelle in _DEUTSCHE_QUELLEN and "?" not in orig:
            return orig.strip(), "Original"
        art = "Bericht"
    return f"{art}: {title_de}", art


def load_summary_cache(base_dir):
    """Laedt summary-cache.json - gespeicherte Uebersetzungen (title_de/summary)
    pro Artikel-Link. Laufzeit-Fix (02.07.26): summarize_news() hat bisher bei
    JEDEM Lauf ALLE ~200+ Artikel neu uebersetzt (~55 LLM-Batches, gemessen
    47 min Wartezeit pro Lauf). title_de/summary sind pro Link stabil - einmal
    uebersetzen reicht. Nur echte LLM-Erfolge werden gecacht (kein Fallback),
    damit englische Titel nicht zementiert werden."""
    path = Path(base_dir) / "summary-cache.json"
    if not path.exists():
        return {}
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    # Einmal-Purge (04.07.26): Muse-Spark-Titel wurde trotz Eigennamen-Regel
    # generisch uebersetzt ("...eines neuen KI-Modells mit erweiterten
    # Codierungsfaehigkeiten"); title_de ist pro Link stabil und wuerde sich
    # nie selbst heilen. Eintrag verwerfen -> naechster Lauf uebersetzt neu
    # (mit verschaerfter Regel). Nach ein paar Tagen ersatzlos entfernbar.
    _poisoned = "eines neuen KI-Modells mit erweiterten Codierungsf"
    cache = {k: v for k, v in cache.items()
             if _poisoned not in (v.get("title_de") or "")}
    # 28.10.26: Eintraege mit Zeichensalat verwerfen -> naechster Lauf uebersetzt neu
    # (summarize_news laesst solche Texte seitdem nicht mehr durch, s. _item_kaputt)
    cache = {k: v for k, v in cache.items()
             if not _ZEICHENSALAT.search((v.get("title_de") or "") + " " + (v.get("summary") or ""))}
    return cache

def save_summary_cache(base_dir, cache):
    """Speichert summary-cache.json, bereinigt Eintraege aelter als 30 Tage
    (Artikel leben max. 10 Tage im Archiv, 30 ist grosszuegig)."""
    cutoff = (datetime.now(BERLIN) - timedelta(days=30)).strftime("%Y-%m-%d")
    pruned = {link: data for link, data in cache.items()
              if data.get("generated_at", "9999") >= cutoff}
    path = Path(base_dir) / "summary-cache.json"
    try:
        path.write_text(json.dumps(pruned, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("summary-cache.json: %d Eintraege gespeichert", len(pruned))
    except Exception as e:
        logger.exception("Fehler beim Schreiben summary-cache.json: %s", e)

def save_post_cache(base_dir, cache):
    """Speichert post-cache.json, bereinigt Einträge älter als 90 Tage."""
    cutoff = (datetime.now(BERLIN) - timedelta(days=90)).strftime("%Y-%m-%d")
    pruned = {link: data for link, data in cache.items()
              if data.get("generated_at", "9999") >= cutoff}
    path = Path(base_dir) / "post-cache.json"
    try:
        path.write_text(json.dumps(pruned, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("post-cache.json: %d Eintraege gespeichert", len(pruned))
    except Exception as e:
        logger.exception("Fehler beim Schreiben post-cache.json: %s", e)

# -------------------------
# Logging
# -------------------------
LOG_PATH = Path("ki_news.log")
_fmt = logging.Formatter("%(asctime)s %(levelname)s: %(message)s")
_fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
_fh.setFormatter(_fmt)
logger = logging.getLogger("ki_news")
logger.setLevel(logging.INFO)
logger.addHandler(_fh)
logger.propagate = False  # Kein Doppel-Logging durch Root-Logger

# -------------------------
# Zeitzone
# -------------------------
try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo("Europe/Berlin")
except Exception:
    BERLIN = timezone(timedelta(hours=2))

# -------------------------
# Keys
# -------------------------
OPENROUTER_KEY = os.environ.get("OPENROUTER_KEY", "").strip()
if not OPENROUTER_KEY:
    cfg = Path.home() / "Documents" / "Projekte" / "ki-news" / "config.txt"
    if cfg.exists():
        try:
            OPENROUTER_KEY = cfg.read_text(encoding="utf-8").strip()
        except Exception as e:
            logger.warning("Fehler beim Lesen config.txt: %s", e)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "9096438").strip()
GROQ_CHAT_KEY = os.environ.get("GROQ_CHAT_KEY", "").strip()

# -------------------------
# Konfiguration
# -------------------------
# Kurzwörter (ki, ai, llm, gpt) brauchen Wort-Grenzen – sonst matched "Kinostart", "marketing" etc.
# Längere Begriffe (openai, chatgpt, anthropic...) sind sicher als Substring.
KI_KEYWORDS_WORD = {
    # Nur als ganzes Wort matchen (Regex \b...\b)
    "ki", "ai", "llm", "gpt",
}
KI_KEYWORDS_SUBSTR = {
    # Substring-Match ok – lang genug um keine Fehlalarme zu erzeugen
    # Bug-Fix (14.07.26): "model" ENTFERNT - "modell" ist im Deutschen ein
    # generisches Wort (Apple Pencil, Auto, Geschaeftsmodell...), keine
    # KI-spezifische Signatur. "model" matchte als Substring sogar in "modell"
    # und liess so einen Apple-Pencil-Stift-Artikel durch den KI-Relevanzfilter
    # (Fall 14.07.: "...ein neues Modell" -> als "wichtig" gelabelt, obwohl
    # kein KI-Bezug). "sprachmodell" bleibt - das IST spezifisch genug.
    "kunstliche", "künstliche", "intelligenz", "claude",
    "chatgpt", "openai", "google", "meta ai", "agent", "nvidia",
    "anthropic", "gemini", "mistral", "deepseek", "roboter", "automation",
    "sprachmodell", "chatbot", "machine learning", "neural", "generativ",
}

# 16.11.26 (Fund 6, Daniel "weiter im Plan"): "google" allein liess jede Google-Meldung durch
# (Pixel-Angebote, Chrome-Updates, Fitbit, Maps-Urteile, Akkutests). Gemessen an
# summary-cache.json (30 Tage, 4595 Meldungen): 209 kamen nur ueber "google" durch, davon 29
# mit KI-Bezug, 13 Grenzfaelle (Rechenzentren, Gmail-Werbung) und 167 ohne KI-Bezug.
# Neu: "google" zaehlt nicht mehr allein. Dafuer eindeutige KI-Woerter, die in den 29 standen
# (DeepMind, TPU, AlphaGenome, Weltmodell, Nano Banana ...). Damit bleiben 18 der 29, keiner der
# 167. Dazu "a.i.": so schreibt die NYT, das bisherige \bai\b trifft das nicht. Feed-Probe
# 16.11.: 3 NYT-Titel mit "A.I." kamen so neu durch, 10 Google-Titel fielen weg.
# Kill-Switch: KI_FILTER_GOOGLE_ALLEIN = True (genau das alte Verhalten, ohne die neuen Woerter).
KI_FILTER_GOOGLE_ALLEIN = False
KI_KEYWORDS_SUBSTR_NEU = {
    "deepmind", "a.i.", "world model", "weltmodell", "nano banana", "reinforcement learning",
    "alphagenome", "alphafold", "alphaproof", "alphaevolve",
}
KI_KEYWORDS_WORD_NEU = {"tpu", "tpus"}


def _is_ki_relevant(title: str) -> bool:
    """Prüft ob ein Titel KI-relevant ist – mit Wortgrenzen für Kurzkürzel."""
    t = title.lower()
    if KI_FILTER_GOOGLE_ALLEIN:
        sub, wort = KI_KEYWORDS_SUBSTR, KI_KEYWORDS_WORD
    else:
        sub = (KI_KEYWORDS_SUBSTR - {"google"}) | KI_KEYWORDS_SUBSTR_NEU
        wort = KI_KEYWORDS_WORD | KI_KEYWORDS_WORD_NEU
    # Substr-Check (unkritische, lange Keywords)
    if any(k in t for k in sub):
        return True
    # Wort-Grenze-Check für ki / ai / llm / gpt (und tpu)
    if any(re.search(r'\b' + re.escape(k) + r'\b', t) for k in wort):
        return True
    return False

# -------------------------
# Wochenzusammenfassungen (Roundups) erkennen
# -------------------------
# Caschy "Immer wieder sonntags KW NN", Heise "Fotonews der Woche", The Batch (weekly)
# usw. Diese Titel sind Multi-Thema und wirken im Clustering als Keyword-Magnet, der
# unzusammenhaengende Artikel kuenstlich in einen Cluster zieht (aufgeblaehter Score) –
# ausserdem sind es keine Breaking-News. Wir trennen sie ab: sie bleiben als Material
# in news.json -> "roundups", landen aber nicht in der News-Liste/Startseite/Breaking.
_ROUNDUP_PATTERN = re.compile(
    r'immer wieder sonntags'
    r'|fotonews der woche'
    r'|\bKW\s?\d{1,2}\b'
    r'|wochenr(ü|ue)ckblick'
    r'|week in review|this week in|the week in ai'
    r'|weekly (recap|roundup|digest|wrap)'
    r'|news der woche|das war die woche'
    # Evergreen-Tracker (z.B. TechCrunch "The Complete List of 2026 Tech
    # Layoffs") sind keine Wochenzusammenfassung, aber dasselbe Grundproblem:
    # Multi-Themen-Sammelartikel ohne konkretes Einzelereignis, der als
    # Keyword-Magnet Cluster aufbläht und ohne Namen/Specifics als Breaking-
    # Karte nichtssagend wirkt. Beobachtet: "Die fortlaufende Liste: große
    # Entlassungen..." rutschte durch, weil kein "week"/"KW"-Muster passte.
    r'|the (complete|full|ongoing|running) list|layoff tracker|\btracker\b'
    r'|fortlaufende liste|laufend aktualisiert',
    re.I,
)
_ROUNDUP_SOURCES = {"The Batch"}

# 14.11.26 (Daniels Fund): Sammelsendungen von Heise. "#heiseshow: Jensen Huang,
# US-Wahlergebnisse und KI-Wasserstoff" und "KI-Update kompakt: Nvidia-Affaere,
# Coding-Agenten, ..." fassen mehrere Themen zusammen. Die Heise-Show vom 12.11. bekam
# eine Karte und zog danach im Themen-Dedup von generate_news_cards.py fuenf echte
# Huang-Meldungen an sich (NYT, Reuters, Golem, 2x WCCFtech), die darum keine eigene
# Karte bekamen und auf der Seite das Heise-Show-Video zeigten. Erkannt am Link (bleibt
# gleich, der Titel wird uebersetzt) und am Titel.
# Am selben Tag auf Daniels Wunsch erweitert: alle Heise-Podcasts, auch mit nur einem
# Thema. KI-Update in allen Formen (kompakt, Deep-Dive, Wochenausgabe "KI-Update: ..."),
# Bit-Rauschen (Podcast und Kolumne), c't uplink, c't-Podcast, Mac & i-Podcast, Passwort,
# Digital-Health-Podcast, software-architektur.tv, heise meets. Dazu der Sammelbeitrag
# "Post zum Freitag". Bewusst nicht: c't 3003 (Videos), Missing Link (Essays).
# Wirkt an zwei Stellen: neue Meldungen werden als Roundup abgetrennt, schon vorhandene
# fliegen aus archive.json (update_archive). Gleiches Link-Muster in generate_news_cards.py.
# Kill-Switch: ROUNDUP_HEISE = False (altes Verhalten).
ROUNDUP_HEISE = True
# Link-Slug: Sendungsname vorn (heiseshow-..., KI-Update-...) oder hinten (...-c-t-uplink-<id>.html).
_ROUNDUP_HEISE_LINK = re.compile(
    r'heise\.de/[^?#]*/(?:'
    r'(?:heiseshow|KI-Update|Bit-Rauschen|c-t-Podcast|Passwort-Folge|Digital-Health-Podcast'
    r'|software-architektur-tv|heise-meets|Post-zum-Freitag)-'
    r'|[^/?#]*-(?:c-t-uplink|Mac-i-Podcast)-\d+\.html)', re.I)
_ROUNDUP_HEISE_TITEL = re.compile(
    r'#heiseshow|\bheise-?show\b|^KI-Update(?: kompakt| Deep-Dive)?:|\bKI-Update (?:kompakt|Deep-Dive)\b'
    r'|Bit-Rauschen|\bc.t uplink\b|\bc.t-Podcast\b|Mac & i-Podcast|^Podcast:|^Post zum Freitag', re.I)


def _ist_heise_sammelsendung(news_item) -> bool:
    """True fuer Heise-Sendungen, Heise-Podcasts und Post zum Freitag (Link oder Titel), siehe oben."""
    if not ROUNDUP_HEISE:
        return False
    link = news_item.get("link") or ""
    if _ROUNDUP_HEISE_LINK.search(link):
        return True
    # Titel nur bei Heise-Links (oder ganz ohne Link): "KI-Update" oder "Podcast:" kann
    # auch bei anderen Quellen vorn stehen.
    if link and "heise.de" not in link:
        return False
    return bool(_ROUNDUP_HEISE_TITEL.search(news_item.get("title") or ""))


# Fund 7 (17.11.26): Tages-Sammelmeldungen mit mehreren Themen landeten oben.
# - Heise "Dienstag: Schärfere US-Exportregeln für KI-Chips, Störungen bei US-Banken." stand am
#   17.11. mit 35 Punkten in den Top 5. Heise bringt so jeden Morgen zwei bis drei fremde Themen.
# - Digg "X-Posts: Nvidia-Führungsumbruch und stärkere KI-Chip-Export-Push." war am 16.11. um
#   06 UTC mit 59 Punkten Aufmacher. Das ist eine Sammlung von X-Beiträgen, keine Meldung.
# Archiv 17.11. (1879 Meldungen): 3 Heise-Wochentagsmeldungen, 1 X-Sammlung, sonst kein Treffer.
# Wirkt wie die Heise-Sendungen: neue Meldungen werden als Roundup abgetrennt (Material bleibt in
# news.json "roundups"), vorhandene fliegen aus archive.json. Kill-Switch: ROUNDUP_TAGESSAMMEL = False.
ROUNDUP_TAGESSAMMEL = True
_TAGESSAMMEL_HEISE = re.compile(r'^\s*(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag)\s*:')
_TAGESSAMMEL_X = re.compile(r'^\s*X[- ]Posts?\s*:', re.I)


def _ist_tagessammlung(news_item) -> bool:
    """True fuer Heise-Wochentagsmeldungen ("Dienstag: A, B") und X-Sammlungen ("X-Posts: ...")."""
    if not ROUNDUP_TAGESSAMMEL:
        return False
    titel = news_item.get("title") or ""
    if _TAGESSAMMEL_X.search(titel):
        return True
    link = news_item.get("link") or ""
    # Wochentag vorn nur bei Heise: bei anderen Quellen kann das eine echte Meldung sein
    return bool(_TAGESSAMMEL_HEISE.search(titel)) and (not link or "heise.de" in link)


def _is_roundup(news_item) -> bool:
    """True wenn der Eintrag eine Wochenzusammenfassung ist (Titel-Muster oder Quelle)."""
    if news_item.get("source") in _ROUNDUP_SOURCES:
        return True
    if _ist_heise_sammelsendung(news_item) or _ist_tagessammlung(news_item):
        return True
    if _ist_podcast_newsletter(news_item):   # 15.11.26, Titel hier noch im Original
        return True
    return bool(_ROUNDUP_PATTERN.search(news_item.get("title", "")))

# Social-Echo (03.09.26): AlignedNews aggregiert X-Beitraege. Neben echten
# Meldungen (Gemini-3.8-Reihe u.a.) kommen dabei reine Reaktions-Posts einer
# einzelnen Person herein - Titel wie "Scoble reagiert mit einem kurzen Ausruf
# und einem Smiley auf eine Nachricht von @GregoryNimer" oder "Scoble Records
# zeigt sich von AniC_dev begeistert". Das sind X-Links auf Aeusserungen, keine
# Nachrichten: kein Ereignis, keine Quelle, nichts zu verifizieren.
# Ausgezaehlt in archive.json am 03.09.26: 111 AlignedNews-Eintraege, davon 30
# mit "scoble" im Titel - und ALLE 30 beginnen damit. Die restlichen ~80 sind
# echte Meldungen, deshalb KEIN Quellen-Hardfilter, sondern ein Titelmuster.
# Bewusst eng: nur "scoble". Die bestehenden PENALTY_KEYWORDS ("reacts to" -15,
# "promotes" -20, "aligned news" -30) senken den Score, verhindern aber nicht,
# dass die Meldungen in Bestand und Clustering landen - genau dort waren sie am
# 01.09. Ausloeser fuer Fehlverschmelzungen (Vor-/Nachname erfuellt MIN_SHARED
# von selbst, siehe MIN_SHARED_GLEICHE_QUELLE in cluster_news()).
_SOCIAL_ECHO_MUSTER = ("scoble",)

def _is_social_echo(news_item) -> bool:
    """True bei reinen Social-Media-Reaktionsposts ohne Nachrichtenwert."""
    t = (news_item.get("title", "") or "").lower()
    return any(m in t for m in _SOCIAL_ECHO_MUSTER)

# 14.11.26 (Daniels Wunsch): Werbung von Heise fuer eigene Webinare, Workshops und
# Konferenzen (iX-Workshop, c't-Webinar, betterCode, secIT, OOP Focus Day ...). Im
# Heise-RSS beginnt jeder solche Titel mit "heise-Angebot:" (summary-cache.json: 30 von
# 30 Werbe-Links, kein Werbe-Link ohne). Die Uebersetzung laesst das Praefix oft weg
# ("Heise bietet iX-Workshop ..."), darum zaehlt der Rohtitel: hier in _is_ad und fuers
# Archiv ueber title_orig aus summary-cache.json (update_archive).
# Kill-Switch: WERBUNG_HEISE = False (altes Verhalten).
WERBUNG_HEISE = True


def _ist_heise_angebot(titel) -> bool:
    """True, wenn der (Roh-)Titel mit 'heise-Angebot' beginnt, siehe oben."""
    return WERBUNG_HEISE and (titel or "").strip().lower().startswith("heise-angebot")


# 15.11.26 (Daniels Fund): Der CNBC Investing Club ist der Depot-Dienst von Jim Cramer
# ("Nvidias Fuehrungskrise erschuettert den KI-Handel. So passen wir unser Portfolio
# an"). Das sind Kauf- und Verkaufstipps fuer Club-Mitglieder, keine Nachricht, und
# Handelsempfehlungen gehoeren nicht auf die Seite. Der uebersetzte Titel verraet das
# nicht sicher, der Link schon: alle Beitraege liegen unter cnbc.com/investingclub/.
# Stand 15.11.: 2 in news.json + archive.json (05.11., 14.11.), 6 in archiv-monate
# (09.10. bis 03.11.). Wirkt in _is_ad (neue Meldungen) und in update_archive (schon
# archivierte). Gleiches Link-Muster in generate_news_cards.py (_CNBC_CLUB_LINK).
# Kill-Switch: WERBUNG_CNBC_CLUB = False (altes Verhalten).
WERBUNG_CNBC_CLUB = True
_CNBC_CLUB_LINK = re.compile(r'cnbc\.com/investingclub/', re.I)


def _ist_cnbc_club(news_item) -> bool:
    """True fuer Beitraege des CNBC Investing Club (Link-Pfad), siehe oben."""
    return WERBUNG_CNBC_CLUB and bool(_CNBC_CLUB_LINK.search(news_item.get("link") or ""))


# 15.11.26 (Durchsicht nach Lauf 43708137799): Werbung, die nur am Link erkennbar ist.
# - Sponsored: TechRepublic "/a/sponsored/", Popular Science "/sponsored-content/", Sifted
#   "...-sponsored-by-...". Die TechRepublic-Meldung "Sandbox to Scale" bekam am 15.11. eine
#   Videokarte und ging nach Telegram.
# - Kaufberatung und Rabatte: CNet "/deals/", Heise "/bestenlisten/", Gutscheine
#   ("promo-code", "/coupons/"), WCCFtech-Angebote ("amazon-deal", "-30-off").
# - OpenAI-Kundenberichte ("/customer-stories/", "/customers/"): Werbetexte fuer Kunden.
# - Golem und Caschy: Anzeigen mit "/anzeige-" im Link.
# Gemessen am 15.11. an 20.861 Meldungen (archiv-monate, archive.json, news.json), kein
# Fehltreffer. Bewusst nicht "-deal-" allein (trifft echte Firmen-Deals wie "cloud-deal")
# und nicht "sponsor" allein (trifft Meldungen ueber gesponserte ChatGPT-Antworten).
# Bei Google-News-Links (TechRepublic) zeigt erst die Verlagsadresse (link_verlag), dass
# es Werbung ist. Darum zaehlt link_verlag mit: vor Telegram fuer die Top-Meldungen, beim
# Bau von news.json und im Archiv. Die so gefundenen Links stehen in news.json unter
# "werbung_links", damit generate_news_cards.py eine schon vorhandene Karte entfernen kann.
# Gleiches Link-Muster in generate_news_cards.py (_WERBE_LINK, beide gleich halten).
# Kill-Switch: WERBUNG_LINKS = False (altes Verhalten).
WERBUNG_LINKS = True
_WERBE_LINK = re.compile(
    r'/(?:a/)?sponsored(?:-content)?/|-sponsored-by-'
    r'|cnet\.com/deals/'
    r'|heise\.de/bestenlisten/'
    r'|promo-codes?(?:[/-]|$)|/coupons?/'
    r'|openai\.com/(?:[a-z-]+/)*(?:customer-stories|customers)/'
    r'|(?:amazon|laptop|pc|retail)-deals?(?:[/-]|$)|-\d+-off(?:[/-]|$)|-off-on-amazon'
    r'|/anzeige-', re.I)


def _ist_werbe_link(news_item) -> bool:
    """True, wenn link oder link_verlag auf Werbung zeigt, siehe oben."""
    if not WERBUNG_LINKS:
        return False
    return any(_WERBE_LINK.search(news_item.get(f) or "") for f in ("link", "link_verlag"))


_WERBUNG_GEFUNDEN = set()   # Links, die dieser Lauf als Werbe-Link erkannt hat (news.json "werbung_links")


# 15.11.26: Podcasts und Newsletter sind Sammelmaterial, keine Einzelmeldung. Beispiel:
# NYT "Hard Fork" lief als "Jensen Huang tritt bei Nvidia zurueck" im Belegstrang (Daniels
# Screenshot vom 15.11.). Erkannt am Link (Verge, TechCrunch und BigGo "/podcast/", NYT
# "/podcasts/", Wired "...-podcast", MIT "The Download", CNBC "5 things to know before the
# market opens") und am ROH-Titel (Economist "World in Brief", FT "FirstFT", Reuters
# "Morning Bid" und "NEWSLETTER:", WSJ "PODCAST:"). Der uebersetzte Titel zaehlt nie, denn
# "The Download:" steht auch vor falsch uebersetzten NYT-Titeln. Wirkt wie bei den
# Heise-Sendungen: neue Meldungen werden als Roundup abgetrennt (Material, nicht sichtbar),
# schon archivierte fliegen aus archive.json (Rohtitel dort aus summary-cache.json).
# Bewusst nicht: Meldungen UEBER Podcasts (Spotify), Bloomberg "Markets Wrap", Reuters
# "Wall St Week Ahead". Gleiche Muster in generate_news_cards.py (beide gleich halten).
# Kill-Switch: ROUNDUP_PODCAST_NEWSLETTER = False (altes Verhalten).
ROUNDUP_PODCAST_NEWSLETTER = True
_ROUNDUP_PN_LINK = re.compile(
    r'(?:techcrunch\.com|theverge\.com|biggo\.com)/podcast/'
    r'|nytimes\.com/[^?#]*/podcasts/'
    r'|wired\.com/story/[^/?#]*-podcast(?:[-/]|$)'
    r'|technologyreview\.com/[^?#]*/the-download-'
    r'|cnbc\.com/[^?#]*/5-things-to-know-before-the-(?:stock-)?market-opens', re.I)
_ROUNDUP_PN_TITEL = re.compile(
    r'^(?:World in Brief|FirstFT|Morning Bid|NEWSLETTER|PODCAST|The Download):'
    r'|\bnewsletter:|\bWSJ Podcasts\b', re.I)


def _ist_podcast_newsletter(news_item, roh_titel=None) -> bool:
    """True fuer Podcasts und Newsletter, siehe oben. roh_titel: Originaltitel, wenn
    news_item["title"] schon uebersetzt ist. "" heisst: Titel nicht pruefen."""
    if not ROUNDUP_PODCAST_NEWSLETTER:
        return False
    if any(_ROUNDUP_PN_LINK.search(news_item.get(f) or "") for f in ("link", "link_verlag")):
        return True
    titel = news_item.get("title") if roh_titel is None else roh_titel
    return bool(_ROUNDUP_PN_TITEL.search((titel or "").strip()))


def _is_ad(news_item) -> bool:
    """Werbung/Sponsored erkennen – z.B. Golem 'Anzeige: ...'. Nur Titel, die DAMIT
    ANFANGEN, damit echte News wie 'Immobilienanzeigen' nicht getroffen werden.
    Dazu Depot-Tipps des CNBC Investing Club und Werbe-Links, erkannt am Link (siehe oben)."""
    t = (news_item.get("title", "") or "").strip().lower()
    return (t.startswith("anzeige:") or t.startswith("anzeige ")
            or t.startswith("[anzeige]") or t.startswith("sponsored")
            or t.startswith("werbung:")
            or _ist_heise_angebot(t)
            or _ist_cnbc_club(news_item)
            or _ist_werbe_link(news_item))

FEEDS = [
    # Deutsch
    ("The Decoder", "https://the-decoder.de/feed/"),
    ("Heise",       "https://www.heise.de/newsticker/heise.rdf"),
    # Regional Sachsen, via Google News RSS (kein eigener KI-Feed vorhanden -
    # +KI im Query filtert grob vor, regional_score() filtert danach nochmal).
    # Quelle/Idee: Daniel, 26.06.26 (Zukunftsblog = Sächs. Staatsministerium f.
    # Wirtschaft; live getestet, beide liefern echte KI-relevante Treffer).
    ("Zukunftsblog Sachsen",  "https://news.google.com/rss/search?q=site:smwa.sachsen.de+KI&hl=de&gl=DE&ceid=DE:de"),
    ("Sächsische Zeitung KI", "https://news.google.com/rss/search?q=site:saechsische.de+KI&hl=de&gl=DE&ceid=DE:de"),
    ("Golem",       "https://rss.golem.de/rss.php?feed=RSS2.0"),
    ("Caschy Blog", "https://stadt-bremerhaven.de/feed/"),
    # Englisch – AI-spezifische Feeds bevorzugt
    ("TechCrunch AI",  "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("Ars Technica",   "https://feeds.arstechnica.com/arstechnica/technology-lab"),
    ("Wired",          "https://wired.com/feed/rss"),
    ("The Verge",      "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("CNBC", 		"https://www.cnbc.com/id/19854910/device/rss/rss.html"),
    ("SiliconAngle",   "https://siliconangle.com/feed"),
    # 22.08.26: Direktfeed gab in 10 von 10 Laeufen HTTP 403 -- TechRepublic
    # sperrt GitHub-Actions-IPs grundsaetzlich. Der Umweg ueber Google News
    # funktioniert (live geprueft: 101 Eintraege), genau wie bei Bloomberg,
    # WSJ, Reuters und FT weiter oben, die aus demselben Grund so eingebunden
    # sind.
    ("TechRepublic",   "https://news.google.com/rss/search?q=site:techrepublic.com+AI&hl=en&gl=US&ceid=US:en"),
    # Paywall-Quellen via Google News RSS
    ("Reuters AI",   "https://news.google.com/rss/search?q=site:reuters.com+artificial+intelligence&hl=en&gl=US&ceid=US:en"),
    ("Bloomberg AI", "https://news.google.com/rss/search?q=site:bloomberg.com+AI&hl=en&gl=US&ceid=US:en"),
    ("WSJ AI",       "https://news.google.com/rss/search?q=site:wsj.com+artificial+intelligence&hl=en&gl=US&ceid=US:en"),
    ("FT AI",        "https://news.google.com/rss/search?q=site:ft.com+artificial+intelligence&hl=en&gl=US&ceid=US:en"),
    ("Economist AI", "https://news.google.com/rss/search?q=site:economist.com+artificial+intelligence&hl=en&gl=US&ceid=US:en"),
    ("CNet", 		"https://www.cnet.com/rss/all/"),
    ("MIT", 		"https://www.technologyreview.com/feed/"),
    ("NYT Technology",  "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml"),
    ("OpenAI",         "https://openai.com/blog/rss.xml"),
    # Kuratiert – bereits AI-spezifisch, kein KI-Filter nötig
    ("AlignedNews",    "https://alignednews.com/feed"),
    # Primärquellen – Lab-Announcements direkt (via Olshansk/rss-feeds, stündlich aktualisiert)
    ("Anthropic News",     "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_anthropic_news.xml"),
    ("Anthropic Research", "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_anthropic_research.xml"),
    ("Meta AI Blog",       "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_meta_ai.xml"),
    ("Google AI Blog",     "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_google_ai.xml"),
    ("xAI News",           "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_xainews.xml"),
    ("Mistral News",       "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_mistral.xml"),
    ("The Batch",          "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_the_batch.xml"),
    # Hardware / AI-Hardware (Computex, AI-Laptops, Server)
    ("WCCFtech",           "https://wccftech.com/feed/"),
    # Kuratiertes Signal, kein eigener RSS-Feed, aber ueber Google News site:-Suche
    # erreichbar (Fund 01.07.26, Daniel): Digg (Relaunch) aggregiert, was fuehrende
    # AI/Tech-Koepfe auf X teilen (@ylecun, @levie, @nathanbenaich ua.) - fing die
    # Fable-5-Jailbreak-Abschaltung frueher als die Presse-Feeds.
    ("Digg AI",             "https://news.google.com/rss/search?q=site:digg.com+AI&hl=en&gl=US&ceid=US:en"),
    # Chinesische Labs (Luecke geschlossen 17.07.26, Anlass: Kimi K3 fehlte komplett
    # in Top Storys, siehe Kontext-Chat). GitHub-Releases-Ansatz getestet und verworfen:
    # MoonshotAI/zai-org/QwenLM nutzen kein GitHub-Release-Feature, nur deepseek-ai
    # hat einen einzelnen archivarischen Tag (nicht als laufender Kanal geeignet).
    # Kill-Switch: <2 wirklich neue (nicht schon anderweitig abgedeckte) Storys/Woche
    # nach 7 Tagen -> Zeilen wieder raus.
    ("China AI Labs",  "https://news.google.com/rss/search?q=%22Moonshot+AI%22+OR+%22DeepSeek%22+OR+%22Alibaba+Qwen%22+OR+%22Zhipu+AI%22+OR+%22GLM-5%22+OR+%22MiniMax%22&hl=en&gl=US&ceid=US:en"),
    ("Qwen Blog",      "https://qwenlm.github.io/blog/index.xml"),  # nativer Hugo-RSS-Feed, verifiziert 17.07.26
    ("Kimi Blog",      "https://news.google.com/rss/search?q=site:kimi.com/blog&hl=en&gl=US&ceid=US:en"),  # kein natives RSS an kimi.com/blog, echte Quelle verifiziert (K3-Post datiert 14.07.26)
]

# News, die an den LLM fuer Posts/Einordnungen gehen.
# 02.07.26: 3 -> 5, damit jede der 5 Top-Karten der Startseite eine
# Scampy-Einordnung bekommt (Daniels Feedback: "nicht jede News oben hat
# eine Analyse"). Kosten sind mit dem Summary-Cache vernachlaessigbar.
# Nebenwirkung, bewusst akzeptiert: bis zu 5 statt 3 Telegram-Nachrichten
# pro Lauf mit neuen Stories. Der alte Hinweis "mehr = generischer
# Fuelltext" galt fuer einen einzelnen Prompt mit vielen News - ask_llm
# bekommt weiterhin nur die UNCACHED Stories (meist 1-2 pro Lauf).
MAX_LLM_NEWS = 5

# 18.10.26: Reasoning-Schalter auch im Uebersetzungs-Pfad (summarize_news ruft die API direkt auf und
# umging den Schalter aus _call_llm_api). Messung ki_news.log 17.-18.10., 10 Laeufe: nemotron-3-ultra
# :free lieferte nur 10 von 28 Batches, 10 der 18 Fehlversuche "leerer Content (Reasoning-Budget
# aufgebraucht?)", 5 leere/kaputte JSON-Antworten, 3 abgeschnittene Strings. Gleiches Muster wie 14.08.
# (siehe Kommentar in _call_llm_api). VERMUTUNG, nicht bewiesen. Kill-Switch: False.
UEBERSETZUNG_NVIDIA_OHNE_DENKEN = True
# 26.12.26 Claude uebersetzt zuerst, aber ueber OpenRouter und nur als erster Eintrag der Kette
# (Daniel: "ueber Openrouter bleiben", falls das Claude-Abo einmal kleiner wird). Reihenfolge bei
# OpenRouter: zuerst Daniels eigener Claude-Schluessel (dort als "Prioritized" hinterlegt, bezahlt aus
# dem Monatsguthaben des Abos), dann dasselbe Modell auf OpenRouter-Guthaben (0,10/0,50 Dollar je 1 Mio.
# Token, etwa wie gemini-2.5-flash-lite). Geht beides nicht, folgt wie immer das naechste Modell.
# WICHTIG: Bei leerem OpenRouter-Konto antwortet OpenRouter auch mit eigenem Schluessel HTTP 402
# (Probe 26.12.: 3 von 3). Ein kleines Guthaben muss also immer drauf sein.
# Kill-Switch: UEBERSETZUNG_CLAUDE = "".
UEBERSETZUNG_CLAUDE = "anthropic/claude-haiku-5.5"
MODELLE = [
    # Free-Modelle – Gemma zuerst (empirisch: llama/hermes dauerhaft auf 429)
    # 14.09.26 NEU GEORDNET (ox-analyse/MODELLCHECK_140926.md). Log-Bilanz 10 Laeufe
    # 12.-14.09.: gemma-4-31b 1 Erfolg bei 26x 429, gemma-4-26b 0 Erfolge bei 26x 429,
    # minimax-m3:free 34x HTTP 404 und glm-5.2:free 15x HTTP 404 (beide aus dem
    # OpenRouter-Katalog verschwunden, nur noch bezahlt), nemotron-3-super 0 Erfolge
    # bei 15x kaputtem JSON. Getragen haben nur nemotron-3-ultra (19 OK) und das
    # bezahlte gemini-2.5-flash-lite. Produktionsformat-Test 14.09. (8 Artikel,
    # 4er-Batches, summarize_news-Pfad): nex-agi/nex-n2.5-pro:free 8/8 (111 s),
    # poolside/laguna-s-2.1:free 4/8 (18 s), alle bisherigen Gratis-Slots 0/8.
    # Gemma bleibt als letzter Gratis-Slot, weil es an ruhigen Stunden durchkommt.
    # Ebenfalls getestet und NICHT aufgenommen: nex-n2.5-mini, nemotron-3.5-lightning,
    # ling-3.0-flash-vl (je 0/8, kaputtes JSON). Bezahlt getestet, NICHT aufgenommen:
    # deepseek/deepseek-v4.1-flash - 4/8 (ein Batch leer, auch mit reasoning:false),
    # 19-92 s, und mit $0.30/$1.20 dreimal so teuer wie gemini-2.5-flash-lite (8/8, 5 s).
    "nvidia/nemotron-3-ultra-550b-a55b:free",           # traegt heute die Gratis-Batches (19 OK / 10 Laeufe)
    # 01.10.26 entfernt: "nex-agi/nex-n2.5-pro:free" - nicht mehr im OpenRouter-Katalog,
    # 18 Fehlversuche in den Laeufen 30.09. 18 UTC bis 01.10. 05 UTC.
    # 02.10.26: laguna-s-2.1:free nach hinten verschoben (siehe Ende der Liste).
    # 25.09.26 entfernt: "google/gemma-4-31b-it:free" - Modell-Check 15.09.: 0 von 30 Versuchen
    # in MODELLE, nur Wartezeit als Fallback-Slot. In MODELLE_POSTS bleibt es (eigenes Thema).
    # 14.08.26: meta-llama/llama-3.3-70b-instruct:free und
    # nousresearch/hermes-3-llama-3.1-405b:free entfernt - Live-Check gegen
    # OpenRouter /api/v1/models (14.08.26) zeigt: beide :free-Varianten
    # existieren nicht mehr im Katalog, nur noch die bezahlten IDs ohne
    # ":free"-Suffix. Jeder Aufruf lieferte seit mind. 12.08. durchgehend
    # HTTP 404 (kein Rate-Limit, echtes Modell-Ende) - reiner Zeitverlust
    # pro Batch. Siehe ki_news.log 12.-14.08.
    # 14.08.26: neue Free-Modelle nach Live-Check gegen den echten OpenRouter-
    # Katalog + echtem Testaufruf im Produktions-Batch-Format (4 Items,
    # max_tokens=1500) hinzugefuegt. gpt-oss-20b lief im Test sofort sauber
    # (JSON vollstaendig, 4/4 ids, echtes Deutsch). Die vier Nemotron-Modelle
    # brauchten dafuer den reasoning:{enabled:false}-Schalter in
    # _call_llm_api() (sonst verbrennen sie das ganze Token-Budget im
    # unsichtbaren Denkprozess und liefern nie die Antwort) - siehe Kommentar
    # dort. Alle 5 danach live verifiziert: vollstaendiges 4/4-JSON, deutsch.
    # 22.08.26: openai/gpt-oss-20b:free ENTFERNT. Es war bis zum 21.08. der
    # Arbeitspferd-Slot (die meisten "Batch N OK mit ..."-Zeilen im Log liefen
    # darueber), ist seitdem aber aus dem OpenRouter-Katalog verschwunden --
    # Live-Abgleich gegen /api/v1/models am 22.08.: nicht mehr vorhanden.
    # Danach 63x HTTP 404 + 52x leere Antwort + 7x 429 in einem Log-Fenster,
    # zusammen rund 135 Fehlaufrufe. Sein Wegfall ist auch die Ursache dafuer,
    # dass Uebersetzungen scheiterten und Artikel still verworfen wurden.
    # 26.08.26 NEU, live im Produktions-Batch-Format vermessen (4 Titel,
    # max_tokens=1500, derselbe Prompt-Aufbau wie summarize_news):
    #   minimax/minimax-m3:free                2.9s  4/4  sauberes Deutsch
    #   nvidia/nemotron-3-ultra-550b-a55b:free 3.1s  4/4  sauberes Deutsch (reasoning:false)
    # Beide vor gemma einzusortieren waere falsch -- gemma ist im Zweifel
    # besser im Deutschen; sie stehen hier als erste ECHTE Auffangstufe, weil
    # gemma/glm im Messfenster 25.-26.08. zu ueber 90% auf 429 liefen.
    # Ebenfalls im selben Test durchgefallen, deshalb NICHT aufgenommen:
    #   dots-studio/dots-3-note-preview:free   1500 Tokens verbrannt, Antwort leer
    #   thinkingmachines/inkling(-small):free  HTTP 403 (kein Zugang mit diesem Key)
    #   minimax/minimax-m2.7:free              4/4, aber 22.9s -- zu langsam als Free-Slot
    # 14.09.26 ENTFERNT an dieser Stelle: minimax/minimax-m3:free und z-ai/glm-5.2:free
    # (aus dem Katalog verschwunden), nvidia/nemotron-3-super-120b-a12b:free (0 Erfolge);
    # nemotron-3-ultra steht jetzt oben. Messwerte siehe Block am Listenanfang.
    # 26.08.26 ENTFERNT: nvidia/nemotron-3-nano-30b-a3b:free und
    # nvidia/nemotron-nano-9b-v2:free. Beide seit dem 22.08. nicht mehr im
    # OpenRouter-Katalog (live gegen /api/v1/models geprueft) - im Log-Fenster
    # 25.-26.08. zusammen 104x HTTP 404, kein einziger Treffer. modell_check.py
    # hat sie in JEDEM CI-Lauf gemeldet, aber der Schritt laeuft mit
    # continue-on-error und ohne --streng: der Befund stand nur in der
    # Actions-Ausgabe, die niemand liest. Siehe Workflow-Aenderung vom 26.08.
    # 26.08.26 abends ENTFERNT: nvidia/nemotron-3.5-lightning:free.
    # Bilanz ueber zwei Log-Fenster: 25./26.08. 52x "Expecting value: line 1
    # column 1" (= leere/kaputte Antwort), 26.08. nach dem Umbau nochmal 10x
    # derselbe Fehler. In Summe 62 Versuche, NULL erfolgreiche Batches. Der
    # reasoning:false-Schalter greift, es liefert trotzdem nichts. Steht nur
    # noch als Latenz in der Kaskade.
    # Ebenfalls beobachtet, aber (noch) drin: nvidia/nemotron-3-ultra-550b-a55b:free.
    # Im Einzeltest 3.1s und 4/4, im Produktionslauf vom 26.08. nur 1 Treffer
    # bei 10 Versuchen (4x leerer Content, 3x abgeschnittener JSON-String,
    # 2x Sprachmix). Lehre fuer den naechsten Modelltausch: ein Einzelaufruf
    # sagt wenig, weil er weder Rate-Limit noch Lastspitze sieht. Erst nach
    # einem vollen Tag beurteilen, nicht nach einem Nachmittag.
    # stealth/ox-alpha (22.08.26): anonymes Testmodell bei OpenRouter, gratis
    # bei 1M Kontext. Live geprueft, Ergebnis gemischt:
    #   Uebersetzung (1500 Tokens): 4/4, sauberes Deutsch -- aber 24,5 Sekunden.
    #                               Zum Vergleich: gemini-lite 2,3s, qwen 3,7s.
    #   Scoring (150 Tokens):       LEER, 150 Tokens im Reasoning verbraucht.
    #   reasoning:{enabled:false}:  HTTP 400 "Reasoning is mandatory for this
    #                               endpoint and cannot be disabled."
    # Deshalb ABSICHTLICH als LETZTES Free-Modell und NICHT in MODELLE_POSTS:
    # dort laufen die 150-Token-Aufrufe von score_cluster_llm, und der Schalter,
    # der die Nemotrons rettet, greift hier nicht.
    # Zwei Dinge im Blick behalten: Stealth-Modelle verschwinden ohne Ankuendigung
    # (genau das ist gpt-oss-20b:free am 21.08. passiert), und der Anbieter ist
    # anonym -- was hier an Prompts hingeht, sind oeffentliche Schlagzeilen,
    # nichts Vertrauliches. Faellt es weg, greift einfach der naechste Eintrag.
    # 26.08.26 abends ENTFERNT: stealth/ox-alpha ist aus dem Katalog
    # verschwunden (modell_check.py meldet es als TOT, live gegen
    # /api/v1/models geprueft) - im Nachmittagslauf 10x HTTP-Fehler, 0 Treffer.
    # Genau die Lebensdauer, die der Kommentar oben vorhergesagt hat: vier
    # Tage. Stealth-Slots sind Leihgaben, keine Infrastruktur.
    # Kostenpflichtige Anker - nur wenn alle Free-Modelle 429 oder leer liefern.
    # 22.08.26 im Batch-Format live vermessen (4 Artikel, max_tokens=1500):
    #   qwen3.7-flash          $0.03/$0.13 je 1M   3.7s   4/4 sauber
    #   gemini-2.5-flash-lite  $0.10/$0.40 je 1M   2.3s   4/4 sauber
    #   llama-3.3-70b-instruct $0.10/$0.32 je 1M          bisheriger Anker
    # qwen zuerst: rund dreimal billiger als llama bei gleicher Qualitaet.
    # Hochgerechnet auf vier Laeufe taeglich liegt der Monatspreis bei etwa
    # $0.40 (qwen) bzw. $1.20 (gemini-lite) -- die teureren Gemini-3.x-Modelle
    # koennen dasselbe, kosten aber das Zehnfache und sind hier nicht noetig.
    # 26.08.26: qwen/qwen3.7-flash ENTFERNT. Der Kommentar vom 22.08. oben
    # sagt, es liefere bei 1500 Tokens sauber -- das Log widerlegt das:
    # 44x "leerer Content (Reasoning-Budget aufgebraucht?)" im Fenster
    # 25.-26.08., kein einziger Treffer. Das sind BEZAHLTE Aufrufe ohne
    # jedes Ergebnis, im Uebersetzungs-Pfad mit vollem 1500-Token-Budget.
    # Das reasoning:{enabled:false}-Gegenmittel greift nur fuer nvidia/.
    # Wieder aufnehmen erst nach erneuter Live-Messung, nicht auf Verdacht.
    # 02.10.26 neu geordnet (Daniel: "was stabil laeuft, kriegt Vorrang"). Produktionspfad,
    # 21 Artikel, 3 Runden (ox-analyse/MESSUNG_021026_Uebersetzer-Partner.md):
    # llama-3.3 Ø 17,7/21 (am stabilsten, langsam), gemini-2.5-flash-lite Ø 15,3 (10 s),
    # gemma-4-26b Ø 12,7, nemotron-ultra bezahlt Ø 7 (lohnt nicht), laguna:free 4/8 + 429.
    # Erfunden hat keines etwas (Jev-Satzpruefung).
    "meta-llama/llama-3.3-70b-instruct",               # stabilster Partner fuer ultra
    "google/gemini-2.5-flash-lite",                     # schnell, zweite Wahl
    # 06.11.26 entfernt: "poolside/laguna-s-2.1:free" - seit 31.10. 14:01 UTC nicht mehr im
    # OpenRouter-Katalog (modell_check.py: TOT, Annotation in jedem Lauf). Gegenprobe:
    # /api/v1/models/poolside/laguna-s-2.1:free/endpoints liefert "endpoints": [] (ohne
    # :free genauso), im Katalog steht kein Poolside-Modell mehr, also kein Nachfolger.
    # Produktion 31.10.-06.11.: 57x HTTP 404, 0 Treffer. Letzter Erfolg 29.10.
    # Damit war nemotron-ultra oben der einzige Gratis-Slot (bis 26.12.26, siehe unten). Neuen Gratis-Slot
    # erst nach Produktionsformat-Test aufnehmen, nicht auf Verdacht.
    "google/gemma-3-27b-it",                            # letzter bezahlter Fallback
    # 26.12.26 Notnagel ohne Guthaben. Am 23.12. war das OpenRouter-Guthaben leer (HTTP 402) und
    # nemotron-ultra oben seit 24.12. tot (HTTP 404), 785 Pakete in Folge ohne Uebersetzung.
    # Bewusst GANZ hinten: mit Guthaben uebersetzen die besseren bezahlten Modelle, ohne Guthaben
    # kosten deren Absagen rund 1 s je Paket. Produktionsformat-Test 26.12. (3 Laeufe, ohne
    # Nachdenken, Waermegrad 0,3): 19 von 24, 44 von 48 und 43 von 48 Artikeln, meist 5 bis 8 s
    # je Paket. Inhalt meist richtig, Deutsch schwaecher als bei nemotron-ultra (verlorene
    # Umlaute und Prompt-Woerter faengt _item_kaputt ab). Getestet und NICHT aufgenommen:
    # glm-5.3:free, intellect-4:free, particle-1:free, gemma-4-31b:free, gemma-4-26b:free
    # (0 bis 4 von 24, 429 oder 402), flint-v1.1:free (400), nemotron-3.5-lightning:free und
    # nemotron-3-nano-omni:free (23 und 24 von 24, aber mehrere Sinnfehler).
    "nvidia/nemotron-3.5-super-vl:free",
]
if UEBERSETZUNG_CLAUDE:
    MODELLE.insert(0, UEBERSETZUNG_CLAUDE)
# Waermegrad je Modell, nur in summarize_news. Nicht genannte Modelle laufen wie bisher ohne Angabe.
UEBERSETZUNG_WAERME = {"nvidia/nemotron-3.5-super-vl:free": 0.3}
# 26.12.26 Zwei Sperren in _item_kaputt, beide aus dem Modelltest. Gemessen an 5070 Eintraegen im
# summary-cache: 4 und 9 Treffer, alle echte Fehler. Verworfene Artikel fragt die Nachzuegler-Runde neu.
# 1) Woerter aus unserem Prompt: "Kein Anriss vorhanden.", "laut Anriss", "Der Original-Titel fragt".
_PROMPTWORT = re.compile(r"\bAnriss\b|\bOriginal-?Titel\b|^\W*keiner\W*$", re.I)
# 2) Verlorene Umlaute: "veroffentlicht", "konnen", "groe". Nur Formen, die es ohne Umlaut nicht gibt.
#    26.12.26 abends erweitert (Lauf 16 UTC: "einschrankt", "fugt", "KI-Angste" gingen durch). Grundlage
#    sind die haeufigsten Umlautwoerter im summary-cache. Bewusst NICHT dabei, weil es das Wort ohne
#    Umlaut gibt: wurde, konnte, hatte, mochte, hoher, langer, Losung, losen, gestutzt, Lucke, Lander,
#    Plane, Falle, Schaden, lasst, halt, Handler, Kaufer, Grunder, Bucher (Nachnamen). "Prufrock" ist
#    eine Maschine der Boring Company.
_UMLAUT_WEG = re.compile(r"\b(?:" + "|".join((
    r"[Ff]ur|(?:da|hier|wo)fur|uber|(?:[Gg]egen|[Dd]ar|hier|wor)uber|konnen|konne|mussen|musse|[Ww]ahrend",
    r"[Zz]uruck\w*|Ruck(?:kehr|tritt|gang|zug|schlag)\w*|spater\w*|[Ff]unf|zwolf|schlagt|horen|gehort|Anhorung\w*",
    r"groe[nmrs]?|großte[nmrs]?|starkere[nmrs]?|starkste[nmrs]?|starkt|[Vv]erstark(?:t|en)",
    r"\w*[Oo]ffentlich\w*|(?:er|ge)?offn(?:et\w*|en|ung\w*)|Eroffnung\w*",
    r"\w*gefuhrt\w*|\w*fuhrung(?:en|s\w*)?|\w*[Ff]uhrungs\w+|\w*fuhrt|fuhrende[nmrs]?|(?:ein|aus|durch)zufuhren",
    r"[Uu]ber(?:nahm|nehm|nimm|nomm|wach|pruf|trag|treff|triff|troff|setz|sicht|hol|arbeit|rasch|zeug)\w*",
    r"[Kk]unstlich\w*|\w*[Kk]unftig\w*|[Zz]usatzlich\w*|\w*[Mm]oglich\w*|[Uu]nterstutz\w*|KI-gestutzt\w*",
    r"[Vv]erander\w*|Anderung\w*|geandert\w*|[Vv]erfug\w*|(?:hin)?(?:zu)?(?:ge)?fugt\w*|hinzu(?:zu)?fugen",
    r"(?:[Ee]in|[Bb]e)(?:ge|zu)?schrank\w*|\w+beschrankung\w*|[Vv]erscharf\w*|[Vv]erzoger\w*|[Vv]erlanger\w*",
    r"Geschaft\w*|Anhanger\w*|\w*[Pp]rasident\w*|\w*[Pp]rasent\w*|\w*[Bb]ehorde\w*|\w*[Aa]ngsten?|Vorwurfen?",
    r"Sudkorea\w*|Sudost\w*|[Ee]uropaisch\w*|(?:aus|in)landisch\w*|[Ee]rklar\w*|[Bb]estatig\w*|[Bb]enotig\w*",
    r"(?:[Aa]n(?:ge)?)?kundigt\w*|[Aa]nkundig\w*|Kundigung\w*|\w*[Ff]ahig\w*|\w*[Pp]ruf(?!rock)\w*|[Bb]efurcht\w*",
    r"\w*[Nn]achste?[nmrs]?|\w*[Ss]tandig\w*|\w*[Aa]bhangig\w*|[Ee]rhoh\w*|[Tt]atsachlich\w*|\w*gunstig\w*",
    r"[Gg]efahrlich\w*|[Gg]efahrde\w*|\w*[Pp]ersonlich\w*|\w*[Ss]chlussel\w*|[Gg]esprach\w*|Geruchten?",
    r"\w*(?:tag|jahr|wochent)lich\w*|[Aa]hnlich\w*|[Vv]organger\w*|Okosystem\w*|[Ee]rganz\w*|[Ee]nttausch\w*",
    r"[Mm]itgrunder\w*|[Gg]egrundet\w*|Grundung\w*|Verkaufer\w*|Borsen\w+|(?:Milliard|Million)ar(?:e|en|s|in)?",
    r"Kapazitat\w*|\w{3,}[^\Wbz]itat(?:en|s)?|(?:be)?kampf(?:t|te|en)|[Bb]ewaltig\w*|lauft|fallt|wachst|verlasst",
    r"[Ww]ettrusten|(?:Aktien|Finanz|Kapital)markten?|Markten?|Beitragen?|Bemuhung\w*|[Ee]nthull\w*|[Ss]chutz(?:t|en)",
)) + r")\b")
NACHZUEGLER_MAX = 12   # 02.10.26: einzeln aussortierte Artikel bekommen eine zweite Runde (0 = aus)

# 30.11.26 Blindvergleich der Uebersetzung (Daniel: "du darfst das einbauen", Entscheidungsvorlage
# ENTSCHEIDUNG_301126_Uebersetzung-und-R5.md, Option 3). Heute uebersetzt fast nur das Gratis-Modell
# nemotron-3-ultra. Ob ein bezahltes Modell besser schreibt, ist nicht gemessen. Darum uebersetzt
# UEBERSETZUNG_VERGLEICH jedes erfolgreiche Paket im Schatten noch einmal mit demselben Prompt.
# Seite, Cache und Modell-Bilanz bleiben unberuehrt, beide Fassungen landen nur in VERGLEICH_DATEI.
# Danach werden sie ohne Modellnamen nebeneinander gelesen (Sprachfehler, Sinnfehler).
# Endet von selbst nach VERGLEICH_MAX Paaren (etwa 10 neue Titel je Lauf, also rund 2 Tage).
# Kosten gemini-2.5-flash-lite: etwa 0,06 Cent je Paket. Kill-Switch: UEBERSETZUNG_VERGLEICH = "".
UEBERSETZUNG_VERGLEICH = "google/gemini-2.5-flash-lite"
VERGLEICH_DATEI = "uebersetzung_vergleich.json"
VERGLEICH_MAX = 160

# NEU: Separate Modellliste für Post-Generierung
# Gemma-4-31b schreibt bessere deutsche Posts als Llama – empirisch aus Logs bestätigt.
# Reihenfolge bewusst anders als MODELLE: Gemma zuerst, Llama als Fallback.
MODELLE_POSTS = [
    # 25.09.26 entfernt: "google/gemma-4-31b-it:free" - letzte 10 Laeufe (ki_news.log)
    # 224 Nennungen, 0 Erfolge (502/504/429); kostete je Lauf ~10 Fehlversuche in
    # score_cluster_llm. gemma-4-26b lieferte am 24.09. noch Posts, bleibt.
    # 01.10.26: ":free"-Variante tot - HTTP 402 in allen 10 Laeufen 29.09.-01.10. (40-56
    # Fehlversuche je Lauf), Ursache: Googles AI-Studio-Guthaben hinter dem Gratis-Endpunkt
    # leer. Bezahlte Variante ($0.08/$0.26 je 1M, billiger als gemini-2.5-flash-lite):
    # Produktionsformat-Test 01.10. 8/8 in 16 s. Gratis-Alternativen im selben Test:
    # dots-3-note-preview:free 0/8, nemotron-3-super:free 0/8 (beide leer, Reasoning).
    "google/gemma-4-26b-a4b-it",                       # Gemma (DE-Format, Scampy-6)
    # 14.08.26: :free-IDs von llama-3.3-70b-instruct/hermes-3-405b entfernt,
    # siehe Begruendung bei MODELLE oben - identischer Befund (100% 404).
    # gpt-oss-20b ergaenzt (live getestet, siehe MODELLE oben) - die Nemotron-
    # Modelle bewusst NICHT hier: diese Liste bedient auch score_cluster_llm
    # mit nur 150 Tokens Budget, dort noch nicht gegen reasoning:false getestet.
    # 22.08.26: gpt-oss-20b:free entfernt, Begruendung bei MODELLE oben.
    # Nemotron bleibt auch hier draussen -- diese Liste bedient score_cluster_llm
    # mit nur 150 Tokens Budget, und dort verbrennen Reasoning-Modelle alles.
    #
    # qwen/qwen3.7-flash steht aus genau demselben Grund NICHT hier, obwohl es
    # in MODELLE der billigste Anker ist. Nachgemessen am 22.08. im echten
    # 150-Token-Pfad: Antwort leer, completion_tokens=152, davon
    # reasoning_tokens=150 -- das gesamte Budget im unsichtbaren Denken
    # verbraucht, wie bei den Nemotrons. Bei 1500 Tokens (MODELLE) liefert es
    # dagegen sauber. Hier waere es ein BEZAHLTER Aufruf ohne jedes Ergebnis.
    # Der reasoning:{enabled:false}-Schalter greift nur fuer nvidia/-Modelle,
    # siehe _call_llm_api().
    #
    # gemini-2.5-flash-lite dagegen im selben Test: '85' nach 2 Tokens, 1.2s,
    # reasoning_tokens=0. Passt.
    "google/gemini-2.5-flash-lite",                     # 150-Token-Pfad live geprueft
    "meta-llama/llama-3.3-70b-instruct",               # bisheriger Paid-Anker, ebenfalls geprueft
    "google/gemma-3-27b-it",                            # Letzter Fallback
]

# 429-Circuit-Breaker (02.07.26): gemma-4-31b:free ist praktisch dauerhaft
# rate-limited, wurde aber von JEDEM Batch erneut zuerst probiert - Messung
# (Log 02.07., 05:00-Lauf): 47 von 55 Minuten Laufzeit waren 429-Fehlversuche
# plus Latenz der Fallback-Modelle. Nach N aufeinanderfolgenden 429 desselben
# Modells wird es fuer den REST DES LAUFS uebersprungen (in-memory, kein State).
_MODEL_429_STREAK = {}
_MODEL_429_LIMIT = 3

# ── Lauf-Bilanz (26.08.26) ───────────────────────────────────────────────
# Warum: die Modellliste ist zwischen dem 21. und 25.08. lautlos zerfallen --
# sieben von zwoelf Eintraegen lieferten nichts mehr, ein einziges Modell
# (gemini-2.5-flash-lite) trug 26 von 44 erfolgreichen Batches. Sichtbar war
# das nur, wenn man 532 Batch-Zeilen im Log auszaehlt. Genau das hat niemand
# getan, und die Degradation lief fuenf Tage. Diese eine Zeile am Laufende
# macht daraus einen Blick:
#   BILANZ: Batches 12/9 OK | Traeger: gemini-2.5-flash-lite 7x, ... | Guard verwarf 3 Artikel
# Faustregel fuer den taeglichen Check: traegt EIN Modell mehr als die Haelfte
# der Batches, ist die Liste schon halb tot -- unabhaengig davon, ob im Log
# eine Exception steht.
_BATCH_VERSUCHE = 0
_BATCH_OK = {}          # modell -> Anzahl erfolgreicher Batches
_GUARD_VERWORFEN = 0    # Artikel, die der Sprach-Guard aus news.json geworfen hat
_GUARD_GEPRUEFT = 0     # Artikel, die der Sprach-Guard in diesem Lauf angesehen hat (fuer den Waechter)


def _waechter_pruefen(versucht, ok_je_modell, geprueft, verworfen):
    """Lauf-Waechter (17.10.26): meldet nur, wenn die Uebersetzung WIRKLICH ausfaellt.
    Hintergrund: Faellt der Uebersetzer aus, wirft der Sprach-Guard englische Meldungen weg,
    statt den Lauf zu kippen - die Seite duennt dann still aus, der Lauf bleibt gruen.
    Die alte BILANZ-WARNUNG (ein Modell traegt >=70 %) feuert seit Wochen bei jedem Lauf
    (llama-3.3 ist de facto der Standard) und wird deshalb ueberlesen. Der Waechter prueft
    darum das ERGEBNIS, nicht die Verteilung. Gemessene Normalwerte 15.-17.10.26: Batch-Quote
    ab 75 %, Guard verwirft 0 bis 1 Artikel von ~200. Gibt eine Liste von Meldungen zurueck."""
    ok = sum(ok_je_modell.values())
    meldungen = []
    if versucht >= 4 and ok == 0:
        meldungen.append("Uebersetzung ausgefallen: %d Batches versucht, keiner OK." % versucht)
    elif versucht >= 8 and ok < versucht * 0.5:
        meldungen.append("Uebersetzung wackelt: nur %d von %d Batches OK." % (ok, versucht))
    if verworfen >= 5 and geprueft and verworfen >= geprueft * 0.10:
        meldungen.append("Sprach-Guard verwirft %d von %d Artikeln (%.0f %%) - die Seite duennt aus."
                         % (verworfen, geprueft, 100.0 * verworfen / geprueft))
    return meldungen


# Guthaben-Warnung (26.12.26): Am 23.12. war das OpenRouter-Guthaben leer. Gemerkt hat es
# erst der Waechter oben, da war die Uebersetzung schon ausgefallen. Diese Warnung kommt vorher,
# am Laufende per Telegram, hoechstens einmal je UTC-Tag (Datum in telegram_state.json).
# Der Betrag steht NUR in der Telegram-Nachricht: ki_news.log und telegram_state.json sind oeffentlich.
# Kill-Switch: GUTHABEN_WARN_DOLLAR = 0.
GUTHABEN_WARN_DOLLAR = 3.0


def _guthaben_lesen():
    """Restguthaben bei OpenRouter in Dollar oder None, wenn es nicht lesbar ist."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/credits",
                                 headers={"Authorization": f"Bearer {OPENROUTER_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read())["data"]
        return float(d["total_credits"]) - float(d["total_usage"])
    except HTTPError as e:
        logger.warning("Guthaben nicht lesbar: HTTP %s", e.code)
    except Exception as e:
        logger.warning("Guthaben nicht lesbar: %s", type(e).__name__)
    return None


def _guthaben_melden(pfad="telegram_state.json"):
    """Warnt Daniel, bevor das Guthaben leer ist. Gibt fuer Log und Test einen kurzen Status zurueck."""
    if GUTHABEN_WARN_DOLLAR <= 0 or not OPENROUTER_KEY:
        return "aus"
    rest = _guthaben_lesen()
    if rest is None:
        return "nicht lesbar"
    if rest >= GUTHABEN_WARN_DOLLAR:
        logger.info("Guthaben: ueber der Warnschwelle")
        return "ok"
    logger.warning("Guthaben: unter der Warnschwelle, OpenRouter aufladen")
    print("::warning title=OpenRouter-Guthaben::unter der Warnschwelle, bitte aufladen", flush=True)
    heute = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        stand = json.loads(Path(pfad).read_text(encoding="utf-8"))
    except Exception:
        # Ohne lesbare Datei nicht senden: Ein Neuschreiben wuerde sent_links verlieren.
        logger.warning("Guthaben: %s nicht lesbar, keine Nachricht", pfad)
        return "kein Stand"
    if stand.get("guthaben_gewarnt") == heute:
        return "heute schon gewarnt"
    if not TELEGRAM_TOKEN:
        return "kein Token"
    if rest <= 0:
        text = ("\u26a0\ufe0f <b>OpenRouter-Guthaben ist leer</b>\nPosts, Bewertung und Recherche fallen aus, "
                "die Übersetzung hängt allein an den Gratis-Modellen.")
    else:
        text = ("\u26a0\ufe0f <b>OpenRouter-Guthaben wird knapp</b>\nNoch %s Dollar. Ist es leer, fallen Posts, "
                "Bewertung und Recherche aus." % ("%.2f" % rest).replace(".", ","))
    if not _telegram_send_message(text + "\nAufladen: https://openrouter.ai/settings/credits"):
        return "Versand fehlgeschlagen"
    stand["guthaben_gewarnt"] = heute
    Path(pfad).write_text(json.dumps(stand, ensure_ascii=False, indent=2), encoding="utf-8")
    return "gewarnt"


_VERWORFEN_LISTE = []   # 25.09.26 (D4): dieselben Artikel einzeln, -> verworfen.json


def _verworfen_schreiben(pfad, liste, tage=14):
    """Haengt die im Lauf verworfenen Artikel an verworfen.json an (je Link ein
    Eintrag mit Zaehler, erstes/letztes Datum), haelt `tage` Tage. Nur Protokoll -
    wer verworfen wurde, kommt im naechsten Lauf wieder dran; die Datei zeigt, ob
    und wie lange Artikel wiederholt an der Uebersetzung scheitern."""
    try:
        alt = json.loads(Path(pfad).read_text(encoding="utf-8")) if Path(pfad).exists() else {}
    except Exception:
        alt = {}
    eintraege = alt.get("eintraege", {}) if isinstance(alt, dict) else {}
    jetzt = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for v in liste:
        e = eintraege.setdefault(v["link"], {"quelle": v["quelle"], "titel": v["titel"],
                                             "erstmals": jetzt, "anzahl": 0})
        e["anzahl"] += 1
        e["zuletzt"] = jetzt
        e["titel"] = v["titel"]
    grenze = (datetime.now(timezone.utc) - timedelta(days=tage)).isoformat(timespec="seconds")
    eintraege = {l: e for l, e in eintraege.items() if e.get("zuletzt", "") >= grenze}
    Path(pfad).write_text(json.dumps({"_hinweis": "Sprach-Guard-Protokoll (ki_news.py), %d Tage" % tage,
                                      "stand": jetzt, "eintraege": eintraege},
                                     ensure_ascii=False, indent=1), encoding="utf-8")

def _model_blocked(model):
    return _MODEL_429_STREAK.get(model, 0) >= _MODEL_429_LIMIT

def _model_note_429(model):
    _MODEL_429_STREAK[model] = _MODEL_429_STREAK.get(model, 0) + 1
    if _MODEL_429_STREAK[model] == _MODEL_429_LIMIT:
        logger.warning("Modell %s: %dx 429 in Folge - wird fuer den Rest des Laufs uebersprungen",
                       model, _MODEL_429_LIMIT)

def _model_note_ok(model):
    _MODEL_429_STREAK[model] = 0

# NEU: Ollama – lokaler Provider (wird automatisch erkannt, GitHub Actions ignoriert das)
# Setup: https://ollama.ai → `ollama pull gemma3:27b` oder `ollama pull gemma2:27b`
# Wenn OLLAMA_HOST gesetzt ist UND ein Server antwortet, werden Ollama-Modelle
# an ERSTER Stelle in MODELLE_POSTS eingefügt (kein Rate-Limit, kostenlos).
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODELS_POSTS = [
    "ollama/gemma3:27b",    # Beste Qualität lokal
    "ollama/gemma2:27b",    # Fallback
    "ollama/llama3.3:70b",  # Llama lokal
]

def _detect_ollama_models():
    """Prüft welche Ollama-Modelle lokal verfügbar sind. Gibt [] zurück wenn kein Server."""
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags")
        with urllib.request.urlopen(req, timeout=2) as r:
            data = json.loads(r.read())
            available = {m["name"].split(":")[0] for m in data.get("models", [])}
            matched = []
            for om in OLLAMA_MODELS_POSTS:
                name = om.replace("ollama/", "").split(":")[0]
                if name in available:
                    matched.append(om)
            if matched:
                logger.info("Ollama verfügbar – %d Modelle: %s", len(matched), matched)
            return matched
    except Exception:
        return []  # Kein Ollama-Server – kein Problem

SOURCE_COLORS = {
    "The Decoder": "#1d9bf0",
    "TechCrunch AI": "#ff6b35",
    "Ars Technica": "#16a34a",
    "MIT Tech Review": "#dc2626",
    "Heise": "#ca8a04",
}

THREAD_LABELS = ["Hook", "Kontext", "Kaskade", "Gruselig", "Konsequenz", "Fazit"]

# -------------------------
# NEU: Story-Scoring & Clustering
# -------------------------

# Quellen-Prestige: höhere Zahl = glaubwürdiger / reichweitenstärker
SOURCE_PRESTIGE = {
    "Bloomberg":      5,
    "The Decoder":    5,
    "TechCrunch AI":  5,
    "Heise":          5,
    "Ars Technica":   5,
    "Wired":          5,
    "The Verge":      5,
    "Golem":          5,
    "SiliconAngle":   5,
    "TechRepublic":   5,
    "Caschy Blog":    5,
    "CNet":	      5,
    "CNBC":           5,
    "NYT Technology":  5,
    # Gizmodo entfernt (blockiert GitHub Actions)
    # Primärquellen (direkt vom Hersteller) – höher gewichtet als Media
    "Anthropic News":     10,
    "Anthropic Research": 10,
    "Meta AI Blog":       10,
    "Google AI Blog":     10,
    "xAI News":           10,
    "Mistral News":       10,
    "OpenAI":             10,
    "The Batch":          5,
}

# Wichtigkeits-Keywords → Punktebonus
# Tuple: (keyword, punkte)
IMPORTANCE_KEYWORDS = [
    # Mega-Events (15 Punkte) – echte Nachricht, nicht nur ein Update
    ("ban", 15), ("banned", 15), ("verboten", 15), ("lawsuit", 15), ("klage", 15),
    ("billion", 15), ("milliard", 15), ("fired", 15), ("entlassen", 15),
    ("merger", 15), ("acqui", 15), ("übernimmt", 15), ("shutdown", 15),
    ("regulation", 15), ("gesetz", 15), ("verbot", 15),
    ("valuation", 15), ("bewertung", 15),
    # Neue Modelle / Fähigkeiten – KERN einer KI-News-Seite, höher als Finanzierung.
    # Bug-Fix (14.07.26): nackte "model"/"modell"-Treffer entfernt - zu generisch
    # (matcht Apple Pencil, Autos, Geschaeftsmodelle...), s. Kommentar bei
    # KI_KEYWORDS_SUBSTR. Die verbleibenden Begriffe sind spezifisch genug, um
    # echte Modell-Launches ohne Fehlalarme zu erkennen.
    ("open-weight", 12), ("open weight", 12),
    ("state-of-the-art", 12), ("outperforms", 10), ("übertrifft", 8), ("beats", 8),
    ("open source", 10), ("open-source", 10),
    # Wichtige Ereignisse (10 Punkte)
    ("launch", 10), ("release", 10), ("veröffentlicht", 10), ("vorgestellt", 10),
    ("unveils", 10), ("introduces", 8), ("einführung", 8),
    ("breakthrough", 10), ("durchbruch", 10), ("opens", 8), ("patent", 10),
    # Finanzierung ENTSCHÄRFT: kleine Seed/Series-A-Runden sind Nebengeräusch.
    # Nur große Runden bleiben über "billion"/"valuation" oben. "million" entfernt
    # (war Haupttreiber für No-Name-Startup-Rauschen vor Modell-News).
    ("funding round", 5), ("raises $", 5), ("funding", 3), ("investment", 5), ("raises", 3),
    # Interessante Entwicklungen (5 Punkte)
    ("study", 5), ("studie", 5), ("research", 5), ("warnt", 5),
    ("kritik", 5), ("erstmals", 5), ("kostenlos", 5),
]


# -------------------------
# Release-Signatur (Fix 18.08.26, V2)
# -------------------------
# score_cluster() ist der Tuersteher fuer die LLM-Bewertung (pick_top_news:
# nur die Top-N nach Legacy-Score bekommen einen LLM-Call). Seit dem
# 14.07.-Fix, der "model"/"modell" als zu generisch entfernte, gibt es kein
# Signal mehr fuer "hier erscheint ein neues Modell". Eine Hersteller-
# Ankuendigung am Tag 0 hat 1 Quelle -> ~25 Punkte -> unter der Schwelle.
# Gemessen an archive.json (08.-18.08.): 105 Artikel auf base_score 25,
# darunter 12 echte Launches ("Claude Opus 5 wird vorgestellt" = Rang 114/155).
#
# Der Bonus ist KEIN Ranking, sondern ein Kandidatenfilter: er oeffnet die
# Tuer zur LLM-Bewertung. Ein Fehltreffer kostet einen LLM-Call, keine
# Sichtbarkeit — das LLM stuft ihn danach selbst zurueck.
#
# Bewusst NICHT wieder eingefuehrt: nacktes "model"/"modell". Die Signatur
# verlangt ein Release-Verb UND (Modellfamilie ODER Herstellerquelle) —
# der Apple-Pencil-Fehlalarm vom 14.07. erfuellt das nicht.

FIRST_PARTY_SOURCES = {
    "OpenAI", "Anthropic News", "Anthropic Research", "Meta AI Blog",
    "xAI News", "Mistral News", "Qwen Blog", "Kimi Blog",
    "Google AI Blog", "DeepMind",
}

# Trennbare Verben als Satzklammer suchen, NICHT mit fester Wortdistanz:
# "xAI stellt Grok Build vor" hat zwei Woerter dazwischen, "Google stellt das
# neue Gemini 3.7 Flash Modell fuer Programmierung und KI-Agenten vor" acht.
RELEASE_TRENNBAR = re.compile(
    r"(stellt\b.*\bvor\b|führt\b.*\bein\b|bringt\b.*\b(heraus|auf den markt)\b)", re.I)

RELEASE_DIREKT = re.compile(
    r"(vorgestellt|vorstellung von|veröffentlicht|veroeffentlicht|eingeführt|"
    r"launcht|launches|unveils|introduc\w+|debuts|releases?|ist da|is here|"
    r"jetzt verfügbar|now available|ab sofort verfügbar|angekündigt|startet)", re.I)

MODELL_FAMILIEN = re.compile(
    r"\b(gpt|claude|gemini|llama|mistral|qwen|deepseek|grok|kimi|glm|opus|"
    r"sonnet|haiku|muse|sora|veo|imagen|flux|nova|command|phi|falcon|voxtral|"
    r"nemotron|daybreak|mai-code|seedance|minimax)\b", re.I)

# An echten Fehltreffern kalibriert: trotz Release-Verb kein Produkt-Launch.
KEIN_LAUNCH = re.compile(
    r"(preisgestaltung|preise|preis|abrechnung|tarif|"
    r"forschungsartikel|forschungsagenda|technische blogs|whitepaper|"
    r"bösartig|angriff|schwachstelle|sicherheitsvorfall|"
    r"einheit|abteilung|team|stellt\s+\S+\s+ein\b|einstellung|"
    r"meetup|hackathon|summit|konferenz|webinar)", re.I)

# Hersteller-Case-Studies: Marketing im Nachrichtenkanal. Greift unabhaengig
# davon, ob der Satz mit "Wie" beginnt. Partnerschafts- und Kooperations-
# meldungen bekommen bewusst KEINEN Malus — die sind oft echte News.
CASE_STUDY = re.compile(
    r"(wie\s+\S+.*(nutzt|verwendet|transformiert|optimiert|einsetzt)|"
    r"case study|customer story|erfahrungsbericht|customer journey|"
    r"\b(optimiert|transformiert|automatisiert|beschleunigt)\b.*"
    r"\bmit\s+(chatgpt|claude|gemini|copilot|mistral|grok)\b)", re.I)

RELEASE_BONUS = 20
CASE_STUDY_MALUS = -10


def _release_signal(all_titles: str, sources=()) -> int:
    """Punkte fuer 'hier erscheint ein neues Modell/Produkt'.

    all_titles ist lowercase (kommt aus score_cluster), sources ist die Menge
    der Quellennamen im Cluster.
    """
    if CASE_STUDY.search(all_titles):
        return CASE_STUDY_MALUS
    if KEIN_LAUNCH.search(all_titles):
        return 0
    if not (RELEASE_TRENNBAR.search(all_titles) or RELEASE_DIREKT.search(all_titles)):
        return 0
    if MODELL_FAMILIEN.search(all_titles):
        return RELEASE_BONUS
    if any(s in FIRST_PARTY_SOURCES for s in sources):
        return RELEASE_BONUS
    return 0


# Malus-Keywords → Punkteabzug (senkt Score, filtert nicht hart aus)
# Tuple: (keyword, punkte)
PENALTY_KEYWORDS = [
    # Heise-Selbstvermarktung
    ("webinar", -30), ("academy", -30), ("online-kurs", -25), ("anmeldung", -20),
    ("schulung", -25), ("zertifikat", -20), ("workshop", -15),
    # Gaming / Hardware ohne KI-Relevanz
    ("gaming", -20), ("esports", -30), ("playstation", -30), ("xbox", -30),
    ("nintendo", -30), ("benchmark", -5), (" fps", -20), ("game pass", -30),
    ("grafikkarte test", -20), ("monitor test", -20),
    # Gaming/Entertainment-Genre (Spiele-News ohne echte KI-Relevanz, z.B.
    # "Fantasy-Spiel mit KI-NPCs"). Senkt den Score, filtert nicht hart raus.
    ("open-world", -15), ("open world", -15), ("fantasy", -15), (" rpg", -15),
    ("videospiel", -15), ("video game", -15), ("videogame", -15),
    ("dungeon", -15), ("spieler", -10), ("zähmen", -10),
    # Deals / Commerce
    (" sale", -20), ("deal:", -20), ("discount", -20), ("angebot:", -20),
    ("best buy", -25), ("preis fällt", -15),
    # Gerüchte ohne Substanz
    ("rumor:", -10), ("leak:", -10), ("leaked:", -10), ("könnte kommen", -10),
    # Persoenliche Reaktions-/Meinungs-Posts statt echter News (typisch fuer
    # X-Aggregatoren wie AlignedNews: "Scoble Reacts to...", "X Promotes Y...").
    # Senkt Score, filtert nicht hart raus - falls doch mal wichtig genug.
    ("reacts to", -15), ("promotes", -20), ("offers $", -10),
    ("aligned news", -30),
    # Veranstaltungswerbung (Fund 22.08.26): vier "AI Tinkerers"-Meldungen zu
    # verschiedenen Staedten (Munich, Wellington, Osaka, Seattle) und eine
    # Peking-Barmeldung standen gleichzeitig im Bestand. Der KI-Keyword-Filter
    # greift korrekt -- es SIND KI-Themen -- aber es sind Einladungen, keine
    # Nachrichten. "meetup" steht bereits in KEIN_LAUNCH, das verhindert nur
    # den Release-Bonus und senkt den Score nicht.
    # Eng gefasst (Nachschaerfung 22.08.26 nach Pruefung): die erste Fassung
    # hatte "teilnahme an", "meetup" und "tickets" allein stehen. Das haette
    # echte Nachrichten getroffen -- "EU-Kommission bestaetigt Teilnahme an
    # KI-Sicherheitsgipfel", "Support-Tickets werden von KI beantwortet",
    # "Meetup-Plattform integriert KI-Empfehlungen". Jetzt matchen nur noch
    # Formulierungen, die als Einladung nicht misszuverstehen sind.
    ("ai tinkerers", -30), ("nehmen sie an", -25), ("nehmen sie am", -25),
    ("rsvp", -30), ("jetzt anmelden", -25),
    ("teilnahme an ai ", -25), ("teilnahme am meetup", -25),
    ("meetup in ", -25), ("tickets sichern", -20), ("jetzt tickets", -20),
]

# Score-Labels für Telegram-Log und news.json
# Schwellen angehoben (04.07.26, Backtest 21.06.-01.07. gegen archive.json):
# episch>=40 gab je nach Tag 3-25% "BREAKING" (instabil, entwertet den Begriff),
# >=55 liefert stabil 0-6/Tag - selbst an den Cluster-Inflationstagen 22.-25.06.
# ACHTUNG: Frontend-Pendants in index.html (scoreToLevel, scoreBadge) fuehren
# dieselben Schwellen hartkodiert - immer zusammen aendern!
SCORE_LABELS = [
    (55, "🔥 episch"),
    (35, "⚡ wichtig"),
    (0,  "📰 normal"),
]

# Breite-Boden (23.11.26, Daniel "Ja, bauen"): Eine Story mit mindestens BREITE_BODEN_QUELLEN
# verschiedenen Quellen bekommt mindestens BREITE_BODEN_PUNKTE, egal ob der Score vom LLM oder
# aus dem Legacy-Fallback kommt. Anlass: "Nvidia setzt Jensen Huang wieder als CEO ein" hatte
# 20 Meldungen aus 15 Quellen, das LLM gab 5 und 0 von 65 Punkten (Score 37 und 32, Legacy 65),
# die Story fiel auf Platz 17. Die Quellen zaehlen im LLM-Score nur bis 4 (min(Quellen,4)*8),
# 15 Quellen wogen so viel wie 4. HuggingNews hatte sie mit 170 Tweets auf Platz 7.
# Simuliert auf 61 Laeufen (17.11. 14 UTC bis 23.11. 16 UTC): 7 Anhebungen, alle grosse Themen
# (OpenAI-Klage Kalifornien, Nvidia-Board, Anthropic-IPO), nur 2 Wechsel in den Top 5, beide die
# Huang-Rueckkehr. Kill-Switch: BREITE_BODEN_QUELLEN = 0.
BREITE_BODEN_QUELLEN = 8
BREITE_BODEN_PUNKTE = 60

# Firmen-Namensvarianten, die im Cluster-Matching als zwei verschiedene
# Firmen erscheinen, obwohl es dieselbe ist (Kurzname vs. offizieller Name).
# Fund 26.06.: "ON Semiconductor" (CNBC) und "Onsemi" (SiliconAngle) teilten
# bei derselben Synaptics-Uebernahme nur 1 Keyword ("synaptics") -> Cluster-
# Schwelle (>=2) verfehlt, zwei Karten fuer eine Story. Liste bei Bedarf
# erweitern (gleiches Pattern wie SACHSEN_KW).
COMPANY_ALIASES = {
    "onsemi": "on semiconductor",
}


def _normalize_company_aliases(text):
    t = text.lower()
    for alias, canonical in COMPANY_ALIASES.items():
        t = re.sub(rf"\b{re.escape(alias)}\b", canonical, t)
    return t


def _title_keywords(title):
    """Extrahiert bedeutsame Wörter aus einem Titel (min. 4 Zeichen, keine Stopwörter)."""
    STOPWORDS = {
        "die", "der", "das", "ein", "eine", "und", "oder", "mit", "von", "für",
        "auf", "in", "an", "bei", "zu", "ist", "sind", "hat", "wird", "nach",
        "the", "a", "an", "of", "in", "to", "for", "on", "with", "and", "or",
        "is", "are", "new", "its", "their", "by", "as", "at", "from", "that",
        "this", "was", "has", "have", "will", "über", "nach", "beim", "auch",
        # Generische Finanz-/Füllwörter: clusterten unzusammenhängende Startup-/Finanz-
        # Meldungen zu einem Müll-Cluster zusammen (z.B. alle "X sammelt Y Millionen").
        "million", "millionen", "milliarde", "milliarden", "dollar", "euro", "startup",
        "startups", "prozent", "percent", "raises", "funding", "sammelt", "series",
        # Generische Presse-Floskeln (01.09.26): live gefunden, verschmolzen ueber
        # das gemeinsame Wort drei bzw. zwei tatsaechlich unabhaengige Meldungen
        # (s014 "KI-Bedrohung" fuer G20/Beratungsbranche/Software-Investitionen,
        # s016 "naechste Generation der..." fuer Polimill/Japan vs. OpenAI/Thailand).
        # Gegen Trainings-/Holdout-Daten geprueft: 0 Aenderung an bestehenden
        # Ergebnissen (ox-analyse/CHRONIK_Clustering-Kampagne_bis_310826.md).
        # Kein struktureller Fix, nur ein gezielter Flicken fuer diese beiden
        # beobachteten Floskeln - eine andere generische Phrase koennte denselben
        # Fehler mit anderem Wortlaut wieder auslösen.
        "bedrohung", "bedrohungen", "generation", "naechste", "nächste",
        # Live gefunden (01.09.26): AlignedNews trackt jeden einzelnen Social-
        # Media-Mikro-Post von Robert Scoble als eigenen "Artikel" - 8 voellig
        # unabhaengige Kurzmeldungen (Linkliste teilen, Glueckwunsch, Podcast-
        # Angebot, Link korrigiert, ...) teilten sich nur "Robert"+"Scoble" als
        # Vorname+Nachname und wurden faelschlich zu einem Cluster. Ein
        # zweiteiliger Eigenname erfuellt die 2-Wort-Mindestgrenze komplett von
        # selbst, unabhaengig vom eigentlichen Ereignis - dieselbe Falle wie
        # "Anthropic", nur diesmal ohne dass ein zweites Wort noetig waere.
        "scoble",
    }
    words = re.findall(r'\b\w{4,}\b', _normalize_company_aliases(title))
    return {w for w in words if w not in STOPWORDS}

# Outlet-Anhang in Feed-Titeln (09.09.26): Google-News-Titel tragen die Quelle im
# Titel (" - Financial Times", " - Reuters", " - Bloomberg.com"). An einem echten
# 157-Artikel-Batch gemessen (ox-analyse/EXPERIMENT_090926_Sprachregime.md): 32 %
# aller Originaltitel tragen so einen Anhang, und er allein erzeugte dort 10
# Fehlverschmelzungen - vier voellig unabhaengige FT-Meldungen (UBS-Juniorbanker,
# OpenAI-Mathe-Streit, Anthropic/UK-Testbehoerde, IPO-Ratings) landeten in EINEM
# Cluster, weil "financial"+"times" MIN_SHARED=2 schon von selbst erfuellt.
#
# WARUM NICHT jeden " - ..."-Anhang abschneiden: an 942 gesammelten Originaltiteln
# nachgezaehlt waeren dabei auch echte Titelteile weggefallen ("... - und machen
# trotzdem weiter", "... - im Talk mit Randy Shoup"). Deshalb die Frequenzschranke:
# abgeschnitten wird nur ein Anhang, der im SELBEN Batch mehrfach vorkommt. Das
# trifft genau den Schadensfall - ein Anhang, den nur ein Artikel traegt, kann per
# Definition keine zwei Artikel verschmelzen - und laesst einzelne deutsche
# Untertitel unangetastet. Betrifft ausschliesslich das Clustering: _title_keywords
# wird nur von cluster_news() benutzt, Anzeige und Scoring sehen den vollen Titel.
_TITEL_ANHANG = re.compile(r"\s+[-\u2013\u2014|]\s+([^-\u2013\u2014|]{2,40})$")


def _haeufige_anhaenge(titel, min_vorkommen=2):
    """Anhaenge, die im Batch mehrfach vorkommen - praktisch immer Outlet-Namen."""
    zaehler = {}
    for t in titel:
        m = _TITEL_ANHANG.search(t or "")
        if m:
            k = m.group(1).strip().lower()
            zaehler[k] = zaehler.get(k, 0) + 1
    return {k for k, v in zaehler.items() if v >= min_vorkommen}


def _ohne_anhang(title, anhaenge):
    """Schneidet den Outlet-Anhang ab, wenn er zu den haeufigen des Batches zaehlt."""
    m = _TITEL_ANHANG.search(title or "")
    if m and m.group(1).strip().lower() in anhaenge:
        return title[:m.start()].strip()
    return title

# Tokens für Bigram-Bildung: inkl. Zahlen/Versionen (z.B. "2.5", "gpt"), min. 3 Zeichen.
_BIGRAM_STOP = {
    "die","der","das","ein","eine","und","oder","mit","von","für","fur","auf","im","in",
    "den","des","dem","zu","ist","sind","wie","sich","the","a","an","of","to","for","on",
    "with","and","or","is","are","new","its","their","by","as","at","from","that","this",
    "million","millionen","milliarde","milliarden","dollar","euro","startup","startups",
    "prozent","percent","raises","funding","sammelt","series",
}

def _title_tokens(title):
    return [w for w in re.findall(r'[a-z0-9äöüß\.]{3,}', _normalize_company_aliases(title)) if w not in _BIGRAM_STOP]

def _title_bigrams(title):
    """Gemeinsame 2-Wort-Phrasen – ein distinktiverer Cluster-Anker als Einzelwörter."""
    t = _title_tokens(title)
    return set(zip(t, t[1:]))

# Token, das in <= so vielen Titeln vorkommt, gilt als distinktiv (Produkt-/Eigenname).
CLUSTER_RARE_DF_MAX = 3
# Harter Deckel gegen Schneeball-Cluster (03.07.26, auf 20 angehoben 31.08.26).
# War urspruenglich fuer die alte Union-Find-Logik gedacht (mehr Artikel nimmt
# ein Cluster nicht auf). Mit der Kohaerenz-Regel unten ist echtes Schneeballen
# strukturell verhindert, ein Deckel bei 8 hat aber am echten 96-Artikel-
# Holdout (27.08.26) einen echten 9+-Artikel-Cluster künstlich abgeschnitten,
# der 9. Artikel waere als Duplikat auf die Startseite gegangen. 20 verhaelt
# sich auf allen bisher gemessenen Batches identisch zu "kein Deckel" (siehe
# ox-analyse/CHRONIK...), bleibt aber als Sicherheitsnetz gegen einen
# unbekannten Pathologiefall.
CLUSTER_MAX_SIZE = 20
# 14.09.26 (Daniel): hoechstens 2 Tage zwischen aeltestem und neuestem Artikel
# eines Clusters - ein Nachzuegler soll keine alte Story an die Spitze holen.
CLUSTER_MAX_ALTERSSPANNE_TAGE = 2

def _recent_story_anchors(existing_archive, days=3):
    """Cross-Run-Duplikat-Fix (13.07.26): cluster_news() vergleicht bisher NUR
    Artikel, die im SELBEN Pipeline-Lauf gleichzeitig frisch im RSS-Fenster
    liegen. Berichten mehrere Outlets zeitlich verteilt (verschiedene Laeufe,
    4x/Tag) ueber dasselbe Ereignis, landet jedes im eigenen Cluster - keins
    sieht je die anderen. Fund 13.07.: Apple-vs-OpenAI-Klage lief als 5
    separate Karten (The Decoder/TechCrunch/Caschy/Wired/NYT), 13 Artikel
    insgesamt, obwohl die Titel massiv Vokabular teilen ("Apple verklagt
    OpenAI wegen ... Diebstahls von ... Geheimnissen").

    Liefert die letzten `days` Tage aus archive.json als "Anker"-Pseudo-
    Mitglieder fuer cluster_news(): sie nehmen an der GLEICHEN Keyword/Bigram-
    Pruefung teil wie frische Artikel. Matcht ein frischer Artikel gegen einen
    Anker, landet er in dessen Cluster und erbt darueber automatisch die
    Story-Historie (first_seen/base_score kommen ueber den bestehenden
    history-Mechanismus - der Anker-Link ist ja bereits ein history-Eintrag).
    Anker werden NIE selbst als news.json-Zeile ausgegeben (s. Filter am Ende
    von cluster_news() und die _anchor-Checks bei der Repraesentanten-Wahl)."""
    if not existing_archive:
        return []
    anchors, seen = [], set()
    for entry in existing_archive:
        link = entry.get("link")
        if not link or link in seen:
            continue
        if _days_since(entry.get("first_seen") or entry.get("date")) > days:
            continue
        seen.add(link)
        anchors.append({
            "title": entry.get("title", ""),
            "source": entry.get("source", ""),
            "link": link,
            "_anchor": True,
        })
    return anchors


def cluster_news(alle_news, anchors=None, log_diag=True, erstdatum=None):
    """
    Gruppiert ähnliche Artikel zu Stories.

    UMGEBAUT 31.08.2026 (Root-Cause-Fix fuer die Sony/Warner- und Pentagon-Live-
    Dubletten vom 30.08.26): Die alte Regel ("2+ geteilte Keywords, davon 1 mit
    Tages-Dokumenthaeufigkeit <= CLUSTER_RARE_DF_MAX=3") verwarf Woerter allein
    wegen roher Haeufigkeit - bei einer gross abgedeckten Story (viele Quellen)
    steigt die eigene Wortfrequenz ueber die Schwelle, die Story kann sich selbst
    nicht mehr clustern. Nachgemessen an einem echten 96-Artikel-Tagesbatch
    (27.08.26, siehe ox-analyse/EINBAUTEST_310826_verschmelzung.md): Woerter wie
    "hugging"/"face"/"openai" kamen in 9-10 von 96 Titeln vor und wurden deshalb
    als "zu generisch" verworfen, obwohl sie dort die richtigen Woerter waren.

    NEUE REGEL: ein geteiltes Keyword zaehlt nach seiner KOHAERENZ, nicht nach
    seiner rohen Haeufigkeit. Kohaerenz(w) = durchschnittliche paarweise
    Titel-Aehnlichkeit (Jaccard) aller Artikel des heutigen Batches, die w
    enthalten. Ein haeufiges Wort wie "hugging" ist vertrauenswuerdig, wenn seine
    Traeger-Artikel sich UNTEREINANDER auch sonst aehneln (echtes Grossereignis).
    Ein haeufiges Fuellwort wie "bericht" bleibt Rauschen, weil seine Traeger
    thematisch nichts miteinander zu tun haben - unabhaengig von der Haeufigkeit.

    ARCHITEKTUR: fester Anker pro Cluster (das erste Mitglied), neue Artikel
    werden NUR gegen den Anker verglichen, nie gegen spaeter hinzugekommene
    Mitglieder. Das ist bewusst KEIN Union-Find/Connected-Components mehr -
    Grund: am 31.08. hat ein Kandidat mit "gegen jedes Mitglied vergleichen"
    auf denselben Testdaten 118 Punkte erreicht, aber Nur 1 von 39 echten
    Duplikaten auf einem dritten, unbenutzten Tag erkannt (Verkettungsrisiko).
    Der Anker-Ansatz erreichte auf demselben unbenutzten Tag 18 von 39 -
    Details in ox-analyse/CHRONIK_Clustering-Kampagne_bis_310826.md.

    Bewusst NICHT mehr Teil dieser Funktion: das alte Bigram-ODER-Kriterium
    ("Seedance 2.5"/"ByteDance Seedance"-Fall). Es wurde nie in Kombination mit
    der Kohaerenz-Regel gemessen - lieber eine schmalere, aber durchgemessene
    Regel als eine breitere, ungetestete Kombination. Falls dieser Fall wieder
    auftritt: neu aufnehmen, aber zuerst gegen echte Batches testen wie hier.

    Gemessen (ox-analyse/aufgaben/verschmelzung.py, echter Tokenizer aus dieser
    Datei): 137/194 Testpaare richtig, 1 Fehlverschmelzung (Grenze 3) auf zwei
    Trainings-Batches, 37/58 richtig / 0 Fehlverschmelzungen auf einem dritten,
    beim Training unbenutzten Tag (27.08.26).

    anchors (optional): Pseudo-Mitglieder aus _recent_story_anchors() - Story-Titel
    der letzten Tage, die bei der Merge-Pruefung mitspielen (Cross-Run-Duplikat-Fix,
    13.07.26), aber nie selbst als eigenstaendiger Artikel zurueckgegeben werden.

    erstdatum (optional, 14.09.26): {link: "YYYY-MM-DD"} Erst-Erfassung je Artikel,
    Artikel ohne Eintrag gelten als heute. Gesetzt, liegen in einem Cluster
    hoechstens CLUSTER_MAX_ALTERSSPANNE_TAGE zwischen aeltestem und neuestem
    Mitglied. Fall 14.09.: ein Golem-Artikel von heute verband einen Verge-Artikel
    (13.09.) mit einem FT-Artikel (11.09.), die Story sprang von Score 10 auf 64 an
    die Spitze. Ohne erstdatum (Analyse-Werkzeuge in ox-analyse) keine Grenze.

    Gibt Liste von Clusters zurück (jeder Cluster = Liste von Artikeln).
    """
    combined = list(anchors or []) + list(alle_news)

    # Outlet-Anhaenge dieses Batches bestimmen (09.09.26, siehe _haeufige_anhaenge
    # oben). Vor dem Sortieren berechnet - die Titelmenge aendert sich dadurch nicht.
    _anhaenge = _haeufige_anhaenge([it.get("title", "") for it in combined])

    def _kw(item):
        """Keywords eines Artikels, ohne den Outlet-Anhang im Titel."""
        return _title_keywords(_ohne_anhang(item.get("title", ""), _anhaenge))

    MIN_SHARED = 2
    # NACHTRAG 01.09.26: Artikel derselben Quelle brauchen 3 statt 2 geteilte
    # Woerter. Live gefunden: 8 verschiedene AlignedNews-Kurzmeldungen ueber
    # Robert Scoble verschmolzen nur ueber "Robert"+"Scoble" (Vor-/Nachname
    # erfuellt MIN_SHARED=2 von selbst, unabhaengig vom Ereignis). Eine
    # unabhaengige zweite Quelle, die dieselben 2 Woerter teilt, ist ein
    # staerkeres Signal als dieselbe Quelle zweimal - deshalb hoehere Huerde
    # nur fuer den Gleiche-Quelle-Fall. Gemessen: 0 Kosten auf Trainings-/
    # Holdout-Daten (der echte WCCFtech-DLSS5-Cluster und ein Heise-Pentagon-
    # Paar teilen 3+ Woerter und bleiben bestehen), siehe
    # ox-analyse/CHRONIK_Clustering-Kampagne_bis_310826.md.
    MIN_SHARED_GLEICHE_QUELLE = 3
    SCORE_THRESHOLD = 0.3
    ZWEIT_THRESHOLD = 0.30

    def _jaccard(a, b):
        if not a or not b:
            return 0.0
        u = a | b
        return len(a & b) / len(u) if u else 0.0

    # NACHTRAG 31.08.26 (noch am selben Tag, nach Review): der Anker eines
    # Clusters ist immer dessen ERSTES Mitglied. Ist der erste Artikel zu einer
    # Story kurz/generisch betitelt, muessen spaetere, detailreichere Artikel
    # zufaellig genau 2 von dessen wenigen Woertern treffen - ein reichhaltiger
    # zweiter Artikel mit mehr Kontext (mehr Woertern) faellt sonst durch, weil
    # er *relativ* zum schwachen Anker wenig teilt. Fix: nach Keyword-Anzahl
    # absteigend sortieren, bevor Cluster gebildet werden - der Artikel mit den
    # meisten Keywords wird bevorzugt Anker. Gemessen: 30/86 -> 51/86 erkannte
    # Verschmelzungen auf den Trainingsdaten, bei weiterhin nur 1 Fehlverschmelzung
    # (siehe ox-analyse/CHRONIK_Clustering-Kampagne_bis_310826.md).
    combined = sorted(combined, key=lambda item: len(_kw(item)), reverse=True)

    kw_liste = [_kw(item) for item in combined]

    # Traeger pro Wort: welche Artikel (Index in `combined`) enthalten es.
    traeger = {}
    for idx, kw in enumerate(kw_liste):
        for w in kw:
            traeger.setdefault(w, []).append(idx)

    sim_cache = {}
    def _sim(i, j):
        key = (i, j) if i < j else (j, i)
        if key not in sim_cache:
            sim_cache[key] = _jaccard(kw_liste[i], kw_liste[j])
        return sim_cache[key]

    # Kohaerenz(w) = durchschnittliche paarweise Titel-Aehnlichkeit aller Traeger
    # von w. Ein Wort mit <=1 Traeger ist trivial kohaerent (kein Widerspruch
    # moeglich) - das entspricht dem alten Verhalten fuer echte Einzelfaelle.
    kohaerenz = {}
    for w, idxs in traeger.items():
        if len(idxs) <= 1:
            kohaerenz[w] = 1.0
            continue
        paare = [(idxs[a], idxs[b]) for a in range(len(idxs)) for b in range(a + 1, len(idxs))]
        kohaerenz[w] = sum(_sim(i, j) for i, j in paare) / len(paare)

    # ── Zweitvergleich auf Stammformen (Kandidat 10.09.26) ─────────────────
    # Zweck: Paare retten, die nur an Beugungsformen scheitern -- "Anthropic-
    # Forscher kuendigt" gegen "Ruecktritt eines Anthropic-Forschers" teilen
    # ohne Normalisierung genau ein Wort. Eine globale Normalisierung in
    # _title_keywords() wurde am 10.09. gemessen und VERWORFEN (Training
    # 51->48 erkannt, 0->3 Fehlverschmelzungen). Darum hier nur als zweiter
    # Versuch fuer Paare, die die erste Regel knapp verfehlen.
    kw_stamm = [{_dub_stamm(w) for w in kw} for kw in kw_liste]
    traeger_s = {}
    for idx_s, kw_s in enumerate(kw_stamm):
        for w in kw_s:
            traeger_s.setdefault(w, []).append(idx_s)
    sim_cache_s = {}
    def _sim_s(i, j):
        key = (i, j) if i < j else (j, i)
        if key not in sim_cache_s:
            sim_cache_s[key] = _jaccard(kw_stamm[i], kw_stamm[j])
        return sim_cache_s[key]
    kohaerenz_s = {}
    for w, idxs in traeger_s.items():
        if len(idxs) <= 1:
            kohaerenz_s[w] = 1.0
            continue
        paare_s = [(idxs[a], idxs[b]) for a in range(len(idxs)) for b in range(a + 1, len(idxs))]
        kohaerenz_s[w] = sum(_sim_s(i, j) for i, j in paare_s) / len(paare_s)
    # Nur mit erstdatum rechnen: die Analyse-Werkzeuge in ox-analyse ziehen
    # cluster_news() per AST heraus und haben kein datetime im Namensraum.
    heute_d = datetime.now(BERLIN).date() if erstdatum is not None else None

    def _tag(item):
        if erstdatum is None:
            return None
        try:
            return datetime.strptime(str(erstdatum.get(item.get("link", ""), ""))[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return heute_d

    clusters = []  # je {"items": [...], "anker_idx": int, "quellen": set(), "von": date, "bis": date}
    for idx, item in enumerate(combined):
        kw = kw_liste[idx]
        q = item.get("source", "")
        tag = _tag(item)
        best_cluster, best_score = None, 0.0
        for cluster in clusters:
            if len(cluster["items"]) >= CLUSTER_MAX_SIZE:
                continue
            if erstdatum is not None and (max(cluster["bis"], tag) - min(cluster["von"], tag)).days > CLUSTER_MAX_ALTERSSPANNE_TAGE:
                continue
            akw = kw_liste[cluster["anker_idx"]]
            shared = kw & akw
            noetig = MIN_SHARED_GLEICHE_QUELLE if q in cluster["quellen"] else MIN_SHARED
            if len(shared) < noetig:
                # Zweitversuch auf Stammformen, mit eigener (haerterer) Schwelle.
                s_shared = kw_stamm[idx] & kw_stamm[cluster["anker_idx"]]
                if len(s_shared) < noetig:
                    continue
                score_s = sum(kohaerenz_s[w] for w in s_shared)
                if score_s >= ZWEIT_THRESHOLD and score_s > best_score:
                    best_score, best_cluster = score_s, cluster
                continue
            score = sum(kohaerenz[w] for w in shared)
            if score >= SCORE_THRESHOLD and score > best_score:
                best_score, best_cluster = score, cluster
        if best_cluster is not None:
            best_cluster["items"].append(item)
            best_cluster["quellen"].add(q)
            if tag is not None:
                best_cluster["von"] = min(best_cluster["von"], tag)
                best_cluster["bis"] = max(best_cluster["bis"], tag)
        else:
            clusters.append({"items": [item], "anker_idx": idx, "quellen": {q}, "von": tag, "bis": tag})

    # Diagnose-Log (01.09.26): jeder Mehrfach-Cluster wird protokolliert, damit
    # ein kuenftiger Ratsel-Fall wie s073 (8 FT-AI-Artikel, die live verschmolzen,
    # obwohl kein Paar 2 Keywords teilt - Ursache trotz Log-Analyse nicht
    # abschliessend geklaert) beim naechsten Mal nachvollziehbar ist, statt nur
    # noch das Endergebnis in news.json zu haben. Bewusst auf INFO, nicht DEBUG -
    # nach ausreichend Beobachtungszeit ggf. wieder auf DEBUG zuruecksetzen.
    # log_diag (01.09.26, abends): cluster_news() wird pro Lauf ZWEIMAL gerufen
    # (main() fuer link_to_cluster_age, pick_top_news() fuer die Auswahl; der
    # Aufruf in main() ist seit 14.09.26 entfallen, der Schalter bleibt) - ohne
    # Schalter stand jeder Cluster doppelt im Log und machte die s073-Spurensuche
    # unnoetig schwer. Der Aufruf in main() setzt log_diag=False, geloggt wird nur
    # noch der Lauf, der die Story-Auswahl treibt.
    for cluster in clusters:
        echte = [it for it in cluster["items"] if not it.get("_anchor")]
        if log_diag and len(echte) >= 2:
            logger.info(
                "[cluster_news] Cluster mit %d Artikeln (Quellen: %s): %s",
                len(echte), sorted(cluster["quellen"]),
                [it.get("title", "")[:60] for it in echte],
            )

    # Anker-only Cluster (kein frischer Artikel hat gematcht) sind fuer DIESEN
    # Lauf irrelevant - keine neue Entwicklung, nichts auszugeben. Anker dienen
    # nur als Matching-Ziel, nie als eigenstaendiges Ergebnis.
    return [c["items"] for c in clusters if any(not it.get("_anchor") for it in c["items"])]

# ── Jev-Veto nach dem Clustering (25.09.26, Kampagne Phase 3) ────────────────
# cluster_news() verschmilzt ueber geteilte Woerter und kann nicht sehen, WAS fuer
# ein Ereignis gemeldet wird. Fall 22.09.: "Trump benennt KI in Superintelligenz
# um" landete im Cluster der Opus-5.5-Meldungen; Meta Muse sammelte tagelang
# Charm-Geraet, Amazon-Sperre, Sicherheitsluecke und Downloadzahlen in EINER Story.
# Jev (TypeSafe) beantwortet "dasselbe konkrete Ereignis?" als Wahrscheinlichkeit.
# Gemessen (ox-analyse/MESSUNG_250926c_Jev-Ereignis.md):
#   Handpaare ereignis_daten.json: Jev>=0.2 -> 106/106 gleich behalten, 36/40 False
#   Merges erkannt, 1/74 Gegenprobe zerrissen (Live-Funktion: 28/40, 0/74).
#   Einbautest 189 echte Cluster-Mitglieder 21.-25.09.: <0.2 trennt 72 ab, davon
#   nach Durchsicht ~2 fraglich.
# Ablauf je Cluster: jedes Mitglied gegen den Anker (erstes Mitglied); wer unter
# JEV_VETO_SCHWELLE liegt, faellt raus. Die Abgetrennten werden untereinander wieder
# per Anker gruppiert (Anker statt Verkettung, Invariante I7), damit fuenf Meldungen
# zu "Amazon blockiert Muse" eine Story bleiben. Fail-open: ohne Key, bei Fehlern
# oder erschoepftem Budget bleibt der Cluster, wie cluster_news() ihn gebaut hat.
# Kill-Switch: JEV_VETO_AKTIV = False.
JEV_VETO_AKTIV = True
JEV_VETO_SCHWELLE = 0.2
JEV_VETO_MAX_AUFRUFE = 300       # 26.09.: von 150, alle Paare je Cluster statt nur Anker
JEV_VOLLPAAR_MAX = 12            # bis zu dieser Groesse jedes Paar pruefen (66 Paare)
JEV_VETO_ZEIT_S = 90
# 19.10.26: Telegram-Gedaechtnis (telegram_state.json sent_links) in Tagen, s. Versand in main().
TG_SENT_TAGE = 8

JEV_URTEILE_DATEI = "jev_urteile.json"
JEV_URTEILE_TAGE = 7
_JEV_FRAGE_EREIGNIS = {
    "type": "noul",
    "instructions": "Berichten `meldung_a` und `meldung_b` über dasselbe konkrete Ereignis?",
    "criteria": {
        "true": "Ja: derselbe konkrete Vorgang (dieselbe Ankündigung, derselbe Deal, dieselbe Klage, "
                "derselbe Vorfall, dieselbe Zahl), auch wenn Quelle, Formulierung, Detailtiefe oder "
                "Blickwinkel sich unterscheiden.",
        "false": "Nein: zwei verschiedene Vorgänge, auch wenn dieselbe Firma, dieselbe Person, dasselbe "
                 "Produkt oder dasselbe Thema vorkommt (z. B. Klage vs. Produktstart, zwei verschiedene "
                 "Deals, zwei verschiedene Personalien).",
    },
}
_jev_stat = {"aufrufe": 0, "cache": 0, "fehler": 0, "abgetrennt": 0, "neue_storys": 0, "cluster": 0}


def _jev_gleich(titel_a, titel_b, key):
    body = json.dumps({"model": "jev-latest", "state": {"meldung_a": titel_a, "meldung_b": titel_b},
                       "questions": {"gleich": _JEV_FRAGE_EREIGNIS}}).encode("utf-8")
    req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return float(json.loads(r.read())["answers"]["gleich"]["noul"])


# Werbe-Pruefung per Jev (23.10.26, Daniel). "Das Buch Evals for AI Engineers soll am 12. November
# erscheinen" (Digg AI, Score 23-28) wurde am 22.10. Karte - eine reine Erscheinungsankuendigung.
# Dazu Konferenz-Ankuendigungen von AlignedNews mit Score 18. Eine Wortliste allein trifft zu viel
# echte News ("Deal", "Angebot", "Gipfel"), deshalb: enger Vorfilter auf Titel+Zusammenfassung,
# dann fragt Jev nur bei Storys der Top WERBUNG_JEV_TOP. Ja (p >= Schwelle) -> alle Meldungen der
# Story verlieren WERBUNG_JEV_ABZUG Punkte (Boden 0), damit faellt sie aus Top 12 und Karten.
# Digg AI wird bewusst NICHT pauschal abgewertet (6 von 150 Karten, teils frueher als die Presse).
# Modus "schatten": nur loggen ([WERBUNG-JEV ...] in ki_news.log), "scharf": Abzug, "aus".
WERBUNG_JEV_MODUS = "schatten"
WERBUNG_JEV_TOP = 12
WERBUNG_JEV_MAX = 6
WERBUNG_JEV_SCHWELLE = 0.8
WERBUNG_JEV_ABZUG = 30
_WERBUNG_VORFILTER = re.compile(
    r"\b(?:Buch|Buches|Bücher|Kurs|Kurse|Kursen|Konferenz|Online-Konferenz|Summit|Webinar|Workshop|"
    r"Hackathon|Bootcamp|erscheint|erscheinen|Vorbestell\w*|book|course|conference|webinar)\b",
    re.IGNORECASE)
_JEV_FRAGE_WERBUNG = {
    "type": "noul",
    "instructions": "Ist `meldung` nur die Ankündigung oder Bewerbung eines Buchs, Kurses, Webinars, "
                    "Workshops, einer Konferenz oder eines anderen Events, ohne eigenen Nachrichtenwert?",
    "criteria": {
        "true": "Ja: Kern der Meldung ist, dass ein Buch erscheint, ein Kurs, Webinar oder Workshop "
                "angeboten wird oder eine Konferenz, ein Event oder Hackathon stattfindet. Es wird keine "
                "neue Tatsache über Firmen, Produkte, Forschung, Politik oder Markt berichtet.",
        "false": "Nein: Die Meldung berichtet ein Ereignis mit Nachrichtenwert, z. B. Produktstart, "
                 "Forschungsergebnis, Deal, Gesetz, Personalie oder eine Aussage auf einer Konferenz, "
                 "auch wenn ein Buch, Kurs oder Event darin vorkommt.",
    },
}


def _jev_werbung(meldung, key):
    body = json.dumps({"model": "jev-latest", "state": {"meldung": meldung},
                       "questions": {"werbung": _JEV_FRAGE_WERBUNG}}).encode("utf-8")
    req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return float(json.loads(r.read())["answers"]["werbung"]["noul"])


def _jev_werbung_pruefen(news_list):
    """Fragt Jev bei vorgefilterten Top-Storys, ob es reine Ankuendigungs-Werbung ist. Im Modus
    "scharf" Abzug fuer alle Meldungen der Story. Gibt die Treffer zurueck."""
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if WERBUNG_JEV_MODUS == "aus" or not key:
        return []

    def sid_von(n):
        return (n.get("story_id") or "").strip() or n.get("link", "")

    beste = {}
    for n in sorted(news_list, key=lambda n: -(n.get("score") or 0)):
        beste.setdefault(sid_von(n), n)
    kandidaten = [(sid, n) for sid, n in list(beste.items())[:WERBUNG_JEV_TOP]
                  if _WERBUNG_VORFILTER.search(f"{n.get('title', '')} {(n.get('summary') or '')[:400]}")]
    treffer, gefragt = [], 0
    for sid, n in kandidaten[:WERBUNG_JEV_MAX]:
        titel = n.get("title", "")
        try:
            p = _jev_werbung(f"{titel}\n{(n.get('summary') or '')[:600]}", key)
            gefragt += 1
        except Exception as e:
            logger.info("WERBUNG-JEV: Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
            continue
        ja = p >= WERBUNG_JEV_SCHWELLE
        print(f"[WERBUNG-JEV {WERBUNG_JEV_MODUS} {'ja' if ja else 'nein'} p={p:.2f}] {sid} {titel[:70]!r}")
        logger.info("WERBUNG-JEV %s %s p=%.2f: %s %s %r", WERBUNG_JEV_MODUS, "ja" if ja else "nein", p,
                    sid, n.get("source", ""), titel[:90])
        if not ja:
            continue
        treffer.append({"story": sid, "p": round(p, 3), "titel": titel})
        if WERBUNG_JEV_MODUS == "scharf":
            for m in news_list:
                if sid_von(m) == sid:
                    m["score"] = max(0, (m.get("score") or 0) - WERBUNG_JEV_ABZUG)
                    m["werbung_jev"] = round(p, 3)
    print(f"WERBUNG-JEV {WERBUNG_JEV_MODUS}: {gefragt} von {len(kandidaten)} Kandidaten gefragt "
          f"(Top {WERBUNG_JEV_TOP} Storys), {len(treffer)} Werbung")
    return treffer


# Plauderei-Pruefung fuer Digg per Jev (16.11.26, Daniel: "Bei Digg AI wuerde ich nicht das
# Geplauder nehmen, sondern die Verlinkung auf X und dann den X-Post anschauen und auswerten").
# Digg macht aus X-Beitraegen eigene Seiten, auch aus Witzen, Meinungen und Sammelposts.
# Messung 16.11. an 145 Digg-Seiten: von 105 hervorgehobenen X-Beitraegen waren 20 Plauderei und
# 14 Grenzfaelle. Von 23 Digg-Karten seit 08.11. waren 7 Plauderei (Wasserflasche, Gradio-
# Challenge, Claude-Podium ...), 3 davon ohne hervorgehobenen X-Beitrag. Darum fragt Jev mit
# Titel, Digg-Zusammenfassung und X-Beitrag samt Autorprofil. Gefragt wird in x_ursprung.py
# einmal je Meldung, das Urteil ("pl") steht in x_ursprung.json.
# Modus "schatten": nur loggen ([PLAUDEREI-JEV ...]). "scharf": Digg-Meldungen mit
# p >= PLAUDEREI_JEV_SCHWELLE verlieren PLAUDEREI_JEV_ABZUG Punkte (Boden 0). Anders als bei der
# Werbe-Pruefung nur die Digg-Meldung selbst, nicht die ganze Story: berichten andere Quellen
# dasselbe, ist es keine Plauderei, und die Story behaelt ihren Platz ueber diese Meldungen.
# "aus": keine Jev-Fragen, x_ursprung.py arbeitet wie vorher.
# 19.11.26 scharf mit Schwelle 0.7 (Daniel). Ausgewertet: alle Laeufe vom 17.11. 06 UTC bis
# 19.11. 06 UTC, etwa 41 Urteile. Plauderei waren p=0.90 (Meinungsbeitrag zu Nvidias
# Investitionen, ohne X-Beitrag) und p=0.73 (Aufruf fuer Panelisten zur NeurIPS). Echte
# Meldungen lagen hoechstens bei 0.33. Mit 0.8 waere der NeurIPS-Aufruf durchgerutscht.
# Kill-Switch: PLAUDEREI_JEV_MODUS = "schatten" (nur loggen) oder "aus".
PLAUDEREI_JEV_MODUS = "scharf"
PLAUDEREI_JEV_SCHWELLE = 0.7
PLAUDEREI_JEV_ABZUG = 30
_JEV_FRAGE_PLAUDEREI = {
    "type": "noul",
    "instructions": "Digg hat aus einem X-Beitrag eine eigene Meldung gemacht. Ist `meldung` nur "
                    "Plauderei ohne eigenen Nachrichtenwert statt einer echten Nachricht?",
    "criteria": {
        "true": "Ja, Plauderei: Kern ist eine Meinung, ein Witz oder Meme, eine persoenliche "
                "Erfahrung oder Alltagsbeobachtung, ein Tipp oder eine Sammelliste, ein Aufruf "
                "oder eine Challenge, eine Spekulation oder Frage, oder eine Reaktion auf etwas "
                "Bekanntes, ohne neue Tatsache.",
        "false": "Nein, Nachricht: Es wird eine neue Tatsache berichtet, z. B. Produktstart, "
                 "neues Modell oder Update, Forschungsergebnis, Zahl, Deal, Finanzierung, "
                 "Personalie, Gesetz, Vorfall oder eine offizielle Aussage einer Firma, Behoerde "
                 "oder bekannten Person, auch wenn sie locker formuliert ist.",
    },
}


def _jev_plauderei(meldung, key):
    body = json.dumps({"model": "jev-latest", "state": {"meldung": meldung},
                       "questions": {"plauderei": _JEV_FRAGE_PLAUDEREI}}).encode("utf-8")
    req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return float(json.loads(r.read())["answers"]["plauderei"]["noul"])


def _plauderei_pruefer():
    """Pruef-Funktion fuer x_ursprung.nachtragen() oder None (Modus aus oder kein Key)."""
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if PLAUDEREI_JEV_MODUS == "aus" or not key:
        return None
    return lambda text: _jev_plauderei(text, key)


def _plauderei_anwenden(news_list, urteile):
    """Loggt die Digg-Meldungen mit Plauderei-Urteil ueber der Schwelle. Im Modus "scharf"
    Abzug nur fuer diese Meldungen. Gibt die Treffer zurueck."""
    if PLAUDEREI_JEV_MODUS == "aus" or not urteile:
        return []
    treffer = []
    for n in news_list:
        p = urteile.get(n.get("link")) if isinstance(n, dict) else None
        if not isinstance(p, (int, float)) or p < PLAUDEREI_JEV_SCHWELLE:
            continue
        treffer.append(n)
        alt = n.get("score") or 0
        if PLAUDEREI_JEV_MODUS == "scharf":
            n["score"] = max(0, alt - PLAUDEREI_JEV_ABZUG)
            n["plauderei_jev"] = round(p, 3)
        print(f"[PLAUDEREI-JEV {PLAUDEREI_JEV_MODUS} ja p={p:.2f}] Score {alt} -> {n.get('score')} "
              f"{(n.get('title') or '')[:70]!r}")
        logger.info("PLAUDEREI-JEV %s ja p=%.2f: Score %s %s %r", PLAUDEREI_JEV_MODUS, p, alt,
                    n.get("link", ""), (n.get("title") or "")[:90])
    print(f"PLAUDEREI-JEV {PLAUDEREI_JEV_MODUS}: {len(urteile)} Digg-Meldungen mit Urteil, "
          f"{len(treffer)} Plauderei (p >= {PLAUDEREI_JEV_SCHWELLE})")
    return treffer


# Cluster-Zusammenlegung per Jev, SCHATTEN (21.10.26, Daniel). Gegenstueck zum Veto oben, das
# nur trennt: am 21.10. lag die US-Sperre gegen DeepSeek in s000 (9 Artikel, uebersetzte Quellen)
# und s002 (The Decoder, Heise), dazu s009/s132 - auf der Seite zweimal unter den Top 3. Hier werden
# die besten Vertreter der CLUSTER_JEV_TOP staerksten Storys paarweise gefragt, wenn sie einen
# Eigennamen teilen. Modus "schatten": nur loggen ([CLUSTER-JEV ...]) und in news.json unter
# "cluster_schatten" ablegen, nichts wird zusammengelegt. Erst nach Messung scharf schalten.
# 23.10.26 SCHARF (Daniel). Messung 21.-23.10., 8 Laeufe: 19 Treffer, alle dasselbe Ereignis
# (US-Sperre gegen DeepSeek in 3 Clustern, DeepSeek-15-Mrd.-Runde in bis zu 4 Clustern - am 22.10.
# abends stand sie bis zu viermal in den Top 12 der Seite), 0 Fehlalarme. Grenzfall: Reaktion
# ("China kritisiert das Verbot") wird zur Ursprungsmeldung gelegt - fuer die Seite gewollt.
# "scharf": _jev_cluster_zusammenlegen() gibt den Meldungen des schwaecheren Clusters die
# story_id des staerkeren, VOR _markiere_dubletten, Morgenlage und SSR. Treffer weiter in news.json
# unter "cluster_schatten". Kill-Switch: "schatten" (nur loggen) oder "aus".
# 16.11.26 (Fund 5, Daniel "weiter im Plan"): Jev gibt fuer dasselbe Titelpaar nicht immer dieselbe
# Zahl. Golem "Petition: Mitarbeiter und Musk wollen Huang zurueck" ~ WCCFtech "100.000 fordern
# Rueckkehr" kam in 7 Laeufen auf 0,67 bis 0,70 und wurde nur in 3 davon zusammengelegt. Das
# Paar Siliconangle "Abgang" ~ WCCFtech "100.000" bekam am 15.11. hier 0,65 und im Cache 0,84.
# Darum fragt der Cluster-Abgleich jetzt ueber _JevPaarUrteile: gleicher Cache jev_urteile.json wie
# DUB-JEV (7 Tage), ein Urteil je Linkpaar, die Storys springen nicht mehr von Lauf zu Lauf.
# CLUSTER_JEV_MAX zaehlt jetzt nur neue Fragen, Cache-Treffer sind frei.
# Zweite Frage mit Kurztext (CLUSTER_JEV_TEXT_MODUS): liegt das Titel-Urteil zwischen
# CLUSTER_JEV_TEXT_VON und _BIS, fragt Jev noch einmal mit Titel plus Kurztext beider Meldungen.
# Bis 0,9, weil verschiedene Ereignisse der Huang-Affaere im Cache auch 0,81 und 0,84 bekamen.
# "schatten": nur loggen ("text=0.xx" in der CLUSTER-JEV-Zeile), entschieden wird nach dem
# Titel. "scharf": das Kurztext-Urteil entscheidet. "aus": keine zweite Frage.
# Schatten 16.11. 11 UTC bis 17.11. 14 UTC (12 Laeufe): 6 Kurztext-Urteile, alle lagen ueber
# dem Titel-Urteil. 2 haetten die Entscheidung gedreht (Huang-Rueckkehr 0,69 auf 0,75,
# Boersen in Asien vor den Nvidia-Zahlen 0,63 auf 0,70), beide richtig. Darum seit 17.11. "scharf".
# Schwelle 0,7 und Top 12 bleiben: Messung 14.-16.11. (21 Laeufe) in der PR-Beschreibung.
CLUSTER_JEV_MODUS = "scharf"
CLUSTER_JEV_TOP = 12
CLUSTER_JEV_MAX = 20
CLUSTER_JEV_ZEIT_S = 60
CLUSTER_JEV_SCHWELLE = 0.7
CLUSTER_JEV_LOG_AB = 0.3
CLUSTER_JEV_TEXT_MODUS = "scharf"
CLUSTER_JEV_TEXT_VON = 0.5
CLUSTER_JEV_TEXT_BIS = 0.9
CLUSTER_JEV_TEXT_MAX = 6
CLUSTER_JEV_TEXT_ZEICHEN = 400
# 22.11.26 (Daniel "A und B bauen"): Die Paarauswahl kennt jetzt auch die Eltern aus entities.json
# (gehoert_zu, z. B. Claude -> Anthropic, Grok -> xAI). Am 22.11. lag die Riemann-Meldung in zwei
# Clustern: Golem "Ein Mathematiker will mit Claude die Riemann-Vermutung geloest haben" und The
# Decoder "Anthropic-Forscher loest Riemannsche Vermutung mit KI". Die Titel teilten keinen Namen,
# also wurde Jev nie gefragt. Simuliert auf 16 Laeufen (19.-22.11.): 114 statt 97 Paare, die
# zusaetzlichen waren das Riemann-Paar und Riemann ~ Anthropic-IPO. Jev entscheidet weiter allein.
# Nur hier, nicht im Morgenlage-Jev und nicht in _dub_entitaeten. Kill-Switch: False.
CLUSTER_JEV_ELTERN = True
# 23.11.26 (Daniel "ja c einbauen"): Vertreter-Paare der Top 12 ohne gemeinsamen Namen kommen
# dazu, wenn jev_urteile.json schon ein Titel-Urteil >= CLUSTER_JEV_TEXT_VON fuer genau dieses
# Paar hat (meist von VERWANDT-JEV aus dem Lauf davor). Keine neue Titel-Frage, hoechstens die
# Kurztext-Frage. Gemessen an 61 Laeufen (17.11. 14 UTC bis 23.11. 16 UTC): 3 Paare, alle
# dasselbe Ereignis (Signal 21.11. und 23.11., Riemann 23.11.). Kurztext per jev ask: Signal
# 0,91 und 0,92 (zusammen), Riemann 0,57 (bleibt getrennt). Mitglieder-Urteile statt Vertreter
# wurden verworfen (49 Paare, etwa 7 echt, Schneeball-Gefahr I7). Kill-Switch: False.
CLUSTER_JEV_CACHE_OHNE_NAMEN = True


def _jev_eltern(_cache={}):
    """gehoert_zu aus entities.json (Claude -> Anthropic), einmal je Lauf."""
    if "eltern" not in _cache:
        eltern = {}
        try:
            p = Path(__file__).resolve().parent / "entities.json"
            for e in json.loads(p.read_text(encoding="utf-8")).get("entities", []):
                if e.get("id") and e.get("gehoert_zu"):
                    eltern[e["id"]] = e["gehoert_zu"]
        except Exception as ex:
            logger.warning("Cluster-Jev: entities.json nicht lesbar (%s) - ohne Eltern", ex)
        _cache["eltern"] = eltern
    return _cache["eltern"]


def _jev_meldung_text(n):
    """Titel plus Kurztext (hoechstens CLUSTER_JEV_TEXT_ZEICHEN) fuer die zweite Jev-Frage."""
    titel = (n.get("title") or "").strip()
    kurz = re.sub(r"\s+", " ", n.get("summary") or "").strip()[:CLUSTER_JEV_TEXT_ZEICHEN]
    return titel + "\n" + kurz if kurz else titel


def _jev_gleich_text(a, b, key):
    return _jev_gleich(_jev_meldung_text(a), _jev_meldung_text(b), key)


def _jev_cluster_schatten(news_list, base_dir=None):
    _FOKUS_NAH_PAARE.clear()
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if CLUSTER_JEV_MODUS == "aus" or not key:
        return []
    beste = {}
    for n in sorted(news_list, key=lambda n: -(n.get("score") or 0)):
        beste.setdefault((n.get("story_id") or "").strip() or n.get("link", ""), n)
    reps = list(beste.items())[:CLUSTER_JEV_TOP]
    ent = {sid: _jev_namen(n.get("title", "")) for sid, n in reps}
    roh = ent
    if CLUSTER_JEV_ELTERN:
        eltern = _jev_eltern()
        ent = {sid: e | {eltern[i] for i in e if i in eltern} for sid, e in roh.items()}
    paare = [(a, b) for i, a in enumerate(reps) for b in reps[i + 1:] if ent[a[0]] & ent[b[0]]]
    nur_eltern = sum(1 for (sa, _), (sb, _) in paare if not roh[sa] & roh[sb])
    basis = base_dir or Path(".")
    jev = _JevPaarUrteile(basis, CLUSTER_JEV_MAX, CLUSTER_JEV_ZEIT_S, "CLUSTER-JEV")
    ohne_namen = 0
    if CLUSTER_JEV_CACHE_OHNE_NAMEN:
        drin = {(a[0], b[0]) for a, b in paare}
        for i, a in enumerate(reps):
            for b in reps[i + 1:]:
                u = jev.cache.get(jev.schluessel(a[1], b[1])) or {}
                if (a[0], b[0]) not in drin and (u.get("p") or 0) >= CLUSTER_JEV_TEXT_VON:
                    paare.append((a, b))
                    ohne_namen += 1
    erg = jev.urteile([(a, b) for (_, a), (_, b) in paare])
    text, erg_text, grau = None, {}, []
    if CLUSTER_JEV_TEXT_MODUS in ("scharf", "schatten"):
        grau = [(a, b) for (_, a), (_, b) in paare
                if erg.get(jev.schluessel(a, b)) is not None
                and CLUSTER_JEV_TEXT_VON <= erg[jev.schluessel(a, b)] < CLUSTER_JEV_TEXT_BIS]
        if grau:
            text = _JevPaarUrteile(basis, CLUSTER_JEV_TEXT_MAX, CLUSTER_JEV_ZEIT_S,
                                   "CLUSTER-JEV-TEXT", frage=_jev_gleich_text, praefix="text|")
            erg_text = text.urteile(grau)
    treffer = []
    for (sa, a), (sb, b) in paare:
        k = jev.schluessel(a, b)
        p = erg.get(k)
        if p is None:
            continue
        pt = erg_text.get("text|" + k)
        p_ent = pt if (pt is not None and CLUSTER_JEV_TEXT_MODUS == "scharf") else p
        if max(p, pt or 0) >= CLUSTER_JEV_LOG_AB:
            stufe = "gleich" if p_ent >= CLUSTER_JEV_SCHWELLE else "knapp"
            zusatz = f" text={pt:.2f}" if pt is not None else ""
            print(f"[CLUSTER-JEV {CLUSTER_JEV_MODUS} {stufe} p={p:.2f}{zusatz}] {sa} "
                  f"{a.get('title', '')[:55]!r} ~ {sb} {b.get('title', '')[:55]!r}")
            logger.info("CLUSTER-JEV %s %s p=%.2f%s: %s %r ~ %s %r", CLUSTER_JEV_MODUS, stufe, p,
                        zusatz, sa, a.get("title", "")[:80], sb, b.get("title", "")[:80])
        if pt is not None and p >= CLUSTER_JEV_SCHWELLE > p_ent:
            _FOKUS_NAH_PAARE.append((a.get("link"), b.get("link")))
        if p_ent >= CLUSTER_JEV_SCHWELLE:
            t = {"a": sa, "b": sb, "p": round(p, 3),
                 "titel_a": a.get("title", ""), "titel_b": b.get("title", "")}
            if pt is not None:
                t["p_text"] = round(pt, 3)
            treffer.append(t)
    jev.speichern()
    if text:
        text.speichern()
    st = jev.stat
    msg = (f"CLUSTER-JEV {CLUSTER_JEV_MODUS}: {len(paare)} Paare (Top {len(reps)} Storys, "
           f"{nur_eltern} nur ueber Eltern, {ohne_namen} ohne Namen aus Cache), "
           f"{st['gefragt']} gefragt, {st['cache']} aus Cache, {st['fehler']} Fehler, "
           f"{st['ohne_budget']} ohne Budget, {len(treffer)} gleiche Ereignisse")
    if text:
        msg += (f" | Kurztext {CLUSTER_JEV_TEXT_MODUS}: {len(grau)} Paare, "
                f"{text.stat['gefragt']} gefragt, {text.stat['cache']} aus Cache, "
                f"{text.stat['ohne_budget']} ohne Budget")
    print(msg)
    logger.info(msg)
    return treffer


def _fokus_nah_setzen(news_list):
    """Fokus-Abstand, siehe FOKUS_NAH. Nach dem Zusammenlegen bekommen beide Storys eines knappen
    Paars das Feld fokus_nah (story_id der anderen). Alte Werte (auch aus dem Archiv) fallen
    vorher weg, story_id gilt nur fuer einen Lauf. Gibt die Zahl der Paare zurueck."""
    for n in news_list:
        n.pop("fokus_nah", None)
    if not FOKUS_NAH or not _FOKUS_NAH_PAARE:
        return 0
    sid_je_link = {n.get("link"): n.get("story_id") for n in news_list
                   if n.get("link") and n.get("story_id")}
    nah = {}
    for la, lb in _FOKUS_NAH_PAARE:
        sa, sb = sid_je_link.get(la), sid_je_link.get(lb)
        if sa and sb and sa != sb:
            nah.setdefault(sa, set()).add(sb)
            nah.setdefault(sb, set()).add(sa)
    for n in news_list:
        andere = nah.get(n.get("story_id"))
        if andere:
            n["fokus_nah"] = sorted(andere)
    paare = sum(len(v) for v in nah.values()) // 2
    if paare:
        logger.info("FOKUS-NAH: %d Paare, nur eine Story davon auf die Top-Plaetze: %s", paare,
                    ", ".join("%s~%s" % (a, b) for a in sorted(nah) for b in sorted(nah[a]) if a < b))
    return paare


def _jev_cluster_zusammenlegen(news_list, treffer):
    """Modus "scharf": Cluster, die Jev als dasselbe Ereignis sieht, werden eins. Wurzel ist
    jeweils der Cluster mit der staerksten Meldung (hoechster score), Verkettung ueber
    Union-Find (s000~s003, s003~s009 -> alle drei in s000). Gibt die Zahl umgehaengter
    Meldungen zurueck."""
    if CLUSTER_JEV_MODUS != "scharf" or not treffer:
        return 0

    def sid_von(n):
        return (n.get("story_id") or "").strip() or n.get("link", "")

    best = {}
    for n in news_list:
        k = sid_von(n)
        best[k] = max(best.get(k, 0), n.get("score") or 0)
    eltern = {}

    def wurzel(x):
        while eltern.get(x, x) != x:
            x = eltern[x]
        return x
    for t in treffer:
        ra, rb = wurzel(t["a"]), wurzel(t["b"])
        if ra == rb:
            continue
        stark, schwach = sorted((ra, rb), key=lambda k: (-best.get(k, 0), k))
        eltern[schwach] = stark
    if not eltern:
        return 0
    gruppen, umgehaengt = {}, 0
    wurzeln = {wurzel(x) for x in eltern}
    for n in news_list:
        alt = sid_von(n)
        neu = wurzel(alt)
        if neu != alt:
            n["story_id"] = neu
            n["story_jev_aus"] = alt   # Herkunft, fuer Nachpruefung
            umgehaengt += 1
        if neu in wurzeln:
            gruppen.setdefault(neu, []).append(n)
    for wurzel_id, mitglieder in gruppen.items():
        anzahl = len(mitglieder)
        cscore = max((m.get("story_cluster_score") or m.get("score") or 0) for m in mitglieder)
        for m in mitglieder:
            m["story_article_count"] = anzahl
            m["story_cluster_score"] = cscore
    for schwach in sorted(eltern):
        msg = f"CLUSTER-JEV scharf: {schwach} -> {wurzel(schwach)}"
        print(msg)
        logger.info(msg)
    print(f"CLUSTER-JEV scharf: {len(eltern)} Cluster zusammengelegt, {umgehaengt} Meldungen umgehaengt")
    logger.info("CLUSTER-JEV scharf: %d Cluster zusammengelegt, %d Meldungen umgehaengt",
                len(eltern), umgehaengt)
    return umgehaengt


def _jev_veto(clusters, base_dir):
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not JEV_VETO_AKTIV or not key:
        return clusters
    import time as _time
    from concurrent.futures import ThreadPoolExecutor
    start = _time.time()
    pfad = Path(base_dir) / JEV_URTEILE_DATEI
    try:
        cache = json.loads(pfad.read_text(encoding="utf-8")).get("urteile", {})
    except Exception:
        cache = {}
    heute = datetime.now(timezone.utc).date().isoformat()

    def schluessel(a, b):
        return "|".join(sorted([a.get("link", ""), b.get("link", "")]))

    def urteile(paare):
        """paare: [(a, b)] -> {schluessel: p oder None}; Cache zuerst, Rest parallel."""
        erg, offen = {}, []
        for a, b in paare:
            k = schluessel(a, b)
            if k in cache:
                erg[k] = cache[k]["p"]
                _jev_stat["cache"] += 1
            elif k not in [x[0] for x in offen]:
                offen.append((k, a, b))
        frei = JEV_VETO_MAX_AUFRUFE - _jev_stat["aufrufe"]
        if _time.time() - start > JEV_VETO_ZEIT_S:
            frei = 0
        offen = offen[:max(frei, 0)]

        def frage(x):
            k, a, b = x
            try:
                return k, _jev_gleich(a.get("title", ""), b.get("title", ""), key)
            except Exception as e:
                logger.info("JEV-VETO: Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
                return k, None
        if offen:
            with ThreadPoolExecutor(6) as pool:
                for k, p in pool.map(frage, offen):
                    _jev_stat["aufrufe"] += 1
                    if p is None:
                        _jev_stat["fehler"] += 1
                    else:
                        cache[k] = {"p": round(p, 3), "d": heute}
                    erg[k] = p
        return erg

    def gruppiere(items):
        """Vollstaendige Verknuepfung (26.09.26): ein Artikel kommt nur in eine Gruppe,
        wenn Jev ihn mit ALLEN Mitgliedern als dasselbe Ereignis sieht - nicht nur mit
        dem Anker. Fall 26.09.: Anker war die Sammelmeldung "OpenAI-Agenten versuchten
        vier weitere Websites zu hacken"; dazu passten sowohl "US-Regierungswebsites"
        als auch "australische Gesundheitsseite" - beide blieben im selben Cluster,
        obwohl sie untereinander verschiedene Ereignisse sind. Fehlt ein Urteil (Fehler,
        Budget), zaehlt das Paar als gleich (fail-open, wie bisher)."""
        u = urteile([(x, y) for i, x in enumerate(items) for y in items[i + 1:]])
        gruppen = []
        for it in items:
            for g in gruppen:
                if all((u.get(schluessel(m, it)) is None) or u[schluessel(m, it)] >= JEV_VETO_SCHWELLE
                       for m in g):
                    g.append(it)
                    break
            else:
                gruppen.append([it])
        return gruppen

    ergebnis = []
    for cl in clusters:
        echte = [it for it in cl if not it.get("_anchor")]
        if len(echte) < 2 or len(echte) != len(cl):
            ergebnis.append(cl)
            continue
        _jev_stat["cluster"] += 1
        teile = [cl]
        if len(cl) > JEV_VOLLPAAR_MAX:
            # grosser Cluster: erst grob gegen den Anker, dann jeder Teil vollstaendig
            anker = cl[0]
            u = urteile([(anker, it) for it in cl[1:]])
            drin = [anker] + [it for it in cl[1:] if u.get(schluessel(anker, it)) is None
                               or u[schluessel(anker, it)] >= JEV_VETO_SCHWELLE]
            teile = [drin, [it for it in cl if it not in drin]]
        gruppen = []
        for t in teile:
            if not t:
                continue
            gruppen.extend(gruppiere(t) if len(t) <= JEV_VOLLPAAR_MAX else [t])
        ergebnis.append(gruppen[0])
        if len(gruppen) == 1:
            continue
        for g in gruppen[1:]:
            _jev_stat["abgetrennt"] += len(g)
            logger.info("JEV-VETO: trennt %d Artikel %r von %r", len(g),
                        [x.get("title", "")[:60] for x in g], gruppen[0][0].get("title", "")[:60])
        _jev_stat["neue_storys"] += len(gruppen) - 1
        gruppen = gruppen[1:]
        ergebnis.extend(gruppen)

    grenze = (datetime.now(timezone.utc) - timedelta(days=JEV_URTEILE_TAGE)).date().isoformat()
    try:
        pfad.write_text(json.dumps({"_hinweis": "Jev-Urteile 'gleiches Ereignis' (ki_news.py _jev_veto), Cache %d Tage"
                                    % JEV_URTEILE_TAGE,
                                    "urteile": {k: v for k, v in cache.items() if v.get("d", "") >= grenze}},
                                   ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.info("JEV-VETO: Cache nicht geschrieben (%s)", e)
    logger.info("JEV-VETO: %s, %.1f s", json.dumps(_jev_stat), _time.time() - start)
    return ergebnis


def score_cluster(cluster):
    """
    Berechnet Relevanz-Score für einen Story-Cluster.
    Formel: Multi-Quellen-Bonus + Prestige-Bonus + Wichtigkeits-Keywords
    """
    unique_sources = len({item["source"] for item in cluster})
    # Mehrere Quellen = wichtige Story (Kern-Signal) – max. 4 gewertet (Deckel gegen Google-Dominanz)
    source_score = min(unique_sources, 4) * 15

    # Höchstes Prestige im Cluster zählt
    prestige_score = max(SOURCE_PRESTIGE.get(item["source"], 3) for item in cluster)

    # Keywords aus allen Titeln im Cluster prüfen
    all_titles = " ".join(item["title"].lower() for item in cluster)
    kw_score = sum(pts for kw, pts in IMPORTANCE_KEYWORDS if kw in all_titles)
    penalty_score = sum(pts for kw, pts in PENALTY_KEYWORDS if kw in all_titles)

    release_score = _release_signal(all_titles, {item["source"] for item in cluster})

    total = source_score + prestige_score + kw_score + penalty_score + release_score
    if release_score:
        # 20.08.26 bewusst auf INFO (nicht debug): der Loglevel steht auf INFO,
        # sonst laesst sich nach dem Upload nicht unterscheiden, ob der Bonus
        # nicht greift oder nur nicht durchschlaegt. Nach der Verifikation
        # wieder auf logger.debug zuruecksetzen - ca. 3 Zeilen pro Lauf.
        logger.info("score_cluster: Release-Signatur %+d - %s", release_score, all_titles[:70])
    label = next((lbl for threshold, lbl in SCORE_LABELS if total >= threshold), "📰 normal")
    return total, label

# -------------------------
# NEU: Hybrid-Scoring (24.06. Backtest-Session)
# LLM bewertet Substanz/Einordnungs-Spannung/Abdeckungsluecke (0-65), ein
# deterministisches Keyword-Gate bewertet Regional-Bezug (0-35) - NICHT die
# LLM, weil sich im Backtest gezeigt hat dass die LLM sich Regional-Punkte
# "ausdenkt" (z.B. Sakana/Japan-Story bekam 18 Phantompunkte D-A-CH-Bezug,
# obwohl der Prompt das explizit verbot). Regional-Bezug ist reines Pattern-
# Matching, das macht eine Liste zuverlaessiger als ein LLM-Urteil.
#
# score_cluster_llm() wird der FUEHRENDE Score (treibt pick_top_news-Sortierung
# und damit Dashboard/Telegram/Cron). score_cluster() (Keyword-System oben)
# bleibt als Fallback: schlaegt der LLM-Call fehl (Timeout/429/Parse-Fehler),
# wird automatisch auf den alten Score zurueckgefallen - die Pipeline blockiert
# nie wegen eines LLM-Ausfalls.
#
# Staedte-/Begriffsliste ist ein Erstwurf, kein Dorf-Vollkatalog. "sachsen"
# selbst ist in der Liste, faengt also auch Orte ohne eigenen Eintrag ab,
# SOFERN der Artikeltext das Bundesland nennt (in deutschen Regionalmeldungen
# fast immer der Fall). Liste bei Bedarf erweitern.
# -------------------------
SACHSEN_KW = [
    "sachsen", "sächsisch", "saechsisch", "dresden", "leipzig", "chemnitz",
    "zwickau", "görlitz", "goerlitz", "freiberg", "bautzen", "plauen",
    "pirna", "meißen", "meissen", "torgau", "annaberg",
]
DACH_KW = [
    "deutschland", "österreich", "oesterreich", "schweiz", "berlin", "münchen",
    "muenchen", "hamburg", "frankfurt", "köln", "koeln", "stuttgart",
    "düsseldorf", "duesseldorf", "wien", "zürich", "zuerich", "bundestag",
    "bundesregierung", "bsi", "bafin",
]
EU_KW = [
    "eu-kommission", "european commission", "europäische union", "european union",
    "brüssel", "brussels", "ai act", "dsgvo", "gdpr", "eu-parlament",
]

def regional_score(text):
    """Deterministisches Regional-Gate, KEIN LLM-Urteil. Sachsen > D-A-CH > EU.
    Kein Treffer -> 0, keine Ausnahme (Plausibilitaets-Spekulation zaehlt nicht)."""
    t = (text or "").lower()
    if any(k in t for k in SACHSEN_KW):
        return 33
    if any(k in t for k in DACH_KW):
        return 22
    if any(k in t for k in EU_KW):
        return 4
    return 0

# Karten-/Flaggen-Hintergrund fuer News-Kacheln (02.07.26). Getrennt von
# regional_score(): der Score/das Ranking darf sich NICHT aendern, nur die
# Kartendeko soll feiner aufloesen (eigene Flagge fuer AT/CH statt Sammel-
# Deutschland-Flagge, von Daniel bestaetigt 02.07.26). ACHTUNG: AT_KW/CH_KW
# sind KEINE Teilmengen von DACH_KW mehr — die Staedte unten stehen bewusst
# NICHT in DACH_KW, damit der Score unveraendert bleibt. Ein Basel-Artikel
# bekommt also die CH-Flagge, aber weiterhin 0 Regional-Bonus.
# "bern" fehlt BEWUSST: Substring-Matching wuerde "Übernahme"/"übernimmt"
# treffen -> jeder Uebernahme-Artikel bekaeme die CH-Flagge. "berner" ist safe.
AT_KW = ["österreich", "oesterreich", "wien", "graz", "linz", "salzburg", "innsbruck"]
CH_KW = ["schweiz", "zürich", "zuerich", "basel", "genf", "berner", "lausanne"]


def classify_region(text):
    """Region fuer die Karten-/Flaggen-Deko der News-Kachel.
    Reihenfolge wie regional_score(): Sachsen > AT/CH > Deutschland > EU > Welt.
    Rueckgabewerte: sachsen | oesterreich | schweiz | deutschland | europa | welt.
    """
    t = (text or "").lower()
    if any(k in t for k in SACHSEN_KW):
        return "sachsen"
    if any(k in t for k in AT_KW):
        return "oesterreich"
    if any(k in t for k in CH_KW):
        return "schweiz"
    if any(k in t for k in DACH_KW):
        return "deutschland"
    if any(k in t for k in EU_KW):
        return "europa"
    return "welt"

# Scoring-Fix (02.07.26), zwei Aenderungen am Prompt:
# (a) Kriterium 1 verlangt jetzt KI als KERN-Thema (Fall: Sony-Kopfhoerer-
#     Firmware-Update kam mit Score 44 in die Top-Raenge - der LLM bewertete
#     Substanz/Spannung, ohne je zu fragen, ob das ueberhaupt KI-News ist).
# (b) Kriterium 3 hiess "Abdeckungs-Luecke" und gab 0 Punkte, sobald das Thema
#     in den recent_titles vorkam - das BESTRAFTE Follow-ups grosser Storys
#     aktiv (Fable-5-Relaunch: je laenger die Saga in den Titeln stand, desto
#     tiefer wurde jede NEUE Entwicklung dazu gestuft - genau falsch herum).
#     Jetzt: Statuswechsel/neue Entwicklung in bekanntem Thema zaehlt voll,
#     nur substanzlose Wiederholung faellt auf 0.
LLM_SCORE_PROMPT = """Du bewertest KI-News fuer ScampyKI, einen deutschsprachigen, \
skeptischen KI-Newskanal (kein Hype, echte Einordnung statt Pressemitteilung).
Bewerte den folgenden Artikel nach drei Kriterien (Regional-Bezug wird NICHT von dir \
bewertet, das macht ein separater deterministischer Check):

1. Substanz statt Ankuendigung (0-30): Aendert sich real etwas (neue Faehigkeit, \
echtes Limit, messbarer Effekt)? Reine PR ohne Inhalt = 0. WICHTIG: Ist KI/AI nicht \
das ZENTRALE Thema des Artikels, sondern nur Randnotiz oder Marketing-Etikett \
(z.B. Gadget-Firmware, Gaming-Hardware, Consumer-Deals), maximal 5 Punkte. Gleiches \
Limit fuer Tutorials/Anleitungen/How-tos und Produktblog-Marketing ohne \
Nachrichtenereignis (es wird erklaert oder beworben, aber nichts ist PASSIERT, \
z.B. "Baue ein Multi-Agenten-Team mit Tool X"), auch wenn KI das Kern-Thema ist.
2. Einordnungs-Spannung (0-20): Gibt es einen Widerspruch oder eine eigene These \
zu bilden (Hype vs. Realitaet, Gewinner/Verlierer)?
3. Neuigkeitswert (0-15): Volle Punkte wenn (a) das Thema in den "bereits \
abgedeckten Themen" unten NICHT vorkommt ODER (b) es eine ECHTE NEUE ENTWICKLUNG \
zu einem bekannten Thema ist - ein Statuswechsel zaehlt immer als neu (gesperrt -> \
wieder freigegeben, angekuendigt -> veroeffentlicht, Geruecht -> bestaetigt, \
Klage eingereicht -> Urteil). 0 Punkte NUR, wenn der Artikel dieselbe Meldung \
ohne neue Substanz wiederholt.

Bereits abgedeckte Themen der letzten 3 Tage (Titel):
{recent_titles}

Artikel:
Titel: {title}
Zusammenfassung: {summary}

Antworte NUR mit JSON, keine Erklaerung davor/danach. score ist die Summe der drei \
Kriterien, also 0-65:
{{"score": <0-65>, "begruendung": "<1 Satz>"}}"""

def score_cluster_llm(cluster, recent_titles):
    """
    Hybrid-Score: LLM bewertet Substanz/Spannung/Abdeckungsluecke (0-65),
    regional_score() addiert den deterministischen Regional-Bonus (0-35).
    Gibt (None, None) zurueck wenn der LLM-Call fehlschlaegt -> Aufrufer
    faellt dann auf score_cluster() (Keyword-System) zurueck.
    """
    if not OPENROUTER_KEY:
        return None, None
    # Anker (Cross-Run-Duplikat-Fix, 13.07.26) duerfen nie als Titel-Quelle
    # dienen - sie sind alte, bereits archivierte Artikel, kein frischer Inhalt.
    rep = next((it for it in cluster if not it.get("_anchor")), cluster[0])
    title = rep.get("title", "")
    summary = " ".join(i.get("title", "") for i in cluster)[:600]
    prompt = LLM_SCORE_PROMPT.format(
        recent_titles="\n".join(f"- {t}" for t in recent_titles[:15] if t) or "(keine)",
        title=title,
        summary=summary,
    )
    messages = [{"role": "user", "content": prompt}]
    for modell in MODELLE_POSTS:
        if _model_blocked(modell):
            continue
        try:
            antwort = _call_llm_api(modell, messages, max_tokens=150, timeout=30)
            raw = (antwort or "").strip()
            if raw.startswith("```"):
                raw = raw.strip("`").replace("json", "", 1).strip()
            parsed = json.loads(raw)
            llm_part = int(parsed.get("score", 0))
            reg_part = regional_score(title + " " + summary)
            # Scoring-Fix (02.07.26): Multi-Source-Bonus deterministisch addieren.
            # Vorher floss die Anzahl unabhaengiger Quellen - das staerkste
            # "das ist eine Nachricht"-Signal - NUR in den Legacy-Fallback ein;
            # im fuehrenden LLM-Score wurden 10 berichtende Outlets und ein
            # einzelner Blogpost identisch behandelt (Fable-5-Relaunch-Fall).
            # Deckel bei 4 Quellen wie in score_cluster() (Google-Duplikate).
            src_part = min(len({i.get("source") for i in cluster}), 4) * 8
            total = max(0, min(100, llm_part + reg_part + src_part))
            label = next((lbl for threshold, lbl in SCORE_LABELS if total >= threshold), "📰 normal")
            _model_note_ok(modell)
            return total, label
        except Exception as e:
            if getattr(e, "code", None) == 429:
                _model_note_429(modell)
            logger.warning("score_cluster_llm: %s fehlgeschlagen (%s) - naechstes Modell", modell, e)
            continue
    return None, None

def _recent_titles_from_archive(existing_archive, days=3, limit=15):
    """Titel der letzten N Tage aus archive.json - Kontext fuer die
    Abdeckungs-Luecke-Bewertung. Liest nur, schreibt nichts zurueck."""
    if not existing_archive:
        return []
    heute = datetime.now(BERLIN).date()
    titles = []
    for item in existing_archive:
        try:
            d = datetime.strptime(str(item.get("date", ""))[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        if 0 <= (heute - d).days <= days:
            titles.append(item.get("title", ""))
    return titles[-limit:]

# ── Dubletten-Filter fuer die Top-Storys (27.08.2026) ────────────────────
#
# Anlass: auf der Startseite standen am 26.08. "Nvidia kauft Open-Source-KI-
# Plattform Hugging Face fuer 12,9 Milliarden Dollar" (The Decoder) und "Nvidia
# uebernimmt Hugging Face fuer 12,9 Milliarden Dollar" (Heise) als Top Story 3
# UND Top Story 5. Dieselbe Meldung belegte zwei von fuenf Plaetzen, weil das
# Live-Clustering sie in getrennten Clustern haelt.
#
# BEWUSST NUR HIER, nicht im Clustering selbst. Am echten Bestand erreicht
# gleiches_ereignis() allein 75-78 % Praezision -- zu wenig fuer einen Eingriff
# in den Gesamtbestand, weil eine falsche Zusammenfuehrung eine Meldung ganz
# verschwinden laesst. An dieser Stelle dagegen:
#   * die Menge ist winzig (n Kandidaten statt hunderte Paare),
#   * nichts wird geloescht -- der Zweitplatzierte rueckt nur nach hinten und
#     bleibt in scored/news.json vollstaendig erhalten,
#   * und ein Fehler steht auf der Startseite, wird also sofort bemerkt.
#
# DAS GATE ist entscheidend: gleiches_ereignis() muss True sagen UND die
# normalisierte Textaehnlichkeit muss >= _DUB_MIN_SIM liegen. Ueber die 36
# bestaetigten Storys des Einbau-Tests vom 27.08. gerechnet: mit Gate 7 von 7
# richtig, ohne Gate 28 von 36. Der Hugging-Face-Fall trennt sauber -- die
# Dublette liegt bei 0.72, der thematisch benachbarte "Nvidias Gewinn
# verdoppelt sich"-Artikel bei 0.50 und bleibt damit stehen.
#
# KILL-SWITCH: verschwindet eine Top Story, die dort hingehoert, ist die
# Schwelle zu niedrig -- _DUB_MIN_SIM anheben (0.70, 0.75), NICHT den Filter
# ausbauen. Faellt _DUB_MAX_PRO_LAUF oefter als einmal die Woche, stimmt etwas
# Grundsaetzliches nicht: dann Filter abschalten und nachsehen.
_DUB_MIN_SIM = 0.62
_DUB_MAX_PRO_LAUF = 3          # mehr Dubletten in einer Top-n gibt es nicht

# Morgenlage: eigene, niedrigere Schwelle (10.09.26). Dort stehen nur fuenf
# Zeilen, und eine zweite Fassung derselben Meldung kostet 20 % der Flaeche --
# teurer als eine Meldung, die eine Zeile spaeter erscheint. An den gelabelten
# Paaren aus ox-analyse/material/ereignis_daten.json gemessen:
#   Schwelle 0.62 (Top-Story):  Gegenprobe 20/74 gefunden, 0/528 falsch
#   Schwelle 0.45 (hier):       Gegenprobe 55/74 gefunden, 0/528 falsch
#                               harte Negativfaelle: 2 von 40 falsch
# Tiefer als 0.45 nicht ohne neue Messung: bei 0.40 kippen 4 von 40 harten
# Negativfaellen (Trainingsmenge) bzw. 4 von 528 der Gegenprobe.
_BRIEFING_MIN_SIM = 0.45

try:
    from ereignis import gleiches_ereignis as _gleiches_ereignis
except ImportError:            # pragma: no cover
    logging.getLogger(__name__).warning(
        "ereignis.py nicht gefunden - Top-Story-Dublettenfilter inaktiv")
    _gleiches_ereignis = None


def _dub_entitaeten(titel, _cache={}):
    """Entitaeten eines Titels aus entities.json, wie im Entity-Graph."""
    if "pats" not in _cache:
        pats = []
        try:
            p = Path(__file__).resolve().parent / "entities.json"
            for e in json.loads(p.read_text(encoding="utf-8")).get("entities", []):
                if e.get("id") and e.get("aliasse"):
                    pats.append((e["id"], re.compile(
                        r"\b(?:%s)\b" % "|".join(e["aliasse"]), re.IGNORECASE)))
        except Exception as ex:
            logger.warning("Dublettenfilter: entities.json nicht lesbar (%s) - "
                           "Titelvergleich laeuft ohne Entitaeten", ex)
        _cache["pats"] = pats
    return [i for i, p in _cache["pats"] if p.search(titel or "")]


# Ersatz-Eigennamen fuer die Jev-Paarauswahl (23.10.26, Daniel). Flint (Recursive) stand am
# 22.10. in drei Clustern und kam zweimal als Karte, weil kein Titel einen Namen aus
# entities.json hatte - Cluster-Jev und Morgenlage-Jev fragen nur bei gemeinsamem Namen.
# Hat ein Titel KEINE Entitaet, gelten seine grossgeschriebenen Woerter als Namen, sofern sie
# in hoechstens ERSATZ_NAMEN_MAX_DF Titeln von archive.json vorkommen (seltene Woerter wie
# "Flint", nicht "Modell"). Gemessen 13.-23.10.: alle 3 Flint-Paare gefunden, im Mittel 0,3
# Jev-Fragen mehr je Tag, 2 der 3 Zusatzpaare echte Dubletten. Jev entscheidet weiter allein.
# Kill-Switch: ERSATZ_NAMEN_MAX_DF = 0.
# Genitiv ("OpenAIs", "Anthropics", "Nvidias"): 45 von 1400 Archivtiteln hatten dadurch keine
# Entitaet. Nur HIER beruecksichtigt, nicht in _dub_entitaeten selbst - dort liess das Karten-
# Raster damit zwei verschiedene OpenAI-Meldungen zusammenfallen (Test 23.10. auf news.json).
ERSATZ_NAMEN_MAX_DF = 10
_ERSATZ_TOK = re.compile(r"\b[A-ZÄÖÜ][\wÄÖÜäöüß]*(?:[-.][\wÄÖÜäöüß]+)*")
_GENITIV_S = re.compile(r"\b([A-ZÄÖÜ][\w-]*[A-Za-z0-9])s\b")


def _ersatz_kandidaten(titel):
    return {w for w in _ERSATZ_TOK.findall(titel or "") if len(w) >= 3}


def _titel_df(_cache={}):
    """Wie viele Archivtitel jedes grossgeschriebene Wort enthalten (einmal je Lauf)."""
    if "df" not in _cache:
        df = Counter()
        try:
            p = Path(__file__).resolve().parent / "archive.json"
            for t in {n.get("title", "") for n in json.loads(p.read_text(encoding="utf-8"))}:
                df.update(_ersatz_kandidaten(t))
        except Exception as ex:
            logger.warning("Ersatz-Namen: archive.json nicht lesbar (%s) - nur entities.json", ex)
            df = None
        _cache["df"] = df
    return _cache["df"]


def _jev_namen(titel):
    """Entitaeten des Titels (auch im Genitiv), ohne Entitaet die seltenen grossgeschriebenen
    Woerter (mit "~"). Nur fuer die Jev-Paarauswahl."""
    ent = set(_dub_entitaeten(titel)) | set(_dub_entitaeten(_GENITIV_S.sub(r"\1", titel or "")))
    df = _titel_df() if not ent and ERSATZ_NAMEN_MAX_DF > 0 else None
    if df is None:
        return ent
    return {"~" + w for w in _ersatz_kandidaten(titel) if df[w] <= ERSATZ_NAMEN_MAX_DF}


def _ist_dublette(titel_a, titel_b, min_sim=None):
    """True, wenn beide Titel dieselbe Meldung sind -- streng geprueft."""
    if not _gleiches_ereignis or not titel_a or not titel_b:
        return False
    try:
        a = {"titel": titel_a, "entitaeten": _dub_entitaeten(titel_a)}
        b = {"titel": titel_b, "entitaeten": _dub_entitaeten(titel_b)}
        if not _gleiches_ereignis(a, b):
            return False
        # Zweites, unabhaengiges Kriterium - ohne das liegt die Trefferquote
        # bei 78 statt 100 Prozent (gemessen 27.08.).
        sim = difflib.SequenceMatcher(
            None, _norm_dub(titel_a), _norm_dub(titel_b)).ratio()
        return sim >= (_DUB_MIN_SIM if min_sim is None else min_sim)
    except Exception as ex:
        logger.warning("Dublettenfilter uebersprungen (%s)", ex)
        return False


def _norm_dub(s):
    s = (s or "").lower()
    s = re.sub(r"[^a-zäöüß0-9%. ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

# ── Dubletten auf der Startseite (10.09.26) ────────────────────────────────
# Das Frontend zeigt seit laengerem pro story_id nur den staerksten Artikel.
# Was es NICHT faengt: dieselbe Meldung in zwei verschiedenen Clustern. Am
# 10.09. standen deshalb drei Karten zum selben Anthropic-Ruecktritt auf der
# Startseite (TechCrunch s001, Wired s018, SiliconAngle s019) -- s019 teilt mit
# s001 genau EIN Schlagwort ("anthropic"), weil "Forscher" und "Forschers" zwei
# verschiedene Tokens sind.
#
# Diese Funktion markiert nur, sie loescht nichts: der schwaechere Artikel
# bekommt dub_von (Link des sichtbaren), der sichtbare sammelt in dub_quellen
# die Namen der verdeckten Quellen. Beide Renderer (hier _ssr_card/inject_ssr,
# im Browser renderCard/index.html) blenden dub_von aus und zeigen ab
# _GRID_HINWEIS_AB verdeckten Quellen eine Zeile "auch bei: ...". In news.json,
# Archiv, Suche und ueber den Deep-Link bleibt jeder Artikel erreichbar.
#
# DREI GATES, alle muessen zutreffen: gemeinsame Entitaet, _GRID_MIN_WORTE
# gemeinsame Stammwoerter, Titel-Aehnlichkeit >= _GRID_MIN_SIM plus das Urteil
# von gleiches_ereignis(). Am Bestand vom 10.09. (133 Karten nach dem
# Cluster-Filter) von Hand nachgesehen:
#   0.45 + 2 Worte ->  9 Karten weg, ~2 davon falsch, SiliconAngle bleibt
#   0.40 + 2 Worte -> 14 Karten weg, ~3 davon falsch (Decart-Deal gegen
#                     Sammelklage, NYT-Prozess gegen Vorstandsberufung)
#   0.38 + 3 Worte ->  9 Karten weg, ~1 falsch, dafuer bleibt SiliconAngle
#   0.38 + 2 Worte -> 17 Karten weg, dieselben ~3 Fehlgriffe wie bei 0.40 plus
#                     drei richtige (Wired-Ruecktritt, Decoder-Angestellte,
#                     TechRepublic-Boersengang) -- keine neuen Fehler
# Gewaehlt: 0.38/2, weil genau die Karten verschwinden, die Daniel am 10.09.
# gemeldet hat, und der Schritt von 0.40 auf 0.38 keinen neuen Fehlgriff
# gekostet hat. KILL-SWITCH: zu viel verschwindet -> _GRID_MIN_SIM auf 0.45
# anheben oder _GRID_MIN_WORTE auf 3; die Funktion selbst kann bleiben.
# Das ist ein Anzeige-Pflaster. Die eigentliche Reparatur ist das Clustering
# (Beugungsformen im Tokenizer) -- die gehoert gemessen, nicht geraten.
_GRID_MIN_SIM = 0.38
_GRID_MIN_WORTE = 2
_GRID_HINWEIS_AB = 2      # ab so vielen verdeckten Quellen steht "auch bei:" auf der Karte
_GRID_HINWEIS_MAX = 4     # mehr Quellennamen passen nicht auf eine Kachel


def _dub_stamm(wort):
    """Grobe Endungs-Normalisierung, nur fuer den Dublettenvergleich.
    Absichtlich NICHT in _title_keywords: das benutzt cluster_news(), dort
    wuerde dieselbe Aenderung das komplette Clustering verschieben und
    gehoert gegen Trainings- und Holdout-Menge gemessen."""
    for endung in ("innen", "enden", "ern", "ers", "en", "er", "es", "s", "e"):
        if len(wort) - len(endung) >= 4 and wort.endswith(endung):
            return wort[:-len(endung)]
    return wort


# Presse-Floskeln, die kein Ereignis bezeichnen. NUR fuer den Dublettenvergleich,
# nicht fuer das Clustering: "Anthropic zieht sich von einem ANGEBLICHEN 6-Mrd-Deal
# zurueck" und "Anthropic entdeckt ANGEBLICH neue Antibiotika" teilen sonst zwei
# Stammwoerter (anthropic + angeblich) und erfuellen die Schranke von selbst -
# live gesehen am 10.09. Dieselbe Klasse Fehler wie der Outlet-Anhang vom 09.09.,
# nur am Satzanfang statt am Ende.
_DUB_FLOSKELN = None


def _dub_kw(titel):
    global _DUB_FLOSKELN
    if _DUB_FLOSKELN is None:
        _DUB_FLOSKELN = {_dub_stamm(w) for w in (
            "angeblich", "offenbar", "berichten", "bericht", "berichte", "medienbericht",
            "exklusiv", "kommentar", "breakingviews", "analyse", "update", "laut",
        )}
    return {_dub_stamm(w) for w in _title_keywords(titel or "")} - _DUB_FLOSKELN


# ── Jev-Gegenprobe fuer den Titelvergleich (15.11.26, Daniel "ja so bauen") ──────
# Stufe 3 von _markiere_dubletten() (Titelvergleich) ist zu locker: ein Firmenname, zwei
# gemeinsame Stichwoerter und 38 Prozent Zeichenaehnlichkeit reichen. Am 15.11. (Lauf 06 UTC)
# hing so "Google-DeepMind-Mitarbeiter wenden sich an die britische Regierung" (Wired,
# Gewerkschaft) als Dublette an der Gemini-4-Meldung und verschwand von der Startseite. Von 8
# Titelvergleich-Paaren dieses Laufs waren nur 2 bis 3 wirklich dieselbe Meldung.
# Jetzt fragt Jev bei jedem Paar, das der Titelvergleich verdecken will, "dasselbe konkrete
# Ereignis?" (dieselbe Frage wie _jev_veto). Liegt p unter DUB_JEV_SCHWELLE, bleibt die
# Meldung sichtbar und der Vergleich sucht beim naechsten Kandidaten weiter. Registry-Treffer
# (Stufe 2) fragt Jev seit 16.11.26 auch, siehe REG_JEV_MODUS weiter unten.
# Schwelle 0,5 seit 15.11.26 (Daniel "Ja, Dubletten"). Vorher 0,2 wie JEV_VETO_SCHWELLE. Die
# 0,2 war fuer Cluster gemessen (Meldungen derselben Story), beim Titelvergleich ist sie zu
# niedrig. Messung: 106 Paare, auf die der Titelvergleich zutrifft und zu denen Jev ein Urteil
# hat, aus news.json und archive.json von 14 Laeufen (14.11. 09 UTC bis 15.11. 14 UTC). Von
# Hand bewertet: 44 echte Dubletten, 61 verschiedene Ereignisse, 1 unklar. Bei 0,2 blieben 27
# verschiedene Ereignisse verdeckt, zum Beispiel "Anthropic gefaehrdet NVIDIAs CUDA-Burggraben"
# als Dublette von "Anthropic stellt Claude Fable 5.2 vor" (p 0,21). Bei 0,5 sind es noch 13,
# fast alle aus der Nvidia-Huang-Story, die Jev am Titel allein nicht trennt. Dafuer bleiben 3
# echte Dubletten sichtbar (p 0,37 bis 0,49).
# Urteile: jev_urteile.json (gleicher Cache wie _jev_veto, belege.html liest ihn mit), jedes
# gefragte Paar steht in news.json unter "dub_jev" und im Log als [DUB-JEV ...].
# Fail-open: ohne Key, bei Fehlern, nach DUB_JEV_MAX Aufrufen oder DUB_JEV_ZEIT_S Sekunden
# gilt der Titelvergleich wie bisher.
# Kill-Switch: DUB_JEV_MODUS = "schatten" (nur fragen und loggen) oder "aus".
# Kill-Switch nur fuer die neue Schwelle: DUB_JEV_SCHWELLE = 0.2 (Stand vor dem 15.11.).
DUB_JEV_MODUS = "scharf"
DUB_JEV_SCHWELLE = 0.5
DUB_JEV_MAX = 25
DUB_JEV_ZEIT_S = 60

# ── Jev-Gegenprobe auch fuer Registry-Treffer (16.11.26, Daniel "Ja, Fund 4") ───────────────
# Stufe 2 von _markiere_dubletten() verdeckte bisher ohne Rueckfrage, sobald zwei Meldungen in
# derselben Registry-Story stehen. Die Registry ordnet aber ganze Storys zu, nicht einzelne
# Ereignisse. Am 16.11. (Laeufe 01 und 04 UTC) hingen so "Jensen Huang erwaegt eine Rueckkehr
# zu NVIDIA" und 14 Meldungen aus seinem Cluster hinter "Bessent sagt, Nvidia brauche einen
# dramatischen Umbau mit Huang weg". "Runway veroeffentlicht Praxis-1" hing in 9 Laeufen hinter
# "Robbyant veroeffentlicht LingBot-Touch", obwohl Jev fuer das Paar schon p 0,03 hatte.
# Messung: 26 Registry-Paare aus 20 Laeufen (14.11. 09 UTC bis 16.11. 06 UTC), von Hand
# bewertet: 13 echte Dubletten, 9 verschiedene Ereignisse, 4 unklar. Zu 15 Paaren hatte Jev
# schon ein Urteil: die verschiedenen Ereignisse alle p 0,2 oder weniger, die echten Dubletten
# alle 0,65 oder mehr. Jede Schwelle dazwischen trennt gleich, 0,5 wie beim Titelvergleich.
# Jetzt fragt Jev auch hier, mit derselben Frage, demselben Cache und demselben Budget wie der
# Titelvergleich (DUB_JEV_MAX, DUB_JEV_ZEIT_S). Liegt p unter REG_JEV_SCHWELLE, bleibt die
# Meldung sichtbar und der Vergleich sucht beim naechsten Kandidaten weiter. Das Paar steht in
# news.json unter "dub_jev" mit "stufe": "registry" und im Log als [REG-JEV ...].
# Fail-open: ohne Urteil gilt die Registry wie bisher.
# Kill-Switch: REG_JEV_MODUS = "schatten" (nur fragen und loggen) oder "aus".
REG_JEV_MODUS = "scharf"
REG_JEV_SCHWELLE = 0.5

# 15.11.26 (Daniel, Belegstrang der Lutnick-Story): update_archive() zieht dub_von und
# dub_quellen aus news.json nach, solange die Meldung dort steht. Vorher blieb im Archiv fuer
# immer der Vermerk des ERSTEN Laufs stehen. belege.html fand so bei der Lutnick-Story kein
# Original mehr (alle 6 Meldungen als Dublette, CNBC und NYT zeigten aufeinander) und baute
# einen Platzhalter "Ursprungsquelle ueber Dublettenverweis". Am 15.11. hatten 10 Meldungen
# einen veralteten Vermerk. Kill-Switch: ARCHIV_DUB_NACHZIEHEN = False.
ARCHIV_DUB_NACHZIEHEN = True

# 15.11.26: Meldungen, die nur noch im Archiv stehen, behalten den Vermerk ihres letzten Laufs
# in news.json. Vor heute war das der Vermerk des ERSTEN Laufs, und Titelvergleich und
# Clustering hatten viel Fremdes verbunden. Messung 15.11.: 440 solche Vermerke mit vorhandenem
# Ziel. Fuer 212 hatte Jev schon geurteilt, 17 davon unter 0,2 (zum Beispiel "Alice Huangs
# Firmen investieren in DeepSeek" als Dublette von "Jensen Huang tritt als NVIDIA-CEO zurueck").
# update_archive() fragt Jev darum bei diesen Vermerken (Meldung gegen Ziel, gleiche Frage wie
# oben) und streicht den Vermerk unter ARCHIV_DUB_JEV_SCHWELLE. Je Lauf hoechstens
# ARCHIV_DUB_JEV_MAX neue Fragen, der Rest kommt in den naechsten Laeufen dran. Zeigt ein
# Vermerk auf eine Heise-Sammelsendung (fliegt seit 14.11. aus dem Archiv), wird er ohne Frage
# gestrichen (3 am 15.11.). DUB_JEV_MODUS gilt auch hier ("schatten" = nur loggen).
# Die Archiv-Schwelle bleibt 0,2 und ist bewusst nicht DUB_JEV_SCHWELLE: Im Archiv stehen auch
# Vermerke aus dem Clustering (eine Karte je Story, gewollt) und aus der Registry. Die waren
# nicht Teil der Messung zu 0,5. Alte Titelvergleich-Vermerke zwischen 0,2 und 0,5 altern mit
# dem Archiv raus, Meldungen in news.json bekommen ihren Vermerk ohnehin neu (NACHZIEHEN).
# Kill-Switch: ARCHIV_DUB_JEV_MAX = 0.
ARCHIV_DUB_JEV_MAX = 40
ARCHIV_DUB_JEV_SCHWELLE = 0.2


class _JevPaarUrteile:
    """Jev-Urteile "dasselbe Ereignis" fuer Meldungspaare (15.11.26), mit dem Cache von
    _jev_veto (jev_urteile.json, Schluessel: beide Links sortiert). urteil() gibt None
    zurueck, wenn es kein Urteil gibt (kein Key, Budget oder Zeit erschoepft, Fehler). Der
    Aufrufer bleibt dann beim bisherigen Verhalten (fail-open).
    16.11.26: frage (a, b, key) -> p ersetzt den Titelvergleich, praefix trennt solche Urteile
    im Cache von den Titel-Urteilen (Cluster-Abgleich mit Kurztext: "text|")."""

    def __init__(self, base_dir, max_aufrufe, zeit_s, name, frage=None, praefix=""):
        import time as _time
        self._time = _time
        self.key = os.environ.get("TYPESAFE_API_KEY", "").strip()
        self.pfad = Path(base_dir) / JEV_URTEILE_DATEI
        self.max, self.zeit, self.name = max_aufrufe, zeit_s, name
        self.frage, self.praefix = frage, praefix
        self.start = _time.time()
        self.stat = {"gefragt": 0, "cache": 0, "fehler": 0, "ohne_budget": 0}
        self.neu = 0
        self.cache = {}
        if self.key:
            try:
                self.cache = json.loads(self.pfad.read_text(encoding="utf-8")).get("urteile", {})
            except Exception:
                self.cache = {}

    @staticmethod
    def schluessel(a, b):
        return "|".join(sorted([a.get("link") or "", b.get("link") or ""]))

    def _k(self, a, b):
        return self.praefix + self.schluessel(a, b)

    def _jev(self, a, b):
        if self.frage:
            return self.frage(a, b, self.key)
        return _jev_gleich(a.get("title") or "", b.get("title") or "", self.key)

    def _frei(self):
        if self._time.time() - self.start > self.zeit:
            return 0
        return max(self.max - self.stat["gefragt"], 0)

    def _merken(self, k, p):
        self.cache[k] = {"p": round(p, 3), "d": datetime.now(timezone.utc).date().isoformat()}
        self.neu += 1

    def urteil(self, a, b):
        if not self.key or not a.get("link") or not b.get("link"):
            return None
        k = self._k(a, b)
        if k in self.cache:
            self.stat["cache"] += 1
            return self.cache[k].get("p")
        if not self._frei():
            self.stat["ohne_budget"] += 1
            return None
        self.stat["gefragt"] += 1
        try:
            p = self._jev(a, b)
        except Exception as e:
            self.stat["fehler"] += 1
            logger.info("%s: Jev-Aufruf fehlgeschlagen (%s)", self.name, e.__class__.__name__)
            return None
        self._merken(k, p)
        return p

    def urteile(self, paare):
        """[(a, b)] -> {schluessel: p oder None}. Cache zuerst, der Rest parallel (6 Faeden)."""
        erg, offen = {}, {}
        for a, b in paare:
            if not self.key or not a.get("link") or not b.get("link"):
                continue
            k = self._k(a, b)
            if k in self.cache:
                self.stat["cache"] += 1
                erg[k] = self.cache[k].get("p")
            elif k not in offen:
                offen[k] = (a, b)
        frei = self._frei()
        self.stat["ohne_budget"] += max(len(offen) - frei, 0)
        offen = list(offen.items())[:frei]
        if not offen:
            return erg
        from concurrent.futures import ThreadPoolExecutor

        def frage(x):
            k, (a, b) = x
            try:
                return k, self._jev(a, b)
            except Exception as e:
                logger.info("%s: Jev-Aufruf fehlgeschlagen (%s)", self.name, e.__class__.__name__)
                return k, None
        with ThreadPoolExecutor(6) as pool:
            for k, p in pool.map(frage, offen):
                self.stat["gefragt"] += 1
                if p is None:
                    self.stat["fehler"] += 1
                else:
                    self._merken(k, p)
                erg[k] = p
        return erg

    def speichern(self):
        """Neue Urteile in jev_urteile.json mischen (frisch gelesen, gleiche Form wie _jev_veto)."""
        if not self.neu:
            return
        grenze = (datetime.now(timezone.utc) - timedelta(days=JEV_URTEILE_TAGE)).date().isoformat()
        try:
            try:
                alle = json.loads(self.pfad.read_text(encoding="utf-8")).get("urteile", {})
            except Exception:
                alle = {}
            alle.update(self.cache)
            self.pfad.write_text(json.dumps(
                {"_hinweis": "Jev-Urteile 'gleiches Ereignis' (ki_news.py _jev_veto), Cache %d Tage"
                             % JEV_URTEILE_TAGE,
                 "urteile": {k: v for k, v in alle.items() if v.get("d", "") >= grenze}},
                ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            logger.info("%s: Cache nicht geschrieben (%s)", self.name, e)


def _markiere_dubletten(news_list, base_dir=None):
    """Setzt dub_von / dub_quellen. Aendert sonst nichts am Bestand.

    Drei Stufen (10.09.26, nach der Auszaehlung in
    ox-analyse/MESSUNG_100926_Registry-vs-Heuristik.md):
      1. story_id  -- das Clustering selbst, war schon da
      2. Registry  -- story_registry_shadow.json: Embedding-Kandidat ab
         Cosinus 0,75, Entitaeten-Gate, LLM-Judge. Sagt sie ja, wird ohne
         jede Titelrechnung verdeckt; sagt sie fuer BEIDE Artikel aktiv
         etwas Verschiedenes (je eine Story mit mehreren Mitgliedern), ist
         das ein Veto gegen das Verdecken. Seit 16.11.26 fragt Jev auch
         bei einem Registry-Ja nach (REG_JEV_MODUS, siehe oben).
      3. Titel-Heuristik -- nur noch dort, wo die Registry schweigt. Seit
         15.11.26 mit Jev-Gegenprobe (DUB_JEV_MODUS, siehe oben).

    Gibt die Jev-Urteile der Stufen 2 und 3 zurueck (fuer news.json "dub_jev",
    Registry-Paare mit "stufe": "registry").

    Warum in dieser Reihenfolge: ueber 8 news.json-Staende und 1232 Karten
    gemessen bestaetigt die Registry 20 der 124 Heuristik-Paare, spricht in
    25 Faellen aktiv dagegen und erkennt 13 Dubletten zusaetzlich -- darunter
    die deutsche und die englische Fassung derselben DeepSeek-Meldung, die
    eine Zeichen-Aehnlichkeit prinzipiell nicht finden kann.

    Fail-safe: fehlt die Registry oder ist sie unlesbar, bleibt genau das
    Verhalten von heute frueh uebrig (nur Stufe 1 und 3)."""
    for n in news_list:
        n.pop("dub_von", None)
        n.pop("dub_quellen", None)
    reg_map, reg_gross = {}, set()
    try:
        from story_registry_shadow import link_to_story_map
        reg_map = link_to_story_map(base_dir or Path("."))
        _zaehler = {}
        for _sid in reg_map.values():
            _zaehler[_sid] = _zaehler.get(_sid, 0) + 1
        reg_gross = {sid for sid, k in _zaehler.items() if k > 1}
    except Exception as e:
        logger.info("Entdopplung ohne Registry (%s) - nur Cluster und Titelvergleich", e)
    sortiert = sorted(news_list, key=lambda n: -(n.get("score") or 0))
    titel_jev = DUB_JEV_MODUS in ("scharf", "schatten")
    reg_jev = REG_JEV_MODUS in ("scharf", "schatten")
    jev = (_JevPaarUrteile(base_dir or Path("."), DUB_JEV_MAX, DUB_JEV_ZEIT_S, "DUB-JEV")
           if titel_jev or reg_jev else None)
    dub_jev = []

    # Stufe 1: innerhalb eines Clusters fuehrt der bestbewertete Artikel.
    cluster_kopf = {}
    verdeckt = {}          # id(Artikel) -> Kopf-Artikel
    kopfe = []
    for n in sortiert:
        sid = (n.get("story_id") or "").strip()
        if sid and sid in cluster_kopf:
            verdeckt[id(n)] = cluster_kopf[sid]
            continue
        if sid:
            cluster_kopf[sid] = n
        kopfe.append(n)

    # Stufe 2: dieselbe Meldung in verschiedenen Clustern.
    fuehrer = []
    for n in kopfe:
        titel = n.get("title") or ""
        norm, ents, kws = _norm_dub(titel), set(_dub_entitaeten(titel)), _dub_kw(titel)
        treffer = None
        sid_n = reg_map.get(n.get("link") or "")
        for f, f_norm, f_ents, f_kws in fuehrer:
            sid_f = reg_map.get(f.get("link") or "")
            if sid_n and sid_f:
                if sid_n == sid_f:
                    p = jev.urteil(f, n) if (jev and reg_jev) else None
                    if p is not None:
                        veto = p < REG_JEV_SCHWELLE
                        stufe = "veto" if veto else "ok"
                        print(f"[REG-JEV {REG_JEV_MODUS} {stufe} p={p:.2f}] {titel[:60]!r} ~ "
                              f"{(f.get('title') or '')[:60]!r}")
                        logger.info("REG-JEV %s %s p=%.2f: %r ~ %r", REG_JEV_MODUS, stufe, p,
                                    titel[:80], (f.get("title") or "")[:80])
                        dub_jev.append({"a": f.get("link") or "", "b": n.get("link") or "",
                                        "p": round(p, 3), "veto": veto,
                                        "titel_a": f.get("title") or "", "titel_b": titel,
                                        "stufe": "registry"})
                        if veto and REG_JEV_MODUS == "scharf":
                            continue     # gleiche Registry-Story, aber anderes Ereignis
                    treffer = f          # Registry sagt ja - keine Titelrechnung noetig
                    break
                if sid_n in reg_gross and sid_f in reg_gross:
                    continue             # Registry-Veto: beide aktiv anders zugeordnet
            if not (f_ents & ents):
                continue
            if len(f_kws & kws) < _GRID_MIN_WORTE:
                continue
            if difflib.SequenceMatcher(None, f_norm, norm).ratio() < _GRID_MIN_SIM:
                continue
            if _ist_dublette(f.get("title") or "", titel, _GRID_MIN_SIM):
                p = jev.urteil(f, n) if (jev and titel_jev) else None
                if p is not None:
                    veto = p < DUB_JEV_SCHWELLE
                    stufe = "veto" if veto else "ok"
                    print(f"[DUB-JEV {DUB_JEV_MODUS} {stufe} p={p:.2f}] {titel[:60]!r} ~ "
                          f"{(f.get('title') or '')[:60]!r}")
                    logger.info("DUB-JEV %s %s p=%.2f: %r ~ %r", DUB_JEV_MODUS, stufe, p,
                                titel[:80], (f.get("title") or "")[:80])
                    dub_jev.append({"a": f.get("link") or "", "b": n.get("link") or "",
                                    "p": round(p, 3), "veto": veto,
                                    "titel_a": f.get("title") or "", "titel_b": titel})
                    if veto and DUB_JEV_MODUS == "scharf":
                        continue     # Jev sagt: andere Meldung, weiter beim naechsten Kandidaten
                treffer = f
                break
        if treffer is None:
            fuehrer.append((n, norm, ents, kws))
        else:
            verdeckt[id(n)] = treffer

    # Ketten aufloesen: jeder Verdeckte zeigt auf einen sichtbaren Artikel.
    sichtbar = {id(f[0]) for f in fuehrer}
    for n in sortiert:
        ziel = verdeckt.get(id(n))
        tiefe = 0
        while ziel is not None and id(ziel) not in sichtbar and tiefe < 10:
            ziel = verdeckt.get(id(ziel))
            tiefe += 1
        if ziel is None or ziel is n:
            continue
        n["dub_von"] = ziel.get("link") or ""
        quelle = (n.get("source") or "").strip()
        liste = ziel.setdefault("dub_quellen", [])
        if quelle and quelle != (ziel.get("source") or "").strip() and quelle not in liste:
            liste.append(quelle)

    n_weg = sum(1 for n in news_list if n.get("dub_von"))
    logger.info("Startseite: %d von %d Karten als Dublette markiert", n_weg, len(news_list))
    if jev and jev.key:
        jev.speichern()
        titel_paare = [d for d in dub_jev if d.get("stufe") != "registry"]
        reg_paare = [d for d in dub_jev if d.get("stufe") == "registry"]
        msg = ("DUB-JEV %s: %d Titelvergleich-Paare mit Urteil, %d Veto, %s"
               % (DUB_JEV_MODUS, len(titel_paare), sum(1 for d in titel_paare if d["veto"]),
                  json.dumps(jev.stat)))
        print(msg)
        logger.info(msg)
        if reg_jev:
            msg = ("REG-JEV %s: %d Registry-Paare mit Urteil, %d Veto (Budget gemeinsam mit DUB-JEV)"
                   % (REG_JEV_MODUS, len(reg_paare), sum(1 for d in reg_paare if d["veto"])))
            print(msg)
            logger.info(msg)
    return dub_jev


# ── Jev-Hinweise fuer "Vermutlich verwandt" in belege.html (15.11.26) ──────────────
# belege.html zeigt unter jeder Story bis zu 5 andere Storys als "Vermutlich verwandt, nicht
# geprueft", allein nach Wortueberschneidung von Titel und Kurztext (ab 38 Prozent, Funktion
# likelyStories). Daniel 15.11.: bei der Blackwell-Story standen dort "Hardware-Fingerabdruecke
# von Blackwell-Chips" und "Export-verbotene Nvidia-Chips" (gehoeren fest dazu) gleichrangig
# neben "Wer ist Alice Huang" (gehoert nicht dazu), Aehnlichkeit 68 und 70 Prozent.
# Hier wird dieselbe Rechnung fuer die VERWANDT_JEV_TOP staerksten Storys aus news.json
# nachgebaut (Kandidaten: news.json und archive.json) und Jev fragt jedes Kandidatenpaar.
# Die Urteile landen in jev_urteile.json, belege.html zeigt sie an jedem Eintrag als Hinweis.
# Verbunden wird noch nichts: erst an den Hinweisen messen, dann fest machen.
# Fail-open wie oben. Kill-Switch: VERWANDT_JEV_AKTIV = False.
VERWANDT_JEV_AKTIV = True
VERWANDT_JEV_TOP = 20
VERWANDT_JEV_JE_STORY = 5
VERWANDT_JEV_AB = 0.38
VERWANDT_JEV_MAX = 40
VERWANDT_JEV_ZEIT_S = 60
# Wortliste und Normalisierung wie STOP_WORDS/normalized()/tokens() in belege.html
# (bewusst gleich, auch "für"/"über" mit Umlaut, die dort nach dem Entfernen der Akzente
# nie greifen). Bei Aenderungen dort hier nachziehen.
_BELEGE_STOPP = {
    "aber", "als", "auch", "auf", "aus", "bei", "das", "dass", "dem", "den", "der", "des", "die",
    "ein", "eine", "einen", "einer", "für", "gegen", "im", "in", "ist", "mit", "nach", "oder",
    "sich", "sie", "über", "und", "von", "vor", "wird", "zu", "zum", "zur", "mehr", "neue", "neuen",
    "soll", "sollen", "the", "and", "for", "with", "from", "into", "this", "that"}


def _belege_tokens(text):
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").replace("\u2014", "-").replace("\u2013", "-").lower())
    t = "".join(c for c in t if not unicodedata.combining(c)).replace("ß", "ss")
    t = re.sub(r"[^a-z0-9\s-]", " ", t)
    return {w for w in re.split(r"[\s-]+", t) if len(w) >= 3 and w not in _BELEGE_STOPP}


def _jev_verwandt_hinweise(news_list, base_dir):
    """Fragt Jev bei den "Vermutlich verwandt"-Paaren der staerksten Storys (siehe oben).
    Schreibt nur in jev_urteile.json. Gibt die Zahl der Paare mit Urteil zurueck."""
    if not VERWANDT_JEV_AKTIV:
        return 0
    pruefer = _JevPaarUrteile(base_dir, VERWANDT_JEV_MAX, VERWANDT_JEV_ZEIT_S, "VERWANDT-JEV")
    if not pruefer.key:
        return 0
    storys = {}
    for n in news_list:
        k = (n.get("story_id") or "").strip() or n.get("link") or ""
        if k:
            storys.setdefault(k, []).append(n)
    in_news = {n.get("link") for n in news_list}
    try:
        archiv = json.loads((Path(base_dir) / "archive.json").read_text(encoding="utf-8"))
    except Exception:
        archiv = []
    for e in archiv if isinstance(archiv, list) else []:
        if isinstance(e, dict) and e.get("link") and e["link"] not in in_news:
            storys.setdefault("archiv:" + e["link"], [e])
    leads = {}
    for k, mitglieder in storys.items():
        lead = max(mitglieder, key=lambda m: m.get("score") or 0)
        tok = _belege_tokens((lead.get("title") or "") + " " + (lead.get("summary") or ""))
        if tok:
            leads[k] = (lead, tok)
    oben = sorted((k for k in leads if not k.startswith("archiv:")),
                  key=lambda k: -(leads[k][0].get("score") or 0))[:VERWANDT_JEV_TOP]
    paare, gesehen = [], set()
    for k in oben:
        lead, tok = leads[k]
        kand = []
        for k2, (lead2, tok2) in leads.items():
            if k2 == k:
                continue
            sim = len(tok & tok2) / min(len(tok), len(tok2))
            if sim >= VERWANDT_JEV_AB:
                kand.append((sim, k2))
        kand.sort(key=lambda x: (-x[0], x[1]))
        for sim, k2 in kand[:VERWANDT_JEV_JE_STORY]:
            s = pruefer.schluessel(lead, leads[k2][0])
            if s not in gesehen:
                gesehen.add(s)
                paare.append((lead, leads[k2][0], sim))
    erg = pruefer.urteile([(a, b) for a, b, _ in paare])
    zaehl = {"gleich": 0, "unklar": 0, "anders": 0}
    for a, b, sim in paare:
        p = erg.get(pruefer.schluessel(a, b))
        if p is None:
            continue
        stufe = ("gleich" if p >= CLUSTER_JEV_SCHWELLE
                 else "anders" if p < JEV_VETO_SCHWELLE else "unklar")
        zaehl[stufe] += 1
        logger.info("VERWANDT-JEV %s p=%.2f text=%.2f: %r ~ %r", stufe, p, sim,
                    (a.get("title") or "")[:70], (b.get("title") or "")[:70])
    pruefer.speichern()
    msg = ("VERWANDT-JEV: %d Paare aus %d Storys, %s, %s"
           % (len(paare), len(oben), json.dumps(zaehl), json.dumps(pruefer.stat)))
    print(msg)
    logger.info(msg)
    return sum(zaehl.values())


def _archiv_dub_nachpruefen(archiv, news_links, base_dir):
    """Prueft alte Dublettenvermerke der Meldungen, die nur noch im Archiv stehen (siehe
    ARCHIV_DUB_JEV_MAX). Aendert archiv in place. Gibt die Zahl der gestrichenen Vermerke zurueck."""
    if ARCHIV_DUB_JEV_MAX <= 0 or DUB_JEV_MODUS not in ("scharf", "schatten"):
        return 0
    scharf = DUB_JEV_MODUS == "scharf"
    nach_link = {e.get("link"): e for e in archiv if isinstance(e, dict) and e.get("link")}
    paare, weg = [], []
    sammel = 0
    for e in archiv:
        if not isinstance(e, dict) or not e.get("dub_von") or e.get("link") in news_links:
            continue
        z = nach_link.get(e["dub_von"])
        if z is not None:
            paare.append((e, z))
        elif _ist_heise_sammelsendung({"link": e["dub_von"]}):
            sammel += 1
            logger.info("[ARCHIV-DUB %s] Ziel ist eine Heise-Sammelsendung: %r", DUB_JEV_MODUS,
                        (e.get("title") or "")[:70])
            weg.append((e, None))
    pruefer = _JevPaarUrteile(base_dir, ARCHIV_DUB_JEV_MAX, DUB_JEV_ZEIT_S, "ARCHIV-DUB-JEV")
    erg = pruefer.urteile(paare)
    veto = 0
    for e, z in paare:
        p = erg.get(pruefer.schluessel(e, z))
        if p is None or p >= ARCHIV_DUB_JEV_SCHWELLE:
            continue
        veto += 1
        logger.info("[ARCHIV-DUB-JEV %s veto p=%.2f] %r ~ %r", DUB_JEV_MODUS, p,
                    (e.get("title") or "")[:70], (z.get("title") or "")[:70])
        weg.append((e, z))
    pruefer.speichern()
    if scharf:
        for e, _ in weg:
            e.pop("dub_von", None)
            e.pop("dub_quellen", None)
        # Quelle aus der Liste des Ziels nehmen, wenn keine andere Dublette sie noch traegt.
        traeger = {(o.get("dub_von"), (o.get("source") or "").strip())
                   for o in archiv if isinstance(o, dict) and o.get("dub_von")}
        for e, z in weg:
            quelle = (e.get("source") or "").strip()
            if (z is not None and quelle in (z.get("dub_quellen") or [])
                    and (z.get("link"), quelle) not in traeger):
                z["dub_quellen"] = [q for q in z["dub_quellen"] if q != quelle]
                if not z["dub_quellen"]:
                    z.pop("dub_quellen", None)
    msg = ("ARCHIV-DUB-JEV %s: %d alte Vermerke mit Ziel, %d Veto, %d mit Heise-Sammelziel, %s"
           % (DUB_JEV_MODUS, len(paare), veto, sammel, json.dumps(pruefer.stat)))
    print(msg)
    logger.info(msg)
    return len(weg) if scharf else 0


def _top_ohne_dubletten(scored, n):
    """Die besten n Cluster, aber keine zwei zur selben Meldung.

    Ein uebersprungener Kandidat verschwindet NICHT - er bleibt in scored und
    damit in news.json, er belegt nur keinen der n Top-Plaetze. Der naechste
    Kandidat rueckt nach, die Top-Liste bleibt vollstaendig.
    """
    top, entfernt = [], 0
    for item in scored:
        if len(top) >= n:
            break
        titel = (item.get("rep") or {}).get("title", "")
        dublette_zu = next(
            (t for t in top if _ist_dublette(titel, (t.get("rep") or {}).get("title", ""))),
            None)
        if dublette_zu is not None:
            entfernt += 1
            logger.info(
                "[Top-Dublette] uebersprungen: %r\n"
                "               ist dieselbe Meldung wie: %r",
                titel[:100], (dublette_zu.get("rep") or {}).get("title", "")[:100])
            if entfernt > _DUB_MAX_PRO_LAUF:
                logger.warning(
                    "[Top-Dublette] KILL-SWITCH: %d Dubletten in einer Top-%d - "
                    "das ist zu viel, Filter fuer diesen Lauf gestoppt. "
                    "_DUB_MIN_SIM (%.2f) pruefen.", entfernt, n, _DUB_MIN_SIM)
                return scored[:n]
            continue
        top.append(item)
    return top


def pick_top_news(alle_news, n=3, history=None, featured_links=None, existing_archive=None, already_sent=None):
    """
    Wählt die n wichtigsten Artikel nach Clustering + Scoring.
    Statt blindem [:3] aus der Feed-Reihenfolge.
    Gibt je einen repräsentativen Artikel pro Top-Cluster zurück.

    history (link -> {first_seen, base_score}) optional: wenn gesetzt, wird nach
    dem ZEIT-VERFALLENEN Score sortiert – identisch zur Dashboard-Sortierung,
    damit Telegram und Dashboard dieselben Top-Storys zeigen.
    """
    history = history or {}
    featured_links = set(featured_links or [])
    # Cross-Run-Duplikat-Fix (13.07.26) - WIEDER DEAKTIVIERT (13.07.26, selber
    # Abend): live Fehlverschmelzung beobachtet (Microsoft/Copilot-Meldung
    # zog sich 7 fremde Anker rein, nur weil "microsoft"+"openai" im kleinen
    # frischen Tagesbatch faelschlich distinktiv wirkten - s. Notizen bei
    # _recent_story_anchors()). Df-Berechnung braucht eine Paar-Haeufigkeit
    # statt Einzeltoken-Pruefung, bevor das wieder scharf geschaltet wird.
    # anchors=None -> Verhalten wie vor dem 13.07., unveraendert sicher.
    clusters = cluster_news(alle_news, None,
                            erstdatum={l: h["first_seen"] for l, h in history.items()})
    try:                                   # 25.09.26, siehe JEV_VETO_AKTIV - nie blockierend
        _basis = Path.home() / "Documents" / "Projekte" / "ki-news"
        clusters = _jev_veto(clusters, _basis if _basis.exists() else Path("."))
    except Exception as e:
        logger.warning("JEV-VETO uebersprungen (Pipeline unbeeinflusst): %s", e)
    recent_titles = _recent_titles_from_archive(existing_archive)

    # Legacy-Score (Keyword-System) zuerst fuer ALLE Cluster - dient als
    # (a) Auswahlkriterium, welche Cluster ueberhaupt einen teuren LLM-Call
    #     bekommen (nur die aussichtsreichsten Kandidaten), und
    # (b) Fallback-Wert, falls der LLM-Call fuer einen Kandidaten fehlschlaegt.
    legacy_results = [score_cluster(cluster) for cluster in clusters]
    # 19.08.26: von 10 auf 13 angehoben. Die Release-Signatur bringt ~3,4
    # zusaetzliche Kandidaten pro Lauf durch die Tuer - ohne diese Anhebung
    # wuerden sie andere Storys aus der LLM-Bewertung verdraengen.
    LLM_SCORE_CANDIDATES = 13
    candidate_order = sorted(
        range(len(clusters)), key=lambda i: legacy_results[i][0], reverse=True
    )[:LLM_SCORE_CANDIDATES]
    candidate_set = set(candidate_order)

    # Jeden Cluster bewerten: fuehrender Score = Hybrid-LLM-Score (Substanz/
    # Spannung/Abdeckungsluecke per LLM + Regional-Bonus per Keyword-Gate).
    # Schlaegt der LLM-Call fehl ODER ist der Cluster kein Top-Kandidat,
    # wird auf score_cluster() (Keyword-System) zurueckgefallen.
    scored = []
    for idx, cluster in enumerate(clusters):
        legacy_score, legacy_label = legacy_results[idx]
        llm_score, llm_label = (
            score_cluster_llm(cluster, recent_titles) if idx in candidate_set else (None, None)
        )
        if llm_score is not None:
            score, label, score_source = llm_score, llm_label, "llm"
        else:
            score, label, score_source = legacy_score, legacy_label, "legacy_fallback"
        # Breite-Boden (23.11.26), siehe BREITE_BODEN_QUELLEN
        n_quellen = len({i.get("source") for i in cluster})
        if BREITE_BODEN_QUELLEN and n_quellen >= BREITE_BODEN_QUELLEN and score < BREITE_BODEN_PUNKTE:
            logger.info("BREITE-BODEN: %d Quellen, Score %d (%s) -> %d | %s", n_quellen, score,
                        score_source, BREITE_BODEN_PUNKTE, (cluster[0].get("title") or "")[:70])
            score = BREITE_BODEN_PUNKTE
            label = next((lbl for t, lbl in SCORE_LABELS if score >= t), "📰 normal")

        # Anzeige-Score eines Artikels – GENAU wie news_list/Frontend ihn berechnen
        # (decay_score auf base_score + History-Heilung), damit der für eine Story
        # generierte Teaser an genau der Karte hängt, die oben angezeigt wird.
        # 14.09.26: jeder Artikel verfaellt nach SEINEM Erst-Erfassungstag, neue
        # Artikel gelten als heute. Das fruehere Erben des aeltesten Cluster-Datums
        # ("kein Score-Revival") uebernimmt jetzt CLUSTER_MAX_ALTERSSPANNE_TAGE in
        # cluster_news() - das Erbe wurde gespeichert und machte einen Golem-Artikel
        # vom 14.09. nach Zerfall seines Clusters dauerhaft 3 Tage alt (Score 0).
        def _erst(m):
            h = history.get(m.get("link", ""))
            return h["first_seen"] if h else _today_iso()

        def _display_score(m, _score=score, _mit_fallschirm=True):
            h = history.get(m.get("link", ""))
            base = max(h["base_score"], _score) if h and h["base_score"] <= HEAL_THRESHOLD else _score
            wert = decay_score(base, _erst(m))
            wert = _fallschirm(m.get("link", ""), wert) if _mit_fallschirm else wert
            return _top_halt_deckel(m.get("link", ""), wert)   # Top-Halt (18.12.26)
        # Karte = neuester Artikel der Story (14.09.26, Daniel), bei gleichem Tag
        # der mit dem hoeheren Score. Anker (Cross-Run-Duplikat-Fix) duerfen nie
        # Repraesentant werden; cluster_news() garantiert mind. 1 Nicht-Anker.
        rep = max((m for m in cluster if not m.get("_anchor")),
                  key=lambda m: (str(_erst(m))[:10], _display_score(m)))
        ohne_fallschirm = _display_score(rep, _mit_fallschirm=False)
        # Score-Fallschirm (17.11.26): Haelt der Fallschirm eine aeltere Meldung der Story hoeher
        # als die neueste, wird sie die Karte. Die Startseite zeigt je Story die staerkste Meldung,
        # so zeigen Telegram und Seite dieselbe. Ohne Vorwerte (Kill-Switch) greift das nie.
        if SCORE_FALLSCHIRM and _FALLSCHIRM_VOR:
            gehalten = max((m for m in cluster if not m.get("_anchor")), key=_display_score)
            if _display_score(gehalten) > _display_score(rep):
                rep = gehalten
        eff_score = _display_score(rep)
        fallschirm_hub = max(0, eff_score - ohne_fallschirm)
        boost = 0
        # Featured-Boost aus dashboard_config.json (mit Zeitverfall)
        if featured_links:
            cluster_links = {item.get("link", "") for item in cluster}
            if rep.get("link", "") in featured_links or cluster_links & featured_links:
                fs = history.get(rep.get("link", ""), {}).get("first_seen", _today_iso())
                days_old = _days_since(fs)
                boost = 60 if days_old == 0 else 30 if days_old == 1 else 15 if days_old == 2 else 0
                eff_score += boost
        scored.append({
            "rep": rep,
            "score": score,
            "eff_score": eff_score,
            "label": label,
            "score_legacy": legacy_score,
            "label_legacy": legacy_label,
            "score_source": score_source,
            "sources_count": len({i["source"] for i in cluster}),
            "members": cluster,   # NEU: alle Artikel im Cluster für Story-Mapping
            "pin_bonus": boost,
            "fallschirm_hub": fallschirm_hub,
        })

    # Nach verfallenem Score absteigend sortieren (bei Gleichstand: roher Score)
    scored.sort(key=lambda x: (x["eff_score"], x["score"]), reverse=True)

    # Bug-Fix (26.06.26): already_sent (z.B. telegram_state.json sent_links)
    # nur HIER anwenden - bei der finalen Top-n-Auswahl fuer Telegram/LLM -
    # NICHT vorher beim Scoring (s. Kommentar am Call-Standort in main()).
    # Jeder Cluster wurde oben unabhaengig vom Sent-Status bewertet (eff_score
    # inkl. Featured-Boost bleibt fuer score_map/news.json erhalten), hier
    # werden nur bereits gesendete Reps von den n sichtbaren Telegram-Plaetzen
    # verdraengt, damit frische Stories durchkommen statt staendig wiederholt
    # derselben 3 Top-Score-Cluster zu weichen.
    already_sent = already_sent or set()
    if already_sent:
        frisch = [item for item in scored if item["rep"].get("link", "") not in already_sent]
        top = _top_ohne_dubletten(frisch or scored, n)
    else:
        top = _top_ohne_dubletten(scored, n)
    for item in top:
        logger.info(
            "[Scoring] %s | %s | Score: %d (akt. %d, Quelle: %s, Legacy: %d) | Quellen: %d",
            item["label"], item["rep"]["title"][:60], item["score"], item["eff_score"],
            item["score_source"], item["score_legacy"], item["sources_count"]
        )

    # NEU: link → Story-Metadaten (für news.json-Anreicherung)
    # Jeder Artikel erbt story_id, story_cluster_score und story_article_count seines Clusters.
    # Damit kann die Podcast-Logik Artikel nach Story-Gewicht gruppieren statt nach Einzel-Score.
    # score_source ("llm"/"legacy_fallback") + story_score_legacy bleiben als Vergleichswerte
    # sichtbar in news.json/archive.json, damit man den Hybrid-Score gegen das alte
    # Keyword-System nachvollziehen kann.
    link_to_cluster_info = {}
    for cluster_idx, item in enumerate(scored):
        story_id = f"s{cluster_idx:03d}"
        article_count = len(item.get("members", []))
        for member in item.get("members", []):
            lnk = member.get("link", "")
            if lnk:
                link_to_cluster_info[lnk] = {
                    "story_id":            story_id,
                    "story_cluster_score": item["score"],
                    "story_label":         item["label"],
                    "story_article_count": article_count,
                    "story_score_legacy":  item["score_legacy"],
                    "story_score_source":  item["score_source"],
                }

    # Bug 26.06.: eff_score (= score + Decay + Featured-Boost) wurde bisher NUR
    # lokal zum Sortieren/Top-n-Auswaehlen benutzt und ging beim Return verloren -
    # news.json bekam den UNGEBOOSTETEN "score". Folge: ein gepinnter Artikel
    # gewann seinen Platz in der Telegram-/Dashboard-Top-Liste (wo eff_score
    # zaehlt), aber generate_news_cards.py (liest nur news.json/"score") sah den
    # Boost nie und sortierte die Story trotz Pin nach hinten. Jetzt wird
    # eff_score mit zurueckgegeben, news.json uebernimmt ihn als raw_score.
    return [item["rep"] for item in top], {
        item["rep"]["link"]: {
            "score": item["score"], "eff_score": item["eff_score"], "label": item["label"],
            "score_legacy": item["score_legacy"], "score_source": item["score_source"],
            "pin_bonus": item["pin_bonus"], "fallschirm_hub": item["fallschirm_hub"],
        }
        for item in scored
    }, link_to_cluster_info

# -------------------------
# Score-Verfall (Zeit-Decay)
# -------------------------
# Jeder Artikel verliert pro Tag seit Erst-Erfassung Punkte, Untergrenze 0.
# So sinken alte Stories automatisch nach unten und machen Platz für Neues.
SCORE_DECAY_PER_DAY = 5
SCORE_FLOOR = 0
# Bug-Fix (13.07.26): History-Heilung war bedingungslos max(alt, neu) - dachte
# nur an den Ursprungsfall (faelschlich als 0 archivierte Member sollen sich
# ausheilen koennen), heilte aber symmetrisch JEDEN einmaligen Score-Ausreisser
# nach oben permanent fest (Fall: OnlyFans-Story bekam einmalig base_score 78,
# jede folgende Neuberechnung kam auf ~32, wurde aber via max() 16 Tage lang
# verworfen). Heilung jetzt nur noch erlaubt, wenn der alte Wert nahe 0 war -
# der dokumentierte Ursprungsfall. Alles darueber: frischer Score gewinnt immer.
HEAL_THRESHOLD = 5
MAX_AGE_DAYS = 5  # Artikel älter als 5 Tage werden aus news.json entfernt (Start-/Artikelseite)
# Abschlag fuer Cluster-Member, die NICHT der Repraesentant ihrer Story sind.
# Sie erben den Story-Cluster-Score minus diesen Wert, damit der Repraesentant
# oben bleibt, die Story aber als Block zusammensteht (statt dass Member auf 0 fallen).
CLUSTER_MEMBER_MALUS = 10

def _today_iso():
    return datetime.now(BERLIN).strftime("%Y-%m-%d")

def _monatsarchiv_ablegen(base_dir, eintraege):
    """Legt aus archive.json fallende Eintraege in archiv-monate/YYYY-MM.json ab.

    Schluessel ist der Link; ein vorhandener Eintrag wird durch den neueren
    Stand ersetzt. Sortierung aufsteigend nach first_seen, damit neue Eintraege
    hinten anhaengen (kleine Git-Deltas). Kompaktes JSON, keine Einrueckung."""
    if not eintraege:
        return
    ordner = Path(base_dir) / "archiv-monate"
    ordner.mkdir(exist_ok=True)
    nach_monat = {}
    for n in eintraege:
        monat = str(n.get("first_seen") or n.get("date") or "")[:7]
        if not re.match(r"^\d{4}-\d{2}$", monat):
            monat = "ohne-datum"
        nach_monat.setdefault(monat, []).append(n)
    for monat, neu in nach_monat.items():
        pfad = ordner / ("%s.json" % monat)
        try:
            alt = json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else []
        except Exception:
            logger.warning("Monatsarchiv %s unlesbar - wird NICHT ueberschrieben", pfad.name)
            continue
        nach_link = {e.get("link"): e for e in alt if e.get("link")}
        for n in neu:
            nach_link[n["link"]] = n
        liste = sorted(nach_link.values(), key=lambda e: str(e.get("first_seen") or e.get("date") or ""))
        pfad.write_text(json.dumps(liste, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        logger.info("Monatsarchiv %s: %d neu abgelegt, %d gesamt", pfad.name, len(neu), len(liste))


# 17.11.26 (Daniel): Die Kalender-Heatmap auf Archiv.html zeigte nur die gut 10 Tage aus
# archive.json, obwohl archiv-monate/ alle Meldungen seit Mai haelt. Daniel will mindestens
# 4 Wochen sehen. Statt archive.json zu vergroessern (20 Seiten laden sie, 28 Tage waeren
# rund 6 MB) steht je Tag nur die Zahl der Meldungen in news.json ("archiv_tage", heute 4 KB).
# Die Archivseite fuellt damit den Kalender und laedt die Monatsdatei erst, wenn jemand
# einen aelteren Tag waehlt. Gezaehlt wie auf der Seite: Datum aus "date", sonst
# "first_seen", jeder Link nur einmal. Kill-Switch: ARCHIV_TAGE_EXPORT = False.
ARCHIV_TAGE_EXPORT = True


def _archiv_tage_zaehlen(base_dir, news_list):
    base = Path(base_dir)
    dateien = sorted((base / "archiv-monate").glob("*.json")) + [base / "archive.json"]
    gesehen, tage = set(), Counter()
    quellen = [news_list]
    for pfad in dateien:
        if pfad.exists():
            quellen.append(json.loads(pfad.read_text(encoding="utf-8")))
    for liste in quellen:
        for n in liste if isinstance(liste, list) else []:
            link = n.get("link") if isinstance(n, dict) else None
            if not link or link in gesehen:
                continue
            gesehen.add(link)
            tag = str(n.get("date") or n.get("first_seen") or "")[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", tag):
                tage[tag] += 1
    return dict(sorted(tage.items()))


def _days_since(date_str):
    """Volle Tage zwischen date_str (YYYY-MM-DD) und heute. Robust gegen Müll."""
    if not date_str:
        return 0
    try:
        d0 = datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return 0
    today = datetime.now(BERLIN).date()
    return max(0, (today - d0).days)

def _recall_relevant_from_archive(alle_news, existing_archive, featured_links):
    """Holt Artikel zurueck, die aus dem frischen RSS-Fenster (fetch_feed nimmt nur
    die letzten ~20 Items pro Feed) rausgescrollt sind, aber noch sichtbar bleiben
    sollen.

    Fund 26.06.: ein gepinnter, NUR EINEN TAG alter Sachsen-Artikel (Heise) ist
    komplett aus news.json verschwunden - nicht weil MAX_AGE_DAYS ihn purgte
    (1 Tag << 5 Tage), sondern weil alle_news JEDEN Lauf komplett frisch aus
    fetch_feed() aufgebaut wird (keine Verbindung zu archive.json). Heises
    generischer Newsticker (alle Themen, nicht nur KI) hat ihn binnen Stunden aus
    den letzten 20 RSS-Items rausgedrueckt. Ab da: kein Pin, kein Score, kein
    Boost kann mehr greifen, weil der Artikel nie wieder in alle_news landet.

    Zwei Gruppen werden aus archive.json zurueckgeholt, solange sie innerhalb von
    MAX_AGE_DAYS liegen:
    - featured_links (manuell gepinnt)
    - regional_score(title) > 0 (Sachsen/D-A-CH-Prioritaet) - Daniel: gerade WEIL
      das selten ist (oft nur 1 Quelle), darf es nicht nach ein paar Stunden im
      generischen Feed-Rauschen untergehen, sondern soll die vollen ~5 Tage
      sichtbar bleiben (mindestens 2, ist hier durch MAX_AGE_DAYS automatisch
      erfuellt).
    """
    present = {n.get("link") for n in alle_news if n.get("link")}
    by_link, seen = [], set()
    for n in existing_archive or []:
        link = n.get("link")
        if not link or link in seen:
            continue
        seen.add(link)
        by_link.append(n)

    featured_set = set(featured_links or [])
    recalled = []
    for entry in by_link:
        link = entry.get("link")
        if link in present:
            continue
        age = _days_since(entry.get("first_seen") or entry.get("date"))
        if age > MAX_AGE_DAYS:
            continue
        if link in featured_set or regional_score(entry.get("title", "")) > 0:
            recalled.append(entry)
    return recalled


def decay_score(base_score, first_seen):
    """
    Deterministischer Verfall: score = max(0, base_score - 5 * Tage_seit_Erfassung).

    Bewusst NICHT kumulativ (kein „-5 pro Lauf“): der GitHub-Action-Cron kann
    mehrmals täglich laufen – ein Abzug pro Lauf würde Artikel je nach Laufzahl
    unterschiedlich stark bestrafen. Aus base_score + first_seen neu zu rechnen
    ist idempotent und liefert bei jedem Lauf denselben, korrekten Wert.
    """
    try:
        base = int(base_score)
    except (ValueError, TypeError):
        base = 0
    decayed = base - SCORE_DECAY_PER_DAY * _days_since(first_seen)
    return max(SCORE_FLOOR, decayed)

def _cap_inflated_base_scores(entries):
    """Einmal-Migration (04.07.26): Die Schneeball-Cluster-Inflation vom 03.07.
    hat base_scores bis 77 in archive.json eingefroren (und ueber die History-
    Heilung max(hist, raw) auch AELTERE Links mit hochgezogen). Mit Decay -5/Tag
    verstopfen diese Alt-Eintraege die Startseiten-Sortierung noch ~10 Tage und
    tragen dabei frisch berechnete NIEDRIGE Labels (Zahl alt, Label neu ->
    Karte mit Score 52 ohne Badge, wirkt unsortiert). Kappung auf 54 = knapp
    unter der neuen episch-Schwelle 55. Idempotent, betrifft nur Eintraege bis
    einschliesslich 03.07. - kann nach dem 14.07.26 ersatzlos entfernt werden."""
    for e in entries:
        try:
            if str(e.get("first_seen", ""))[:10] <= "2026-07-03" and float(e.get("base_score", 0)) > 54:
                e["base_score"] = 54
        except (TypeError, ValueError):
            continue

def _uebernehme_ausgefallene_feeds(alle_news, vorige_news, ausgefallene_feeds):
    """Artikel von Quellen, deren Feed in DIESEM Lauf hart ausgefallen ist, aus der
    VORIGEN news.json uebernehmen (14.09.26).

    Fund: am 10.09. 18:27 und am 13.09. 10:01 UTC lieferte news.google.com
    HTTP 503 fuer alle elf Feeds, die darueber laufen (Bloomberg, China AI Labs,
    Digg, Economist, FT, Kimi Blog, Reuters, Saechsische Zeitung, TechRepublic,
    WSJ, Zukunftsblog Sachsen). Weil alle_news jeden Lauf frisch aus den Feeds
    entsteht, fielen deren schon veroeffentlichte Artikel fuer genau einen Lauf
    von der Seite: 151 -> 102 bzw. 164 -> 114 Artikel.

    Warum die vorige news.json und NICHT archive.json: das Archiv haelt alles, was
    je gesehen wurde, auch bewusst nicht Veroeffentlichtes. Am Einbruch vom 13.09.
    nachgespielt haette eine Uebernahme aus dem Archiv 96 Artikel zurueckgeholt,
    39 davon allein von Bloomberg - sichtbar waren vorher 8. Uebernommen wird nur,
    was schon auf der Seite stand.

    Die Artikel laufen danach ganz normal durch Zusammenfassung, Clustering und
    Bewertung und fallen wie jeder andere nach MAX_AGE_DAYS heraus."""
    ausfall = set(ausgefallene_feeds or ())
    if not ausfall:
        return []
    present = {n.get("link") for n in alle_news if n.get("link")}
    uebernommen = []
    for n in vorige_news or []:
        link = n.get("link")
        if not link or link in present or n.get("source") not in ausfall:
            continue
        if _days_since(n.get("first_seen") or n.get("date")) > MAX_AGE_DAYS:
            continue
        eintrag = {k: v for k, v in n.items() if k not in ("dub_von", "dub_quellen")}
        uebernommen.append(eintrag)
        present.add(link)
    return uebernommen


# Top-Halt (18.12.26, Daniel: "da muss noch ein wenig verbessert werden" zu den Top 5, dann
# "Ja, Top-Halt bauen"). news.json entsteht jeden Lauf neu aus den letzten rund 20 Eintraegen
# je Feed. Schnelle Feeds (SiliconAngle, China AI Labs, AlignedNews, Google-News-Suchen) schieben
# starke Meldungen nach wenigen Stunden hinaus, dann fehlen sie ganz. Gemessen an 89 Laeufen
# (08.12. 09 UTC bis 18.12. 06 UTC): 88 von 440 Top-Plaetzen waren im naechsten Lauf weg, 65 Mal
# war die Story danach nicht mehr in den Top 5. Beispiel Claude Conjectures: 01 UTC Platz 2 mit
# 67, um 04 UTC fehlte der SiliconAngle-Link, um 06 UTC stand die Story bei 22.
# Neu: Eine Meldung der vorigen news.json mit Score ab TOP_HALT_MIN_SCORE, hoechstens
# TOP_HALT_TAGE alt, deren Link in diesem Lauf in keinem Feed mehr steht, wird wie bei einem
# Feed-Ausfall uebernommen und laeuft ganz normal durch Zusammenfassung, Clustering und Bewertung.
# Eine gehaltene Meldung verliert je Lauf TOP_HALT_ABZUG Punkte auf ihren base_score aus dem
# vorigen Lauf (_top_halt_deckel), unter TOP_HALT_MIN_SCORE haelt sie nichts mehr. Ohne Abzug
# behielte sie ihre Punkte bis zu 2 Tage: nachgespielt kamen dann nur noch 1,5 statt 2,6 neue
# Meldungen je Lauf in die Top 5, einzelne standen 15 Laeufe oben. Mit Abzug 15: Top-Plaetze im
# Folgelauf weg 88 -> 21, neue Meldungen je Lauf 2,6 -> 2,4, gehalten je Lauf im Mittel 1,3,
# hoechstens 5. Dubletten (dub_von) werden nicht gehalten, die Hauptmeldung reicht. Was der Feed
# noch liefert, aber ein Filter jetzt aussortiert, bleibt draussen (Abgleich gegen alle
# Feed-Links vor den Filtern). news.json-Feld "top_halt" {Quelle: Anzahl}, Logzeile "Top-Halt".
# Kill-Switch: TOP_HALT = False.
TOP_HALT = True
TOP_HALT_MIN_SCORE = 40
TOP_HALT_TAGE = 1
TOP_HALT_ABZUG = 15
_TOP_HALT_VOR = {}   # Link -> base_score der gehaltenen Meldung im vorigen Lauf (main fuellt)


def _top_halt_deckel(link, wert):
    """Obergrenze fuer gehaltene Meldungen: base_score des vorigen Laufs minus TOP_HALT_ABZUG.
    Andere Meldungen bleiben unberuehrt. Siehe TOP_HALT."""
    vor = _TOP_HALT_VOR.get(link) if link else None
    if vor is None:
        return wert
    return min(wert, max(0, vor - TOP_HALT_ABZUG))


def _top_halt(feed_links, vorige_news, schon):
    """Starke Meldungen der vorigen news.json, die nur aus dem RSS-Fenster gerutscht sind,
    siehe TOP_HALT. feed_links: alle Links, die die Feeds in diesem Lauf lieferten (vor den
    Filtern). schon: Links, die schon zurueckgeholt sind (wird ergaenzt). Wirft nie."""
    if not TOP_HALT:
        return []
    gehalten = []
    for n in vorige_news or []:
        try:
            link = n.get("link") if isinstance(n, dict) else None
            if not link or link in feed_links or link in schon or n.get("dub_von"):
                continue
            if float(n.get("score") or 0) < TOP_HALT_MIN_SCORE:
                continue
            datum = n.get("first_seen") or n.get("date")
            if not datum or _days_since(datum) > TOP_HALT_TAGE:   # ohne Datum zaehlt _days_since 0
                continue
            if _is_roundup(n) or _is_social_echo(n):
                continue
        except Exception:
            continue
        gehalten.append({k: v for k, v in n.items() if k not in ("dub_von", "dub_quellen")})
        schon.add(link)
    return gehalten

def build_history_map(*archive_lists):
    """
    Baut link -> {first_seen, base_score} aus vorhandenen Archiv-Einträgen.
    Quelle der Wahrheit für „wann zum ersten Mal gesehen“ + „Ausgangs-Score“.
    Ältere Archive ohne diese Felder werden tolerant migriert (Fallback auf date/score).
    """
    hist = {}
    for lst in archive_lists:
        for n in (lst or []):
            link = n.get("link")
            if not link:
                continue
            first_seen = n.get("first_seen") or n.get("date") or _today_iso()
            base_score = n.get("base_score")
            if base_score is None:
                base_score = n.get("score", 0)
            prev = hist.get(link)
            entry = {"first_seen": first_seen, "base_score": base_score}
            if "image" in n:
                entry["image"] = n.get("image") or ""
            if n.get("img_try"):
                entry["img_try"] = n["img_try"]
            if n.get("link_verlag"):
                entry["link_verlag"] = n["link_verlag"]
            # Frühestes Datum gewinnt (echtes Erst-Sichten)
            if prev is None or str(first_seen) < str(prev["first_seen"]):
                # Bild aus dem vorherigen Eintrag retten, falls neuer keins hat
                if prev and "image" in prev and "image" not in entry:
                    entry["image"] = prev["image"]
                if prev and prev.get("img_try") and not entry.get("img_try"):
                    entry["img_try"] = prev["img_try"]
                if prev and prev.get("link_verlag") and not entry.get("link_verlag"):
                    entry["link_verlag"] = prev["link_verlag"]
                hist[link] = entry
            else:
                if base_score and not prev.get("base_score"):
                    prev["base_score"] = base_score
                if "image" in entry and "image" not in prev:
                    prev["image"] = entry["image"]
                if entry.get("img_try") and not prev.get("img_try"):
                    prev["img_try"] = entry["img_try"]
                if entry.get("link_verlag") and not prev.get("link_verlag"):
                    prev["link_verlag"] = entry["link_verlag"]
    return hist

def apply_decay_to_entries(entries):
    """Rechnet score für eine Liste von Einträgen neu (in-place) aus base_score+first_seen."""
    for n in entries:
        if not isinstance(n, dict):
            continue
        fs = n.get("first_seen") or n.get("date")
        bs = n.get("base_score")
        if bs is None:
            bs = n.get("score", 0)
            n["base_score"] = bs
        if not n.get("first_seen"):
            n["first_seen"] = fs or _today_iso()
        n["score"] = decay_score(bs, n["first_seen"])
    return entries


# -------------------------
# Feeds
# -------------------------
def http_get_with_retry(url, headers=None, timeout=10, retries=3, backoff=2):
    # Realistischer Browser-UA – reduziert 403/Throttling bei Medien-Seiten
    default_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
    headers = headers or {
        "User-Agent": default_ua,
        "Accept": "application/rss+xml,application/xml,*/*"
    }
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except (HTTPError, URLError) as e:
            if hasattr(e, 'code') and e.code == 403:
                # 403 = Feed blockiert GitHub Actions IPs → kein Retry, sofort aufgeben
                logger.warning("HTTP Fehler %s: %s (Versuch %d/%d) – Feed blockiert, überspringe", url, e, attempt, retries)
                break
            logger.warning("HTTP Fehler %s: %s (Versuch %d/%d)", url, e, attempt, retries)
            sleep(backoff * attempt)
        except Exception as e:
            logger.exception("Unerwarteter Fehler %s: %s", url, e)
            break
    return None

# Volltext-Capture fuer den Chat-Bot (Fund 08.07.26): der Bot-Kontext bestand
# bisher NUR aus der RSS-Kurz-Summary (siehe summarize_news) - selbst bei
# Nicht-Paywall-Quellen wurde nie der Artikel-Volltext geholt. Ausloeser: Frage
# zur Saechsische-Zeitung-Betrugskarte, die der Bot nicht beantworten konnte.
# Bewusst NUR fuer die Top-5 nach Score (nicht alle ~30 Feeds) - haelt Scrape-
# Last und rechtliches Risiko (Volltext-Reproduktion fremder Inhalte) klein.
_FULLTEXT_MAX_CHARS = 2000

def _extract_readable_text(raw_html):
    """Grobe Volltext-Extraktion, reines stdlib (kein requests/BeautifulSoup -
    der GitHub-Actions-Workflow installiert dafuer nichts). Kein Anspruch auf
    saubere Artikel-Extraktion (Nav/Footer/Kommentare koennen mit drin sein) -
    Zweck ist "mehr Substanz fuer den Chat-Bot", nicht Archivqualitaet."""
    if not raw_html:
        return ""
    try:
        text = raw_html.decode("utf-8", errors="replace") if isinstance(raw_html, bytes) else raw_html
    except Exception:
        return ""
    text = re.sub(r"(?is)<(script|style|nav|header|footer|noscript)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    text = text.strip()
    return text[:_FULLTEXT_MAX_CHARS]

def fetch_full_text(url):
    """Liefert (full_text, paywalled)-Tupel. paywalled=True heisst: Fetch
    fehlgeschlagen ODER Ausbeute verdaechtig duenn (Paywall-Teaser-Symptom) -
    der Bot soll dann ehrlich 'nur Teaser verfuegbar' sagen statt zu raten."""
    if not url:
        return "", True
    raw = http_get_with_retry(url, timeout=12, retries=1)
    if not raw:
        return "", True
    text = _extract_readable_text(raw)
    # Heuristik: ein echter Artikel liefert deutlich mehr als ein paar Zeilen
    # Teaser/Cookie-Banner. Schwelle bewusst niedrig gehalten (lieber ein
    # duenner Volltext als False-Positive "paywalled" bei kurzen News-Blurbs).
    if len(text) < 200:
        return text, True
    return text, False

# Quellen, die per Definition NUR KI-Themen posten (Labor-Blogs, kuratierte
# KI-News-Aggregatoren) - der _is_ki_relevant()-Titelfilter ist hier nicht nur
# ueberfluessig, sondern schaedlich (siehe Bug-Fix-Kommentar in fetch_feed()).
ALWAYS_KI_RELEVANT_SOURCES = {
    "AlignedNews", "Anthropic News", "Anthropic Research", "OpenAI",
    "Meta AI Blog", "Google AI Blog", "xAI News", "Mistral News",
}

# Ausnahme (30.10.26): AlignedNews ist nur zum Teil ein KI-Aggregator. In diesen
# Feed-Kategorien kommen auch allgemeine Nachrichten (Live: "Erin Patterson loses
# appeal in Australian mushroom-murder case" unter "world", Binance-Hack unter
# "crypto", Munitions-Planspiel unter "industry"), die ohne Titelfilter als Karte
# landeten. Dort gilt deshalb wieder _is_ki_relevant(). Die uebrigen Kategorien
# (companies, dev, robotics, creative, ...) bleiben ungefiltert, weil dort viele
# echte KI-Meldungen ohne Stichwort im Titel stehen ("Qwen4 announced...").
# Ganz aus ALWAYS_KI_RELEVANT_SOURCES nehmen haette laut Archiv Sep/Okt rund 40 %
# der AlignedNews-Meldungen gekostet, darunter viele KI-Themen.
ALIGNEDNEWS_FILTER_KATEGORIEN = {
    "world", "crypto", "industry", "investors", "cyber", "tesla-ev", "x-spacex", "quantum",
}

# Generische Hochvolumen-Newsticker (alle IT-Themen, nicht nur KI) brauchen ein
# tieferes Scan-Fenster als spezialisierte AI-Feeds, siehe Kommentar in fetch_feed().
DEEP_SCAN_SOURCES = {"Heise", "Golem", "NYT Technology", "CNet", "TechRepublic"}

# Feed-Items vor dem Scan-Fenster nach Datum sortieren (02.11.26). Google-News-
# Suchfeeds (Reuters AI, Digg AI, China AI Labs, ...) sind nach Relevanz sortiert,
# nicht nach Zeit: Bei Reuters waren 19 der ersten 20 Items 55-575 h alt, die 3 h
# alte Meldung "South Korea's Lee vows bold AI investment" stand auf Position 43.
# Ueber alle Google-News-Feeds lagen 38 frische KI-Treffer (48 h) hinter dem
# Fenster, nur 28 darin. Kill-Switch: False = alte Feed-Reihenfolge.
FEED_NACH_DATUM = True

# Bug-Fix (02.07.26): Atom-Feeds (z.B. The Verge) deklarieren einen XML-Namespace -
# ElementTree-Tags heissen dann "{http://www.w3.org/2005/Atom}entry", und
# root.iter("entry") findet NICHTS. Folge: The Verge lieferte seit Einfuehrung
# still 0 Artikel (kein Log, weil nur ParseError geloggt wurde; verifiziert
# 02.07.26: Feed hat 10 Entries, alter Code fand 0). Die Helfer hier vergleichen
# nur den lokalen Tag-Namen, egal ob RSS (item) oder Atom (entry), mit/ohne Namespace.
def _tag_local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""

def _first_child_text(el, name):
    for ch in el:
        if _tag_local(ch.tag) == name:
            return (ch.text or "").strip()
    return ""


def _feed_anriss(item, title):
    """Anriss aus dem Feed (description/summary/content), ohne HTML, max. 500 Zeichen.

    28.09.26: summarize_news() bekam bisher NUR den Titel und sollte daraus 2-3 Saetze
    schreiben - das Modell musste Rollen, Wertungen und Folgen erfinden ("ehemaliger/
    designierter Praesident Trump", "hat das Potenzial ..."). Mit Anriss hat es Stoff.
    Leer, wenn der Anriss nur den Titel wiederholt (Google News liefert oft nur Links)."""
    roh = (_first_child_text(item, "description") or _first_child_text(item, "summary")
           or _first_child_text(item, "encoded") or _first_child_text(item, "content"))
    if not roh:
        return ""
    import html as _html
    text = _html.unescape(re.sub(r"<[^>]+>", " ", _html.unescape(roh)))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 40:
        return ""
    if title and difflib.SequenceMatcher(None, text[:len(title) + 20].lower(), title.lower()).ratio() > 0.8 \
            and len(text) < len(title) + 60:
        return ""
    return text[:500]

# Feeds, die im laufenden Lauf HART ausgefallen sind (kein Inhalt / kaputtes XML).
# main() leert die Menge vor der Feed-Schleife. Ein Feed, der antwortet, aber 0
# Items liefert, zaehlt bewusst NICHT dazu - das kann eine echte leere Lage sein.
_FEED_AUSFAELLE = set()

# Bild direkt aus dem Feed (25.09.26). Golem leitet jeden Seitenabruf auf eine
# Zustimmungsseite um (0 von 87 Bildern), liefert das Bild aber im Feed selbst
# (<img> in der description). Reihenfolge: enclosure > media:content/thumbnail >
# erstes <img> in description/content. 1x1-Zaehlpixel werden uebersprungen.
_FEED_IMG_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']([^>]*)>', re.I)
_BILD_ENDUNG = (".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif")


# 10.11.26 (Daniels Video, Fuellmotiv statt Foto): Bildadressen aus HTML (<img src> im
# Feed-Text, og:image im <head>) sind HTML-kodiert, "&" steht dort als "&amp;". So
# gespeichert laedt das Bild nicht (Beispiel pbs.twimg.com ...?format=jpg&amp;name=large)
# und bilder_spiegel.py konnte es nicht spiegeln. Nur das Und-Zeichen wird zurueckgewandelt,
# kein html.unescape: das wuerde "&reg" oder "&copy" in echten Adressen verfaelschen.
def _bild_adresse(url):
    alt = None
    while url and alt != url:
        alt = url
        for kodiert in ("&amp;", "&#38;", "&#x26;", "&#X26;"):
            url = url.replace(kodiert, "&")
    return url


def _feed_bild(item):
    try:
        for ch in item:
            tag = _tag_local(ch.tag)
            url = (ch.get("url") or "").strip()
            if not url.startswith("https://"):
                continue
            typ = (ch.get("type") or ch.get("medium") or "").lower()
            if tag == "enclosure" and typ.startswith("image"):
                return _bild_adresse(url)
            if tag in ("content", "thumbnail") and (typ.startswith("image") or
                                                    url.lower().split("?")[0].endswith(_BILD_ENDUNG)):
                return _bild_adresse(url)
        for ch in item:
            if _tag_local(ch.tag) in ("description", "encoded", "content", "summary") and ch.text:
                for m in _FEED_IMG_RE.finditer(ch.text):
                    url, rest = m.group(1).strip(), m.group(2)
                    if url.startswith("https://") and not re.search(r'width=["\']1["\']', rest):
                        return _bild_adresse(url)
    except Exception:
        pass
    return ""


def _item_zeitstempel(item):
    """Unix-Zeit aus pubDate (RSS) bzw. published/updated (Atom), sonst None."""
    for feld in ("pubDate", "published", "updated"):
        roh = _first_child_text(item, feld)
        if not roh:
            continue
        try:
            dt = parsedate_to_datetime(roh)
        except Exception:
            try:
                dt = datetime.fromisoformat(roh.strip().replace("Z", "+00:00"))
            except Exception:
                continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def fetch_feed(name, url):
    # The Decoder braucht mehr Zeit – Server langsam für GitHub Actions IPs
    timeout = 20 if "the-decoder" in url else 12
    raw = http_get_with_retry(url, timeout=timeout, retries=2, backoff=3)
    if not raw:
        logger.error("[%s] Kein Inhalt erhalten.", name)
        _FEED_AUSFAELLE.add(name)
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        logger.warning("[%s] XML ParseError: %s", name, e)
        _FEED_AUSFAELLE.add(name)
        return []

    items = []
    # Altinhalt sammeln statt je Item loggen (02.11.26): seit FEED_NACH_DATUM 100 Items
    # je Feed gescannt werden, waren das 1057 von 1306 Zeilen eines Laufs (150 von 178 KB
    # in ki_news.log). Eine Summenzeile je Feed nach der Schleife reicht.
    altinhalt = []
    # Namespace-agnostisch: findet RSS-<item> UND Atom-<entry> (auch mit Namespace),
    # siehe Bug-Fix-Kommentar bei _tag_local() oben.
    candidates = [el for el in root.iter() if _tag_local(el.tag) in ("item", "entry")]
    if not candidates:
        logger.warning("[%s] Feed geparst, aber 0 Items/Entries gefunden (Formatwechsel?)", name)
    if FEED_NACH_DATUM:
        # Neueste zuerst; Items ohne lesbares Datum behalten ihre Reihenfolge dahinter
        # (sort ist auch mit reverse stabil). Siehe Kommentar bei FEED_NACH_DATUM.
        candidates.sort(key=lambda el: _item_zeitstempel(el) or 0, reverse=True)
    # Tiefer in den Feed schauen (war 10): aktive Feeds wie TechCrunch haben 15-20
    # Items, wichtige Modell-News stehen oft erst ab Position 11.
    # Bug-Fix (01.07.26): 20 reicht bei generischen Hochvolumen-Newstickern (Heise,
    # Golem, ...) nicht - die posten ueber ALLE IT-Themen, nicht nur KI. Fund: die
    # Heise-Story zu Claude Sonnet 5 / Fable-5-Wiederfreigabe stand auf Position
    # 51 von 159 im Feed (nur ~10h alt, aber Heise postet ~5 Items/Stunde ueber
    # alle Themen) - fiel komplett aus dem 20er-Fenster, kam nie bei
    # _is_ki_relevant() an. Fuer diese Quellen tiefer scannen.
    scan_depth = 60 if name in DEEP_SCAN_SOURCES else 20
    if FEED_NACH_DATUM:
        # Sortiert reicht 20 nicht: bei Reuters sind die neuesten 20 fast nur Nicht-KI-
        # Meldungen (Welt, Politik), dann kaeme nur 1 Treffer statt 8 und aeltere KI-
        # Storys (bis MAX_AGE_DAYS) fielen frueher aus news.json. Tiefer scannen kostet
        # nichts (kein Netz), Altinhalt-Filter und output_cap begrenzen die Menge.
        scan_depth = max(scan_depth, 100)
    for item in candidates[:scan_depth]:
        title = _first_child_text(item, "title")
        if "&" in title:        # 25.09.26: doppelt kodierte Entitaeten ("Google&#8217;s") aufloesen
            title = _html.unescape(title)
        link = _first_child_text(item, "link")
        if not link:
            # Atom: <link href="..."/> (ggf. mehrere; rel="alternate" oder ohne rel bevorzugen)
            for ch in item:
                if _tag_local(ch.tag) == "link" and ch.get("href") and ch.get("rel") in (None, "alternate"):
                    link = ch.get("href", "").strip()
                    break
        # Bug-Fix (01.07.26): Quellen, die AUSSCHLIESSLICH KI-Themen posten (Labor-
        # Blogs), wurden trotzdem durch _is_ki_relevant() gefiltert - der Titel allein
        # reicht dem Wortfilter oft nicht (z.B. Anthropics eigener Post "Redeploying
        # Fable 5" enthaelt weder "AI"/"KI" noch "Claude"/"Anthropic" im Titel und
        # fiel deshalb komplett raus, obwohl es die Story war, die den ganzen Anlass
        # fuer diese Session ausgeloest hat).
        # Google-News-Titel bei Digg haengen " - Digg" an (Google-News-Konvention fuer
        # site:-Suchen) - fuer alle anderen Google-News-Quellen (Reuters/Bloomberg/...)
        # kein Problem, weil deren site-Name selten am Titelende landet, bei "Digg" schon.
        if name == "Digg AI" and title.endswith(" - Digg"):
            title = title[: -len(" - Digg")].strip()
        # Altinhalt-Filter (01.09.26): manche Google-News-SEARCH-Feeds (z.B.
        # "site:smwa.sachsen.de KI") liefern Jahre alte Seiten, sobald Google sie neu
        # indiziert - unser first_seen kennt aber nur "wann WIR den Link zuerst sahen",
        # nicht das echte Alter. Live gefunden: 3 Zukunftsblog-Sachsen-Artikel von
        # 2023/2024 liefen als "heutige" News durch die Pipeline und wurden von der
        # Kohaerenz-Cluster-Logik faelschlich zu einer Story verschmolzen, weil sie
        # gleichzeitig als "neu" auftauchten (ox-analyse/CHRONIK...). Fix: die vom
        # Feed selbst gelieferte pubDate nutzen, falls vorhanden - fehlt sie (viele
        # Feeds liefern keine), bleibt das Verhalten unveraendert (kein Fehlalarm
        # durch Abwesenheit des Felds).
        pubdate_raw = _first_child_text(item, "pubDate") or _first_child_text(item, "published")
        if pubdate_raw:
            try:
                pubdate = parsedate_to_datetime(pubdate_raw)
                if pubdate.tzinfo is None:
                    pubdate = pubdate.replace(tzinfo=timezone.utc)
                alter_tage = (datetime.now(timezone.utc) - pubdate).days
                if alter_tage > MAX_AGE_DAYS:
                    altinhalt.append((alter_tage, (title or "")[:70]))
                    continue
            except Exception:
                pass  # Datum nicht parsebar -> wie bisher behandeln, nicht raten
        immer_ki = name in ALWAYS_KI_RELEVANT_SOURCES
        if immer_ki and name == "AlignedNews":
            kategorie = (_first_child_text(item, "category") or "").strip().lower()
            immer_ki = kategorie not in ALIGNEDNEWS_FILTER_KATEGORIEN
        if title and (immer_ki or _is_ki_relevant(title)):
            eintrag = {"title": title, "link": link, "source": name}
            anriss = _feed_anriss(item, title)
            if anriss:
                eintrag["feed_text"] = anriss
            bild = _feed_bild(item)
            if bild:
                eintrag["feed_image"] = bild
            items.append(eintrag)
    if altinhalt:
        jung = min(altinhalt, key=lambda a: a[0])
        logger.info("[%s] Altinhalt uebersprungen: %d Items, %d bis %d Tage alt, juengstes: %s",
                    name, len(altinhalt), jung[0], max(a[0] for a in altinhalt), jung[1])
    # War [:3] – das warf ~70% der relevanten News pro Feed weg (The Decoder liefert
    # 10 KI-relevante, nur 3 kamen durch). Höher = bessere Abdeckung neuer Modelle,
    # das Scoring + der Zeit-Verfall sortieren die Masse danach.
    # Bug-Fix (01.07.26): dieselbe Deckelung wie oben - bei DEEP_SCAN_SOURCES reicht
    # 8 nicht, wenn im tieferen Fenster mehr als 8 KI-relevante Treffer liegen (an
    # Tagen mit viel KI-News verdraengen die 8 neuesten sonst aeltere, aber noch
    # relevante Treffer wie die Sonnet-5/Fable-5-Story).
    output_cap = 15 if name in DEEP_SCAN_SOURCES else 8
    return items[:output_cap]

# -------------------------
# Vorschaubilder (og:image) – serverseitig für externe Links / X-Posts
# -------------------------
# X-Posts (und andere externe Links) liefern kein eigenes Vorschaubild im RSS.
# Wir holen das og:image / twitter:image einmalig beim Lauf und speichern es in
# news.json + archive.json, damit die Karten im Frontend ein Standbild zeigen –
# ganz ohne dass der Browser des Besuchers das Drittanbieter-HTML laden muss.
_OG_PATTERNS = [
    re.compile(r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url)?["\']', re.I),
    re.compile(r'<meta[^>]+name=["\']twitter:image(?::src)?["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image(?::src)?["\']', re.I),
]

def fetch_og_image(url):
    """Holt das og:image / twitter:image einer URL. Gibt absolute URL oder '' zurück."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    try:
        raw = http_get_with_retry(url, timeout=10, retries=1, backoff=2)
        if not raw:
            return ""
        # Nur den <head> durchsuchen reicht und ist schnell.
        # Bug-Fix (02.07.26): raw ist BYTES, die _OG_PATTERNS sind str-Regexes -
        # pat.search(bytes) wirft TypeError, der vom breiten except unten still
        # geschluckt wurde. Folge: fetch_og_image() hat seit Einfuehrung IMMER ""
        # zurueckgegeben (verifiziert: 0 von 955 archive.json-Eintraegen mit Bild).
        # Fix: erst dekodieren, dann matchen.
        head = raw[:200000].decode("utf-8", errors="replace")
        for pat in _OG_PATTERNS:
            m = pat.search(head)
            if m:
                img = (m.group(1) or "").strip()
                if not img:
                    continue
                # Schema-relative oder Pfad-relative URLs absolut machen
                if img.startswith("//"):
                    img = "https:" + img
                elif img.startswith("/"):
                    from urllib.parse import urlparse
                    p = urlparse(url)
                    img = f"{p.scheme}://{p.netloc}{img}"
                if img.startswith(("http://", "https://")):
                    return _bild_adresse(img)
    except Exception as e:
        logger.debug("og:image-Abruf fehlgeschlagen für %s: %s", url, e)
    return ""

# Bild-Nachfass (09.09.26). Vorher galt ein einmal leer gespeichertes `image`-Feld
# DAUERHAFT als "gibt kein Bild" - ein einziger Fehlversuch (Timeout, kurzzeitiger
# 5xx, Bot-Sperre) hat den Artikel fuer immer ohne Bild festgeschrieben. Gemessen
# am Live-Archiv 09.09.: 473 von 1201 Eintraegen mit leerem Feld, und auf der
# Startseite 72 von 159 Artikeln (45 %) ohne Bild.
#
# Stichprobe vor dem Bau (10 Links aus dem Archiv, alle mit leerem Feld):
#   - 5 von 5 news.google.com-Links liefern auch beim erneuten Versuch nichts
#     (Weiterleitungsseite ohne og:image) -> werden gar nicht erst nachgefasst,
#     das sind 384 der 473 leeren Felder.
#   - 3 von 5 uebrigen liefern jetzt sehr wohl ein Bild (openai.com), 2 nicht
#     (nytimes.com, Bot-Sperre) -> der Nachfass lohnt sich.
#
# Budget statt Vollgas: hoechstens IMG_RETRY_BUDGET zusaetzliche HTTP-Abrufe pro
# Lauf, jeder Artikel fruehestens nach IMG_RETRY_DAYS erneut. Bei 4 Laeufen/Tag
# sind die ~89 echten Kandidaten in rund zwei Tagen abgearbeitet, ohne dass ein
# einzelner Lauf spuerbar laenger wird.
# ── Google-News-Links aufloesen (14.09.26) ───────────────────────────────
# Elf Feeds laufen ueber news.google.com. Deren Links zeigen auf eine Google-
# Weiterleitung, nie auf den Verlag. Gemessen am 14.09. (ox-analyse/
# MESSUNG_140926_Bilder-Volltext-GoogleNews.md): alle 55 Google-News-Karten
# ohne Bild, Volltext-Capture 19 Versuche auf news.google.com, 0 brauchbar.
#
# Verfahren nachgebaut nach github.com/SSujitX/google-news-url-decoder (MIT)
# bzw. dem Ursprungs-Gist von huksley - bewusst NUR mit der Standardbibliothek,
# keine neue Abhaengigkeit im Workflow: Signatur + Zeitstempel von der
# Google-Artikelseite lesen, dann POST an Googles batchexecute. Im Test 18 von
# 18 aufgeloest. Danach lieferten TechRepublic und die offenen Ziele von China
# AI Labs Bild und Volltext; Bloomberg (403), Reuters (401), WSJ (401),
# Saechsische (403), FT und Economist lieferten nichts.
#
# WICHTIG: das Ergebnis steht in einem EIGENEN Feld link_verlag. `link` bleibt
# unveraendert - er ist Schluessel fuer archive.json, summary-cache, die
# Dublettenerkennung und die Deep-Link-ID (_kl_hash_id). Ein Tausch wuerde jeden
# geteilten #a=-Link brechen und jeden Artikel einmal doppelt ins Archiv legen.
#
# Aufgeloest wird einmal je Artikel; das Ergebnis wandert ueber archive.json
# in die naechsten Laeufe (wie img_try). Google hat am 10. und 13.09. schon mit
# 503 abgelehnt - jeder Lauf soll so wenige Abrufe wie noetig machen.
#
# RISIKO: batchexecute ist ein undokumentierter Endpunkt. Aendert Google ihn,
# schlaegt jede Aufloesung fehl und alles bleibt wie vor dem 14.09. Die Log-
# Zeile "Google-News-Aufloesung:" und das news.json-Feld "gn_aufloesung" zeigen
# das sofort. KILL-SWITCH: GN_AUFLOESEN_BUDGET = 0.
GN_AUFLOESEN_BUDGET = 30          # neue Aufloesungen je Lauf
GN_ABSTAND_S = 0.8                # Pause zwischen zwei Google-Abrufen
# Feeds, deren Ziele den Abruf ohnehin sperren - gar nicht erst bei Google anfragen.
GN_PREMIUM_FEEDS = {"Bloomberg AI", "Reuters AI", "WSJ AI", "FT AI", "Economist AI",
                    "Sächsische Zeitung KI"}
# Verlage, die jeden automatischen Abruf sperren (401/403 bzw. leer, 14.09.26
# gemessen; NYT laut Volltext-Log 0 von 2). Fuer Bild, Nachfass und Volltext
# uebersprungen - spart Laufzeit und gibt die Volltext-Plaetze an Artikel frei,
# bei denen es klappt.
# 25.09.26: techrepublic.com (0 von 58 Bildern, jeder Abruf 403) und openai.com
# (0 von 35, 403) ergaenzt - Log-Zeilen "HTTP Error 403: Forbidden" je Lauf.
GESPERRTE_VERLAGE = ("bloomberg.com", "reuters.com", "wsj.com", "ft.com",
                     "economist.com", "saechsische.de", "nytimes.com",
                     "techrepublic.com", "openai.com")
_gn_stat = {"neu": 0, "archiv": 0, "fehler": 0, "premium": 0, "budget": 0}
_gn_lauf = {}       # link -> (link_verlag, neu_aufgeloest), nur fuer diesen Lauf


def _ist_gesperrt(url):
    try:
        host = urllib.parse.urlparse(url or "").netloc.lower()
    except Exception:
        return False
    return any(host == d or host.endswith("." + d) for d in GESPERRTE_VERLAGE)


def _gn_aufloesen(link):
    """Verlagsadresse eines news.google.com-Links oder "" bei jedem Fehler."""
    m = re.search(r"news\.google\.com/(?:rss/)?articles/([^?/]+)", link or "")
    if not m:
        return ""
    gid = m.group(1)
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")
    try:
        req = urllib.request.Request("https://news.google.com/rss/articles/%s" % gid,
                                     headers={"User-Agent": ua})
        with urllib.request.urlopen(req, timeout=12) as r:
            html = r.read().decode("utf-8", "replace")
        sg = re.search(r'data-n-a-sg="([^"]+)"', html)
        ts = re.search(r'data-n-a-ts="([^"]+)"', html)
        if not (sg and ts):
            return ""
        innen = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,'
                 'null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],"%s",%s,"%s"]'
                 % (gid, ts.group(1), sg.group(1)))
        body = urllib.parse.urlencode({"f.req": json.dumps([[["Fbv4je", innen]]])}).encode()
        req = urllib.request.Request(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute", data=body,
            headers={"User-Agent": ua,
                     "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
        with urllib.request.urlopen(req, timeout=12) as r:
            text = r.read().decode("utf-8", "replace")
        ziel = json.loads(json.loads(text.split("\n\n")[1])[:-2][0][2])[1]
        return ziel if isinstance(ziel, str) and ziel.startswith("http") else ""
    except Exception as e:
        logger.debug("Google-News-Aufloesung fehlgeschlagen fuer %s: %s", link, e)
        return ""


def verlagslink(link, source, history_entry):
    """(link_verlag, neu_aufgeloest). Nur fuer news.google.com-Links; fuer alle
    anderen ("", False). Erst Archiv, dann - im Budget - ein neuer Abruf.
    15.11.26: Ergebnis je Link fuer den Lauf gemerkt. Die Werbe-Pruefung vor Telegram
    fragt die Top-Meldungen frueher, der Bau von news.json bekommt dann dasselbe Ergebnis
    ohne zweiten Abruf und ohne doppelte Zaehlung."""
    if "news.google.com" not in (link or ""):
        return "", False
    if link in _gn_lauf:
        return _gn_lauf[link]
    erg = _verlagslink_holen(link, source, history_entry)
    _gn_lauf[link] = erg
    return erg


def _verlagslink_holen(link, source, history_entry):
    alt = (history_entry or {}).get("link_verlag")
    if alt:
        _gn_stat["archiv"] += 1
        return alt, False
    if source in GN_PREMIUM_FEEDS:
        _gn_stat["premium"] += 1
        return "", False
    if _gn_stat["neu"] + _gn_stat["fehler"] >= GN_AUFLOESEN_BUDGET:
        _gn_stat["budget"] += 1
        return "", False
    ziel = _gn_aufloesen(link)
    sleep(GN_ABSTAND_S)
    if ziel:
        _gn_stat["neu"] += 1
        return ziel, True
    _gn_stat["fehler"] += 1
    return "", False


# ── Belegarchiv (14.09.26) ────────────────────────────────────────────────
# Zweck: fuer jede Top-Story einen datierten Nachweis, worauf sich die Einordnung
# bezog. Artikel werden nachtraeglich geaendert oder verschwinden - dann steht
# in belegarchiv.json ein Wayback-Machine-Snapshot vom Tag der Veroeffentlichung.
# Passt zur Tavily-First-Regel. Es wird NICHTS vom Inhalt auf die Seite
# uebernommen, und gesperrte Verlage werden nicht eingereicht.
#
# Schnittstelle: Save Page Now 2 (offizielle SPN2-Doku von archive.org):
#   POST https://web.archive.org/save   Authorization: LOW <access>:<secret>
#   -> {"url": ..., "job_id": ...}
#   GET  https://web.archive.org/save/status/<job_id>
#   -> {"status": "success"|"pending"|"error", "timestamp": ..., "status_ext": ...}
# Snapshot-Adresse: https://web.archive.org/web/<timestamp>/<original_url>
# Limits laut Doku: 7 Captures/Minute und 30.000/Tag mit Schluessel, 5 je URL/Tag.
#
# Schluessel kommen als GitHub-Secrets IA_ACCESS_KEY / IA_SECRET_KEY (erzeugt
# unter archive.org/account/s3.php). Fehlen sie, wird der Schritt still
# uebersprungen - kein anonymer Betrieb, der waere auf 3/Minute gedrosselt.
# Eine Aufnahme dauert Sekunden bis Minuten; darum wird hier nur eingereicht und
# der Status erst im naechsten Lauf abgeholt. Der Lauf wartet nie darauf.
#
# KILL-SWITCH: BELEG_JE_LAUF = 0 (dann werden nur noch offene Jobs abgeschlossen).
BELEG_DATEI = "belegarchiv.json"
BELEG_JE_LAUF = 5            # Top-Storys, die je Lauf geprueft werden
BELEG_STATUS_JE_LAUF = 15    # offene Aufnahmen, deren Status je Lauf abgefragt wird
BELEG_ABSTAND_S = 9          # 7 Captures je Minute erlaubt -> knapp darunter bleiben
BELEG_OFFEN_MAX_TAGE = 2     # laenger "pending" gilt als gescheitert
BELEG_MAX_VERSUCHE = 3       # Einreichungen je Artikel bei voruebergehender Ablehnung
BELEG_NACHHOLEN_JE_LAUF = 5  # gescheiterte Aufnahmen, die je Lauf erneut eingereicht werden


def _ia_kopf():
    a = os.environ.get("IA_ACCESS_KEY", "").strip()
    k = os.environ.get("IA_SECRET_KEY", "").strip()
    if not (a and k):
        return None
    return {"Accept": "application/json", "Authorization": "LOW %s:%s" % (a, k),
            "User-Agent": "ki-news.live Belegarchiv (+https://ki-news.live)"}


def _beleg_einreichen(url, kopf):
    """(job_id, fehler) - genau eines ist gesetzt."""
    try:
        body = urllib.parse.urlencode({"url": url, "skip_first_archive": "1"}).encode()
        req = urllib.request.Request("https://web.archive.org/save", data=body, headers=kopf)
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "replace") or "{}")
        if d.get("job_id"):
            return d["job_id"], ""
        return "", (d.get("status_ext") or d.get("message") or "keine job_id")[:120]
    except HTTPError as e:
        return "", "HTTP %s" % e.code
    except Exception as e:
        return "", str(e)[:120]


def _beleg_status(job_id, kopf):
    try:
        req = urllib.request.Request("https://web.archive.org/save/status/%s" % job_id, headers=kopf)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")
    except Exception as e:
        return {"status": "abruf-fehler", "message": str(e)[:120]}


def belegarchiv_aktualisieren(base_dir, news_list):
    """Schliesst offene Aufnahmen ab und reicht neue Top-Storys ein. Gibt eine
    Zaehlung fuer news.json zurueck. Wirft nie - jeder Fehler nur ins Log."""
    stat = {"aktiv": False, "eingereicht": 0, "gesichert": 0, "fehler": 0,
            "offen": 0, "uebersprungen": 0}
    kopf = _ia_kopf()
    if not kopf:
        logger.info("Belegarchiv: IA_ACCESS_KEY/IA_SECRET_KEY nicht gesetzt - uebersprungen")
        return stat
    stat["aktiv"] = True
    pfad = Path(base_dir) / BELEG_DATEI
    try:
        liste = json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else []
    except Exception as e:
        logger.warning("Belegarchiv: %s nicht lesbar (%s) - Schritt uebersprungen", BELEG_DATEI, e)
        return stat
    jetzt = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. offene Aufnahmen aus frueheren Laeufen abschliessen
    offen = [e for e in liste if e.get("status") == "pending" and e.get("job_id")]
    for e in offen[:BELEG_STATUS_JE_LAUF]:
        r = _beleg_status(e["job_id"], kopf)
        if r.get("status") == "success" and r.get("timestamp"):
            e["status"] = "gesichert"
            e["snapshot"] = "https://web.archive.org/web/%s/%s" % (
                r["timestamp"], r.get("original_url") or e.get("quelle", ""))
            e["gesichert_am"] = jetzt
            stat["gesichert"] += 1
        elif r.get("status") == "error":
            e["status"] = "fehler"
            e["fehler"] = (r.get("status_ext") or r.get("message") or "")[:120]
            stat["fehler"] += 1
        elif _days_since((e.get("eingereicht") or "")[:10]) > BELEG_OFFEN_MAX_TAGE:
            e["status"] = "fehler"
            e["fehler"] = "zeitueberschreitung (%s)" % r.get("status", "?")
            stat["fehler"] += 1

    # 2. neue Top-Storys einreichen. Voruebergehende Ablehnungen (Drosselung,
    # Sitzungslimit - naheliegend, weil je Slot zwei Laeufe kurz hintereinander
    # starten) duerfen bis zu BELEG_MAX_VERSUCHE mal erneut eingereicht werden.
    # 25.09.26: Netzfehler (Zeitueberschreitung, Verbindung abgelehnt, 5xx) und zu lange
    # "pending" gelten ebenfalls als voruebergehend - Stand 19.09.: 33 von 37 Fehlern waren
    # genau das, 36 nach nur EINEM Versuch aufgegeben. Und: Nachholen haengt nicht mehr
    # davon ab, ob der Artikel noch in den Top-n steht. Vorher flog ein solcher Eintrag
    # aus der Liste und wurde nie gesichert. Hoechstens BELEG_NACHHOLEN_JE_LAUF je Lauf.
    voruebergehend = ("HTTP 429", "error:too-many-requests", "error:user-session-limit",
                      "error:too-many-daily-captures", "<urlopen error", "HTTP 50",
                      "zeitueberschreitung (pending)")
    nachhol = [e for e in liste
               if e.get("status") == "fehler" and (e.get("fehler") or "").startswith(voruebergehend)
               and e.get("versuche", 1) < BELEG_MAX_VERSUCHE][:BELEG_NACHHOLEN_JE_LAUF]
    erneut = {e.get("link") for e in nachhol}
    alte_versuche = {e.get("link"): e.get("versuche", 1) for e in nachhol}
    liste = [e for e in liste if e.get("link") not in erneut]
    bekannt = {e.get("link") for e in liste}
    top = sorted(news_list, key=lambda n: -(n.get("score") or 0))[:BELEG_JE_LAUF]
    top += [{"link": e.get("link"), "link_verlag": e.get("quelle"), "title": e.get("titel", ""),
             "source": e.get("source", ""), "score": e.get("score", 0),
             "first_seen": e.get("veroeffentlicht", "")} for e in nachhol]
    erster = True
    for n in top:
        link = n.get("link") or ""
        if not link or link in bekannt:
            continue
        quelle = n.get("link_verlag") or link
        eintrag = {"link": link, "quelle": quelle, "titel": n.get("title", ""),
                   "source": n.get("source", ""), "score": n.get("score", 0),
                   "veroeffentlicht": n.get("first_seen", ""), "eingereicht": jetzt,
                   "versuche": alte_versuche.get(link, 0) + 1}
        if "news.google.com" in quelle:
            eintrag.update(status="uebersprungen", grund="Google-News-Link nicht aufgeloest")
            stat["uebersprungen"] += 1
        elif _ist_gesperrt(quelle):
            eintrag.update(status="uebersprungen", grund="gesperrter Verlag")
            stat["uebersprungen"] += 1
        else:
            if not erster:
                sleep(BELEG_ABSTAND_S)
            erster = False
            job, fehler = _beleg_einreichen(quelle, kopf)
            if job:
                eintrag.update(status="pending", job_id=job)
                stat["eingereicht"] += 1
            else:
                eintrag.update(status="fehler", fehler=fehler)
                stat["fehler"] += 1
        liste.append(eintrag)
        bekannt.add(link)

    stat["offen"] = sum(1 for e in liste if e.get("status") == "pending")
    try:
        pfad.write_text(json.dumps(liste[-20000:], ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        logger.warning("Belegarchiv: %s nicht schreibbar (%s)", BELEG_DATEI, e)
    logger.info("Belegarchiv: %d eingereicht, %d gesichert, %d Fehler, %d offen, %d uebersprungen",
                stat["eingereicht"], stat["gesichert"], stat["fehler"], stat["offen"],
                stat["uebersprungen"])
    return stat

IMG_RETRY_DAYS = 1       # 25.09.26: von 2 (Daniel abgenickt 09.09., D3)
IMG_RETRY_BUDGET = 12

# Zaehler fuer den laufenden Prozess (ein Pipeline-Lauf = ein Prozess).
_img_nachfass = {"genutzt": 0}


def _darf_bild_nachfassen(link, history_entry):
    """Entscheidet, ob ein leeres Bildfeld in diesem Lauf erneut versucht wird."""
    if _img_nachfass["genutzt"] >= IMG_RETRY_BUDGET:
        return False
    # Google-News-Links sind Weiterleitungsseiten ohne og:image (5/5 in der
    # Stichprobe) - jeder Versuch waere verbrannte Lauf-Zeit.
    if "news.google.com" in (link or ""):
        return False
    if _ist_gesperrt(link):          # 14.09.26: 401/403 garantiert, siehe GESPERRTE_VERLAGE
        return False
    letzter = (history_entry or {}).get("img_try") or (history_entry or {}).get("first_seen")
    if letzter and _days_since(letzter) < IMG_RETRY_DAYS:
        return False
    _img_nachfass["genutzt"] += 1
    logger.info("Bild-Nachfass %d/%d: %s", _img_nachfass["genutzt"], IMG_RETRY_BUDGET, (link or "")[:100])
    return True


def resolve_preview_image(link, history_entry):
    """
    Liefert das Vorschaubild für einen Link. Nutzt den Cache (history_entry aus
    archive.json) und holt nur dann neu, wenn noch keins gespeichert ist – das
    spart HTTP-Abrufe bei jedem Lauf. Leerer String = kein Bild gefunden.

    Rueckgabe: (bild_url, versucht) - `versucht` sagt, ob in DIESEM Lauf ein
    HTTP-Abruf stattgefunden hat. Nur dann darf `img_try` neu gestempelt werden,
    sonst wuerde der Zeitstempel bei jedem Lauf vorruecken und die Wartezeit
    IMG_RETRY_DAYS liefe nie ab.
    """
    if history_entry and "image" in history_entry:
        img = history_entry.get("image") or ""
        if img:
            return img, False
        if not _darf_bild_nachfassen(link, history_entry):
            return "", False
    if _ist_gesperrt(link):
        return "", False
    return fetch_og_image(link), True

# -------------------------
# X-Beiträge: Vorschaubild serverseitig holen (kein CORS-Problem)
# -------------------------
def _tweet_id_from_url(url):
    m = re.search(r"status(?:es)?/(\d+)", url or "")
    return m.group(1) if m else ""

def fetch_tweet_image(tweet_id):
    """
    Holt das Vorschaubild eines X-Beitrags über die CORS-freie fxtwitter-API.
    Serverseitig (GitHub-Action) – im Gegensatz zum Browser kein CORS-Block.
    Gibt eine pbs.twimg.com-Bild-URL zurück oder '' wenn keins gefunden.
    """
    if not tweet_id:
        return ""
    try:
        raw = http_get_with_retry(f"https://api.fxtwitter.com/status/{tweet_id}", timeout=10, retries=1)
        if not raw:
            return ""
        d = json.loads(raw)
        t = (d or {}).get("tweet") or {}
        m = t.get("media") or {}
        photos = m.get("photos") or []
        if photos and photos[0].get("url"):
            return photos[0]["url"]
        videos = m.get("videos") or []
        if videos and videos[0].get("thumbnail_url"):
            return videos[0]["thumbnail_url"]
        allm = m.get("all") or []
        if allm:
            return allm[0].get("thumbnail_url") or allm[0].get("url") or ""
        author = t.get("author") or {}
        if author.get("avatar_url"):
            return author["avatar_url"]
    except Exception as e:
        logger.debug("Tweet-Bild (fx) fehlgeschlagen %s: %s", tweet_id, e)
    return ""

def fetch_tweet_data(tweet_url):
    """
    Holt die vollen Daten eines X-Beitrags über die freie fxtwitter-API
    (Autor, Text, Likes/Retweets/Views) statt nur das Vorschaubild.
    Grundlage fuer den "Was X dazu sagt"-Reaktionsblock (Community-Pulse,
    Idee aus dem HuggingNews-Vergleich 12.07.26 - kein X-API-Abo noetig).
    Gibt {} zurueck wenn nichts gefunden wurde.
    """
    tweet_id = _tweet_id_from_url(tweet_url)
    if not tweet_id:
        return {}
    try:
        raw = http_get_with_retry(f"https://api.fxtwitter.com/status/{tweet_id}", timeout=10, retries=1)
        if not raw:
            return {}
        d = json.loads(raw)
        t = (d or {}).get("tweet") or {}
        if not t:
            return {}
        author = t.get("author") or {}
        return {
            "url": tweet_url,
            "author_name": author.get("name", ""),
            "author_handle": author.get("screen_name", ""),
            "author_avatar": author.get("avatar_url", ""),
            "text": t.get("text", ""),
            "likes": t.get("likes", 0),
            "retweets": t.get("retweets", 0),
            "views": t.get("views", 0),
        }
    except Exception as e:
        logger.debug("Tweet-Daten (fx) fehlgeschlagen %s: %s", tweet_id, e)
    return {}

def update_media_xpost_images(base_dir):
    """Ergänzt fehlende Vorschaubilder der X-Beiträge in media.json (serverseitig)."""
    path = base_dir / "media.json"
    try:
        if not path.exists():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    xposts = data.get("xposts") or []
    changed = False
    for x in xposts:
        if not isinstance(x, dict) or x.get("image"):
            continue
        img = fetch_tweet_image(_tweet_id_from_url(x.get("url", "")))
        if img:
            x["image"] = img
            changed = True
            logger.info("X-Vorschaubild ergänzt: %s", x.get("url", ""))
    if changed:
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info("media.json: X-Vorschaubilder aktualisiert")
        except Exception as e:
            logger.exception("Fehler beim Schreiben media.json: %s", e)

# -------------------------
# LLM – Zusammenfassungen (alle News, fuer Dashboard links)
# -------------------------
def _vergleich_pfad():
    return Path(__file__).resolve().parent / VERGLEICH_DATEI


def _vergleich_bestand():
    """Paare aus VERGLEICH_DATEI. Fehlt die Datei: []. Kaputt: None (dann in diesem Lauf kein
    Vergleich, damit die gesammelten Paare nicht ueberschrieben werden)."""
    p = _vergleich_pfad()
    if not p.exists():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return list(d.get("paare") or []) if isinstance(d, dict) else []
    except Exception as e:
        logger.warning("Vergleich: %s nicht lesbar (%s), in diesem Lauf kein Vergleich", VERGLEICH_DATEI, e)
        return None


def _vergleich_paket(prompt, batch_indices, alle_news, result, kaputte_ids, modell_a,
                     item_kaputt, anchor_ok):
    """Schatten-Uebersetzung eines Pakets mit UEBERSETZUNG_VERGLEICH. Gibt je Artikel ein Paar
    (Fassung a = Produktion, Fassung b = Vergleich) zurueck. Aendert result und Cache nicht.
    Fassung b bekommt dieselbe Nacharbeit (LaTeX-Reparatur, Vorbehalt) und dieselben Pruefungen
    wie die Produktion (item_kaputt, Anker), die Gruende stehen in "fehler"."""
    import time as _zeit
    modell_b = UEBERSETZUNG_VERGLEICH
    t0 = _zeit.time()
    fehler_b = ""
    b_items = {}
    try:
        nutzlast = {"model": modell_b, "messages": [{"role": "user", "content": prompt}], "max_tokens": 1500}
        if UEBERSETZUNG_NVIDIA_OHNE_DENKEN and modell_b.startswith("nvidia/"):
            nutzlast["reasoning"] = {"enabled": False}
        req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions",
                                     data=json.dumps(nutzlast).encode(), headers={
                                         "Authorization": f"Bearer {OPENROUTER_KEY}",
                                         "Content-Type": "application/json",
                                         "HTTP-Referer": "https://ki-news.live/",
                                         "X-Title": "KI News Dashboard"})
        with urllib.request.urlopen(req, timeout=60) as r:
            roh = json.loads(r.read())
        antwort = (((roh.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not antwort:
            raise ValueError("leere Antwort")
        zaun = "`" * 3
        liste = json.loads(antwort.replace(zaun + "json", "").replace(zaun, "").strip())
        for it in (liste if isinstance(liste, list) else []):
            iid = it.get("id") if isinstance(it, dict) else None
            if isinstance(iid, int) and 1 <= iid <= len(batch_indices) and iid not in b_items:
                b_items[iid] = it
    except HTTPError as e:
        fehler_b = "HTTP %s" % e.code
    except Exception as e:
        fehler_b = str(e)[:120]
    sek = round(_zeit.time() - t0, 1)
    jetzt = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    paare = []
    for pos, gi in enumerate(batch_indices, start=1):
        n = alle_news[gi]
        a = result.get(gi) or {}
        a_grund = kaputte_ids.get(pos, "")
        if not a_grund and (a.get("title_de") or "") == (n.get("title") or ""):
            a_grund = "nicht uebersetzt"
        b = {"modell": modell_b, "titel": "", "text": "", "fehler": fehler_b}
        it = b_items.get(pos)
        if it is None and not fehler_b:
            b["fehler"] = "fehlt in der Antwort"
        elif it is not None:
            try:
                t = _fix_latex_escapes(it.get("title_de") or "").strip()
                if t:
                    t, _ = _vorbehalt_ergaenzen(t, n.get("title", ""), n.get("source", ""))
                b["titel"] = t
                b["text"] = _fix_latex_escapes(it.get("summary") or "").strip()
                gruende = [g for g in (item_kaputt(dict(it, id=pos)),) if g]
                if not anchor_ok(it.get("src_title", ""), n.get("title", "")):
                    gruende.append("Anker")
                b["fehler"] = ", ".join(gruende)
            except Exception as e:
                b["fehler"] = "Pruefung: %s" % str(e)[:80]
        paare.append({
            "lauf": jetzt, "link": n.get("link", ""), "quelle": n.get("source", ""),
            "orig": n.get("title", ""),
            "a": {"modell": modell_a, "titel": "" if a_grund else a.get("title_de", ""),
                  "text": "" if a_grund else a.get("summary", ""), "fehler": a_grund},
            "b": b, "b_sek": sek})
    return paare


def _vergleich_speichern(neu):
    """Haengt neue Paare an VERGLEICH_DATEI an (hoechstens VERGLEICH_MAX). Wirft nie."""
    try:
        alt = _vergleich_bestand()
        if alt is None:
            return
        paare = (alt + neu)[:VERGLEICH_MAX]
        _vergleich_pfad().write_text(json.dumps({
            "hinweis": "Schatten-Uebersetzung, nicht auf der Seite. Siehe UEBERSETZUNG_VERGLEICH in ki_news.py.",
            "modell_b": UEBERSETZUNG_VERGLEICH, "max": VERGLEICH_MAX,
            "stand": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "paare": paare}, ensure_ascii=False, indent=1), encoding="utf-8")
        b_fehler = sum(1 for x in neu if x["b"].get("fehler"))
        sek = [x["b_sek"] for x in neu]
        logger.info("Vergleich: %d Paare neu (Fassung b %d mit Fehler), %d von %d gesammelt, "
                    "b im Mittel %.1f s je Paket (%s)", len(neu), b_fehler, len(paare), VERGLEICH_MAX,
                    sum(sek) / max(1, len(sek)), UEBERSETZUNG_VERGLEICH)
    except Exception as e:
        logger.warning("Vergleich: Speichern fehlgeschlagen (%s)", e)


def summarize_news(alle_news, summary_cache=None):
    result = {i: {"title_de": n["title"], "summary": ""} for i, n in enumerate(alle_news)}
    if not OPENROUTER_KEY:
        logger.info("Kein OPENROUTER_KEY: Ueberspringe Zusammenfassungen.")
        return result

    # Laufzeit-Fix (02.07.26): bereits uebersetzte Artikel (per Link) aus dem
    # Cache bedienen, nur NEUE Artikel gehen an den LLM. Siehe load_summary_cache().
    pending = []
    for i, n in enumerate(alle_news):
        c = (summary_cache or {}).get(n.get("link", ""))
        # 19.11.26: Cache-Eintrag mit fremden Buchstaben neu uebersetzen (siehe
        # _fremde_buchstaben). Klappt das nicht, faellt der Artikel in diesem Lauf auf den
        # Originaltitel zurueck. Der alte Eintrag bleibt dann, und der naechste Lauf fragt neu.
        if c and c.get("title_de"):
            _fremd = _fremde_buchstaben((c.get("title_de") or "") + " " + (c.get("summary") or ""),
                                        " ".join((c.get("title_orig") or "", n.get("title") or "",
                                                  n.get("feed_text") or "")))
            if _fremd:
                logger.warning("Fremde Buchstaben %r im Cache, neu uebersetzen: %s", _fremd,
                               c["title_de"][:80])
                c = None
        # 26.12.26: dasselbe fuer englische Kurztexte und verlorene Umlaute (siehe _item_kaputt).
        if c and c.get("title_de"):
            if (c.get("summary") and not _looks_german(c["summary"])) or \
               _UMLAUT_WEG.search(c["title_de"] + " " + (c.get("summary") or "")):
                logger.warning("Kurztext nicht deutsch oder Umlaute verloren im Cache, neu uebersetzen: %s",
                               c["title_de"][:80])
                # Klappt es nicht, bleibt der alte Text stehen. Ohne ihn stuende hier der englische
                # Originaltitel, und der Sprach-Guard wuerde die ganze Meldung entfernen.
                result[i] = {"title_de": _umlaute_reparieren(c["title_de"]),
                             "summary": _umlaute_reparieren(c.get("summary", ""))}
                c = None
        if c and c.get("title_de"):
            # 19.10.26: auch Cache-Eintraege reparieren (Umschrift aus frueheren Laeufen)
            result[i] = {"title_de": _umlaute_reparieren(c["title_de"]),
                         "summary": _umlaute_reparieren(c.get("summary", ""))}
            # title_orig nachtragen (02.09.26): Bestandseintraege aus der Zeit vor
            # diesem Feld bekommen den Originaltitel beim naechsten Sehen ergaenzt -
            # sonst waere der Datensatz erst nach dem 30-Tage-Pruning vollstaendig.
            # Die Bedingung title != title_de schliesst Archiv-Recalls aus:
            # _recall_relevant_from_archive() haengt Artikel mit dem bereits
            # PUBLIZIERTEN (deutschen) Titel an alle_news an - deren "title" ist
            # kein Originaltitel und wuerde den Datensatz verderben.
            if not c.get("title_orig") and n.get("title") and n["title"] != c["title_de"]:
                c["title_orig"] = n["title"]
        else:
            pending.append(i)
    if summary_cache is not None:
        logger.info("Summary-Cache: %d von %d Artikeln aus Cache, %d neu zu uebersetzen",
                    len(alle_news) - len(pending), len(alle_news), len(pending))
    if not pending:
        return result

    # Kleinere Batches: je weniger News pro Call, desto seltener verwechselt das
    # LLM, welcher uebersetzte Titel zu welcher id gehoert (siehe Anker-Check unten).
    batch_size = 4
    url = "https://openrouter.ai/api/v1/chat/completions"

    # Placeholder-Erkennung: LLMs kopieren manchmal den Beispieltext aus dem Prompt
    PLACEHOLDER_PATTERNS = {
        "kurzer deutscher titel", "kurznews", "kurze meldung", "titel auf deutsch",
        "deutsche zusammenfassung", "news zusammenfassung", "hier der titel",
        "zusammenfassung hier", "titel hier", "schlagzeile", "beispieltitel",
    }
    def _is_placeholder(title: str) -> bool:
        t = title.lower().strip()
        return len(t) < 8 or any(p in t for p in PLACEHOLDER_PATTERNS)

    # Bekannte KI-Firmen-/Produktnamen - bewusst klein und kuratiert, KEINE
    # generische Grossschreibungs-Erkennung wie bei topic_keywords/entity_words
    # in generate_news_cards.py: im Deutschen wird jedes Substantiv grossgeschrieben,
    # eine Blacklist generischer Nomen waere hier so lang wie das halbe Vokabular.
    # Dient nur dem Content-Blending-Check unten - bei neuen wiederkehrenden
    # Faellen (andere Firma/Produkt wird vermischt) ergaenzen.
    _KNOWN_AI_ENTITIES = {
        "openai", "anthropic", "google", "deepmind", "meta", "microsoft",
        "samsung", "spacex", "tencent", "xai", "nvidia", "apple", "amazon",
        "chatgpt", "claude", "gemini", "codex", "reflection", "mistral",
        "perplexity", "groq", "cohere", "stability", "midjourney", "alibaba",
        "baidu", "huawei", "ibm", "salesforce", "oracle", "tesla",
    }

    def _entities_in(text: str) -> set:
        t = (text or "").lower()
        return {e for e in _KNOWN_AI_ENTITIES if e in t}

    # Sprachreinheit: title_de/summary sollen reines Deutsch sein. Beobachtet:
    # "AlpSemi收集 19,5 Millionen Dollar" - chinesische Zeichen aus der
    # Original-Quelle (oder einem mehrsprachigen Modell-Output) landeten
    # unuebersetzt im deutschen Titel. CJK-Unicode-Block reicht als Heuristik,
    # da deutsche Texte naturgemaess keine CJK-Zeichen enthalten.
    # 19.08.26 um Kyrillisch erweitert: im Summary eines Eintrags vom 16.08.
    # stand "war fast ein Jahr lang senderстви" - der Guard griff nicht, weil
    # er nur CJK/Kana/Hangul kannte.
    _TITEL_ABKUERZUNG_AM_ENDE = re.compile(
        r"\b(?:Dr|Prof|Nr|St|bzw|ca|vs|Mio|Mrd|Inc|Corp|Ltd|Jr|Sr|z\.\s?B|u\.\s?a|d\.\s?h)\.$")
    _CJK_PATTERN = re.compile(r'[一-鿿぀-ヿ가-힣Ѐ-ӿ]')
    # 06.11.26: Fuer "Titel mehrsatzig" zaehlen nur echte Satzenden, also Satzzeichen vor Leerzeichen
    # oder Textende. Vorher zaehlte jeder Punkt, auch in "GPT-6.1", "mink 1.4.0", "itch.io" oder
    # "Co., Ltd.". Setzte das Modell dahinter den Schlusspunkt, fiel der Titel bei allen Modellen durch
    # und der Artikel als "unuebersetzt" aus news.json (30.10.-06.11.: 8 von 9 Ausfaellen, 6 nie live).
    # Kill-Switch: _SATZENDE = re.compile(r"[.!?]") und _ABK_MIT_PUNKT = re.compile(r"(?!)") setzen.
    _SATZENDE = re.compile(r"[.!?][\"'”“]?(?=\s|$)")
    _ABK_MIT_PUNKT = re.compile(
        r"\b(?:Co|Inc|Ltd|Corp|Jr|Sr|Dr|Prof|Nr|St|bzw|ca|vs|Mio|Mrd|U\.S|e\.V|z\.\s?B|u\.\s?a|d\.\s?h)\.")

    def _has_foreign_script(text: str) -> bool:
        return bool(_CJK_PATTERN.search(text or ""))

    def _anchor_ok(src_echo: str, orig_title: str) -> bool:
        """Prueft ob das vom LLM zurueckgegebene src_title wirklich zum Original-
        Artikel an diesem Index gehoert. So faellt auf, wenn das Modell title_de
        an die falsche id gehaengt hat (Titel verrutscht -> falscher Link)."""
        if not src_echo or not orig_title:
            return False
        a = src_echo.lower().strip()
        b = orig_title.lower().strip()
        if not a:
            return False
        # Schneller Treffer: Anfang stimmt ueberein (Modell soll Originalanfang kopieren)
        if a[:18] in b or b[:18] in a:
            return True
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.5

    # Batches laufen ueber die PENDING-Indizes (Cache-Fix 02.07.26) - lokale
    # Batch-id 1..N wird ueber batch_indices auf den globalen Index abgebildet.
    # 02.10.26 Nachzuegler-Runde: Artikel, die in ihrem Paket einzeln aussortiert wurden
    # (Mehrheitsregel) oder deren Paket bei allen Modellen scheiterte, bekommen am Ende
    # einzeln eine zweite Chance durch die ganze Modellkette. Vorher fielen sie still auf
    # den Originaltitel zurueck und wurden danach als "unuebersetzt" verworfen.
    # Messung: ox-analyse/MESSUNG_021026_Uebersetzer-Partner.md (ein Wired-Sammeltitel
    # riss ein Paket bei 5 von 6 Modellen mit). Kill-Switch: NACHZUEGLER_MAX = 0.
    _pakete = [pending[s:s + batch_size] for s in range(0, len(pending), batch_size)]
    _paket_nr = 0
    _nachzuegler_gestartet = False
    _uebersetzt = set()
    _vorbehalt_ergaenzt = []
    # 30.11.26 Blindvergleich (siehe UEBERSETZUNG_VERGLEICH): wie viele Paare fehlen noch.
    _vgl_neu = []
    _vgl_frei = None
    if UEBERSETZUNG_VERGLEICH:
        _vgl_alt = _vergleich_bestand()
        if _vgl_alt is not None:
            _vgl_frei = max(0, VERGLEICH_MAX - len(_vgl_alt))
            if not _vgl_frei:
                logger.info("Vergleich: voll (%d Paare), Auswertung steht an, Schalter kann aus", len(_vgl_alt))
    while True:
        if _paket_nr >= len(_pakete):
            offen = [gi for gi in pending if gi not in _uebersetzt]
            if _nachzuegler_gestartet or not offen or NACHZUEGLER_MAX <= 0:
                break
            _nachzuegler_gestartet = True
            logger.info("Nachzuegler-Runde: %d Artikel einzeln (max. %d): %s", len(offen),
                        NACHZUEGLER_MAX, "; ".join(alle_news[gi]["title"][:50] for gi in offen[:NACHZUEGLER_MAX]))
            _pakete += [[gi] for gi in offen[:NACHZUEGLER_MAX]]
            continue
        batch_indices = _pakete[_paket_nr]
        _paket_nr += 1
        batch_start = (_paket_nr - 1) * batch_size   # nur fuer die Paket-Nummer im Log
        globals()["_BATCH_VERSUCHE"] = globals()["_BATCH_VERSUCHE"] + 1
        batch = [alle_news[gi] for gi in batch_indices]
        news_text = "\n".join([
            f"{i+1}. {n['title']} (via {n['source']})"
            + (f"\n   Anriss: {n['feed_text'][:450]}" if n.get("feed_text") else "\n   Anriss: (keiner)")
            for i, n in enumerate(batch)])
        prompt = f"""Du bist ein deutschsprachiger KI-News-Redakteur.
Uebersetze und fasse JEDE der folgenden News auf Deutsch zusammen.
Antworte AUSSCHLIESSLICH mit einem JSON-Array – kein Text davor oder danach, keine Backticks, kein Markdown.

Format (ersetze Inhalt mit echten Werten fuer jede News):
[{{"id": 1, "src_title": "die ersten Woerter des ORIGINAL-Titels exakt kopiert", "title_de": "Echter deutscher Titel der News", "summary": "1-3 Saetze: was ist passiert, nur aus Titel und Anriss."}}, ...]

NICHTS ERFINDEN (wichtigste Regel, 28.09.26):
- summary darf NUR enthalten, was in Titel oder Anriss steht. Kein Weltwissen ergaenzen.
- Personen KEINE Rolle, kein Amt und keinen Zusatz geben, der nicht im Titel/Anriss steht: nicht "ehemaliger", "designierter", "frueherer", "kuenftiger", "scheidender" Praesident/Minister/Chef. Steht nur "Trump", schreibe "Trump" oder "US-Praesident Trump" NUR wenn das Amt im Text steht.
- KEINE Wertungen, Prognosen oder Bedeutungs-Saetze: nicht "hat das Potenzial", "koennte die Branche veraendern", "zeigt, wie wichtig", "ein wichtiger Schritt", "unterstreicht", "verdeutlicht".
- KEINE Zahl, kein Datum, kein Name, der nicht im Titel/Anriss steht.
- Anriss "(keiner)": summary ist EIN sachlicher Satz, der den Titel ausformuliert, sonst nichts.

Wichtig:
- src_title MUSS die ersten Woerter des jeweiligen Original-Titels WORTWOERTLICH (unveraendert, gleiche Sprache) kopieren – das dient der Zuordnung
- title_de MUSS eine echte Uebersetzung GENAU DIESES Originaltitels sein
- Falls der Original-Titel einen Firmen-, Produkt- oder Personennamen enthaelt, MUSS title_de diesen Namen ebenfalls enthalten – ein Titel ohne das eigentliche Subjekt ("KI-Startup sammelt Millionen" statt "Baseten sammelt Millionen") ist nutzlos. Das gilt AUCH fuer Produkt-/Modellnamen aus mehreren Woertern ("Muse Spark", "Claude Sonnet 5"): den Namen WOERTLICH uebernehmen, NIEMALS durch einen Gattungsbegriff ersetzen - "Meta plant neues KI-Modell mit besseren Coding-Faehigkeiten" statt "Meta kuendigt Muse Spark an" ist ein FEHLER, denn Leser suchen nach genau diesem Namen
- Namen BUCHSTABENGETREU uebernehmen: keinen Buchstaben verdoppeln oder weglassen, an Modell- und Produktnamen KEIN Genitiv-s haengen ("die Architektur von Hy3" statt "Hy3s Architektur"; "Anthropic" bleibt "Anthropic")
- title_de und summary AUSSCHLIESSLICH auf Deutsch, keine Zeichen aus anderen Schriftsystemen (z.B. chinesische/japanische/koreanische Zeichen) uebernehmen, auch wenn der Original-Titel mehrsprachig ist
- title_de MUSS ein Aussagesatz sein, KEINE Frage (kein Fragezeichen, keine Frageform wie "Hat X sich...?"). Falls der Original-Titel selbst eine Frage oder reine Spekulation ist, in eine Aussage mit Unsicherheits-Marker umformulieren (z.B. "moeglicherweise", "laut Bericht") statt die Frage zu uebernehmen – das gilt nur fuer die Formulierung, nicht als Grund den Artikel zu verwerfen
- Vorbehalte aus dem Original-Titel MUESSEN in title_de bleiben. Steht dort "reportedly", "allegedly", "sources say", "says report", "according to", ", Bloomberg reports" oder "offenbar", "angeblich", "laut", "Berichten zufolge", dann gehoert ein Vorbehalt in title_de ("offenbar", "angeblich", "laut Bericht", "laut Insidern", "berichtet Bloomberg"). Eine Behauptung darf nie wie eine bestaetigte Tatsache klingen
- title_de MUSS GENAU EIN Satz sein (genau EIN Satzzeichen . oder ! am Ende, sonst nichts) – KEIN zweiter Satz mit weiteren Erlaeuterungen ("...ins Auge gefasst. Dies koennte..."). Alles ueber den Kern-Fakt Hinausgehende (Einordnung, Kontext, Vermutungen zur Bedeutung) gehoert in summary, NIEMALS in title_de. Card-Rendering nutzt title_de als feste Kachel-Ueberschrift – ein zweisaetziger Titel sprengt das Layout.
- Schreibe echte deutsche Umlaute und ß (ä, ö, ü, Ä, Ö, Ü, ß), NIEMALS ae/oe/ue/ss als Ersatz ("für", nicht "fuer")
- Jede id muss vorkommen (1 bis {len(batch)})
- Die Woerter "Anriss" und "Original-Titel" NIE in title_de oder summary schreiben, auch nicht "laut Anriss": der Leser sieht nur deinen Text
- Nur das JSON-Array zurueckgeben, sonst nichts

News:
{news_text}"""

        for modell in MODELLE:
            if _model_blocked(modell):
                continue
            try:
                _nutzlast = {
                    "model": modell,
                    "messages": [{"role": "user", "content": prompt}],
                    # 1500 statt vormals 900: bei batch_size=4 muss das Modell pro
                    # Item src_title (volle Kopie des Originaltitels) + title_de +
                    # summary unterbringen. 900/4 = 225 Tokens/Item war an der
                    # Grenze - beobachtetes Symptom in Live-Karten: title_de/summary
                    # brechen mitten im Satz ab ("SpaceX unterzeichnet"), JSON bleibt
                    # aber syntaktisch gueltig, daher faengt die ID-/Anker-Pruefung
                    # das nicht ab (siehe Vollstaendigkeits-Check unten).
                    "max_tokens": 1500
                }
                if UEBERSETZUNG_NVIDIA_OHNE_DENKEN and modell.startswith("nvidia/"):
                    _nutzlast["reasoning"] = {"enabled": False}
                # 26.12.26: Haiku 5.5 denkt sonst von selbst nach, das ginge von den 1500 Tokens ab.
                # Kein Waermegrad: Claude lehnt temperature mit HTTP 400 ab.
                if modell == UEBERSETZUNG_CLAUDE:
                    _nutzlast["reasoning"] = {"enabled": False}
                if modell in UEBERSETZUNG_WAERME:
                    _nutzlast["temperature"] = UEBERSETZUNG_WAERME[modell]
                data = json.dumps(_nutzlast).encode()
                req = urllib.request.Request(url, data=data, headers={
                    "Authorization": f"Bearer {OPENROUTER_KEY}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://ki-news.live/",
                    "X-Title": "KI News Dashboard"
                })
                with urllib.request.urlopen(req, timeout=60) as r:
                    _roh = json.loads(r.read())
                    # HIER entstand das 'NoneType' object has no attribute
                    # 'strip' aus dem Log (4x, 21.08.): Reasoning-Modelle
                    # liefern HTTP 200 mit content=null, wenn das Token-Budget
                    # im unsichtbaren Denken aufgebraucht wird. Dieser Pfad ruft
                    # die API direkt auf, nicht ueber _call_llm_api() -- der
                    # Guard dort half hier also nicht. Sauber als Fehlschlag
                    # behandeln statt mit einer Meldung abzubrechen, die nach
                    # Programmierfehler aussieht.
                    antwort = (((_roh.get("choices") or [{}])[0].get("message")
                                or {}).get("content") or "").strip()
                    if not antwort:
                        raise ValueError(
                            "leerer Content (Reasoning-Budget aufgebraucht?)")
                    antwort = antwort.replace("```json", "").replace("```", "").strip()
                    summaries = json.loads(antwort)

                    # Validierung: kleinere/free Modelle liefern bei Batch-Uebersetzungen
                    # manchmal doppelte oder ausserhalb-des-Bereichs ids zurueck. Ohne
                    # Check landet ein title_de am FALSCHEN Artikel-Index - derselbe
                    # uebersetzte Titel-Text taucht dann bei einem anderen Artikel (anderer
                    # Link/Quelle) auf. Passt zum beobachteten Symptom wiederkehrender
                    # "falscher" Stories im Archiv (z.B. Wired-Eintraege mit Claude-Code-
                    # Preis-Titel, obwohl Link auf ein anderes Thema zeigt). Im Zweifel:
                    # ganzen Batch verwerfen, naechstes Modell versuchen, statt mit
                    # unsicherer Zuordnung weiterzumachen.
                    seen_ids = set()
                    ids_valid = True
                    for item in summaries:
                        iid = item.get("id")
                        if not isinstance(iid, int) or not (1 <= iid <= len(batch)) or iid in seen_ids:
                            ids_valid = False
                            break
                        seen_ids.add(iid)
                    if not ids_valid:
                        logger.warning(
                            "Batch %d: %s lieferte doppelte/ungueltige ids - Batch verworfen, naechstes Modell",
                            batch_start // batch_size + 1, modell
                        )
                        continue

                    # Anker-Pruefung: title_de + summary werden zusammen generiert und
                    # bleiben gepaart - aber das LLM haengt sie manchmal an die falsche
                    # id. Dann landet eine in sich stimmige Uebersetzung am falschen
                    # Artikel-Index (= falscher Link/Quelle). Die ID-Pruefung oben faengt
                    # das NICHT, weil die id formal gueltig bleibt. Wir lassen das Modell
                    # den Originaltitel zurueckgeben (src_title) und verifizieren, dass er
                    # zum Artikel an diesem Index passt. Bei Mismatch: ganzen Batch
                    # verwerfen statt falsche Zuordnung durchzulassen.
                    anchors_ok = True
                    for item in summaries:
                        gi = batch_indices[item["id"] - 1]
                        if not _anchor_ok(item.get("src_title", ""), alle_news[gi]["title"]):
                            anchors_ok = False
                            break
                    if not anchors_ok:
                        logger.warning(
                            "Batch %d: %s Anker-Mismatch (Titel verrutscht) - Batch verworfen, naechstes Modell",
                            batch_start // batch_size + 1, modell
                        )
                        continue

                    # Vollstaendigkeits-Pruefung: bei knappem max_tokens bricht das
                    # Modell manchmal das LETZTE Feld eines Items mitten im Gedanken
                    # ab, bleibt dabei aber JSON-valide - weder ID- noch Anker-Pruefung
                    # faengt das ab, weil beide nur auf Index-Verrutschen pruefen, nicht
                    # auf Vollstaendigkeit. Symptom beobachtet in Live-Karten: title_de
                    # "SpaceX unterzeichnet" (kein Satzende), summary endet ohne
                    # Satzzeichen mitten im Wort. Heuristik: title_de braucht >=3 Woerter
                    # (deutsche Kurznews-Titel sind praktisch nie kuerzer), summary muss
                    # auf Satzzeichen enden.
                    #
                    # 26.08.26: von "ein Item kaputt = ganzer Batch weg" auf eine
                    # MEHRHEITSREGEL umgebaut. Der alte Alles-oder-nichts-Wurf hat
                    # bei vier Items pro Batch drei gesunde Uebersetzungen an einem
                    # kaputten haengen lassen. Ein einzelner Ausreisser ist ein
                    # Ausreisser; erst wenn die MEHRHEIT kaputt ist, hat das Modell
                    # als Ganzes versagt -- dann lohnt der Wechsel zum naechsten.
                    # Verworfene Einzel-Items landen nicht in result und fallen damit
                    # weiter unten auf den Originaltitel zurueck, statt zu verschwinden.
                    def _item_kaputt(item):
                        # WICHTIG: gegen den REPARIERTEN Text pruefen, nicht gegen den
                        # rohen. _fix_latex_escapes() macht aus f{"u}r ein "für" -- wer
                        # vorher prueft, verwirft Texte, die sich reparieren lassen.
                        # (Belegt am 26.08.: beide LaTeX-Reste in archive.json vom
                        # 16.08. werden von _fix_latex_escapes vollstaendig geheilt.)
                        t = _fix_latex_escapes(item.get("title_de") or "").strip()
                        s = _fix_latex_escapes(item.get("summary") or "").strip()
                        # Zentraler Artefakt-Filter (26.08.26). Faengt das Muster hinter
                        # drei der letzten vier Produktionsfehler: Padding-Token,
                        # Refusals, Meta-Geschwaetz, Roh-JSON, HTML, Sprachmix,
                        # Emoji-/Wort-Spam, abgebrochene Texte. Alle Schwellen liegen
                        # bewusst weit vom echten Bestand entfernt -- siehe sanitize.py.
                        if (t and not _sanitize_llm_output(t)) or \
                           (s and not _sanitize_llm_output(s)):
                            return "Artefakt"
                        # 28.10.26 (Daniels Handy-Video): "Disruptive schlie├¤t ... f├╝r",
                        # "H├Čhere Gewalt" - ein Modell lieferte Zeichensalat statt Umlauten,
                        # gecacht und live. Rahmenzeichen kommen in echten Titeln nie vor.
                        if _ZEICHENSALAT.search(t + " " + s):
                            return "Zeichensalat"
                        if t and len(t.split()) < 3:
                            return "Titel zu kurz"
                        # Fund 06.07.26 (Daniels Karten-Screenshots): title_de kam manchmal
                        # als 2-Satz-Mini-Absatz zurueck ("...ins Auge gefasst. Dies koennte
                        # eine strategische Partnerschaft..."). generate_news_cards.py rendert
                        # title_de als feste Kachel-Ueberschrift - eine ueberlange 2-Satz-
                        # Headline sprengt dort das Flexbox-Layout und verdraengt den
                        # kompletten "Was ist passiert"-Block. Hier an der Wurzel abfangen:
                        # title_de darf nur EIN Satzende-Zeichen enthalten.
                        if t and len(_SATZENDE.findall(_ABK_MIT_PUNKT.sub("", t))) > 1:
                            return "Titel mehrsatzig"
                        # Phase 4 (25.09.26), Watchlist 09.08.: "... vertrauen oft auf Dr." -
                        # ein Titel, der nach einer Abkuerzung abbricht, hat nur EIN Satzzeichen
                        # und rutschte durch. Rueckwaerts gegen 2919 Cache-Titel: 0 Fehltreffer.
                        if t and _TITEL_ABKUERZUNG_AM_ENDE.search(t):
                            return "Titel endet auf Abkuerzung"
                        if s and s[-1] not in ".!?\"'”":
                            return "Zusammenfassung abgebrochen"
                        # 26.12.26, Funde im Modelltest: siehe _PROMPTWORT und _UMLAUT_WEG.
                        if _PROMPTWORT.search(t) or _PROMPTWORT.search(s):
                            return "Prompt-Wort im Text"
                        if _UMLAUT_WEG.search(t + " " + s):
                            return "Umlaute verloren"
                        # 26.12.26: Der Sprach-Guard prueft nur den Titel. Vier CNBC-Meldungen kamen
                        # mit deutschem Titel und englischem Kurztext auf die Seite.
                        if s and not _looks_german(s):
                            return "Kurztext nicht deutsch"
                        if _has_foreign_script(t) or _has_foreign_script(s):
                            return "fremdes Schriftsystem"
                        # 19.11.26: alle anderen fremden Schriften, mit Abgleich gegen das
                        # Original (siehe _fremde_buchstaben). Die id ist oben schon geprueft.
                        _gi = batch_indices[item["id"] - 1]
                        _fremd = _fremde_buchstaben(t + " " + s, (alle_news[_gi].get("title") or "")
                                                    + " " + (alle_news[_gi].get("feed_text") or ""))
                        if _fremd:
                            return "fremde Buchstaben " + _fremd
                        return None

                    kaputte_ids = {}
                    for item in summaries:
                        grund = _item_kaputt(item)
                        if grund:
                            kaputte_ids[item.get("id")] = grund

                    # Mehrheit kaputt -> das Modell selbst taugt fuer diesen Batch
                    # nicht, kompletter Wurf wie bisher.
                    if summaries and len(kaputte_ids) * 2 > len(summaries):
                        logger.warning(
                            "Batch %d: %s lieferte %d von %d Items unbrauchbar (%s) - "
                            "Batch verworfen, naechstes Modell",
                            batch_start // batch_size + 1, modell,
                            len(kaputte_ids), len(summaries),
                            ", ".join(sorted(set(kaputte_ids.values())))
                        )
                        continue
                    if kaputte_ids:
                        logger.info(
                            "Batch %d: %s - %d von %d Items uebersprungen (%s), "
                            "Rest wird uebernommen",
                            batch_start // batch_size + 1, modell,
                            len(kaputte_ids), len(summaries),
                            ", ".join("id %s: %s" % kv for kv in sorted(kaputte_ids.items()))
                        )

                    # Content-Blending-Check: src_title sagt uns das WIRKLICHE Thema
                    # des Artikels an diesem Index (durch Anker-Pruefung oben schon
                    # verifiziert). Wenn die summary NUR bekannte KI-Entitaeten nennt,
                    # die im Original-Thema gar nicht vorkommen, hat das Modell
                    # vermutlich Inhalte zweier verschiedener Artikel im selben Batch
                    # vermischt (beobachtet: Titel "OpenAI startet", Text faktisch ueber
                    # Anthropic). Anders als der Anchor-Check (Index verrutscht) bleibt
                    # hier der Index korrekt - nur der Inhalt selbst ist vermischt.
                    # Bewusst nur auf das kuratierte Namens-Set begrenzt (siehe oben),
                    # sonst zu viele False Positives durch legitime Konkurrenz-Vergleiche.
                    blending_ok = True
                    for item in summaries:
                        title_entities   = _entities_in(item.get("src_title", ""))
                        summary_entities = _entities_in(item.get("summary", ""))
                        if title_entities and summary_entities and not (title_entities & summary_entities):
                            blending_ok = False
                            break
                    if not blending_ok:
                        logger.warning(
                            "Batch %d: %s vermischt vermutlich Inhalte verschiedener Artikel (Entitaeten in summary passen nicht zum Thema) - Batch verworfen, naechstes Modell",
                            batch_start // batch_size + 1, modell
                        )
                        continue

                    for item in summaries:
                        # Einzeln aussortierte Items nicht uebernehmen: ohne Eintrag
                        # in result greift weiter unten der Fallback auf den
                        # Originaltitel. Auch NICHT cachen -- sonst zementiert ein
                        # kaputter Text sich fuer alle Folgelaeufe.
                        if item.get("id") in kaputte_ids:
                            continue
                        global_index = batch_indices[item["id"] - 1]
                        raw_title = _fix_latex_escapes(item.get("title_de", ""))
                        # Placeholder-Schutz: falls LLM Beispieltext zurückgibt → Original behalten
                        title_de = raw_title if raw_title and not _is_placeholder(raw_title) \
                                   else alle_news[global_index]["title"]
                        # 30.11.26: Vorbehalt aus dem Original erhalten (siehe TITEL_VORBEHALT).
                        if raw_title and not _is_placeholder(raw_title):
                            title_de, _vb_art = _vorbehalt_ergaenzen(
                                title_de, alle_news[global_index].get("title", ""),
                                alle_news[global_index].get("source", ""))
                            if _vb_art:
                                _vorbehalt_ergaenzt.append((_vb_art, title_de))
                        result[global_index] = {
                            "title_de": title_de,
                            "summary": _fix_latex_escapes(item.get("summary", ""))
                        }
                        if raw_title and not _is_placeholder(raw_title):
                            _uebersetzt.add(global_index)
                        # Nur ECHTE LLM-Erfolge cachen (kein Placeholder-Fallback),
                        # sonst wuerde ein englischer Originaltitel zementiert.
                        link = alle_news[global_index].get("link", "")
                        if link and summary_cache is not None and raw_title and not _is_placeholder(raw_title):
                            summary_cache[link] = {
                                "title_de": title_de,
                                "summary": _fix_latex_escapes(item.get("summary", "")),
                                "generated_at": _today_iso(),
                                # title_orig (02.09.26): der unuebersetzte RSS-Titel.
                                # Grund: cluster_news() arbeitet auf den Originaltiteln,
                                # alle Offline-Testdaten enthalten aber nur die deutschen.
                                # Ohne Ablage ist dieser Unterschied nicht messbar - die
                                # Originaltitel sind nach Stunden aus den Feeds
                                # verschwunden (deutsche Quellen rotieren am schnellsten,
                                # Heise: 3 von 155 Feed-Artikeln noch matchbar).
                                # Beleg: ox-analyse/EXPERIMENT_020926_Sprachregime.md
                                "title_orig": alle_news[global_index].get("title", ""),
                            }
                    logger.info("Zusammenfassungen Batch %d OK mit %s", batch_start // batch_size + 1, modell)
                    # 30.11.26 Blindvergleich im Schatten. Eigenes try, damit ein Fehler hier nie
                    # in das except unten faellt (das wuerde das Paket mit dem naechsten Modell
                    # neu uebersetzen).
                    if _vgl_frei and modell != UEBERSETZUNG_VERGLEICH and len(_vgl_neu) < _vgl_frei:
                        try:
                            _vgl_neu.extend(_vergleich_paket(prompt, batch_indices, alle_news, result,
                                                             kaputte_ids, modell, _item_kaputt, _anchor_ok))
                        except Exception as _vgl_e:
                            logger.warning("Vergleich: Paket %d uebersprungen (%s)",
                                           batch_start // batch_size + 1, _vgl_e)
                    _model_note_ok(modell)
                    globals()["_BATCH_OK"][modell] = globals()["_BATCH_OK"].get(modell, 0) + 1
                    break
            except HTTPError as e:
                if e.code == 429:
                    _model_note_429(modell)
                    logger.warning("Batch %d: %s Rate-Limit (429) – naechstes Modell",
                                   batch_start // batch_size + 1, modell)
                else:
                    logger.warning("Batch %d mit %s fehlgeschlagen: HTTP %s",
                                   batch_start // batch_size + 1, modell, e.code)
                continue
            except Exception as e:
                logger.warning("Batch %d mit %s fehlgeschlagen: %s",
                               batch_start // batch_size + 1, modell, e)
                continue
    if _vorbehalt_ergaenzt:
        logger.info("Vorbehalt: %d Titel ergaenzt (%s): %s", len(_vorbehalt_ergaenzt),
                    ", ".join("%s %d" % (a, sum(1 for x, _ in _vorbehalt_ergaenzt if x == a))
                              for a in ("Bericht", "Insider", "Original")),
                    "; ".join(tt[:70] for _, tt in _vorbehalt_ergaenzt[:5]))
    if _vgl_neu:
        _vergleich_speichern(_vgl_neu)
    return result

# -------------------------
# NEU: Einheitlicher LLM-Aufruf (OpenRouter + Ollama)
# -------------------------
def _call_llm_api(model, messages, max_tokens, timeout=90, temperature=None):
    """
    Ruft OpenRouter oder einen lokalen Ollama-Server auf.
    Modell-Prefix 'ollama/' → Ollama, alles andere → OpenRouter.
    Wirft HTTPError(429) bei Rate-Limit, Exception bei anderen Fehlern.
    """
    if model.startswith("ollama/"):
        ollama_model = model[7:]  # "ollama/gemma3:27b" → "gemma3:27b"
        url = f"{OLLAMA_HOST}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}
    else:
        if not OPENROUTER_KEY:
            raise ValueError("Kein OPENROUTER_KEY gesetzt")
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {OPENROUTER_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://ki-news.live/",
            "X-Title": "KI News Dashboard",
        }
        ollama_model = model

    payload = {
        "model": ollama_model,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    # 30.09.26: optional (Registry-Richter setzt 0). Ohne Angabe wie bisher Anbieter-Standard.
    if temperature is not None:
        payload["temperature"] = temperature
    # Reasoning-Schalter (14.08.26, Live-Test gegen die echte OpenRouter-API):
    # nvidia/nemotron-*:free-Modelle sind standardmaessig "Reasoning"-Modelle -
    # sie verbrauchen das GESAMTE max_tokens-Budget fuer unsichtbares Nachdenken
    # (completion_tokens_details.reasoning_tokens) und liefern bei unserem eng
    # bemessenen Budget (1500 fuer 4-Item-Batch, nur 150 fuer score_cluster_llm)
    # NIE die eigentliche Antwort - JSON leer/kaputt. Erst reasoning:{enabled:
    # false} schaltet das ab, live getestet: alle 4 Nemotron-Free-Modelle liefern
    # danach sauberes JSON. ACHTUNG: Nicht global setzen - openai/gpt-oss-*
    # (bereits im Einsatz, z.B. JUDGE_MODELLE) antwortet auf denselben Parameter
    # mit HTTP 400 "Reasoning is mandatory for this endpoint and cannot be
    # disabled." Deshalb bewusst nur fuer nvidia/-Modelle gesetzt.
    if ollama_model.startswith("nvidia/"):
        payload["reasoning"] = {"enabled": False}
    # 30.09.26: gpt-oss laesst sich nicht abschalten, aber drosseln. Ohne das verbrauchte
    # der Registry-Richter sein Budget fuers Denken und lieferte leeren Text (siehe
    # story_registry_shadow.JUDGE_JE_AUFRUF). Nutzt aktuell nur JUDGE_MODELLE.
    # 02.10.26: Pruefung bewusst in zwei Teilen. Der String "openai/gpt-oss" sah fuer
    # modell_check.py wie eine Modell-ID aus -> "Tote Modell-ID" in jedem Lauf (Fehlalarm).
    # 02.10.26: gpt-6-luna (neuer Registry-Richter) denkt ebenfalls vor der Antwort - ohne
    # Drossel und mit 400 Tokens kamen 180 von 216 Urteilen leer zurueck.
    elif ollama_model.startswith("openai/") and ("gpt-oss" in ollama_model or "gpt-6-luna" in ollama_model):
        payload["reasoning"] = {"effort": "low"}
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        antwort = json.loads(r.read())
    inhalt = ((antwort.get("choices") or [{}])[0].get("message") or {}).get("content")
    # Leerer Content trotz HTTP 200: Reasoning-Modelle verbrennen bei knappem
    # Budget das ganze max_tokens im unsichtbaren Denken und liefern
    # content=null. Die beiden Aufrufer hier (score_cluster_llm, ask_llm) waren
    # dagegen schon abgesichert -- die NoneType-Meldungen im Log kamen aus dem
    # direkten API-Aufruf in summarize_news(), der jetzt ebenfalls prueft.
    # Trotzdem sinnvoll: eine Logzeile mit Modellnamen macht sichtbar, WELCHES
    # Modell leer liefert, statt es nur als anonymen Batch-Fehler zu zaehlen.
    if not inhalt:
        logger.warning("%s lieferte HTTP 200 mit leerem Content "
                       "(Reasoning-Budget aufgebraucht?) - gilt als Fehlschlag",
                       ollama_model)
        return ""
    return inhalt

# -------------------------
# LLM – Posts Scampy-6
# Bekommt nur MAX_LLM_NEWS Items – mehr = Fuelltext
# -------------------------
def ask_llm(top_news, n=None, summaries=None):
    """summaries: {link: {"title_de", "summary"}} - 27.09.26: das Modell bekam bis dahin
    NUR den Titel und musste den Inhalt raten (Googlebook-Teaser handelte vom "Pixel 8a")."""
    if not OPENROUTER_KEY:
        fallback = ""
        for i in range(1, 4):
            fallback += f"TEASER {i}: Keine LLM-Verbindung – kein OPENROUTER_KEY.\n"
            for j in range(1, 7):
                fallback += f"THREAD {i}-{j}: Kein Key.\n"
            fallback += f"ERKLAERUNG {i}: Kein Key.\n"
        return fallback

    summaries = summaries or {}
    def _eintrag(item):
        s = summaries.get(item.get("link", ""), {}) or {}
        titel = s.get("title_de") or item["title"]
        zeile = f"- {titel} (via {item['source']})"
        if s.get("summary"):
            zeile += f"\n  Zusammenfassung: {s['summary'][:600]}"
        return zeile
    news_text = "\n".join(_eintrag(item) for item in top_news)

    system = """Du bist @ScampyKI, ein sachlicher aber neugieriger KI-Beobachter aus Deutschland.
Dein Stil: direkt, menschlich, keine Floskeln, keine Ausrufezeichen, kein "Sie".
Du ziehst den Leser rein – jeder Satz endet mit einer kleinen Spannung die zum naechsten zieht.
Du erklaerst was eine News WIRKLICH bedeutet – die Erkenntnis, nicht das Ereignis.
Du schreibst immer auf Deutsch, auch wenn die Quelle englisch ist.
Du erfindest keine Fakten."""

    n = n or len(top_news)
    # 02.07.26: Format-Block dynamisch fuer n Posts generieren - war vorher fest
    # auf 3 Posts kodiert und haette bei n=5 (MAX_LLM_NEWS-Erhoehung) dem Modell
    # ein widerspruechliches Beispiel gezeigt.
    format_block = "\n".join(
        f"TEASER {i}: [Text]\n"
        + "\n".join(f"THREAD {i}-{j}: [Text]" for j in range(1, 7))
        + f"\nERKLAERUNG {i}: [Text]"
        for i in range(1, n + 1)
    )
    user = f"""Schreibe GENAU {n} Posts – einen pro News. Nicht mehr, nicht weniger.

HAUPTREGEL (gilt fuer TEASER, THREAD und ERKLAERUNG): Du weisst NUR, was in Titel und
Zusammenfassung der jeweiligen News steht. Erfinde KEINE Gruende, Motive, Folgen, Zahlen,
Produktnamen oder Bewertungen, die dort nicht stehen - auch nicht als Stimmung
("verzweifelt", "Effizienz siegt ueber Ideale"). Die Erkenntnis muss sich aus der Meldung
ableiten lassen. Fehlt eine Zahl oder ein Grund, lass ihn weg.

TEASER-Regeln:
- Reaktion zuerst, nie mit dem Ereignis oder Firmennamen beginnen. Starke Einstiege:
  "Verstehst du was gerade passiert ist..", die haerteste Zahl aus der Meldung,
  oder Negation als Kontrast ("Das ist kein X.. das ist Y..")
- Hook + Flip: erst die Erkenntnis aus der Meldung, dann die Konsequenz fuer den Leser
- Die Zuspitzung kommt aus der Meldung selbst (Zahl, Kontrast, Folge) - nie aus erfundenen Fakten
- ".." als Atemzeichen zwischen Gedanken, kurze Saetze, ein laengerer dazwischen
- Der letzte Satz landet hart. Verboten am Ende: "wirft Fragen auf", "bleibt abzuwarten",
  "zeigt, wie", "Das zeigt", "Es zeigt", "koennte die Art aendern", "ist fraglich"
- 200 bis 265 Zeichen, den Platz nutzen (Emojis zaehlen als 2). Der ganze Teaser steht in
  EINER Zeile hinter "TEASER X:" - keine Zeilenumbrueche, sonst geht alles nach der ersten Zeile verloren
- Kein Ausrufezeichen, kein Promotional Content
- Kein Gedankenstrich (— oder –) als Pause im Satz, stattdessen einen Punkt setzen
- Ende: (via Quellenname)

THREAD-Regeln – Scampy-6-Struktur:
THREAD X-1 Hook: Sofort rein, kein Anlauf, die Erkenntnis als erster Satz
THREAD X-2 Kontext: Rahmen + konkrete Zahlen, aber NUR Zahlen aus der Meldung (keine erfundenen)
THREAD X-3 Kaskade: Was das Schritt fuer Schritt konkret bedeutet
THREAD X-4 Gruselig: Was daran beunruhigend oder faszinierend ist
THREAD X-5 Konsequenz: Was das fuer echte Menschen heute bedeutet
THREAD X-6 Fazit: Ein Gedanke der nachhallt – endet mit einer persoenlichen Frage an den Leser
Jeder Thread-Teil: mindestens 180, maximal 265 Zeichen. Kurze Antworten sind Fehler.

ERKLAERUNG (die "Scampy-Einordnung" auf der Website): zwei bis drei VOLLSTAENDIGE,
einfache Saetze, 90 bis 200 Zeichen. Stell dir vor, ein Kollege auf Arbeit ohne
KI-Vorwissen fragt dich in der Pause, was das bedeutet - erklaere es ihm so, dass
er es versteht, ohne sich dumm zu fuehlen, und weiss, warum es ihn betrifft (oder
ehrlich: dass es ihn nicht betrifft). Alltagssprache, gern ein Vergleich aus dem
Arbeitsleben, konkrete Zahlen. Keine Spitznamen fuer Laender/Behoerden, kein
Fachjargon, keine dramatische Zuspitzung. Beispiel fuer den Ton: "Die KI schreibt
jetzt Code, den man frueher einem Entwickler fuer 500 Euro am Tag gegeben haette.
Fuer grosse Firmen heisst das sparen, fuer Entwickler heisst das umdenken." KEINE
abgehackten Halbsaetze, kein Satz der mitten im Gedanken aufhoert.

Format – EXAKT so, keine Abweichungen:
{format_block}

News (genau diese {n}, je eine pro Post):
{news_text}"""

    # NEU: Ollama-Modelle an erster Stelle wenn lokal verfügbar
    ollama_available = _detect_ollama_models()
    modell_liste = ollama_available + MODELLE_POSTS

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    for modell in modell_liste:
        if _model_blocked(modell):
            continue
        try:
            # 02.07.26: max_tokens skaliert mit n (war fest 3600 fuer 3 Posts -
            # 5 volle Posts a 8 Segmente waeren sonst mitten im Text abgeschnitten
            # worden; die Vollstaendigkeits-Symptome kennen wir von summarize_news).
            antwort = _call_llm_api(modell, messages, max_tokens=min(1200 * n, 6000), timeout=120)
            if not antwort:
                logger.warning("Posts: %s liefert leeren Content – naechstes Modell", modell)
                continue
            logger.info("Posts OK mit Modell: %s", modell)
            _model_note_ok(modell)
            return antwort
        except HTTPError as e:
            if e.code == 429:
                _model_note_429(modell)
                logger.warning("Posts: %s Rate-Limit (429) – naechstes Modell", modell)
            else:
                logger.warning("Posts: %s fehlgeschlagen: HTTP %s", modell, e.code)
            continue
        except Exception as e:
            logger.warning("Posts: %s fehlgeschlagen: %s", modell, e)
            continue
    logger.error("Posts: Kein Modell verfuegbar – alle Fallbacks erschoepft")
    return "Fehler: Kein Modell verfuegbar"

# -------------------------
# Parsing
# -------------------------
def parse_posts(posts_raw):
    """Parst die LLM-Posts in ein Dict {post_nummer: {...}}.

    Frueher eine Liste in Ausgabe-Reihenfolge: gab das Modell TEASER 2 vor TEASER 1
    aus, verband das spaetere zip() in main() News 1 mit Post 2. Jetzt wird die
    Nummer aus 'TEASER N:' extrahiert und als Schluessel genutzt – Reihenfolge egal.
    """
    lines = posts_raw.strip().splitlines()
    result = {}
    current_idx = None
    current = None
    feld = None  # 27.09.26: letztes Feld - Folgezeilen ohne Marke gehoeren noch dazu

    for line in lines:
        line = line.strip()
        if not line:
            continue
        upper = line.upper()

        m_teaser = re.match(r'TEASER\s+(\d+)\s*:', upper)
        if m_teaser:
            if current is not None and current_idx is not None:
                result[current_idx] = current
            current_idx = int(m_teaser.group(1))
            current = {"teaser": line.split(":", 1)[1].strip(), "thread": [], "erklaerung": ""}
            feld = "teaser"
        elif re.match(r'THREAD\s+\d+-\d+\s*:', upper):
            if current is not None:
                current["thread"].append(line.split(":", 1)[1].strip())
                feld = "thread"
        elif re.match(r'ERKLAERUNG\s+\d+\s*:', upper):
            if current is not None:
                current["erklaerung"] = line.split(":", 1)[1].strip()
                feld = "erklaerung"
        elif current is not None and feld:
            # Modell hat umgebrochen (Probe 27.09.: Teaser nach der Hook-Zeile abgeschnitten)
            if feld == "thread" and current["thread"]:
                current["thread"][-1] = (current["thread"][-1] + " " + line).strip()
            elif feld in ("teaser", "erklaerung"):
                current[feld] = (current[feld] + " " + line).strip()

    if current is not None and current_idx is not None:
        result[current_idx] = current

    return result

# -------------------------
# Telegram – plain text, keine Labels
# Du teilst den Thread selbst ein beim Posten auf X
# -------------------------
def _sanitize_for_telegram(text):
    """Entfernt Zeichen die Telegram HTTP 400 verursachen."""
    # Telegram mag keine ungepaarten < > & Zeichen ohne parse_mode
    # Einfachste Loesung: plain text ohne parse_mode, aber < > & ersetzen
    text = text.replace("&", "und").replace("<", "(").replace(">", ")")
    return text

def _telegram_send_chunk(text, max_retries=3, delay=5):
    text = _sanitize_for_telegram(text)
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode()
    for attempt in range(1, max_retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                resp = json.loads(r.read())
                if resp.get("ok"):
                    logger.info("Telegram: Chunk gesendet (Versuch %d)", attempt)
                    return True
                logger.warning("Telegram API ok=false: %s", resp)
        except Exception as e:
            logger.warning("Telegram Fehler (Versuch %d): %s", attempt, e)
        sleep(delay)
    return False

def _x_intent_url(text):
    """X mit vorbefuelltem Post-Text oeffnen (ein Tap vom Ticker zum Posting)."""
    return "https://x.com/intent/post?text=" + urllib.parse.quote(text or "", safe="")

def _kl_hash_id(link: str) -> str:
    """Portiert klHashId() aus assets/ki-layout.js 1:1 (djb2, base36) - MUSS
    exakt gleich bleiben, sonst passt der hier gebaute Deep-Link nicht mehr
    zur ID, die __kiOpenFromHash() im Frontend erwartet."""
    h = 5381
    for ch in (link or ""):
        h = ((h * 33) ^ ord(ch)) & 0xFFFFFFFF
    if h == 0:
        return "0"
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = []
    while h:
        h, r = divmod(h, 36)
        out.append(digits[r])
    return "".join(reversed(out))

def _deep_link(link: str) -> str:
    """Kurzer, klickbarer Link zur Story auf ki-news.live (#a=<hash>, siehe
    klOpenArticle()/__kiOpenFromHash() in index.html + ki-layout.js). Ist die
    Story inzwischen aus news.json gerollt, findet das Frontend keinen Treffer
    und zeigt einfach die normale Startseite - kein Fehlerzustand, kein
    zusaetzlicher Code hier noetig."""
    return f"https://ki-news.live/#a={_kl_hash_id(link)}" if link else "https://ki-news.live/"

X_MAX_ZEICHEN = 265   # Redaktionsregel (00 Kontext/CLAUDE.md): nicht auf 280 planen
X_LINK_KOSTEN = 23    # X kuerzt jede URL auf t.co: 23 Zeichen, egal wie lang sie ist.
                      # Mit der echten Laenge gerechnet fiel die Ueberschrift bei
                      # ChatGPT Images 2.5 um EIN Zeichen raus (266 statt 259).

def _x_post_text(teaser: str, link: str, titel: str = "") -> str:
    """Text fuer den X-Intent-Button (09.09.26, Daniels Wunsch): das Pflicht-
    Suffix '(via Quelle)' -- das ist NUR ein Qualitaets-Gate-Fingerabdruck fuer
    die Redaktions-Zuordnung (siehe Kommentar bei parse_posts()), kein Text,
    der auf X einen Mehrwert hat -- wird hier durch den Deep-Link zur Story auf
    ki-news.live ersetzt. p['teaser'] selbst bleibt unveraendert (Anzeige in
    Telegram, Post-Cache, Qualitaets-Gate lesen weiter den Original-Teaser).

    Ueberschrift + Leerzeile (10.09.26): Genau das hat Daniel am 10.09. von Hand
    ergaenzt, bevor er einen Vorschlag gepostet hat. Der Teaser allein laesst
    offen, worum es ueberhaupt geht, und schoepft das Limit nicht aus (Beispiel
    ChatGPT Images 2.5: 168 von 265 Zeichen). Passt beides nicht zusammen ins
    Limit, faellt die UEBERSCHRIFT weg und nicht der Teaser: der Teaser ist der
    redigierte Post, sein letzter Satz soll landen (Redaktions-Doktrin 4.6) --
    ein Schnitt mittendrin waere schlechter als gar keine Ueberschrift."""
    # 27.09.26 Kanalregel @ScampyKI: kein Link in Post 1 - der Deep-Link kommt als
    # Antwort (_x_antwort, in der Telegram-Nachricht zum Kopieren). `link` bleibt
    # als Parameter, wird hier aber nicht mehr eingesetzt.
    base = re.sub(r"\s*\(via [^)]*\)\s*$", "", teaser or "").rstrip()
    kopf = (titel or "").strip()
    if not base:
        return kopf
    # Ueberschrift weglassen, wenn der Teaser sie ohnehin wiederholt (10.09.26 an
    # den 9 Live-Posts gesehen: Titel "Google investiert Milliarden in KI-Infra-
    # struktur in Finnland." + Teaser "Google investiert Milliarden in KI-Hardware
    # in Finnland - ..." waere zweimal derselbe Satz gewesen). Schranke: 70 % der
    # Titel-Schlagwoerter stehen schon im Teaser.
    if kopf:
        kw_kopf = _title_keywords(kopf)
        if kw_kopf and len(kw_kopf & _title_keywords(base)) / len(kw_kopf) >= 0.7:
            kopf = ""
    if kopf and len(kopf) + 2 + len(base) <= X_MAX_ZEICHEN:
        return f"{kopf}\n\n{base}"
    return base

# ── X-Tor (27.09.26, Roadmap P3) ────────────────────────────────────────────
# Prueft jeden NEUEN Teaser, bevor er als X-Vorschlag rausgeht: Redaktions-Checkliste
# maschinell + Jev "jede Aussage durch Titel/Zusammenfassung gedeckt?". Sperrt nichts -
# Ergebnis steht in post-cache.json ("tor"), Telegram markiert Verstoesse mit ⚠️, die
# Startseite zeigt bei Verstoss die Zusammenfassung statt des Teasers.
# Messung vor Einfuehrung: 12 von 16 Live-Teasern p >= 0.5 (u. a. "Pixel 8a" statt Googlebook).
X_TOR_JEV_SCHWELLE = 0.5
X_TOR_VERBOTEN = ("revolution", "bahnbrechend", "game-changer", "gamechanger", "disruptiv",
                  "paradigmenwechsel", "verändert die welt", "veraendert die welt",
                  "nie dagewesen", "synergie")
_X_TOR_FRAGE = {
    "type": "noul",
    "instructions": "Enthaelt `post` eine Tatsachenbehauptung (Grund, Ursache, Motiv, Zahl, Folge, "
                    "Bezeichnung des Vorgangs als Fakt), die weder in `titel` noch in "
                    "`zusammenfassung` steht?",
    "criteria": {
        "true": "Ja: `post` stellt etwas als Tatsache dar, das in `titel` und `zusammenfassung` "
                "nirgends vorkommt (auch nicht sinngemaess), z. B. einen Grund, ein Motiv, eine Zahl, "
                "eine Folge oder eine andere Bezeichnung des Vorgangs.",
        "false": "Nein: jede Tatsachenbehauptung in `post` steht so oder sinngemaess schon in "
                 "`titel`/`zusammenfassung`. Einordnung, Meinung, rhetorische Fragen und allgemeine "
                 "Vergleiche zaehlen NICHT als erfunden, solange sie keine neue Tatsache behaupten.",
    },
}


# 02.10.26: X-Tor fragt positiv "Fakten belegt?" statt "etwas erfunden?". Messung an 30 echten
# Teasern (ox-analyse/MESSUNG_021026_Kapiteltexte.md, Abschnitt X-Tor): beide Fragen stoppen
# alle 30 untergeschobenen Fakten, die neue deutlicher (p 0,02-0,06 statt 0,95-0,98); echte
# Teaser laesst die neue 19 von 30 durch statt 11, ein angehaengter Rhetorik-Satz aendert
# nichts. Ergebnis wird als 1 - p(belegt) gespeichert, damit "jev" weiter "Risiko erfunden"
# heisst und Schwelle, Nachbesserung und Telegram-Markierung unveraendert bleiben.
_X_TOR_FRAGE_BELEGT = {
    "type": "noul",
    "instructions": "Sind alle Tatsachenbehauptungen in `post` durch `titel` oder `zusammenfassung` belegt? "
                    "Tatsachen sind Namen, Firmen, Produkte, Zahlen, Daten, Rollen, Ursachen, Motive und Folgen. "
                    "Uebersetzung und Umformulierung sind erlaubt.",
    "criteria": {
        "true": "Jede Tatsache in `post` steht so oder sinngemaess in `titel` oder `zusammenfassung`. "
                "Meinung, Einordnung, Ironie, rhetorische Fragen und Ausrufe ohne neue Tatsache sind erlaubt.",
        "false": "`post` behauptet mindestens eine Tatsache (Name, Zahl, Datum, Grund, Motiv, Folge, "
                 "andere Bezeichnung des Vorgangs), die weder in `titel` noch in `zusammenfassung` steht.",
    },
}


def _x_tor(teaser, titel, zusammenfassung):
    """-> {"ok": bool, "gruende": [...], "jev": p|None}. Jev-Fehler/kein Key = nicht
    geprueft (jev None), zaehlt nicht als Verstoss."""
    text = re.sub(r"\s*\(via [^)]*\)\s*$", "", teaser or "").strip()
    gruende = []
    if len(text) > X_MAX_ZEICHEN:
        gruende.append(f"{len(text)} Zeichen")
    # anti-patterns.md Abschnitt 0: Strich als Pause im Fliesstext -> Punkt. " – " ist dasselbe Muster.
    if "—" in text or " – " in text:
        gruende.append("Gedankenstrich")
    low = text.lower()
    treffer = [w for w in X_TOR_VERBOTEN if w in low]
    if treffer:
        gruende.append("Verbotswort: " + ", ".join(treffer))
    p = None
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if key and text:
        try:
            body = json.dumps({"model": "jev-latest",
                               "state": {"titel": titel or "", "zusammenfassung": (zusammenfassung or "")[:600],
                                         "post": text},
                               "questions": {"belegt": _X_TOR_FRAGE_BELEGT}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + key,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                p = round(1.0 - float(json.loads(r.read())["answers"]["belegt"]["noul"]), 2)
        except Exception as e:
            logger.warning("X-Tor: Jev nicht erreichbar (%s)", e)
    if p is not None and p >= X_TOR_JEV_SCHWELLE:
        gruende.append(f"nicht gedeckt (Jev {p:.2f})")
    return {"ok": not gruende, "gruende": gruende, "jev": p}


def _teaser_nachbessern(teaser, titel, zusammenfassung, quelle):
    """Ein Nachbesserungsversuch fuer einen Teaser, den Jev als nicht gedeckt markiert hat
    (27.09.26: scharfe Hooks erfinden gern Folgen/Wertungen). Gibt neuen Teaser oder ''."""
    text = re.sub(r"\s*\(via [^)]*\)\s*$", "", teaser or "").strip()
    prompt = (
        "Dieser X-Teaser behauptet etwas, das nicht in der Meldung steht:\n"
        f"TEASER: {text}\n\nMeldung:\nTitel: {titel}\nZusammenfassung: {(zusammenfassung or '')[:600]}\n\n"
        "Schreibe ihn neu. Gleicher Biss: Reaktion zuerst, harte Zahl oder Kontrast aus der Meldung, "
        "'..' als Atemzeichen, der letzte Satz landet. Aber JEDE Tatsache, Folge und Wertung muss "
        "aus Titel oder Zusammenfassung stammen. Keine Prognosen ('koennte das Ende sein'), keine "
        "erfundenen Folgen, kein Gedankenstrich. 200 bis 265 Zeichen, eine Zeile. "
        "Antworte NUR mit dem Teaser-Text, ohne Anfuehrungszeichen und ohne (via ...)."
    )
    messages = [{"role": "user", "content": prompt}]
    for modell in MODELLE_POSTS:
        if _model_blocked(modell):
            continue
        try:
            antwort = (_call_llm_api(modell, messages, max_tokens=400, timeout=60) or "").strip()
        except Exception as e:
            logger.warning("X-Tor Nachbesserung: %s fehlgeschlagen: %s", modell, e)
            continue
        antwort = " ".join(antwort.replace("TEASER:", "").split()).strip('"„“ ')
        if antwort:
            return f"{antwort} (via {quelle})" if quelle else antwort
    return ""


X_ANTWORT_TEXT = "Interessiert dich diese Story, dann schau mal hier vorbei:"

def _x_antwort(link: str) -> str:
    """Post 2 (Antwort) mit festem Wortlaut und ki-news.live-Deep-Link (Kanalregel 26.09.26)."""
    return X_ANTWORT_TEXT + "\n" + _deep_link(link)

def _telegram_send_message(text, buttons=None, max_retries=3, delay=5):
    """Einzelnachricht mit HTML-Formatierung + optionalen Inline-Buttons.
    Faellt bei HTML-Parse-Fehlern automatisch auf plain text zurueck."""
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for attempt in range(1, max_retries + 1):
        try:
            data = json.dumps(payload).encode()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                resp = json.loads(r.read())
                if resp.get("ok"):
                    return True
                logger.warning("Telegram API ok=false: %s", resp)
                if "parse" in str(resp.get("description", "")).lower():
                    # HTML-Problem -> naechster Versuch ohne parse_mode
                    payload.pop("parse_mode", None)
                    payload["text"] = _sanitize_for_telegram(text)[:4000]
        except Exception as e:
            logger.warning("Telegram Fehler (Versuch %d): %s", attempt, e)
        sleep(delay)
    return False

def send_telegram_stories(stories, score_map=None, detailliert=False):
    """Eine Nachricht PRO neuer Story: Label + fetter Titel + Teaser +
    Erklaerung, Buttons 'Auf X posten' (Intent-Link) und 'Artikel'.
    detailliert=True (wenige neue Storys, Schwelle beim Aufrufer): Die ERSTE
    Story der Liste (= hoechster Score) bekommt den kompletten Thread-Entwurf
    angehaengt. Vorher (bis 04.07.26) nur bei GENAU 1 neuer Story - dadurch war
    der Analyse-Ausbau bei Nachrichtenflaute praktisch verschwunden."""
    if not TELEGRAM_TOKEN:
        logger.warning("Kein Telegram Token. Ueberspringe Versand.")
        return False
    score_map = score_map or {}

    def esc(t):
        return _html.escape(t or "", quote=False)

    ok_all = True
    for _story_idx, (n, p) in enumerate(stories):
        label = score_map.get(n.get("link", ""), {}).get("label", "")
        teile = [f"{label} <b>{esc(n.get('title', ''))}</b>".strip()]
        if p.get("teaser"):
            teile += ["", esc(p["teaser"])]
        if p.get("erklaerung"):
            teile += ["", f"<i>{esc(p['erklaerung'])}</i>"]
        if detailliert and _story_idx == 0 and p.get("thread"):
            teile += ["", "<b>Thread-Entwurf:</b>"]
            teile += [f"{i}/ {esc(tweet)}" for i, tweet in enumerate(p["thread"], 1)]
        tor = p.get("tor")
        if p.get("teaser") and tor:
            teile += ["", "✅ X-Tor bestanden" if tor.get("ok")
                      else "⚠️ X-Tor: " + esc("; ".join(tor.get("gruende", []))) + " - vor dem Posten pruefen"]
        if p.get("teaser"):
            teile += ["", "Antwort auf deinen X-Post (antippen zum Kopieren):",
                      f"<pre>{esc(_x_antwort(n.get('link', '')))}</pre>"]
        buttons_row = []
        if p.get("teaser"):
            buttons_row.append({"text": "Auf X posten" if not tor or tor.get("ok") else "⚠️ Auf X posten (pruefen)",
                                "url": _x_intent_url(_x_post_text(p["teaser"], n.get("link", ""), n.get("title", "")))})
        if n.get("link"):
            buttons_row.append({"text": "Artikel", "url": n["link"]})
        ok = _telegram_send_message("\n".join(teile), [buttons_row] if buttons_row else None)
        ok_all = ok and ok_all
        sleep(1)  # Telegram-Rate-Limit schonen
    return ok_all

def send_telegram(parsed):
    if not TELEGRAM_TOKEN:
        logger.warning("Kein Telegram Token. Ueberspringe Versand.")
        return False

    teile = ["KI News fuer @ScampyNews24_bot\n"]
    for i, p in enumerate(parsed, 1):
        teile.append(f"--- Post {i} ---")
        teile.append(p["teaser"])
        if p.get("erklaerung"):
            teile.append(f"({p['erklaerung']})")
        teile.append("")

    nachricht = "\n".join(teile).strip()

    chunks = []
    if len(nachricht) <= 4000:
        chunks = [nachricht]
    else:
        current_chunk = ""
        for zeile in teile:
            candidate = (current_chunk + "\n" + zeile).strip()
            if len(candidate) > 4000:
                if current_chunk:
                    chunks.append(current_chunk.strip())
                current_chunk = zeile
            else:
                current_chunk = candidate
        if current_chunk.strip():
            chunks.append(current_chunk.strip())

    success = all(_telegram_send_chunk(chunk) for chunk in chunks)
    if not success:
        logger.error("Telegram: Mindestens ein Chunk fehlgeschlagen.")
    return success

# -------------------------
# HTML
# -------------------------
def create_html(alle_news, parsed, summaries):
    datum = datetime.now(BERLIN).strftime("%d.%m.%Y %H:%M")

    news_html = ""
    for i, n in enumerate(alle_news):
        farbe = SOURCE_COLORS.get(n["source"], "#555")
        summary = summaries.get(i, {})
        title_de = summary.get("title_de", n["title"])
        summary_text = summary.get("summary", "")
        news_html += f'''
        <div class="news-item" onclick="toggleNews(this)">
            <div class="news-header">
                <span class="source-badge" style="background:{farbe}">{n["source"]}</span>
                <span class="news-title">{title_de}</span>
                <span class="news-arrow">&#9662;</span>
            </div>
            <div class="news-expand">
                {f'<p class="news-summary">{summary_text}</p>' if summary_text else ""}
                <a href="{n["link"]}" target="_blank" onclick="event.stopPropagation()">&#8594; Artikel lesen</a>
            </div>
        </div>'''

    posts_html = ""
    for i, p in enumerate(parsed, 1):
        teaser = p["teaser"]
        erklaerung = p.get("erklaerung", "")
        thread = p.get("thread", [])
        zeichen = len(teaser)
        zahl_farbe = "#16a34a" if zeichen <= 265 else "#dc2626"

        quelle_name = ""
        quelle_farbe = "#555"
        if "(via " in teaser:
            try:
                quelle_name = teaser.split("(via ")[-1].rstrip(")").strip()
                quelle_farbe = next(
                    (v for k, v in SOURCE_COLORS.items() if k.lower() in quelle_name.lower()), "#555"
                )
            except Exception:
                quelle_name = ""

        thread_html = ""
        if thread:
            n_parts = len(thread)
            thread_parts_html = ""
            for j, t in enumerate(thread, 1):
                label = THREAD_LABELS[j - 1] if j - 1 < len(THREAD_LABELS) else str(j)
                t_zeichen = len(t)
                t_farbe = "#16a34a" if t_zeichen <= 265 else "#dc2626"
                thread_parts_html += f'''
                <div class="thread-part">
                    <div class="thread-meta">
                        <span class="thread-nr">{j}/{n_parts} {label}</span>
                        <span class="thread-zeichen" style="color:{t_farbe}">{t_zeichen}/265</span>
                    </div>
                    <p class="thread-text" id="thread{i}-{j}">{t}</p>
                    <button class="btn-copy-sm" onclick="copyPost(\'thread{i}-{j}\', this)">Kopieren</button>
                </div>'''

            thread_html = f'''
            <div class="thread-toggle" onclick="toggleThread(this)">&#9658; Thread anzeigen ({n_parts} Teile)</div>
            <div class="thread-section" style="display:none">
                {thread_parts_html}
            </div>'''

        posts_html += f'''
        <div class="post-card">
            <div class="post-meta">
                <span class="post-nr">Post {i}</span>
                <span class="post-zeichen" style="color:{zahl_farbe}">{zeichen}/265</span>
            </div>
            <p class="post-text" id="teaser{i}">{teaser}</p>
            {f'<p class="post-erklaerung">{erklaerung}</p>' if erklaerung else ""}
            {f'<span class="post-quelle" style="background:{quelle_farbe}">{quelle_name}</span>' if quelle_name else ""}
            <div class="post-actions">
                <button class="btn-copy" onclick="copyPost(\'teaser{i}\', this)">Kopieren</button>
                <a href="https://x.com/intent/tweet?text={{}}"
                   onclick="this.href=\'https://x.com/intent/tweet?text=\'+encodeURIComponent(document.getElementById(\'teaser{i}\').textContent)"
                   target="_blank" class="btn-x">Posten</a>
            </div>
            {thread_html}
        </div>'''

    html = f"""<!DOCTYPE html>
<html lang="de">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>KI News Dashboard</title>
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{ font-family: -apple-system, Arial, sans-serif; background: #0a0a0a; color: #e7e9ea; min-height: 100vh; }}
        .header {{ background: #000; border-bottom: 1px solid #2f3336; padding: 14px 24px; display: flex; align-items: center; gap: 12px; position: sticky; top: 0; z-index: 10; }}
        .header h1 {{ color: #1d9bf0; font-size: 18px; font-weight: 700; }}
        .header-stats {{ margin-left: auto; display: flex; gap: 20px; }}
        .stat {{ text-align: center; }}
        .stat-zahl {{ font-size: 18px; font-weight: 700; color: #1d9bf0; }}
        .stat-label {{ font-size: 10px; color: #536471; text-transform: uppercase; letter-spacing: 0.5px; }}
        .datum {{ color: #536471; font-size: 12px; margin-left: 16px; }}
        .layout {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0; max-width: 1200px; margin: 0 auto; min-height: calc(100vh - 57px); }}
        .panel {{ padding: 20px; }}
        .panel-left {{ border-right: 1px solid #2f3336; }}
        .panel-title {{ color: #536471; font-size: 10px; text-transform: uppercase; letter-spacing: 1px; padding-bottom: 12px; border-bottom: 1px solid #2f3336; margin-bottom: 4px; }}
        .news-item {{ border-bottom: 1px solid #1a1a1a; cursor: pointer; transition: background 0.15s; border-radius: 6px; }}
        .news-item:hover {{ background: #111; }}
        .news-item.open {{ background: #111; border: 1px solid #2f3336; margin: 4px 0; }}
        .news-header {{ padding: 12px 8px; display: flex; align-items: flex-start; gap: 8px; }}
        .news-title {{ color: #e7e9ea; font-size: 14px; line-height: 1.4; flex: 1; }}
        .news-arrow {{ color: #536471; font-size: 12px; margin-top: 2px; flex-shrink: 0; transition: transform 0.2s; }}
        .news-item.open .news-arrow {{ transform: rotate(180deg); color: #1d9bf0; }}
        .source-badge {{ color: white; font-size: 9px; font-weight: 700; padding: 2px 6px; border-radius: 10px; white-space: nowrap; margin-top: 2px; flex-shrink: 0; }}
        .news-expand {{ display: none; padding: 0 8px 14px 8px; }}
        .news-item.open .news-expand {{ display: block; }}
        .news-summary {{ font-size: 13px; color: #94a3b8; line-height: 1.5; margin-bottom: 10px; }}
        .news-expand a {{ color: #1d9bf0; font-size: 13px; font-weight: 600; text-decoration: none; }}
        .news-expand a:hover {{ text-decoration: underline; }}
        .post-card {{ background: #111; border: 1px solid #2f3336; border-radius: 14px; padding: 16px; margin: 10px 0; transition: border-color 0.2s; }}
        .post-card:hover {{ border-color: #1d9bf0; }}
        .post-meta {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
        .post-nr {{ color: #1d9bf0; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; }}
        .post-zeichen {{ font-size: 11px; font-weight: 700; }}
        .post-text {{ font-size: 15px; line-height: 1.5; color: #e7e9ea; margin-bottom: 6px; }}
        .post-erklaerung {{ font-size: 12px; color: #536471; margin-bottom: 8px; font-style: italic; }}
        .post-quelle {{ display: inline-block; color: white; font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 10px; margin-bottom: 10px; }}
        .post-actions {{ display: flex; gap: 8px; margin-top: 10px; }}
        .btn-copy, .btn-x {{ padding: 6px 16px; border-radius: 20px; font-size: 13px; font-weight: 700; cursor: pointer; text-decoration: none; display: inline-block; transition: opacity 0.2s; border: none; }}
        .btn-copy {{ background: #2f3336; color: #e7e9ea; }}
        .btn-copy:hover {{ opacity: 0.8; }}
        .btn-x {{ background: #1d9bf0; color: white; }}
        .btn-x:hover {{ opacity: 0.8; }}
        .copied {{ background: #16a34a !important; }}
        .thread-toggle {{ color: #536471; font-size: 12px; cursor: pointer; margin-top: 12px; padding: 8px 0 0 0; border-top: 1px solid #1a1a1a; user-select: none; transition: color 0.2s; }}
        .thread-toggle:hover {{ color: #1d9bf0; }}
        .thread-section {{ margin-top: 8px; }}
        .thread-part {{ background: #0a0a0a; border: 1px solid #1a1a1a; border-radius: 10px; padding: 10px 12px; margin: 6px 0; }}
        .thread-meta {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
        .thread-nr {{ color: #536471; font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; }}
        .thread-zeichen {{ font-size: 10px; font-weight: 700; }}
        .thread-text {{ font-size: 14px; line-height: 1.5; color: #e7e9ea; margin-bottom: 8px; }}
        .btn-copy-sm {{ padding: 4px 12px; border-radius: 20px; font-size: 11px; font-weight: 700; cursor: pointer; background: #1a1a1a; color: #94a3b8; border: 1px solid #2f3336; transition: opacity 0.2s; }}
        .btn-copy-sm:hover {{ opacity: 0.8; }}
        @media (max-width: 700px) {{
            .layout {{ grid-template-columns: 1fr; }}
            .panel-left {{ border-right: none; border-bottom: 1px solid #2f3336; }}
        }}
    </style>
    <script>
        function toggleNews(el) {{ el.classList.toggle('open'); }}
        function toggleThread(btn) {{
            const section = btn.nextElementSibling;
            const isOpen = section.style.display !== 'none';
            section.style.display = isOpen ? 'none' : 'block';
            const n = section.querySelectorAll('.thread-part').length;
            btn.innerHTML = isOpen
                ? '&#9658; Thread anzeigen (' + n + ' Teile)'
                : '&#9660; Thread ausblenden';
        }}
        function copyPost(id, btn) {{
            navigator.clipboard.writeText(document.getElementById(id).textContent);
            const orig = btn.textContent;
            btn.textContent = 'Kopiert';
            btn.classList.add('copied');
            setTimeout(() => {{ btn.textContent = orig; btn.classList.remove('copied'); }}, 2000);
        }}
    </script>
</head>
<body>
    <div class="header">
        <h1>KI News</h1>
        <div class="header-stats">
            <div class="stat"><div class="stat-zahl">{len(alle_news)}</div><div class="stat-label">News</div></div>
            <div class="stat"><div class="stat-zahl">{len(parsed)}</div><div class="stat-label">Posts</div></div>
            <div class="stat"><div class="stat-zahl">{len(set(n['source'] for n in alle_news))}</div><div class="stat-label">Quellen</div></div>
        </div>
        <span class="datum">Stand: {datum}</span>
    </div>
    <div class="layout">
        <div class="panel panel-left">
            <div class="panel-title">Aktuelle KI-News</div>
            {news_html}
        </div>
        <div class="panel panel-right">
            <div class="panel-title">Post-Vorschlaege fuer @ScampyKI</div>
            {posts_html}
        </div>
    </div>
</body>
</html>"""

    proj_dir = Path.home() / "Documents" / "Projekte" / "ki-news"

    if proj_dir.exists():
        # Lokal: nur ki_news.html schreiben – index.html ist die Tailwind-Seite, nie überschreiben
        pfad_lokal = str(proj_dir / "ki_news.html")
        try:
            Path(pfad_lokal).write_text(html, encoding="utf-8")
            logger.info("HTML geschrieben: ki_news.html")
        except Exception as e:
            logger.exception("Fehler beim Schreiben HTML: %s", e)
        return pfad_lokal
    else:
        # GitHub Actions: Posts-HTML als ki_news.html, index.html (Tailwind-Dashboard) NICHT anfassen
        pfad = "ki_news.html"
        try:
            Path(pfad).write_text(html, encoding="utf-8")
            logger.info("HTML geschrieben: %s", pfad)
        except Exception as e:
            logger.exception("Fehler beim Schreiben HTML: %s", e)
        return pfad

# -------------------------
# Entity-Graph (Phase 2, 16.07.26) — kumulativer, unsichtbarer Daten-Step
# -------------------------
def update_entity_graph(base_dir, news_items, link_to_story=None):
    """Schreibt graph.json kumulativ fort: Knoten = kuratierte Entitäten aus
    entities.json, Kanten = Ko-Okkurrenzen zweier Entitäten in Titel+Summary
    desselben Artikels. Zählt über Läufe hinweg weiter (kumulativ), auch wenn
    Artikel längst aus archive.json (10 Tage) herausgealtert sind.

    Vertragsregeln (ki-news-architektur-vertrag):
    - entities.json wird NUR GELESEN — kuratierte Registry, Pflege manuell
      per GitHub-Web-Upload (wie dashboard_config.json). Fehlt sie: Skip + WARN.
    - graph.json hat genau EINEN Schreiber: diese Funktion (Invariante I5).
      GENERIERTE Datei — nie manuell editieren (Invariante I6).
    - Idempotent über "seen"-Delta-State: jeder Artikel-Link wird genau einmal
      gezählt, egal wie oft ein Lauf wiederholt wird. seen wird nach 30 Tagen
      geprunt — ungefährlich, weil archive.json/news.json nur max. 10 Tage
      alte Artikel liefern, ein Link also nie nach >30 Tagen wiederkommt.
    - Fehler blockieren NIE die Pipeline (Invariante I8): nur Log, kein Raise.
    - Unsichtbar: kein SSR, kein Frontend-Bezug, reiner Datenaufbau.

    link_to_story (11.08.2026, erste Live-Nutzung der Shadow-Registry):
    optionale {link: story_id}-Map aus story_registry_shadow.link_to_story_map().
    Wenn vorhanden, wird pro STORY (nicht mehr pro Link) höchstens einmal
    gezählt — verhindert, dass dieselbe reale Meldung über mehrere Quellen-
    Links (Cross-Source-Duplikate, von der Registry erkannt) die Kanten-
    Gewichte künstlich vervielfacht. Fail-safe additiv: fehlt die Map oder
    kennt sie einen Link nicht, verhält sich der Code exakt wie vorher
    (Dedup rein über den Link). Bewusst NUR die Zähllogik hier betroffen —
    kein SSR/Frontend-Bezug, also weiterhin "unsichtbar" im Sinne des
    Vertrags oben; das ist der von Daniel gewünschte erste Schritt (Graph-
    Datenqualität), noch keine sichtbare Graph-Feature auf der Website.
    """
    ENTITY_SEEN_MAX_DAYS = 30
    link_to_story = link_to_story or {}
    try:
        base = Path(base_dir)
        ent_path = base / "entities.json"
        graph_path = base / "graph.json"
        if not ent_path.exists():
            logger.warning("entities.json fehlt - Entity-Graph-Step uebersprungen")
            return
        registry = json.loads(ent_path.read_text(encoding="utf-8")).get("entities", [])
        meta, comp = {}, []   # id -> Registry-Eintrag | Liste (id, kompiliertes Pattern)
        for e in registry:
            try:
                comp.append((e["id"], re.compile("|".join(e["aliasse"]), re.I)))
                meta[e["id"]] = e
            except Exception:
                logger.warning("entities.json: Eintrag %r unbrauchbar, uebersprungen", e.get("id"))
        if not comp:
            logger.warning("entities.json: keine brauchbaren Eintraege - Step uebersprungen")
            return

        # Bestehenden Graph laden (kumulativer Zustand); unlesbar -> Neustart bei 0
        nodes, edges, seen, seen_stories = {}, {}, {}, {}
        if graph_path.exists():
            try:
                g = json.loads(graph_path.read_text(encoding="utf-8"))
                nodes = {n["id"]: n for n in g.get("nodes", []) if n.get("id")}
                edges = {(ed["source"], ed["target"]): ed
                         for ed in g.get("edges", []) if ed.get("source") and ed.get("target")}
                if isinstance(g.get("seen"), dict):
                    seen = g["seen"]
                if isinstance(g.get("seen_stories"), dict):
                    seen_stories = g["seen_stories"]
            except Exception:
                logger.exception("graph.json unlesbar - Graph startet neu bei 0")

        today = datetime.now(BERLIN).strftime("%Y-%m-%d")
        new_articles = 0
        story_dupes_skipped = 0
        for it in news_items:
            link = it.get("link")
            if not link or link in seen:
                continue
            seen[link] = today
            sid = link_to_story.get(link)
            if sid:
                if sid in seen_stories:
                    # Eine andere Quelle derselben Registry-Story hat diese
                    # Entitaeten in einem frueheren Lauf schon gezaehlt.
                    story_dupes_skipped += 1
                    continue
                seen_stories[sid] = today
            text = f"{it.get('title', '')} {it.get('summary', '')}"
            found = [eid for eid, pat in comp if pat.search(text)]
            if not found:
                continue
            new_articles += 1
            for eid in found:
                n = nodes.get(eid)
                if n is None:
                    n = {"id": eid, "count": 0, "first_seen": today}
                    nodes[eid] = n
                # typ/gehoert_zu bei jedem Lauf aus der Registry auffrischen,
                # damit Kuratierungs-Aenderungen in entities.json durchschlagen
                n["typ"] = meta[eid].get("typ")
                n["gehoert_zu"] = meta[eid].get("gehoert_zu")
                n["count"] = int(n.get("count", 0)) + 1
                n["last_seen"] = today
            for i, a in enumerate(found):
                for b in found[i + 1:]:
                    key = tuple(sorted((a, b)))
                    ed = edges.get(key)
                    if ed is None:
                        ed = {"source": key[0], "target": key[1], "count": 0, "first_seen": today}
                        edges[key] = ed
                    ed["count"] = int(ed.get("count", 0)) + 1
                    ed["last_seen"] = today

        # seen-Delta-State prunen (Datei waechst sonst unbegrenzt)
        seen = {k: v for k, v in seen.items() if _days_since(v) <= ENTITY_SEEN_MAX_DAYS}
        seen_stories = {k: v for k, v in seen_stories.items() if _days_since(v) <= ENTITY_SEEN_MAX_DAYS}

        out = {
            "_hinweis": "GENERIERT von ki_news.py (update_entity_graph) - NICHT manuell editieren. Kuratierung laeuft ueber entities.json.",
            "stand": datetime.now(BERLIN).strftime("%Y-%m-%d %H:%M"),
            "nodes": sorted(nodes.values(), key=lambda n: -int(n.get("count", 0))),
            "edges": sorted(edges.values(), key=lambda e: -int(e.get("count", 0))),
            "seen": seen,
            "seen_stories": seen_stories,
        }
        graph_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("graph.json aktualisiert: %d Knoten, %d Kanten (+%d neue Artikel mit Entitaeten, "
                    "%d Cross-Source-Duplikate per Story-Registry uebersprungen)",
                    len(nodes), len(edges), new_articles, story_dupes_skipped)
    except Exception as e:
        logger.exception("Entity-Graph-Step fehlgeschlagen (Pipeline laeuft weiter): %s", e)


# ── Linien-Dossiers (27.09.26) ──────────────────────────────────────────────
# Aus jeder Linie (Entwicklungskette, s. themenkette_shadow.linien_fuer_anzeige)
# mit mindestens 3 Ereignissen wird eine automatische Dossier-Zusammenfassung:
# Titel + "worum"-Absatz per LLM, Ausreisser-Ereignisse per Jev abgesetzt.
# Fail-open: jeder Fehler laesst die betroffene Linie einfach ohne "dossier".
LINIEN_DOSSIER_AKTIV = True
# 30.09.26: war 8. news.json 30.09. 07:10 hatte 12 Linien - genau die 4 kleinsten
# (je 3 Ereignisse, u. a. Papst Leo/Nvidia 6206552f) bekamen nie ein Dossier.
# Aus dem Cache kostet ein Dossier nichts, das LLM-Budget unten deckelt weiterhin.
LINIEN_DOSSIER_MAX_LINIEN = 16
LINIEN_DOSSIER_MAX_LLM = 12
LINIEN_DOSSIER_MAX_JEV = 160  # Probe 27.09.: 40 reichten fuer 6 von 8 Linien; 02.10.: satzweise (~4 je Einleitung)
DOSSIER_SATZWEISE = True      # 02.10.26: Einleitung satzweise mit Jev "belegt?" pruefen
LINIEN_DOSSIER_MAX_SEKUNDEN = 150

_LINIE_DOSSIER_FRAGE = {
    "type": "noul",
    "instructions": "Gehoert `meldung` inhaltlich zum Kern des Themas `thema`?",
    "criteria": {
        "true": "Ja: `meldung` behandelt denselben Vorgang/Themenkomplex wie `thema` - "
                "gleiche Firma/Angelegenheit im selben Zusammenhang, auch wenn ein neuer "
                "Aspekt oder eine neue Folge dazukommt.",
        "false": "Nein: `meldung` geht um etwas anderes (andere Firma, andere Personalie, "
                 "ein Vorgang, der nur zufaellig aehnliche Stichworte teilt), auch wenn sie "
                 "im selben Lauf/derselben Linie aufgetaucht ist.",
    },
}


def _linie_dossier_llm(ereignisse):
    """Ein LLM-Aufruf: chronologische Ereignisliste -> {"titel","worum"} oder None.
    Wirft nichts nach aussen - Aufrufer faengt ab und zaehlt den Versuch."""
    chrono = sorted(ereignisse, key=lambda e: e.get("d", ""))
    zeilen = []
    for e in chrono:
        z = (e.get("z") or "").strip()
        zeile = f"- {e.get('d','')} ({e.get('q','')}): {e.get('t','')}"
        if z:
            zeile += f" -- {z}"
        zeilen.append(zeile)
    prompt = (
        "Hier ist eine chronologische Liste von Meldungen zum selben Thema:\n\n"
        + "\n".join(zeilen) +
        "\n\nSchreibe daraus:\n"
        "1. \"titel\": ein sachlicher Titel, max. 60 Zeichen, benennt das Thema, kein Clickbait.\n"
        "2. \"worum\": 2 bis 4 Saetze, max. 400 Zeichen - was ist passiert und was verbindet "
        "die Ereignisse. Der letzte Satz ist eine Tatsache aus der Liste, keine Floskel. Verboten: "
        "\"wirft Fragen auf\", \"zeigt, wie\", \"bleibt abzuwarten\", \"unterstreicht\", \"verdeutlicht\". "
        "Melden mehrere Quellen dieselbe Tatsache, nenne sie nur einmal.\n\n"
        "HAUPTREGEL: nur Tatsachen, die in den Zeilen oben stehen. Keine Gruende, Folgen, "
        "Zahlen oder Wertungen erfinden, die dort nicht stehen. Kein Gedankenstrich (- oder --) "
        "als Satzpause. Personen nur mit Rolle nennen, wenn die Rolle oben steht. Deutsch.\n"
        "Antworte NUR mit einem JSON-Objekt: {\"titel\": \"...\", \"worum\": \"...\"}"
    )
    messages = [{"role": "user", "content": prompt}]
    for modell in MODELLE_POSTS:
        if _model_blocked(modell):
            continue
        try:
            antwort = _call_llm_api(modell, messages, max_tokens=700, timeout=90)
        except Exception as e:
            logger.info("Linien-Dossier: %s fehlgeschlagen (%s)", modell, e.__class__.__name__)
            continue
        if not antwort:
            continue
        m = re.search(r"\{.*\}", antwort, re.S)
        if not m:
            continue
        try:
            daten = json.loads(m.group(0))
        except Exception:
            continue
        titel = _kuerzen_wortgrenze(str(daten.get("titel", "")).strip(), 80)
        worum = _kuerzen_satz(str(daten.get("worum", "")).strip(), 480)
        if titel and worum:
            return {"titel": titel, "worum": worum}
    return None


_KUERZ_ENDWOERTER = {"und", "oder", "sowie", "mit", "für", "fuer", "von", "der", "die", "das",
                     "den", "dem", "des", "bei", "in", "im", "zu", "zur", "zum", "auf", "als", "an"}


def _kuerzen_wortgrenze(text, maxlen):
    """Kuerzt an Wortgrenze statt mitten im Wort (LLM haelt Laengenvorgaben nicht immer ein).
    27.09.26: kein Ende auf "und"/"mit"/Artikel (Probe: "... Sicherheitsluecken und")."""
    if len(text) <= maxlen:
        return text
    woerter = text[:maxlen].rsplit(" ", 1)[0].rstrip(" ,.;:-").split(" ")
    while len(woerter) > 1 and woerter[-1].lower().strip(",.;:") in _KUERZ_ENDWOERTER:
        woerter.pop()
    return " ".join(woerter).rstrip(" ,.;:-")


def _kuerzen_satz(text, maxlen):
    """Kuerzt am letzten Satzende vor maxlen (Fliesstext soll nicht mitten im Satz enden)."""
    if len(text) <= maxlen:
        return text
    kurz = text[:maxlen]
    ende = max(kurz.rfind(". "), kurz.rfind("! "), kurz.rfind("? "), kurz.rfind(".") if kurz.endswith(".") else -1)
    if ende >= maxlen * 0.4:
        return kurz[:ende + 1].strip()
    return _kuerzen_wortgrenze(text, maxlen) + "."


def _linien_dossiers(linien, post_cache):
    """Erzeugt fuer die groessten Linien (>= 3 Ereignisse, max. LINIEN_DOSSIER_MAX_LINIEN
    je Lauf) automatische Dossiers: Titel, Kurztext, Ausreisser-Ereignisse ("abseits"),
    Jev-Deckung. Schreibt linien[id]["dossier"] und cached in post_cache unter
    "linie:<id>". Fail-open: Fehler pro Linie -> diese Linie bleibt ohne "dossier",
    nie eine Exception nach aussen. Budget: max. LINIEN_DOSSIER_MAX_LLM LLM-Aufrufe,
    max. LINIEN_DOSSIER_MAX_JEV Jev-Aufrufe, max. LINIEN_DOSSIER_MAX_SEKUNDEN Sekunden."""
    if not LINIEN_DOSSIER_AKTIV or not linien:
        return
    import time as _time
    start = _time.time()
    llm_aufrufe = [0]
    jev_aufrufe = [0]
    neu = 0
    aus_cache = 0
    ereignisse_abseits = 0
    heute = datetime.now(BERLIN).strftime("%Y-%m-%d")
    tsk = os.environ.get("TYPESAFE_API_KEY", "").strip()

    def budget_frei():
        return (_time.time() - start < LINIEN_DOSSIER_MAX_SEKUNDEN
                and llm_aufrufe[0] < LINIEN_DOSSIER_MAX_LLM
                and jev_aufrufe[0] < LINIEN_DOSSIER_MAX_JEV)

    def jev_kern(thema_titel, thema_worum, ereignis):
        """p < 0.35 -> Ereignis gilt als Ausreisser ("abseits"). Kein Key/Fehler -> None
        (zaehlt nicht als Ausreisser)."""
        if not tsk or jev_aufrufe[0] >= LINIEN_DOSSIER_MAX_JEV:
            return None
        jev_aufrufe[0] += 1
        try:
            state = {"thema": (thema_titel + ". " + thema_worum)[:1800],
                     "meldung": (ereignis.get("t", "") + ". " + (ereignis.get("z") or ""))[:1200]}
            body = json.dumps({"model": "jev-latest", "state": state,
                               "questions": {"kern": _LINIE_DOSSIER_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["kern"]["noul"]), 2)
        except Exception as e:
            logger.info("Linien-Dossier Jev: Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
            return None

    def jev_satz_belegt(titel, zsm, satz):
        """02.10.26: p(Satz steht in den Ereignissen), Frage wie bei den Kapiteln."""
        if not tsk or jev_aufrufe[0] >= LINIEN_DOSSIER_MAX_JEV:
            return None
        jev_aufrufe[0] += 1
        try:
            body = json.dumps({"model": "jev-latest",
                               "state": {"titel": titel, "stoff": zsm, "satz": satz},
                               "questions": {"belegt": _KAPITEL_BELEGT_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["belegt"]["noul"]), 2)
        except Exception as e:
            logger.info("Linien-Dossier Jev (Satz): Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
            return None

    def jev_deckung(titel, worum, ereignisse):
        if not tsk or jev_aufrufe[0] >= LINIEN_DOSSIER_MAX_JEV:
            return None
        jev_aufrufe[0] += 1
        try:
            # 30.09.26: vorher nur die "z"-Texte, bei 1800 Zeichen abgeschnitten. Folge:
            # Titel, Datum und alles ab Ereignis ~6 fehlten dem Pruefer -> 3 von 8 Einleitungen
            # verworfen (Muse: "500.000 Nutzer" stand nur im Titel; OpenAI-Agenten: 12 Ereignisse).
            zsm = _linien_stofftext(ereignisse, 2400)
            body = json.dumps({"model": "jev-latest",
                               "state": {"titel": titel, "zusammenfassung": zsm, "post": worum},
                               "questions": {"erfunden": _X_TOR_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["erfunden"]["noul"]), 2)
        except Exception as e:
            logger.info("Linien-Dossier Jev (Deckung): Aufruf fehlgeschlagen (%s)", e.__class__.__name__)
            return None

    kandidaten = [(lid, l) for lid, l in linien.items() if len(l.get("e", [])) >= 3]
    kandidaten.sort(key=lambda x: len(x[1].get("e", [])), reverse=True)
    kandidaten = kandidaten[:LINIEN_DOSSIER_MAX_LINIEN]

    for lid, linie in kandidaten:
        if not budget_frei():
            break
        try:
            ereignisse = linie.get("e", [])
            sig = ",".join(sorted(e.get("k", "") for e in ereignisse))
            cache_key = "linie:" + lid
            cached = post_cache.get(cache_key)
            # 30.09.26: verworfene Einleitungen aus der Zeit vor dem Pruefer-Fix (ohne "v")
            # einmal neu erzeugen, gedeckte bleiben aus dem Cache.
            if cached and cached.get("sig") == sig and (cached.get("worum_ok") or cached.get("v") == 3):  # 02.10.26 v3: verworfene Einleitungen einmal satzweise neu pruefen
                linie["dossier"] = {"titel": cached.get("titel", ""),
                                     "worum": cached.get("worum", "") if cached.get("worum_ok") else "",
                                     "abseits": cached.get("abseits", []),
                                     "jev": cached.get("jev")}
                aus_cache += 1
                continue

            if llm_aufrufe[0] >= LINIEN_DOSSIER_MAX_LLM or not budget_frei():
                continue
            llm_aufrufe[0] += 1
            erg = _linie_dossier_llm(ereignisse)
            if not erg:
                continue
            titel, worum = erg["titel"], erg["worum"]

            # Ausreisser-Pruefung je Ereignis
            abseits_keys = []
            behalten = list(ereignisse)
            if tsk:
                for e in ereignisse:
                    if not budget_frei():
                        break
                    p = jev_kern(titel, worum, e)
                    if p is not None and p < 0.35:
                        abseits_keys.append(e.get("k", ""))
                behalten = [e for e in ereignisse if e.get("k", "") not in abseits_keys]

            # Bei Ausreissern und genug verbleibenden Ereignissen: Titel/Text einmal neu
            if abseits_keys and len(behalten) >= 3 and budget_frei() and llm_aufrufe[0] < LINIEN_DOSSIER_MAX_LLM:
                llm_aufrufe[0] += 1
                erg2 = _linie_dossier_llm(behalten)
                if erg2:
                    titel, worum = erg2["titel"], erg2["worum"]
            ereignisse_abseits += len(abseits_keys)

            # 02.10.26: satzweise wie die Kapitel statt "erfunden?" ueber den ganzen Text.
            # Messung (11 Live-Dossiers, ox-analyse/MESSUNG_021026_Kapiteltexte.md): die alte
            # Frage verwarf 2 Einleitungen ganz wegen je eines Satzes und liess eine
            # untergeschobene Zahl durch (0,46); satzweise lagen alle untergeschobenen Fakten
            # bei 0,01-0,39. Kill-Switch: DOSSIER_SATZWEISE = False -> alte Pruefung.
            if DOSSIER_SATZWEISE:
                zsm = _linien_stofftext(behalten, 2400)
                ok_saetze, ps = [], []
                for satz in _saetze(worum):
                    if any(w in satz.lower() for w in X_TOR_VERBOTEN):
                        ps.append(0.0)
                        continue
                    p_s = jev_satz_belegt(titel, zsm, satz)
                    ps.append(p_s)
                    if p_s is not None and p_s >= KAPITEL_SATZ_SCHWELLE:
                        ok_saetze.append(satz)
                worum_neu = " ".join(ok_saetze)
                worum_ok = len(ok_saetze) >= 2 and len(worum_neu) >= 80
                if worum_ok:
                    worum = worum_neu
                # "jev" bleibt ein Risiko-Wert (hoch = schlecht) wie bisher
                jev_p = round(1.0 - min((x for x in ps if x is not None), default=0.0), 2) if ps else None
            else:
                jev_p = jev_deckung(titel, worum, behalten)
                worum_ok = jev_p is not None and jev_p < X_TOR_JEV_SCHWELLE

            post_cache[cache_key] = {"sig": sig, "titel": titel, "worum": worum,
                                     "worum_ok": worum_ok, "jev": jev_p, "v": 3,
                                     "abseits": abseits_keys, "generated_at": heute}
            linie["dossier"] = {"titel": titel, "worum": worum if worum_ok else "",
                                "abseits": abseits_keys, "jev": jev_p}
            neu += 1
        except Exception as e:
            logger.warning("Linien-Dossier: Linie %s uebersprungen (%s)", lid, e)
            continue

    logger.info("Dossiers: %d neu, %d aus Cache, %d Ereignisse abseits", neu, aus_cache, ereignisse_abseits)


def _linien_stofftext(ereignisse, maxlen):
    """Chronologische Zeilen "Datum (Quelle): Titel. Zusammenfassung" fuer Pruefer/Prompts.
    Passt es nicht in maxlen, wird jede Zusammenfassung auf ihren ersten Satz gekuerzt,
    statt hinten ganze Ereignisse abzuschneiden."""
    chrono = sorted(ereignisse, key=lambda e: e.get("d", ""))

    def zeilen(kurz):
        out = []
        for e in chrono:
            z = (e.get("z") or "").strip()
            if kurz and z:
                m = re.match(r"(.+?[.!?])(\s|$)", z)
                z = m.group(1) if m else z
            out.append(f"{e.get('d','')} ({e.get('q','')}): {(e.get('t') or '').strip()} {z}".strip())
        return "\n".join(out)

    text = zeilen(False)
    if len(text) > maxlen:
        text = zeilen(True)
    return text[:maxlen]


# ── Reportage-Kapitel (30.09.26) ────────────────────────────────────────────
# Je Linien-Ereignis ein Kapiteltext "kx" (2-4 Saetze Hintergrund) und ein Kapitelbild
# "b". Der Text entsteht NUR aus Stoff, den die Pipeline wirklich hat: Feed-Anriss,
# Meldungen anderer Quellen derselben Story (story_id), Artikeltext (Volltext-Abruf
# ueber die Verlagsadresse). Anriss und Volltext gibt es nur im Lauf, in dem das
# Ereignis frisch ist - deshalb Cache je Ereignis ("kapitel:<k>"), nicht je Linie.
# Ohne genug Stoff kein Text (die Seite zeigt dann nur die Kurzmeldung). Gezeigt wird
# ein Text nur, wenn Jev ihn als gedeckt einstuft UND jede Zahl darin im Stoff steht.
# Fail-open wie die Dossiers. Kill-Switch: LINIEN_KAPITEL_AKTIV = False.
LINIEN_KAPITEL_AKTIV = True
LINIEN_KAPITEL_MAX_LLM = 8          # ein Aufruf je Linie (alle neuen Ereignisse zusammen)
LINIEN_KAPITEL_MAX_JEV = 160         # 02.10.26: je Satz eine Frage (belegt?) + je Kapitel eine (beim Ereignis?)
LINIEN_KAPITEL_MAX_VOLLTEXT = 6     # HTTP-Abrufe je Lauf, je max. 12 s
LINIEN_KAPITEL_MAX_SEKUNDEN = 180
LINIEN_KAPITEL_MIN_STOFF = 160      # Zeichen Stoff ueber die Kurzmeldung hinaus
LINIEN_KAPITEL_JE_AUFRUF = 6


# 02.10.26: Kapiteltexte satzweise pruefen statt ganz verwerfen. Die bisherige Frage
# (_X_TOR_FRAGE "erfunden?" ueber den ganzen Text) streute bei langem englischem Artikeltext
# von 0,11 bis 0,98 ohne Muster: 51 von 79 Kapiteln verworfen, auch reine Faktentexte.
# Messung (ox-analyse/MESSUNG_021026_Kapiteltexte.md, 16 Kapitel, 50 echte Saetze,
# 16 angehaengte Wertungen, 8 falsch eingesetzte Fakten): diese Frage gibt echten Saetzen
# 0,80-0,99, Wertungen 0,02-0,21, falschen Fakten 0,01-0,02. Schwelle 0,5.
_KAPITEL_BELEGT_FRAGE = {
    "type": "noul",
    "instructions": "Steht die Aussage von `satz` im `stoff` (Titel, Anriss oder Artikeltext, auch auf "
                    "Englisch)? Uebersetzung, Umformulierung und Kuerzung sind erlaubt.",
    "criteria": {
        "true": "Jede Tatsache in `satz` (Namen, Zahlen, Daten, Zitate, Ablaeufe) findet sich so oder "
                "sinngemaess im `stoff`.",
        "false": "`satz` enthaelt mindestens eine Tatsache, Folge, Absicht, Strategie, Bedeutung oder "
                 "Wertung, die im `stoff` nicht vorkommt.",
    },
}
# 02.10.26 abends 0,5 -> 0,6: erster Live-Lauf liess einen Satz mit 0,51 durch ("Nachdem bisherige
# Versuche ... gescheitert sind ..."). Echte Saetze lagen in der Messung bei >= 0,80.
KAPITEL_SATZ_SCHWELLE = 0.6


def _saetze(text):
    """Satzweise teilen, ohne an "9. November" oder "Björn R." zu brechen."""
    teile = re.split(r"(?<=[.!?“\"])\s+(?=[A-ZÄÖÜ„\"])", (text or "").strip())
    out = []
    for t in teile:
        if out and re.search(r"(\b\d{1,2}|\b[A-ZÄÖÜ])\.$", out[-1]):
            out[-1] += " " + t
        else:
            out.append(t)
    return [t for t in out if t]


def _zahlen_gedeckt(text, stoff):
    """Jede Zahl im Text muss (ohne Tausender-/Dezimalzeichen) auch im Stoff stehen."""
    norm_stoff = re.sub(r"(?<=\d)[.,](?=\d)", "", stoff)
    for z in re.findall(r"\d+(?:[.,]\d+)*", text):
        if re.sub(r"[.,]", "", z) not in norm_stoff:
            return False
    return True


def _linien_kapitel(linien, post_cache, news_list, archiv, feed_texte):
    """Setzt e["kx"] (Kapiteltext) und e["b"] (Bild) an den Linien-Ereignissen.
    Nie eine Exception nach aussen."""
    if not LINIEN_KAPITEL_AKTIV or not linien:
        return
    import time as _time
    start = _time.time()
    heute = datetime.now(BERLIN).strftime("%Y-%m-%d")
    tsk = os.environ.get("TYPESAFE_API_KEY", "").strip()
    zaehler = {"llm": 0, "jev": 0, "volltext": 0, "neu": 0, "cache": 0, "ohne_stoff": 0,
               "verworfen": 0, "bilder": 0}

    alle = [a for a in (archiv or []) if isinstance(a, dict)] + [n for n in news_list if isinstance(n, dict)]
    per_link = {}
    for a in alle:                      # news_list zuletzt -> frischer Stand gewinnt
        if a.get("link"):
            per_link[a["link"]] = a
    # Andere Quellen zum selben Ereignis: NICHT per story_id - die ist nur eine Lauf-Nummer
    # ("s000"), im Archiv teilen sich so Muse, AMD/World Labs und OpenAI-Hacks eine Kennung
    # (Messung 30.09.). Stattdessen: +-2 Tage und mind. 2 gemeinsame Kernwoerter im Titel.
    _stop = {"nach", "wegen", "einer", "einem", "eines", "neue", "neuen", "neuer", "seine", "ihre",
             "gegen", "sagt", "sagte", "laut", "ueber", "über", "wird", "werden", "haben", "hat"}

    def kernwoerter(titel):
        return {w for w in re.findall(r"[a-zäöüß0-9][a-zäöüß0-9\-]{3,}", (titel or "").lower())
                if w not in _stop}

    def tage(a, b):
        try:
            return abs((datetime.strptime(a[:10], "%Y-%m-%d") - datetime.strptime(b[:10], "%Y-%m-%d")).days)
        except Exception:
            return 99

    kandidaten_quellen = [(a, kernwoerter(a.get("title"))) for a in per_link.values() if a.get("title")]

    def geschwister(e):
        kw = kernwoerter(e.get("t"))
        if len(kw) < 2:
            return []
        out = []
        for a, akw in kandidaten_quellen:
            if a.get("link") == e.get("l") or tage(a.get("first_seen") or a.get("date") or "", e.get("d", "")) > 2:
                continue
            if len(kw & akw) >= 2:
                out.append((len(kw & akw), a))
        out.sort(key=lambda x: -x[0])
        return [a for _, a in out[:4]]

    def bild(eintrag):
        if not eintrag:
            return ""
        for feld in ("image_local_gross", "image_local", "image"):
            wert = eintrag.get(feld) or ""
            if isinstance(wert, str) and wert.startswith("https://"):
                return wert
        return ""

    def zeit_frei():
        return _time.time() - start < LINIEN_KAPITEL_MAX_SEKUNDEN

    def stoff_fuer(e):
        eigen = per_link.get(e.get("l", "")) or {}
        teile = []
        anriss = feed_texte.get(e.get("l", ""), "")
        if anriss:
            teile.append("Anriss des Verlags: " + anriss)
        for s in geschwister(e):
            t = f"{s.get('source','')}: {s.get('title','')}. {s.get('summary','')}".strip()
            if t and t not in teile:
                teile.append("Andere Quelle, " + t)
        volltext = "" if eigen.get("paywalled") else (eigen.get("full_text") or "")
        if not volltext and zaehler["volltext"] < LINIEN_KAPITEL_MAX_VOLLTEXT and zeit_frei():
            ziel = eigen.get("link_verlag") or e.get("l", "")
            if ziel and "news.google.com" not in ziel and not _ist_gesperrt(ziel):
                zaehler["volltext"] += 1
                try:
                    txt, pw = fetch_full_text(ziel)
                    volltext = "" if pw else txt
                except Exception:
                    volltext = ""
        if volltext:
            teile.append("Artikeltext: " + volltext[:2500])
        return "\n".join(teile)

    def jev_gedeckt(titel, stoff, text):
        if not tsk or zaehler["jev"] >= LINIEN_KAPITEL_MAX_JEV:
            return None
        zaehler["jev"] += 1
        try:
            body = json.dumps({"model": "jev-latest",
                               "state": {"titel": titel[:300], "zusammenfassung": stoff[:2400], "post": text},
                               "questions": {"erfunden": _X_TOR_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["erfunden"]["noul"]), 2)
        except Exception as ex:
            logger.info("Linien-Kapitel Jev: Aufruf fehlgeschlagen (%s)", ex.__class__.__name__)
            return None

    def jev_satz_belegt(titel, stoff, satz):
        """p(Satz steht im Stoff) mit _KAPITEL_BELEGT_FRAGE, None bei Fehler/Budget."""
        if not tsk or zaehler["jev"] >= LINIEN_KAPITEL_MAX_JEV:
            return None
        zaehler["jev"] += 1
        try:
            body = json.dumps({"model": "jev-latest",
                               "state": {"titel": titel[:300], "stoff": stoff[:2400], "satz": satz},
                               "questions": {"belegt": _KAPITEL_BELEGT_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["belegt"]["noul"]), 2)
        except Exception as ex:
            logger.info("Linien-Kapitel Jev (Satz): Aufruf fehlgeschlagen (%s)", ex.__class__.__name__)
            return None

    def jev_beim_thema(ereignis_text, text):
        """p(Kapiteltext behandelt denselben Vorgang wie das Ereignis), Frage wie bei den Dossiers."""
        if not tsk or zaehler["jev"] >= LINIEN_KAPITEL_MAX_JEV:
            return None
        zaehler["jev"] += 1
        try:
            body = json.dumps({"model": "jev-latest",
                               "state": {"thema": ereignis_text[:1200], "meldung": text[:1200]},
                               "questions": {"kern": _LINIE_DOSSIER_FRAGE}}).encode("utf-8")
            req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                         headers={"Authorization": "Bearer " + tsk,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return round(float(json.loads(r.read())["answers"]["kern"]["noul"]), 2)
        except Exception as ex:
            logger.info("Linien-Kapitel Jev (Thema): Aufruf fehlgeschlagen (%s)", ex.__class__.__name__)
            return None

    def llm_kapitel(thema, offen):
        bloecke = []
        for e, stoff in offen:
            bloecke.append(f"### Ereignis {e.get('k','')}\nDatum: {e.get('d','')}\nKurzmeldung: "
                           f"{e.get('t','')} {(e.get('z') or '')}\nSTOFF:\n{stoff[:1800]}")
        prompt = (
            f"Du schreibst Kapiteltexte fuer ein Dossier zum Thema \"{thema}\". Zu jedem Ereignis "
            "gibt es eine Kurzmeldung (steht schon auf der Seite) und STOFF (Anriss des Verlags, "
            "Meldungen anderer Quellen, Artikeltext, teils Englisch).\n\n" + "\n\n".join(bloecke) +
            "\n\nSchreibe je Ereignis 2 bis 4 Saetze auf Deutsch, max. 450 Zeichen, mit dem, was der "
            "STOFF ueber die Kurzmeldung hinaus hergibt: wer genau beteiligt ist, Zahlen, was vorher "
            "geschah, was Beteiligte sagen. Die Kurzmeldung nicht wiederholen.\n"
            "Nur STOFF verwenden, der GENAU DIESES Ereignis betrifft. Steht im STOFF etwas zu einer "
            "anderen Firma, einem anderen Produkt oder Vorgang (Artikelseiten enthalten oft Links "
            "und Randmeldungen), dann ignorieren. Keine Ereignisse miteinander verknuepfen.\n"
            "HAUPTREGEL: nur Tatsachen aus STOFF oder Kurzmeldung. Kein Allgemeinwissen ergaenzen, "
            "keine Gruende, Folgen, Motive, Zahlen oder Wertungen erfinden. Gibt der STOFF nichts "
            "Neues her, schreibe \"\" fuer dieses Ereignis.\n"
            "Personen beim ersten Nennen mit Rolle, aber nur wenn die Rolle im STOFF steht. Ein Zitat "
            "nur, wenn es im STOFF woertlich steht, dann uebersetzt in „...“ mit Sprecher. Kein "
            "Gedankenstrich als Satzpause, kein Semikolon. Verboten: \"wirft Fragen auf\", "
            "\"zeigt, wie\", \"bleibt abzuwarten\", \"unterstreicht\", \"verdeutlicht\", \"spannend\".\n"
            "Antworte NUR mit einem JSON-Objekt {\"<Ereignis-Kennung>\": \"Text\", ...}."
        )
        messages = [{"role": "user", "content": prompt}]
        for modell in MODELLE_POSTS:
            if _model_blocked(modell):
                continue
            try:
                antwort = _call_llm_api(modell, messages, max_tokens=1600, timeout=90)
            except Exception as ex:
                logger.info("Linien-Kapitel: %s fehlgeschlagen (%s)", modell, ex.__class__.__name__)
                continue
            m = re.search(r"\{.*\}", antwort or "", re.S)
            if not m:
                continue
            try:
                daten = json.loads(m.group(0))
            except Exception:
                continue
            if isinstance(daten, dict):
                return {str(k): str(v or "").strip() for k, v in daten.items()}
        return None

    for lid, linie in linien.items():
        try:
            ereignisse = linie.get("e", [])
            offen = []
            for e in ereignisse:
                eigen = per_link.get(e.get("l", ""))
                b = bild(eigen)
                if not b:
                    for s in geschwister(e):
                        b = bild(s)
                        if b:
                            break
                if b:
                    e["b"] = b
                    zaehler["bilder"] += 1
                k = e.get("k", "")
                if not k:
                    continue
                c = post_cache.get("kapitel:" + k)
                if c and (c.get("ok") or not c.get("offen")):
                    if c.get("ok") and c.get("kx"):
                        e["kx"] = c["kx"]
                    zaehler["cache"] += 1
                    continue
                if not zeit_frei():
                    continue
                stoff = stoff_fuer(e)
                if len(stoff) < LINIEN_KAPITEL_MIN_STOFF:
                    # Stoff kommt vielleicht noch (andere Quelle, Volltext im naechsten Lauf):
                    # "offen" markieren, solange das Ereignis frisch ist.
                    post_cache["kapitel:" + k] = {"kx": "", "ok": False, "stoff": len(stoff),
                                                  "offen": e.get("d", "") >= heute, "generated_at": heute}
                    zaehler["ohne_stoff"] += 1
                    continue
                offen.append((e, stoff))

            thema = (linie.get("dossier") or {}).get("titel") or (ereignisse[0].get("t", "") if ereignisse else "")
            while offen and zaehler["llm"] < LINIEN_KAPITEL_MAX_LLM and zeit_frei():
                paket, offen = offen[:LINIEN_KAPITEL_JE_AUFRUF], offen[LINIEN_KAPITEL_JE_AUFRUF:]
                zaehler["llm"] += 1
                texte = llm_kapitel(thema, paket)
                if texte is None:
                    continue
                for e, stoff in paket:
                    kx = _kuerzen_satz(re.sub(r"\s+", " ", re.sub(r"\s[–—]\s", ", ", texte.get(e.get("k", ""), ""))).strip(), 520)
                    voll = f"{e.get('t','')} {e.get('z') or ''}\n{stoff}"
                    ok, p = False, None
                    roh, ps = kx, []
                    if len(kx) >= 60:
                        # 02.10.26: satzweise. Ein Satz mit Wertung, verbotenem Wort oder nicht
                        # belegter Zahl fliegt raus, der Rest bleibt (vorher: ganzer Text weg).
                        behalten = []
                        for satz in _saetze(kx):
                            if any(w in satz.lower() for w in X_TOR_VERBOTEN) or not _zahlen_gedeckt(satz, voll):
                                ps.append(0.0)
                                continue
                            ps_satz = jev_satz_belegt(e.get("t", ""), voll, satz)
                            ps.append(ps_satz)
                            if ps_satz is not None and ps_satz >= KAPITEL_SATZ_SCHWELLE:
                                behalten.append(satz)
                        zaehler["saetze_raus"] = zaehler.get("saetze_raus", 0) + (len(ps) - len(behalten))
                        kx = " ".join(behalten)
                        p = min((x for x in ps if x is not None), default=None)
                        if len(kx) >= 60:
                            # Gedeckt heisst nicht passend: Artikelseiten liefern Randmeldungen
                            # mit (Messung 30.09.). Bleibt der Text beim Ereignis?
                            pk = jev_beim_thema(e.get("t", "") + " " + (e.get("z") or ""), kx)
                            ok = pk is not None and pk >= 0.5
                    if roh and not ok:
                        zaehler["verworfen"] += 1
                    post_cache["kapitel:" + e["k"]] = {"kx": kx if ok else roh, "ok": ok, "jev": p,
                                                       "jev_saetze": ps, "stoff": len(stoff),
                                                       "generated_at": heute}
                    if ok:
                        e["kx"] = kx
                        zaehler["neu"] += 1
        except Exception as ex:
            logger.warning("Linien-Kapitel: Linie %s uebersprungen (%s)", lid, ex)
            continue

    logger.info("Linien-Kapitel: %d neu, %d aus Cache, %d ohne Stoff, %d verworfen, %d Saetze gestrichen, "
                "%d Bilder (LLM %d, Jev %d, Volltext %d)", zaehler["neu"], zaehler["cache"],
                zaehler["ohne_stoff"], zaehler["verworfen"], zaehler.get("saetze_raus", 0),
                zaehler["bilder"], zaehler["llm"], zaehler["jev"], zaehler["volltext"])



# -------------------------
# Schlagzeile + Anriss fuer die Startseite (27.10.26)
# -------------------------
# Daniel 27.10.: "die Ueberschrift sollte knackig sein und der Fliesstext einladen, mehr
# lesen zu wollen". title_de bleibt die woertliche Uebersetzung (Karten, Zuordnung, Vorlesen
# und Dubletten haengen daran); fuer die Hero-Kandidaten kommen zwei NEUE Felder dazu:
#   schlagzeile - max. SCHLAGZEILE_MAX_ZEICHEN, Name vorn, kein Punkt
#   anriss      - 2 Saetze aus Titel, Zusammenfassung, Feed-Anriss und Artikelanfang
# Die Website zeigt sie, wenn vorhanden, sonst wie bisher. Probe 27.10. (Gemini Flash Lite,
# nur Titel + Zusammenfassung): Anrisse wiederholten den Titel, einer erfand "angesichts der
# aktuellen Marktlage", eine Schlagzeile verdrehte den Sinn ("verbietet ... Einzelentwickler").
# Darum: Artikelanfang als Stoff, Pflichtpruefung im Code und per Jev (fail-closed: ohne
# Jev-Urteil wird nichts veroeffentlicht). Cache in post-cache.json unter "sz:<link>".
# Kill-Switch: SCHLAGZEILEN_AKTIV = False.
SCHLAGZEILEN_AKTIV = True
# Meldungsseiten (28.10.26): meldung/JJJJ-MM/<slug>.html + Sitemaps. Kill-Switch: False.
MELDUNGSSEITEN_AKTIV = True
# Ursprungsquelle fuer X-Sammler (15.11.26, Daniel): AlignedNews liefert nur den X-Beitrag,
# Digg AI nur seine Sammelseite. x_ursprung.py sucht die eigentliche Quelle (Link im Beitrag
# oder in der Antwort des Autors, bei Digg die hervorgehobene Quelle) und setzt die Felder
# link_ursprung, ursprung_name, ursprung_art. Meldungsseiten und belege.html zeigen sie.
# Speicher x_ursprung.json. Kill-Switch: X_URSPRUNG_AKTIV = False.
X_URSPRUNG_AKTIV = True
_X_URSPRUNG_FELDER = ("link_ursprung", "ursprung_name", "ursprung_art")
SCHLAGZEILEN_KANDIDATEN = 8        # Hero zeigt 5 (+ gepinnte); Puffer fuer Umsortierung im Lauf
SCHLAGZEILEN_MAX_SEKUNDEN = 120
SCHLAGZEILE_MAX_ZEICHEN = 70
ANRISS_MIN_ZEICHEN = 120
ANRISS_MAX_ZEICHEN = 290    # Hero zeigt bis 4 Zeilen
_SZ_VERSION = 2   # 28.10.26: v1-Eintraege einmal neu (Neuheits-Pruefung, Bindestriche)
_SZ_VERBOTEN = X_TOR_VERBOTEN + ("stell dir vor", "bleibt abzuwarten", "wirft fragen auf",
                                 "wirft die frage auf", "unterstreicht", "verdeutlicht",
                                 "zeigt, wie", " wir ", " uns ", " unser")


# Cookie-Wand (Golem), Uebersetzungsvermerk (Heise), Abo-Hinweise: kein Artikeltext
_SZ_BOILERPLATE = ("cookie", "javascript", "privacy", "datenschutz", "newsletter", "abonn",
                   "also available in english", "translated with technical assistance",
                   "werbung und tracking", "subscribe", "sign up")


def _artikel_anfang(url, maxlen=1500):
    """Anfang des Artikeltexts: Meta-Beschreibung + erste Absaetze (<p> mit >= 60 Zeichen).
    _extract_readable_text() nimmt die ganze Seite und liefert oft Navigation statt Text."""
    if not url or "news.google.com" in url:
        return ""
    raw = http_get_with_retry(url, timeout=12, retries=1)
    if not raw:
        return ""
    try:
        html_text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    except Exception:
        return ""
    # Skripte/Stile/Navigation weg, sonst greift die Absatzsuche CSS und Menues (Test 27.10.:
    # TechRepublic lieferte Tailwind-CSS, Heise "heise+ entdecken Suchen Abo")
    html_text = re.sub(r"(?is)<(script|style|nav|header|footer|aside|form|noscript)[^>]*>.*?</>", " ", html_text)
    teile = []
    m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:description|description)["\'][^>]+content=["\']([^"\']{40,})',
                  html_text, re.I)
    if m:
        teile.append(_html.unescape(m.group(1)).strip())
    for absatz in re.findall(r"(?is)<p[^>]*>(.*?)</p>", html_text):
        satz = re.sub(r"\s+", " ", _html.unescape(re.sub(r"(?s)<[^>]+>", " ", absatz))).strip()
        # Echter Fliesstext: genug Woerter, endet mit Satzzeichen, kaum Code-Zeichen
        if (len(satz) >= 60 and len(satz.split()) >= 8 and re.search(r"[.!?\"“”]$", satz)
                and sum(satz.count(z) for z in "{};<>=|") < 3 and satz not in teile
                and not any(w in satz.lower() for w in _SZ_BOILERPLATE)):
            teile.append(satz)
        if sum(len(t) for t in teile) >= maxlen:
            break
    return " ".join(teile)[:maxlen]


def _sz_llm(posten):
    """Ein LLM-Aufruf fuer alle neuen Kandidaten. posten: [{"id","titel","zsm","stoff"}].
    -> {id: {"schlagzeile","anriss"}} (leer bei Fehler)."""
    zeilen = []
    for p in posten:
        zeilen.append(f"{p['id']}. Titel: {p['titel']}\n"
                      f"   Zusammenfassung: {p['zsm'] or '(keine)'}\n"
                      f"   Artikelanfang: {p['stoff'] or '(keiner)'}")
    prompt = (
        "Du bist Redakteur einer seriösen deutschen Nachrichtenseite über KI. Für jede Meldung "
        "unten schreibst du eine Schlagzeile und einen Anriss für die Startseite.\n\n"
        "SCHLAGZEILE\n"
        f"- höchstens {SCHLAGZEILE_MAX_ZEICHEN} Zeichen, ein Aussagesatz, kein Punkt am Ende, keine Frage\n"
        "- wer tut was: Firma, Produkt oder Person steht vorne, Namen wörtlich wie im Titel\n"
        "- die wichtigste Zahl aus dem Titel bleibt drin, wenn es eine gibt\n"
        "- der Sinn des Titels bleibt exakt gleich: nichts weglassen, was die Aussage ändert\n"
        "- sachlich und konkret, kein Clickbait, keine Wertung, keine Hype-Wörter\n\n"
        "ANRISS\n"
        "- 2 Sätze, zusammen 160 bis 280 Zeichen\n"
        "- Satz 1: was genau passiert ist, mit dem konkretesten Detail aus dem Material (Zahl, Ort, Name)\n"
        "- Satz 2: das wichtigste weitere Detail aus dem Material, das zum Weiterlesen bringt\n"
        "- Zahlen und Details aus Zusammenfassung und Artikelanfang haben Vorrang vor dem Titel\n"
        "- wiederhole die Schlagzeile nicht\n"
        "- kein \"Stell dir vor\", kein \"wir\"/\"uns\", keine Alltagsvergleiche, keine Frage an den Leser\n"
        "- verboten: \"wirft Fragen auf\", \"zeigt, wie\", \"bleibt abzuwarten\", \"unterstreicht\", "
        "\"verdeutlicht\"; \"könnte\" höchstens einmal\n"
        "- kein Gedankenstrich als Satzpause, kein Semikolon\n"
        "- der Anriss muss mindestens eine Tatsache bringen, die nicht im Titel steht\n\n"
        "BEIDE: Zusammensetzungen mit Zahl und Hauptwort mit Bindestrich: "
        "\"40-Milliarden-Dollar-Vereinbarung\", \"3-Milliarden-Investition\", nicht "
        "\"40 Milliarden US-Dollar Vereinbarung\". Ein Betrag allein bleibt ohne Bindestrich: "
        "\"investiert 3 Milliarden Dollar in Meta\".\n\n"
        "HAUPTREGEL: nur Tatsachen aus Titel, Zusammenfassung und Artikelanfang. Keine Gründe, "
        "Folgen, Zahlen, Rollen oder Wertungen erfinden. Reicht das Material nicht für zwei Sätze, "
        "schreibe einen. Bringt auch der nichts Neues gegenüber dem Titel, lass \"anriss\" leer.\n"
        "Echte Umlaute und ß. Antworte NUR mit einem JSON-Array: "
        "[{\"id\": 1, \"schlagzeile\": \"...\", \"anriss\": \"...\"}]\n\n"
        "Meldungen:\n" + "\n".join(zeilen)
    )
    messages = [{"role": "user", "content": prompt}]
    for modell in MODELLE_POSTS:
        if _model_blocked(modell):
            continue
        try:
            antwort = _call_llm_api(modell, messages, max_tokens=300 * len(posten) + 200, timeout=90)
        except Exception as e:
            logger.info("Schlagzeilen: %s fehlgeschlagen (%s)", modell, e.__class__.__name__)
            continue
        m = re.search(r"\[.*\]", antwort or "", re.S)
        if not m:
            continue
        try:
            daten = json.loads(m.group(0))
        except Exception:
            continue
        erg = {}
        for d in daten if isinstance(daten, list) else []:
            try:
                erg[int(d.get("id"))] = {"schlagzeile": str(d.get("schlagzeile") or "").strip(),
                                         "anriss": str(d.get("anriss") or "").strip()}
            except Exception:
                continue
        if erg:
            logger.info("Schlagzeilen: %d Entwuerfe von %s", len(erg), modell)
            return erg
    return {}


def _sz_namen(titel):
    """Modell-/Produktnamen und Zahlen aus dem Titel, die in der Schlagzeile wieder
    auftauchen muessen: Woerter mit Ziffern oder Grossbuchstaben im Inneren (GPT-6.1,
    60.000, OpenAI). Gewoehnliche Namen ("Microsoft") prueft Jev auf Sinngleichheit."""
    woerter = re.findall(r"[\w./-]+", titel or "")
    namen = [w for w in woerter if re.search(r"\d", w) or re.search(r"[a-z][A-Z]", w)]
    return [n.strip(".-/") for n in namen if len(n.strip(".-/")) >= 2]


# Erster Lauf 27.10.: "SpaceX schließt 40 Milliarden US-Dollar Vereinbarung für KI-Chips".
# Zahl + Einheit + Hauptwort wird zum Kompositum, aber nur wenn danach eine Praeposition oder
# das Ende folgt ("... Vereinbarung fuer KI-Chips"). "sammelt 95 Mrd. Dollar Kapital ein" bleibt.
_SZ_KOMPOSITUM = re.compile(
    r"\b(\d[\d.,]*) (Milliarden|Millionen|Mrd\.|Mio\.) (US-Dollar|Dollar|Euro|Yuan) "
    r"([A-ZÄÖÜ][a-zäöüß]{3,}(?:-[A-Za-zÄÖÜäöüß]+)*)"
    r"(?=\s+(?:für|von|mit|über|zur|zum|in|an|bei|gegen|aus)\b|\s*[.,]?$)")


# 28.10.26 (Daniel, Desktop-Video): Das Modell setzt die Bindestriche aus der Prompt-Regel auch
# bei reinen Betraegen ("Nvidia investiert 3-Milliarden-Dollar in Metas ..."). Ohne folgendes
# Hauptwort ist das kein Kompositum, also wieder Leerzeichen. "3-Milliarden-Dollar-Deal" bleibt.
_SZ_BETRAG = re.compile(
    r"\b(\d[\d.,]*)-(Milliarden|Millionen|Mrd\.?|Mio\.?)-(US-Dollar|Dollar|Euro|Yuan)\b(?!-)")


def _sz_bindestriche(text):
    text = _SZ_KOMPOSITUM.sub(lambda m: "-".join(m.group(i).rstrip(".") if i == 2 and m.group(2) in ("Mrd.", "Mio.")
                                                 else m.group(i) for i in range(1, 5)), text or "")
    return _SZ_BETRAG.sub(lambda m: f"{m.group(1)} {m.group(2).rstrip('.')}"
                                    f"{'.' if m.group(2).startswith(('Mrd', 'Mio')) else ''} {m.group(3)}", text)


# Erster Lauf 27.10.: 3 von 7 Anrissen sagten nur den Titel mit anderen Worten (Reddit,
# Guidewire, Banken); die Aehnlichkeitspruefung greift bei umgestellten Woertern nicht.
_SZ_NEU_FRAGE = {
    "type": "noul",
    "instructions": "Enthaelt `anriss` mindestens eine konkrete Tatsache (Zahl, Name, Ort, Datum, "
                    "Bedingung, Folge, Zitat), die in `titel` nicht vorkommt?",
    "criteria": {
        "true": "Ja: `anriss` nennt mindestens eine Tatsache, die `titel` nicht enthaelt, auch nicht "
                "sinngemaess, z. B. eine zusaetzliche Zahl, einen beteiligten Namen, eine Frist oder eine Bedingung.",
        "false": "Nein: `anriss` formuliert nur `titel` um, ordnet die Woerter neu oder ergaenzt "
                 "allgemeine Fuellwoerter ohne neue Tatsache.",
    },
}


def _sz_neu(titel, anriss):
    """p(anriss bringt Neues ggue. Titel); None = kein Key / Fehler."""
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key or not anriss:
        return None
    try:
        body = json.dumps({"model": "jev-latest", "state": {"titel": titel or "", "anriss": anriss},
                           "questions": {"neu": _SZ_NEU_FRAGE}}).encode("utf-8")
        req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return round(float(json.loads(r.read())["answers"]["neu"]["noul"]), 2)
    except Exception as e:
        logger.info("Schlagzeilen: Jev (neu) nicht erreichbar (%s)", e.__class__.__name__)
        return None


def _sz_code_pruefung(schlagzeile, anriss, titel):
    """-> (schlagzeile, anriss) bereinigt; ein Feld wird '' wenn es eine Regel verletzt."""
    s = _sz_bindestriche(re.sub(r"\s+", " ", schlagzeile or "").strip().rstrip(".").strip())
    a = _sz_bindestriche(re.sub(r"\s+", " ", anriss or "").strip())
    def faul(text):
        low = " " + text.lower() + " "
        return ("—" in text or " – " in text or ";" in text
                or any(w in low for w in _SZ_VERBOTEN) or not _looks_german(text))
    if (not s or len(s) > SCHLAGZEILE_MAX_ZEICHEN or "?" in s or faul(s)
            or any(n.lower() not in s.lower() for n in _sz_namen(titel))
            or s.lower() == (titel or "").lower().rstrip(".")):
        s = ""
    if a and (len(a) < ANRISS_MIN_ZEICHEN or len(a) > ANRISS_MAX_ZEICHEN or "?" in a or faul(a)
              or difflib.SequenceMatcher(None, a.lower(), (titel or "").lower()).ratio() > 0.75):
        a = ""
    return s, a


def _sz_jev(titel, stoff, text):
    """p(nicht belegt) per Jev-Frage des X-Tors; None = kein Key / Fehler."""
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key or not text:
        return None
    try:
        body = json.dumps({"model": "jev-latest",
                           "state": {"titel": titel or "", "zusammenfassung": (stoff or "")[:2400], "post": text},
                           "questions": {"belegt": _X_TOR_FRAGE_BELEGT}}).encode("utf-8")
        req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return round(1.0 - float(json.loads(r.read())["answers"]["belegt"]["noul"]), 2)
    except Exception as e:
        logger.info("Schlagzeilen: Jev nicht erreichbar (%s)", e.__class__.__name__)
        return None


def _schlagzeilen_anrisse(news_list, alle_news, featured_links, post_cache):
    """Setzt n["schlagzeile"]/n["anriss"] fuer die Hero-Kandidaten. Fail-open fuer die
    Pipeline (nie eine Exception nach aussen), fail-closed fuer die Texte."""
    if not SCHLAGZEILEN_AKTIV:
        return
    import time as _time
    start = _time.time()
    heute = datetime.now(BERLIN).strftime("%Y-%m-%d")
    feed_texte = {n.get("link"): n.get("feed_text") for n in alle_news if n.get("link") and n.get("feed_text")}

    # Kandidaten wie die Startseite: gepinnte zuerst, dann je Story die staerkste Meldung
    sichtbar = [n for n in news_list if n.get("link") and not n.get("dub_von")]
    gepinnt = [n for n in sichtbar if n["link"] in set(featured_links or [])]
    kandidaten, storys = list(gepinnt), set()
    for n in sorted(sichtbar, key=lambda x: x.get("score") or 0, reverse=True):
        if len(kandidaten) >= SCHLAGZEILEN_KANDIDATEN + len(gepinnt):
            break
        sid = n.get("story_id")
        if n in kandidaten or (sid and sid in storys):
            continue
        if sid:
            storys.add(sid)
        kandidaten.append(n)
    # 16.11.26: Die Top-Plaetze nach _top_auswahl() gehoeren immer dazu. Mit der Anbieter-Grenze
    # rueckt dort eine Meldung nach, die nach Punkten nicht unter den ersten acht steht.
    schon = {id(n) for n in kandidaten}
    for n in _top_auswahl(sichtbar):
        if id(n) not in schon:
            kandidaten.append(n)

    zaehler = {"cache": 0, "neu": 0, "verworfen": 0}
    offen = []
    for n in kandidaten:
        c = post_cache.get("sz:" + n["link"])
        if c and c.get("v") == _SZ_VERSION and c.get("titel") == n.get("title"):
            # _sz_bindestriche auch auf Cache-Treffer (28.10.26): repariert alte Eintraege ohne Neulauf
            if c.get("schlagzeile"):
                n["schlagzeile"] = _sz_bindestriche(c["schlagzeile"])
            if c.get("anriss"):
                n["anriss"] = _sz_bindestriche(c["anriss"])
            zaehler["cache"] += 1
        else:
            offen.append(n)

    posten = []
    for i, n in enumerate(offen, 1):
        if _time.time() - start > SCHLAGZEILEN_MAX_SEKUNDEN / 2:
            break
        quelle = n.get("link_verlag") or n.get("link")
        stoff = " ".join(t for t in (feed_texte.get(n["link"]), _artikel_anfang(quelle)) if t)
        posten.append({"id": i, "n": n, "titel": n.get("title", ""), "zsm": n.get("summary", ""),
                       "stoff": stoff[:1800]})

    entwuerfe = _sz_llm(posten) if posten else {}
    for p in posten:
        n, e = p["n"], entwuerfe.get(p["id"])
        if not e:
            continue                       # LLM ohne Antwort: nicht cachen, naechster Lauf neu
        material = (p["zsm"] + " " + p["stoff"]).strip()
        s, a = _sz_code_pruefung(e["schlagzeile"], e["anriss"], p["titel"])
        p_s = p_a = None
        if _time.time() - start < SCHLAGZEILEN_MAX_SEKUNDEN:
            if s:
                p_s = _sz_jev(p["titel"], material, s)
                if p_s is None or p_s >= X_TOR_JEV_SCHWELLE:
                    s = ""
            if a:
                p_a = _sz_jev(p["titel"], material, a)
                if p_a is None or p_a >= X_TOR_JEV_SCHWELLE:
                    a = ""
            if a:
                p_neu = _sz_neu(p["titel"], a)
                if p_neu is None or p_neu < 0.5:
                    logger.info("Schlagzeilen: Anriss ohne Neues verworfen (Jev %s): %s", p_neu, a[:80])
                    a = ""
        else:
            s = a = ""
        if not s and not a:
            zaehler["verworfen"] += 1
        else:
            zaehler["neu"] += 1
        if s:
            n["schlagzeile"] = s
        if a:
            n["anriss"] = a
        logger.info("Schlagzeilen: %s | S %r (Jev %s) | A %d Z. (Jev %s)", p["titel"][:60],
                    s or "-", p_s, len(a), p_a)
        post_cache["sz:" + n["link"]] = {"v": _SZ_VERSION, "titel": p["titel"], "schlagzeile": s,
                                         "anriss": a, "entwurf": e, "jev_s": p_s, "jev_a": p_a,
                                         "stoff": len(p["stoff"]), "generated_at": heute}
    logger.info("Schlagzeilen: %d Kandidaten, %d aus Cache, %d neu, %d verworfen (%.0f s)",
                len(kandidaten), zaehler["cache"], zaehler["neu"], zaehler["verworfen"],
                _time.time() - start)


# HuggingNews-Finder Stufe 2 (20.11.26, Daniel "Stufe 2 jetzt bauen"). Grosse HN-Storys, die uns
# fehlen, legt hn_finder_shadow.py als "zugaenge" in hn_finder_shadow.json ab: Titel und Anriss
# nur aus der Originalquelle (t.co-Seite oder Google-News-Treffer), nie aus HN- oder X-Texten,
# vorher Doppel-Schutz per Jev, hoechstens 3 je Lauf und 6 je Tag. Hier werden sie wie
# Feed-Eintraege gelesen. Danach laufen alle normalen Filter, Uebersetzung, Clustering und
# blocked_links. Der Finder laeuft nach ki_news.py, ein Zugang kommt also im naechsten Lauf an.
# Die Datei bietet ihn HN_ZUGANG_HALTEN_H Stunden an, weil alle_news in jedem Lauf frisch aus
# den Feeds entsteht. Kein _is_ki_relevant: HuggingNews sammelt nur KI-Storys.
# Nur lesen, einziger Schreiber der Datei ist hn_finder_shadow.py (Invariante I5).
# Kill-Switch: HN_ZUGANG_AKTIV = False. Einzelne Zugaenge: blocked_links in dashboard_config.json.
HN_ZUGANG_AKTIV = True
HN_ZUGANG_DATEI = "hn_finder_shadow.json"
HN_ZUGANG_HALTEN_H = 48


def _hn_zugaenge(basis):
    """Zugaenge aus hn_finder_shadow.json als Feed-Eintraege {title, link, source, feed_text}.
    Leer bei jedem Fehler, die Pipeline laeuft dann wie vor Stufe 2."""
    if not HN_ZUGANG_AKTIV:
        return []
    try:
        daten = json.loads((Path(basis) / HN_ZUGANG_DATEI).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.warning("[HN-ZUGANG] %s nicht lesbar (%s), keine Zugaenge", HN_ZUGANG_DATEI, e)
        return []
    zugaenge = daten.get("zugaenge") if isinstance(daten, dict) else None
    if not isinstance(zugaenge, dict):
        return []
    grenze = datetime.now(timezone.utc) - timedelta(hours=HN_ZUGANG_HALTEN_H)
    out = []
    for slug, z in zugaenge.items():
        if not isinstance(z, dict):
            continue
        titel = str(z.get("titel") or "").strip()
        link = str(z.get("link") or "").strip()
        quelle = str(z.get("quelle") or z.get("domain") or "").strip()
        if not (titel and link.startswith("http") and quelle):
            continue
        try:
            ab = datetime.fromisoformat(str(z.get("ab") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if ab.tzinfo is None:
            ab = ab.replace(tzinfo=timezone.utc)
        if ab < grenze:
            continue
        eintrag = {"title": titel, "link": link, "source": quelle}
        text = re.sub(r"\s+", " ", str(z.get("text") or "")).strip()
        if len(text) >= 40:       # wie _feed_anriss
            eintrag["feed_text"] = text[:500]
        out.append(eintrag)
        logger.info("[HN-ZUGANG] %s | %s | %s (%s, %s Tweets, seit %s)", titel[:80], quelle,
                    link[:100], z.get("art") or "?", z.get("tweets") or "?", z.get("ab"))
    return out


# -------------------------
# Main
# -------------------------
def main():
    logger.info("Starte KI News Lauf")
    alle_news = []
    _FEED_AUSFAELLE.clear()
    for name, url in FEEDS:
        try:
            items = fetch_feed(name, url)
            alle_news.extend(items)
            logger.info("[%s] %d relevante News", name, len(items))
        except Exception as e:
            logger.exception("Fehler beim Feed %s: %s", name, e)
    # HuggingNews-Finder Stufe 2: Zugaenge hinter den Feeds, damit bei gleichem Link der
    # Feed-Eintrag gewinnt (Link-Dedup direkt darunter, der erste zaehlt).
    try:
        _hn_basis = Path.home() / "Documents" / "Projekte" / "ki-news"
        _hn_items = _hn_zugaenge(_hn_basis if _hn_basis.exists() else Path("."))
        if _hn_items:
            alle_news.extend(_hn_items)
            logger.info("[HN-ZUGANG] %d Zugaenge aus %s", len(_hn_items), HN_ZUGANG_DATEI)
    except Exception as e:
        logger.warning("[HN-ZUGANG] uebersprungen: %s", e)

    seen = set()
    unique_news = []
    for n in alle_news:
        if n.get("link") and n["link"] not in seen:
            seen.add(n["link"])
            unique_news.append(n)
    alle_news = unique_news
    _feed_links = set(seen)     # Top-Halt (18.12.26): alle Feed-Links vor den Filtern

    # Wochenzusammenfassungen (Roundups) abtrennen, BEVOR geclustert/bewertet wird.
    # Sonst wirken sie als Keyword-Magnet und blaehen Cluster-Scores auf. Sie bleiben
    # als Material erhalten (news.json -> "roundups"), erscheinen aber nicht in der
    # News-Liste, auf der Startseite oder in der Breaking-Karte.
    roundup_items = [n for n in alle_news if _is_roundup(n)]
    alle_news     = [n for n in alle_news if not _is_roundup(n)]
    if roundup_items:
        logger.info("%d Wochenzusammenfassung(en) abgetrennt (Material, nicht sichtbar)", len(roundup_items))
    for _r in roundup_items:   # 15.11.26: Podcasts und Newsletter einzeln zeigen
        if _ist_podcast_newsletter(_r):
            logger.info("[PODCAST/NEWSLETTER] als Roundup: %s | %s", (_r.get("title") or "")[:70],
                        (_r.get("link") or "")[:100])

    # Werbung/Sponsored ('Anzeige: ...') komplett raus – kein Material, keine Anzeige.
    _club = sum(1 for n in alle_news if _ist_cnbc_club(n))
    if _club:
        logger.info("CNBC Investing Club: %d Depot-Tipp(s) entfernt (zaehlt unten als Werbung mit)", _club)
    for _n in alle_news:       # 15.11.26: Werbe-Links einzeln zeigen (zaehlen unten als Werbung mit)
        if _ist_werbe_link(_n):
            _WERBUNG_GEFUNDEN.add(_n.get("link") or "")
            logger.info("[WERBUNG weg] %s | %s", (_n.get("title") or "")[:70], (_n.get("link") or "")[:100])
    _before_ads = len(alle_news)
    alle_news = [n for n in alle_news if not _is_ad(n)]
    if _before_ads != len(alle_news):
        logger.info("%d Werbung/Anzeige-Eintraege entfernt", _before_ads - len(alle_news))

    # Social-Echo NACH der Werbe-Bilanz, sonst zaehlt deren Logzeile die hier
    # entfernten Eintraege als Werbung mit.
    _vor_echo = len(alle_news)
    alle_news = [n for n in alle_news if not _is_social_echo(n)]
    if len(alle_news) < _vor_echo:
        logger.info("Social-Echo-Filter: %d Reaktions-Posts entfernt", _vor_echo - len(alle_news))

    if not alle_news:
        logger.info("Keine KI-News gefunden.")
        return

    # Bug 26.06.: gepinnte/regionale Artikel aus archive.json zurueckholen, falls sie
    # aus dem frischen RSS-Fenster rausgescrollt sind (siehe Docstring der Funktion).
    # Muss VOR summarize_news() passieren, damit recallte Items ganz normal mit-
    # zusammengefasst, mit-geclustert und mit-bewertet werden - kein Sonderpfad danach.
    _early_cfg_base = (Path.home() / "Documents" / "Projekte" / "ki-news")
    _early_cfg_base = _early_cfg_base if _early_cfg_base.exists() else Path(".")
    _early_featured_links = load_dashboard_config(_early_cfg_base).get("featured_links", [])
    _early_archive = []
    try:
        _early_arch_path = _early_cfg_base / "archive.json"
        if _early_arch_path.exists():
            _early_archive = json.loads(_early_arch_path.read_text(encoding="utf-8"))
    except Exception:
        _early_archive = []
    recalled_items = _recall_relevant_from_archive(alle_news, _early_archive, _early_featured_links)
    # Feed-Ausfall (14.09.26): Artikel hart ausgefallener Feeds aus der vorigen
    # news.json uebernehmen, siehe Docstring von _uebernehme_ausgefallene_feeds().
    # Auswertbar ueber zwei Wege:
    #   1. Log-Zeile mit festem Praefix "Feed-Ausfall" je Quelle -> grep in ki_news.log
    #   2. news.json-Feld "feed_uebernahme" {Quelle: Anzahl} -> ueber die news.json-
    #      Historie auszaehlbar (ox-analyse/entdopplung_wirkung.py, Spalte "uebern.")
    feed_uebernahme = {}
    top_halt_stat = {}          # Top-Halt (18.12.26), siehe TOP_HALT
    _vorige_news = []
    if _FEED_AUSFAELLE or TOP_HALT:
        try:
            _vorige_pfad = _early_cfg_base / "news.json"
            if _vorige_pfad.exists():
                _vorige_news = (json.loads(_vorige_pfad.read_text(encoding="utf-8")) or {}).get("news") or []
        except Exception as e:
            _vorige_news = []
            logger.warning("Feed-Ausfall/Top-Halt: vorige news.json nicht lesbar (%s) - keine Uebernahme", e)
    if _FEED_AUSFAELLE:
        _present_recall = {n.get("link") for n in recalled_items}
        for _r in _uebernehme_ausgefallene_feeds(alle_news, _vorige_news, _FEED_AUSFAELLE):
            if _r.get("link") in _present_recall:
                continue
            recalled_items.append(_r)
            feed_uebernahme[_r.get("source")] = feed_uebernahme.get(_r.get("source"), 0) + 1
        for _q in sorted(_FEED_AUSFAELLE):
            logger.warning("Feed-Ausfall [%s]: %d Artikel aus voriger news.json uebernommen",
                           _q, feed_uebernahme.get(_q, 0))
    _halt_links = set()
    _TOP_HALT_VOR.clear()
    if TOP_HALT:
        try:
            for _r in _top_halt(_feed_links, _vorige_news, {n.get("link") for n in recalled_items}):
                recalled_items.append(_r)
                _halt_links.add(_r.get("link"))
        except Exception as e:
            logger.warning("Top-Halt uebersprungen (Pipeline unbeeinflusst): %s", e)
    # 15.11.26: Werbung auch beim Zurueckholen draussen lassen (der Werbe-Filter oben lief
    # nur ueber die frischen RSS-Eintraege, archive.json und die vorige news.json koennen
    # noch Alt-Eintraege von vor einem neuen Filter enthalten).
    recalled_items = [r for r in recalled_items if not _is_ad(r)]
    # 15.11.26: dasselbe fuer Podcasts und Newsletter. Der Titel ist hier schon uebersetzt,
    # darum zaehlt der Rohtitel aus summary-cache.json (siehe ROUNDUP_PODCAST_NEWSLETTER).
    if ROUNDUP_PODCAST_NEWSLETTER and recalled_items:
        _roh_recall = load_summary_cache(_early_cfg_base)
        recalled_items = [r for r in recalled_items if not _ist_podcast_newsletter(
            r, (_roh_recall.get(r.get("link")) or {}).get("title_orig") or "")]
    if TOP_HALT:
        _gehalten = [r for r in recalled_items if r.get("link") in _halt_links]
        for _r in _gehalten:
            top_halt_stat[_r.get("source")] = top_halt_stat.get(_r.get("source"), 0) + 1
            try:
                _TOP_HALT_VOR[_r["link"]] = float(_r.get("base_score", _r.get("score")) or 0)
            except (TypeError, ValueError):
                _TOP_HALT_VOR[_r["link"]] = float(TOP_HALT_MIN_SCORE)
        logger.info("Top-Halt: %d Meldungen gehalten (Score ab %d, hoechstens %d Tag alt, nicht mehr im Feed): %s",
                    len(_gehalten), TOP_HALT_MIN_SCORE, TOP_HALT_TAGE,
                    ["%s %s: %s" % (_r.get("score"), _r.get("source"), (_r.get("title") or "")[:50])
                     for _r in _gehalten])
    if recalled_items:
        logger.info(
            "%d Artikel zurueckgeholt (Pin/regional aus archive.json, Feed-Ausfall und Top-Halt aus voriger news.json): %s",
            len(recalled_items), [r.get("title", "")[:50] for r in recalled_items],
        )
        alle_news.extend(recalled_items)
        seen_links_recall = set()
        _dedup_after_recall = []
        for n in alle_news:
            if n.get("link") and n["link"] not in seen_links_recall:
                seen_links_recall.add(n["link"])
                _dedup_after_recall.append(n)
        alle_news = _dedup_after_recall

    logger.info("%d KI-News gefunden (gesamt, ohne Roundups)", len(alle_news))

    # Zusammenfassungen fuer alle News (Dashboard links)
    # Laufzeit-Fix (02.07.26): Cache pro Link - nur neue Artikel gehen an den LLM.
    _summary_cache = load_summary_cache(_early_cfg_base)
    summaries = summarize_news(alle_news, _summary_cache)
    save_summary_cache(_early_cfg_base, _summary_cache)

    # Link->Summary-Map: summaries ist nach dem ORIGINAL-Index gekeyt. Der
    # blocked_links-Filter weiter unten weist alle_news aber NEU zu (kuerzere Liste)
    # -> danach passt summaries.get(i) nicht mehr zu alle_news[i] (Titel/Summary
    # verrutschen gegen Link/Quelle). Wir merken uns die Zuordnung per LINK, bevor
    # gefiltert wird, und richten summaries nach dem Filter wieder am Index aus.
    _summary_by_link = {
        alle_news[i].get("link"): summaries.get(i, {})
        for i in range(len(alle_news))
        if alle_news[i].get("link")
    }

    # Link->Titel-DE-Map: sofort aufgebaut, bevor blocked_links die alle_news-Indizes verschiebt.
    # Wird fuer Telegram benoetigt (send_telegram_stories nutzt n['title'] direkt).
    _title_de_by_link = {
        alle_news[i].get("link"): summaries.get(i, {}).get("title_de") or alle_news[i]["title"]
        for i in range(len(alle_news))
        if alle_news[i].get("link")
    }

    # ── Score-Verfall-Historie früh laden, damit Telegram-Auswahl UND Dashboard
    #    nach demselben (verfallenen) Score ranken → identische Top-Storys ──────
    heute = _today_iso()
    proj_dir = Path.home() / "Documents" / "Projekte" / "ki-news"
    _archive_base = proj_dir if proj_dir.exists() else Path(".")
    _existing_archive = []
    try:
        _arch_path = _archive_base / "archive.json"
        if _arch_path.exists():
            _existing_archive = json.loads(_arch_path.read_text(encoding="utf-8"))
    except Exception:
        _existing_archive = []
    _cap_inflated_base_scores(_existing_archive)  # Einmal-Migration 04.07.26, s. Funktion
    history = build_history_map(_existing_archive)

    # Die Alters-Map link -> aeltester first_seen im Cluster (und damit der zweite
    # cluster_news()-Aufruf pro Lauf) ist seit 14.09.26 entfallen, siehe
    # CLUSTER_MAX_ALTERSSPANNE_TAGE und den Kommentar bei _erst() in pick_top_news().

    # Dashboard-Config laden (featured + blocked links)
    _cfg_base = proj_dir if proj_dir.exists() else Path(".")
    dash_cfg = load_dashboard_config(_cfg_base)
    featured_links = dash_cfg.get("featured_links", [])
    blocked_links  = set(dash_cfg.get("blocked_links", []))
    if blocked_links:
        before = len(alle_news)
        alle_news = [n for n in alle_news if n.get("link") not in blocked_links]
        logger.info("Blocked-Filter: %d News entfernt", before - len(alle_news))

    # summaries nach dem Filter wieder am (neuen) Index ausrichten – per Link, damit
    # create_html und die news.json-Karten (beide nutzen summaries.get(i)) garantiert
    # zum jeweiligen alle_news[i] passen. Idempotent wenn nichts geblockt wurde.
    summaries = {
        i: _summary_by_link.get(n.get("link", ""), {"title_de": n["title"], "summary": ""})
        for i, n in enumerate(alle_news)
    }

    # Bug-Fix (26.06.26), KORRIGIERT (selber Tag, 2. Versuch): bereits per
    # Telegram verschickte Links sollen die MAX_LLM_NEWS=3-Plaetze nicht
    # blockieren (dominante Mega-Stories halten ihren Score stundenlang, der
    # alte Dedup-Check kam erst NACH der Top-3-Auswahl -> alle 3 Plaetze
    # "verbraucht", frische/gepinnte Artikel kamen nie durch).
    # ERSTER Versuch (s.u. als Kommentar zur Erinnerung) hat _alle_news_fuer_
    # topnews VOR pick_top_news() gefiltert - das war falsch: pick_top_news()
    # berechnet eff_score (inkl. Featured-Boost) fuer ALLE Cluster und gibt
    # das ueber score_map an news.json weiter (s. Kommentar bei eff_score
    # oben in pick_top_news). Wer hier rausgefiltert wird, bekommt nie einen
    # eff_score-Eintrag - genau das hat den gepinnten Heise-Polizeigesetz-
    # Artikel getroffen (war schon einmal getelegramt, fiel komplett aus dem
    # Scoring raus, news.json bekam wieder den ungeboosteten Rohscore).
    # Fix jetzt: alle_news bleibt UNGEFILTERT fuer pick_top_news (volles
    # Scoring fuer jeden Artikel bleibt erhalten), der Sent-Filter wirkt erst
    # INNERHALB von pick_top_news beim Befuellen der finalen Top-n-Liste
    # (siehe Parameter already_sent dort) - score_map/link_to_cluster_info
    # bleiben unangetastet fuer alle Artikel.
    _tg_sent_links_early = set()
    try:
        _tg_sent_links_early = set(
            json.loads(Path("telegram_state.json").read_text(encoding="utf-8")).get("sent_links", {}).keys()
        )
    except Exception:
        pass

    # Score-Fallschirm (17.11.26), siehe SCORE_FALLSCHIRM: Werte des vorigen Laufs laden
    _fallschirm_vor_laden(_archive_base / "news.json")

    # NEU: Top-3 nach (verfallenem) Scoring wählen statt blindem [:3]
    top_news, score_map, link_to_cluster_info = pick_top_news(
        alle_news, n=MAX_LLM_NEWS, history=history, featured_links=featured_links,
        existing_archive=_existing_archive, already_sent=_tg_sent_links_early,
    )
    # 15.11.26: Google-News-Links zeigen Werbung erst ueber die Verlagsadresse (siehe
    # WERBUNG_LINKS). Fuer die Top-Meldungen darum schon hier aufloesen, damit Werbung
    # weder einen Post noch eine Telegram-Nachricht bekommt ("Sandbox to Scale" ging am
    # 15.11. raus). Kein Extra-Abruf: beim Bau von news.json gilt dasselbe Ergebnis weiter.
    if WERBUNG_LINKS:
        _top_ohne_werbung = []
        for _t in top_news:
            _lv, _ = verlagslink(_t.get("link", ""), _t.get("source", ""), history.get(_t.get("link")))
            if _lv and _WERBE_LINK.search(_lv):
                _WERBUNG_GEFUNDEN.add(_t.get("link") or "")
                logger.info("[WERBUNG weg] Top-Meldung vor Telegram: %s | %s",
                            (_t.get("title") or "")[:70], _lv[:100])
            else:
                _top_ohne_werbung.append(_t)
        top_news = _top_ohne_werbung
    logger.info("%d News an LLM uebergeben (nach Scoring)", len(top_news))

    # Post-Cache laden – LLM nur für noch nicht analysierte Stories aufrufen
    post_cache = load_post_cache(_cfg_base)
    heute_str  = _today_iso()
    uncached   = [n for n in top_news if n.get("link") not in post_cache]
    cached     = [n for n in top_news if n.get("link") in post_cache]

    # 17.11.26 als Funktion, siehe POSTS_FUER_TOP_PLAETZE: laeuft fuer top_news und am Ende fuer
    # Top-Plaetze ohne Post. Schreibt nur in post_cache.
    def _posts_erzeugen(uncached, cached, _summary_by_link=_summary_by_link):
        posts_raw       = ask_llm(uncached, n=len(uncached), summaries=_summary_by_link)
        parsed_new_dict = parse_posts(posts_raw)  # {nummer: {...}}
        logger.info("%d neue Posts geparst, %d aus Cache", len(parsed_new_dict), len(cached))
        for idx, news_item in enumerate(uncached, start=1):
            link = news_item.get("link", "")
            p = parsed_new_dict.get(idx, {"teaser": "", "erklaerung": "", "thread": []})
            # Zuordnungs-Guard (03.07.26): Der Teaser MUSS laut Prompt mit
            # "(via Quellenname)" enden - das ist ein Fingerabdruck, WORUEBER
            # das LLM wirklich geschrieben hat. Passt er nicht zur Quelle der
            # News an Position idx, hat das LLM die Nummerierung verwuerfelt
            # (Vorfall 03.07.: OpenAI-Headline bekam den Mistral-Teaser und
            # der Fehler wurde dann auch noch gecacht). Mismatch -> Post
            # verwerfen und NICHT cachen: naechster Lauf generiert neu.
            # Besser keine Einordnung als eine falsche.
            _teaser = p.get("teaser", "")
            _via = ""
            if "(via " in _teaser:
                _via = _teaser.rsplit("(via ", 1)[-1].rstrip(")").strip()
            _src = (news_item.get("source") or "").strip()
            if _via and _src and _via.lower() != _src.lower():
                logger.warning(
                    "Post-Zuordnung verworfen: TEASER %d nennt '(via %s)', News-Quelle ist aber '%s' (%s)",
                    idx, _via, _src, link,
                )
                continue
            # Qualitaets-Gate (03.07.26 abends, OpenRouter-Brownout): Der Prompt-
            # Vertrag verlangt "(via Quelle)" am Ende UND deutschen Text. Der
            # Brownout lieferte drei Sorten Muell, die der via-Check oben NICHT
            # faengt: Token-Salat ohne via ("Anth helpers uidPolicy Cain..."),
            # englische Teaser mit korrektem via (CNBC-Fall) und Sprachmix.
            # Regel: kein "(via " = Formatbruch; kein einziges deutsches
            # Funktionswort im ganzen Teaser = keine deutsche Antwort. Ein
            # echter deutscher Teaser (>=100 Zeichen) ohne der/die/das/und/...
            # existiert praktisch nicht.
            if _teaser:
                _fmt_ok = "(via " in _teaser
                # Wortliste erweitert (03.07. 21:18): "Zuckerberg enttaeuscht
                # VON KI-Entwicklung, interne Kritik BEI Meta" wurde als
                # nicht-deutsch verworfen - von/bei/als/... fehlten. Nur
                # Woerter ohne englische Doppelbedeutung ("am" fehlt bewusst:
                # engl. "I am").
                _de_ok = bool(re.search(
                    r"\b(der|die|das|den|dem|des|ein|eine|und|für|fuer|mit|auf|ist|sind|wird|werden|nicht|mehr|jetzt|sich"
                    r"|von|bei|als|aus|zum|zur|im|um|dass|kein|keine|noch|nur|auch|schon|gegen|ohne|wenn|wie)\b",
                    _teaser.lower()))
                # Reparatur statt Verwurf (14.08.26, Fund: 05:14-Lauf verwarf
                # alle 5 Posts von meta-llama/llama-3.3-70b-instruct - Text
                # war inhaltlich einwandfrei deutsch, das Modell hatte nur den
                # "(via Quelle)"-Formatvertrag ignoriert). Ist der Teaser
                # nachweislich deutsch (_de_ok) und NUR das via-Suffix fehlt,
                # selbst anhaengen statt den ganzen Post wegzuwerfen. Ist der
                # Teaser gar nicht deutsch (wie am selben 14.08.-Lauf bei den
                # 2 Faellen mit englischem Original-Titel), bleibt Verwerfen
                # richtig - das laesst sich nicht reparieren, nur neu
                # generieren (naechster Lauf).
                if not _fmt_ok and _de_ok and _src:
                    _teaser = f"{_teaser.rstrip()} (via {_src})"
                    p["teaser"] = _teaser
                    logger.info(
                        "Post repariert (Qualitaets-Gate): fehlendes '(via Quelle)' ergaenzt -> %r (%s)",
                        _teaser[:60], link,
                    )
                    _fmt_ok = True
                if not _fmt_ok or not _de_ok:
                    logger.warning(
                        "Post verworfen (Qualitaets-Gate): via_ok=%s deutsch_ok=%s teaser=%r (%s)",
                        _fmt_ok, _de_ok, _teaser[:60], link,
                    )
                    continue
            if link:
                _s = _summary_by_link.get(link, {}) or {}
                _titel = _s.get("title_de") or news_item.get("title", "")
                _tor = _x_tor(p.get("teaser", ""), _titel, _s.get("summary", ""))
                # Ein Nachbesserungsversuch bei Jev-Verstoss; die bessere Fassung gewinnt
                if _tor["jev"] is not None and _tor["jev"] >= X_TOR_JEV_SCHWELLE:
                    _neu = _teaser_nachbessern(p.get("teaser", ""), _titel, _s.get("summary", ""), _src)
                    if _neu:
                        _tor2 = _x_tor(_neu, _titel, _s.get("summary", ""))
                        if _tor2["ok"] or (_tor2["jev"] is not None and _tor2["jev"] < _tor["jev"]
                                           and len(_tor2["gruende"]) <= len(_tor["gruende"])):
                            logger.info("X-Tor: Teaser nachgebessert (Jev %.2f -> %s)", _tor["jev"], _tor2["jev"])
                            p["teaser"], _tor = _neu, _tor2
                logger.info("X-Tor %s: %s (%s)", "ok" if _tor["ok"] else "VERSTOSS",
                            ", ".join(_tor["gruende"]) or f"Jev {_tor['jev']}", link)
                post_cache[link] = {
                    "teaser":      p.get("teaser", ""),
                    "erklaerung":  p.get("erklaerung", ""),
                    "thread":      p.get("thread", []),
                    "generated_at": heute_str,
                    "tor":         _tor,
                }
        save_post_cache(_cfg_base, post_cache)

    if uncached:
        _posts_erzeugen(uncached, cached)
    else:
        logger.info("Alle %d Top-Stories aus Post-Cache (keine LLM-Kosten)", len(top_news))

    # Posts in Reihenfolge der Top-News zusammenbauen
    parsed = [
        {
            "teaser":     post_cache.get(n.get("link",""), {}).get("teaser", ""),
            "erklaerung": post_cache.get(n.get("link",""), {}).get("erklaerung", ""),
            "thread":     post_cache.get(n.get("link",""), {}).get("thread", []),
            "tor":        post_cache.get(n.get("link",""), {}).get("tor"),
        }
        for n in top_news
    ]
    logger.info("%d Posts bereit", len(parsed))

    # ── Telegram-Delta: nur NEUE Top-Storys senden, 1 Nachricht pro Story ──
    tg_state_file = Path("telegram_state.json")
    tg_sent = {}
    _tg_stand = {}
    try:
        _tg_stand = json.loads(tg_state_file.read_text(encoding="utf-8"))
        tg_sent = _tg_stand.get("sent_links", {})
    except Exception:
        pass
    # p.get("teaser")-Filter (03.07.26): Stories ohne (oder mit verworfenem,
    # siehe Zuordnungs-Guard oben) Post NICHT als Headline-Stummel senden -
    # sonst steht der Link in tg_sent und die Story bekommt NIE eine richtige
    # Nachricht. Zurueckhalten -> naechster Lauf generiert den Post neu und
    # sendet dann komplett.
    neue_stories = [
        ({**n, "title": _title_de_by_link.get(n.get("link"), n["title"])}, p)
        for n, p in zip(top_news, parsed)
        if n.get("link") and n["link"] not in tg_sent and p.get("teaser")
        # Phase 4 (25.09.26), Watchlist 10.08.: Telegram lief VOR dem Sprach-Guard und
        # fiel bei gescheiterter Uebersetzung auf den englischen Originaltitel zurueck.
        # Zurueckhalten statt senden -> nicht in tg_sent, naechster Lauf versucht es.
        and _looks_german(_title_de_by_link.get(n.get("link"), n["title"]), n["title"])
    ]
    if not neue_stories:
        logger.info("Telegram: keine neuen Top-Storys – Versand uebersprungen.")
    elif send_telegram_stories(neue_stories, score_map, detailliert=(len(neue_stories) <= 3)):
        jetzt = datetime.now(BERLIN).isoformat()
        for n, _ in neue_stories:
            tg_sent[n["link"]] = jetzt
        # 19.10.26: nach ALTER statt nach Anzahl begrenzen (TG_SENT_TAGE). Die 60er-Grenze
        # reichte nur ~1,5 Tage, Artikel bleiben aber bis MAX_AGE_DAYS in news.json. Beleg:
        # Golem "16-Jaehrige in Koeln von Roboter belaestigt" ging am 13.10. 12:13 und erneut
        # am 15.10. 16:59 raus (telegram_state.json-Historie). Kill-Switch: TG_SENT_TAGE = 0.
        if TG_SENT_TAGE > 0:
            _tg_grenze = (datetime.now(BERLIN) - timedelta(days=TG_SENT_TAGE)).date().isoformat()
            tg_sent = {l: t for l, t in tg_sent.items() if str(t) >= _tg_grenze}
        _tg_max = 2000 if TG_SENT_TAGE > 0 else 60
        if len(tg_sent) > _tg_max:
            tg_sent = dict(sorted(tg_sent.items(), key=lambda kv: str(kv[1]))[-_tg_max:])
        try:
            tg_state_file.write_text(
                json.dumps({**({"guthaben_gewarnt": _tg_stand["guthaben_gewarnt"]}
                               if _tg_stand.get("guthaben_gewarnt") else {}),
                            "sent_links": tg_sent, "stand": jetzt}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning("telegram_state.json nicht schreibbar: %s", e)

    # ── news.json schreiben (fuer Dashboard + Archiv) ──────────────────────
    def write_json_file(path_obj, data):
        try:
            path_obj.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info("JSON geschrieben: %s", path_obj)
        except Exception as e:
            logger.exception("Fehler beim Schreiben %s: %s", path_obj, e)

    datum = datetime.now(BERLIN).strftime("%d.%m.%Y %H:%M")

    # News-Liste mit deutschen Titeln + Zusammenfassungen aufbauen
    # NEU: score + label aus score_map ergänzen, dann Zeit-Verfall anwenden
    news_list = []
    _fallschirm_neu, _fallschirm_gehalten = {}, []   # 17.11.26, siehe SCORE_FALLSCHIRM
    for i, n in enumerate(alle_news):
        s = summaries.get(i, {})
        link = n.get("link", "")
        # Sprach-Guard (14.08.26): title_de ist bei fehlgeschlagener Uebersetzung
        # schlicht der unveraenderte englische Original-Titel (Platzhalter aus
        # summarize_news(), nie ueberschrieben - siehe Kommentar bei
        # GERMAN_MARKERS oben). Bisher ging das ungeprueft in news.json und damit
        # in Hero + Grid-Karten der Website. Artikel NICHT in diesem Lauf
        # anzeigen (kein card_sent/archive-Eintrag hier, s. update_archive()
        # weiter unten) - taucht automatisch wieder auf, sobald ein spaeterer
        # Lauf die Uebersetzung schafft. Analog zu generate_news_cards.py's
        # SKIP-Logik, damit Website und Cards konsistent filtern.
        _title_de_check = s.get("title_de", n.get("title", ""))
        globals()["_GUARD_GEPRUEFT"] = globals()["_GUARD_GEPRUEFT"] + 1
        # 26.08.26: Originaltitel wird mitgegeben, aber von _looks_german()
        # bewusst nicht mehr ausgewertet - Begruendung im Docstring dort
        # (deutsche Quellen liefern title_de == Original als Normalfall).
        # 28.09.26 (Auftrag 9): 'ACEMAGIC Launches World's First Ryzen AI Max+ ...' (WCCFtech)
        # rutschte durch - py3langid hielt den Titel fuer Deutsch (p=0.61, Produktnamen),
        # die Uebersetzung war ausgefallen (summary leer). Ohne deutsche Zusammenfassung
        # UND ohne jedes deutsche Signal im Titel (Umlaut, Marker) gilt er als unuebersetzt.
        _ohne_teaser = not (s.get("summary") or "").strip()
        if _title_de_check and (not _looks_german(_title_de_check, n.get("title", ""))
                                or _ZEICHENSALAT.search(_title_de_check)   # 28.10.26
                                or (_ohne_teaser and n.get("source", "") not in _DEUTSCHE_QUELLEN
                                    and not _hat_deutsches_signal(_title_de_check))):
            globals()["_GUARD_VERWORFEN"] = globals()["_GUARD_VERWORFEN"] + 1
            _VERWORFEN_LISTE.append({"link": link, "quelle": n.get("source", ""),
                                     "titel": _title_de_check[:160]})
            logger.warning(
                "news.json: Artikel uebersprungen, Titel wirkt unuebersetzt/nicht Deutsch "
                "(%r) - ki_news.py-Uebersetzung fehlgeschlagen, naechster Lauf versucht es erneut. (%s)",
                _title_de_check[:60], link,
            )
            continue
        cluster_info = link_to_cluster_info.get(link, {})
        scoring = score_map.get(link, {})
        # Befund 1: score_map enthaelt nur den Cluster-Repraesentanten. Ein Nicht-rep-
        # Member stand bisher mit raw_score 0 da -> die Story zerfiel im Ranking und der
        # Member rutschte ans Ende, obwohl er zur selben (oft wichtigen) Story gehoert.
        # Fix (Variante B): Member erbt den Story-Cluster-Score minus Abschlag, damit der
        # rep oben bleibt, die Story aber als Block zusammensteht. Der 7-Tage-Verfall
        # raeumt das Thema danach ohnehin auf 0.
        if "score" in scoring:
            # eff_score (inkl. Featured-Boost) bevorzugen, falls vorhanden - sonst
            # faellt ein gepinnter Artikel im persistierten Score auf den
            # ungeboosteten Wert zurueck (siehe Kommentar oben in pick_top_news).
            raw_score = scoring.get("eff_score", scoring["score"])  # Cluster-Repraesentant
        else:
            cscore = cluster_info.get("story_cluster_score", 0)
            raw_score = max(0, cscore - CLUSTER_MEMBER_MALUS) if cscore else 0
        # Schon mal gesehen? Dann ursprüngliches Datum behalten, sonst heute.
        # Kein Erben des Cluster-Alters mehr (14.09.26), siehe _erst() in pick_top_news.
        hist = history.get(link)
        first_seen = hist["first_seen"] if hist else heute
        # History-Heilung: frueher faelschlich als 0 archivierte Member duerfen ausheilen,
        # wenn ihr Cluster jetzt einen echten Score hat. Ohne max() bliebe base_score
        # wegen hist dauerhaft 0 (Selbstvergiftung ueber archive.json).
        # Bug-Fix (13.07.26): nur noch heilen wenn alter Wert <= HEAL_THRESHOLD war -
        # sonst frisst ein einmaliger Score-Ausreisser sich fuer die gesamte
        # Lebensdauer der Story fest (s. Kommentar bei HEAL_THRESHOLD oben).
        base_score = max(hist["base_score"], raw_score) if hist and hist["base_score"] <= HEAL_THRESHOLD else raw_score
        # Google-News-Link aufloesen (14.09.26, siehe GN_AUFLOESEN_BUDGET)
        link_verlag, gn_neu = verlagslink(link, n.get("source", ""), hist)
        # 15.11.26: Werbung, die erst die Verlagsadresse zeigt (siehe WERBUNG_LINKS)
        if WERBUNG_LINKS and link_verlag and _WERBE_LINK.search(link_verlag):
            _WERBUNG_GEFUNDEN.add(link)
            logger.info("[WERBUNG weg] news.json: %s | %s",
                        (s.get("title_de") or n.get("title") or "")[:70], link_verlag[:100])
            continue
        # Score-Fallschirm (17.11.26), siehe SCORE_FALLSCHIRM. Nie blockierend.
        try:
            base_score = _fallschirm_eintrag(link, base_score, scoring, _fallschirm_neu,
                                             _fallschirm_gehalten, s.get("title_de", n.get("title", "")))
        except Exception as e:
            logger.warning("Score-Fallschirm fuer %s uebersprungen: %s", link[:80], e)
        # Top-Halt (18.12.26): gehaltene Meldungen verlieren je Lauf TOP_HALT_ABZUG Punkte.
        # Nach dem Fallschirm, der sonst den alten Wert stuetzen wuerde. Nie blockierend.
        if _TOP_HALT_VOR:
            try:
                _gedeckelt = _top_halt_deckel(link, base_score)
                if _gedeckelt < base_score:
                    base_score = _gedeckelt
                    _fk = _fallschirm_schluessel(link)
                    if _fk in _fallschirm_neu:
                        _fallschirm_neu[_fk] = int(min(_fallschirm_neu[_fk], base_score))
            except Exception as e:
                logger.warning("Top-Halt-Abzug fuer %s uebersprungen: %s", link[:80], e)
        # Vorschaubild (og:image) – aus Cache oder einmalig serverseitig holen.
        # Frisch aufgeloest und noch ohne Bild: SOFORT ueber die Verlagsadresse
        # versuchen, nicht erst nach IMG_RETRY_DAYS - bisher gab es fuer diese
        # Artikel ja nie eine abrufbare Adresse.
        if gn_neu and not (hist or {}).get("image") and not _ist_gesperrt(link_verlag):
            preview_img, img_versucht = fetch_og_image(link_verlag), True
        else:
            preview_img, img_versucht = resolve_preview_image(link_verlag or link, hist)
        if not preview_img and n.get("feed_image"):     # 25.09.26, siehe _feed_bild()
            preview_img = n["feed_image"]
        title_de = s.get("title_de", n["title"])
        summary_de = s.get("summary", "")
        entry = {
            "title":      title_de,
            "summary":    summary_de,
            "link":       link,
            "source":     n.get("source", ""),
            "color":      SOURCE_COLORS.get(n.get("source", ""), "#555"),
            "image":      preview_img,                     # Vorschaubild für die Karte
            # Karten-/Flaggen-Hintergrund (02.07.26): bewusst der DEUTSCHE Text
            # (title_de/summary_de) — der Score nutzt den Originaltext, die
            # Keywords sind aber deutsch, daher trifft die Deko hier besser.
            # Score-Region und Deko-Region KOENNEN dadurch abweichen (ok, Deko
            # ist rein visuell und aendert kein Ranking).
            "region":     classify_region(title_de + " " + summary_de),
            "base_score": base_score,                      # Ausgangs-Score (verfällt nie)
            "score":      decay_score(base_score, first_seen),  # aktueller, verfallener Score
            "label":      cluster_info.get("story_label", scoring.get("label", "📰 normal")),  # NEU: aus Cluster, nicht Einzel-Artikel
            "first_seen": first_seen,                      # Erst-Erfassung (Basis für Verfall)
            "date":       first_seen,                      # date = Erst-Erfassung (für Sortierung/Anzeige)
            # NEU: Story-Cluster-Felder – alle Artikel einer Story teilen dieselbe story_id
            "story_id":            cluster_info.get("story_id", ""),
            "story_cluster_score": cluster_info.get("story_cluster_score", 0),
            "story_article_count": cluster_info.get("story_article_count", 1),
        }
        if link_verlag:
            entry["link_verlag"] = link_verlag
        # Bild-Nachfass-Stempel (09.09.26): nur fortschreiben, wenn in diesem Lauf
        # wirklich abgerufen wurde - sonst verschoebe sich die Wartezeit endlos.
        if not preview_img:
            _letzter = _today_iso() if img_versucht else ((hist or {}).get("img_try") or "")
            if _letzter:
                entry["img_try"] = _letzter

        news_list.append(entry)

    if SCORE_FALLSCHIRM:
        _fallschirm_gehalten.sort(key=lambda x: x[0], reverse=True)
        logger.info("Score-Fallschirm: %d Meldungen gehalten (hoechstens %d Punkte je Lauf)%s",
                    len(_fallschirm_gehalten), SCORE_FALLSCHIRM,
                    "".join(" | +%d auf %d '%s'" % (h, w, (t or "")[:50])
                            for h, w, t in _fallschirm_gehalten[:3]))

    # Volltext-Capture Top-5 fuer Chat-Bot-Kontext (Fund 08.07.26, siehe
    # fetch_full_text()-Kommentar oben). Lauf-Zeit-Kosten: max. 5 sequenzielle
    # HTTP-Fetches mit kurzem Timeout - im Rahmen des bestehenden Job-Budgets.
    # Diagnose-Logging (Fund 09.07.26): Lauf 2026-07-09T08:31:49Z zeigte nur 1 von
    # 5 Top-Storys mit full_text in news.json, OHNE jede "Volltext-Fetch
    # fehlgeschlagen"/"HTTP Fehler"-Zeile im Log - die bisherigen except-Faelle
    # decken das nicht ab. INFO-Zeile pro Versuch (vor+nach), um beim naechsten
    # Lauf zu sehen ob die Schleife ueberhaupt 5x durchlaeuft.
    logger.info("Google-News-Aufloesung: %d neu aufgeloest, %d aus Archiv, %d fehlgeschlagen, "
                "%d Premium-Feed uebersprungen, %d ueber Budget",
                _gn_stat["neu"], _gn_stat["archiv"], _gn_stat["fehler"],
                _gn_stat["premium"], _gn_stat["budget"])

    # 14.09.26: die Top-5 nach Score bleiben der Kern, aber ein Artikel ohne
    # abrufbare Adresse (unaufgeloester Google-News-Link oder gesperrter Verlag)
    # wird NICHT mehr angefragt, sondern direkt als paywalled markiert - der Bot
    # sagt dann ehrlich "nur Teaser". Die frei gewordenen Abrufe gehen an die
    # naechsten abrufbaren Artikel (Rang 6-15). Vorher gingen 19 von 50 Versuchen
    # an news.google.com, ohne einen einzigen Treffer.
    def _volltext_ziel(e):
        ziel = e.get("link_verlag") or e.get("link", "")
        return "" if ("news.google.com" in ziel or _ist_gesperrt(ziel)) else ziel
    _nach_score = sorted(news_list, key=lambda n: -(n.get("score") or 0))
    for _e in _nach_score[:5]:
        if not _volltext_ziel(_e):
            _e["full_text"], _e["paywalled"] = "", True
    _top5_for_fulltext = [_e for _e in _nach_score[:15] if _volltext_ziel(_e)][:5]
    logger.info("Volltext-Capture: %d Kandidaten (abrufbare Artikel aus den Top-15)", len(_top5_for_fulltext))
    for _i, _entry in enumerate(_top5_for_fulltext):
        _link = _volltext_ziel(_entry)
        logger.info("Volltext-Capture [%d/%d] Start: %s", _i + 1, len(_top5_for_fulltext), _link)
        try:
            _entry["full_text"], _entry["paywalled"] = fetch_full_text(_link)
            logger.info(
                "Volltext-Capture [%d/%d] OK: %d Zeichen, paywalled=%s, %s",
                _i + 1, len(_top5_for_fulltext),
                len(_entry["full_text"]), _entry["paywalled"], _link,
            )
        except Exception as e:
            logger.warning("Volltext-Fetch fehlgeschlagen fuer %s: %s", _link, e)
            _entry["full_text"], _entry["paywalled"] = "", True

    # Artikel älter als MAX_AGE_DAYS aus news.json entfernen
    news_list = [
        n for n in news_list
        if _days_since(n.get("first_seen")) <= MAX_AGE_DAYS
    ]

    # Bug-Fix (26.06.26): news_list hatte bis hier KEINE definierte Reihenfolge –
    # sie folgte 1:1 alle_news, also der Reihenfolge, in der fetch_feed() die
    # Quellen abgearbeitet hat. Auf der Archiv-Seite (Archiv.html) wird diese
    # Reihenfolge 1:1 als Anzeige-Reihenfolge übernommen (kein Sort im Frontend),
    # dadurch standen dort scheinbar zufällige/alte Artikel "ganz oben" – es war
    # schlicht die Quellen-Verarbeitungsreihenfolge, nie Score oder Datum.
    # Fix: explizit nach first_seen sortieren, neueste zuerst.
    news_list.sort(key=lambda n: n.get("first_seen", ""), reverse=True)

    # Analyse-Fix (04.07.26): Posts nicht mehr NUR fuer die aktuellen top_news
    # exportieren. Seit dem already_sent-Fix (26.06.) verdraengt der Sent-Filter
    # bereits getelegramte Top-Storys aus top_news - deren Posts fehlten dann in
    # news.json, der Hero (Top-5 nach SCORE) fand keinen Link-Match mehr und die
    # "Analyse anzeigen"-Sektion verschwand ausgerechnet bei den grossen Storys.
    # Jetzt: Kandidaten = Top-15 nach Score + top_news + featured; Posts kommen
    # aus dem post_cache (reiner Cache-Lookup, keine LLM-Kosten). Jeder Post
    # traegt weiterhin Link + story_id, Frontend matcht exakt per Link.
    _post_link_cands = [n.get("link", "") for n in
                        sorted(news_list, key=lambda x: -(x.get("score") or 0))[:15]]
    _post_link_cands += [tn.get("link", "") for tn in top_news]
    _post_link_cands += list(featured_links or [])
    posts_list = []
    _pl_seen = set()
    for _lnk in _post_link_cands:
        if not _lnk or _lnk in _pl_seen:
            continue
        _pl_seen.add(_lnk)
        _pc = post_cache.get(_lnk, {})
        if not _pc.get("teaser"):
            continue
        posts_list.append({
            "teaser":     _pc.get("teaser", ""),
            "erklaerung": _pc.get("erklaerung", ""),
            "thread":     _pc.get("thread", []),
            "link":       _lnk,
            "story_id":   link_to_cluster_info.get(_lnk, {}).get("story_id", ""),
            # 27.09.26 X-Tor: False = Teaser nicht gedeckt -> Startseite zeigt die Zusammenfassung
            "tor_ok":     (_pc.get("tor") or {}).get("ok"),
        })

    # Roundups als separates Feld – Material zum Abgleich, nicht in der News-Liste.
    # Frontend und Breaking-Karte lesen nur "news" und ignorieren dieses Feld.
    roundups_list = []
    for n in roundup_items:
        link = n.get("link", "")
        h = history.get(link)
        fs = h["first_seen"] if h else heute
        roundups_list.append({
            "title":      n.get("title", ""),
            "link":       link,
            "source":     n.get("source", ""),
            "date":       fs,
            "first_seen": fs,
        })

    try:
        beleg_stat = belegarchiv_aktualisieren(proj_dir if proj_dir.exists() else Path("."), news_list)
    except Exception as e:                      # Invariante: nie die Pipeline blockieren
        logger.warning("Belegarchiv-Schritt fehlgeschlagen (%s) - Pipeline laeuft weiter", e)
        beleg_stat = {"aktiv": False, "fehler_schritt": str(e)[:120]}
    # Ursprungsquelle fuer AlignedNews- und Digg-Meldungen (15.11.26, siehe X_URSPRUNG_AKTIV).
    # Hoechstens 20 Abrufe und 60 Sekunden je Lauf. Darf den Lauf nie kippen.
    if X_URSPRUNG_AKTIV:
        try:
            import x_ursprung
            # 16.11.26: dazu Plauderei-Pruefung fuer Digg (siehe PLAUDEREI_JEV_MODUS)
            _xu = x_ursprung.nachtragen(proj_dir if proj_dir.exists() else Path("."), news_list,
                                        pruefer=_plauderei_pruefer())
            _plauderei_anwenden(news_list, (_xu or {}).get("urteile") or {})
        except Exception as e:
            logger.exception("X-Ursprung uebersprungen (Pipeline unbeeinflusst): %s", e)
    # ── Themenkette (14.09.26 Schatten, 19.09.26 Anzeige): ordnet Artikel den
    #    Entwicklungslinien von HuggingNews zu und schreibt themenketten.json.
    #    19.09.: laeuft jetzt VOR news.json, damit die Linien fuer die Anzeige aus
    #    DIESEM Lauf stammen (vorher erst danach -> ein Lauf Verzug). Kill-Switch
    #    = diesen Block entfernen oder Secret HUGGINGNEWS_API loeschen. Details:
    #    themenkette_shadow.py, Plan ox-analyse/PLAN_140926_Themenkette.md.
    try:
        from themenkette_shadow import update_themenketten_shadow
        update_themenketten_shadow(proj_dir if proj_dir.exists() else Path("."), news_list, _call_llm_api)
    except Exception as e:
        logger.exception("Themenkette uebersprungen (Pipeline unbeeinflusst): %s", e)
    # ── Story-Registry (20.07.26 Shadow, 30.09.26 vorgezogen): lief bisher erst nach
    #    update_archive(). _markiere_dubletten() liest die Registry aber schon HIER -
    #    frische Meldungen waren beim Markieren noch unbekannt, Dubletten fielen erst
    #    einen Lauf spaeter auf, die Karten entstehen aber im ersten Lauf. Die Registry
    #    braucht nur news_list (archive.json nur fuer Wortfrequenzen). Kill-Switch:
    #    Block wieder hinter update_archive() setzen. Details: story_registry_shadow.py.
    try:
        from story_registry_shadow import update_story_registry_shadow, JUDGE_MODELLE
        update_story_registry_shadow(proj_dir if proj_dir.exists() else Path("."),
                                     news_list, cluster_news, _call_llm_api, JUDGE_MODELLE)
    except Exception as e:
        logger.exception("Shadow-Registry uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Werbe-Pruefung per Jev (23.10.26, s. WERBUNG_JEV_MODUS): vor Cluster-Jev und Ranking, damit
    # eine abgewertete Ankuendigung keinen Top-12-Platz und keine Karte mehr bekommt.
    try:
        _jev_werbung_pruefen(news_list)
    except Exception as e:
        logger.exception("WERBUNG-JEV uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Cluster-Zusammenlegung per Jev (23.10.26 scharf, s. CLUSTER_JEV_MODUS): vor den Dubletten-
    # Markierungen, der Morgenlage und dem SSR, damit alle mit den zusammengelegten Storys arbeiten.
    try:
        _cluster_treffer = _jev_cluster_schatten(news_list,
                                                 proj_dir if proj_dir.exists() else Path("."))
        _jev_cluster_zusammenlegen(news_list, _cluster_treffer)
    except Exception as e:
        _cluster_treffer = []
        logger.exception("CLUSTER-JEV uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Fokus-Abstand (23.11.26), siehe FOKUS_NAH. Nie blockierend.
    try:
        _fokus_nah_setzen(news_list)
    except Exception as e:
        logger.exception("FOKUS-NAH uebersprungen (Pipeline unbeeinflusst): %s", e)
    _dub_jev = _markiere_dubletten(news_list, proj_dir if proj_dir.exists() else Path("."))
    # 15.11.26: Jev-Hinweise fuer "Vermutlich verwandt" in belege.html, siehe VERWANDT_JEV_AKTIV.
    try:
        _jev_verwandt_hinweise(news_list, proj_dir if proj_dir.exists() else Path("."))
    except Exception as e:
        logger.exception("VERWANDT-JEV uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Linien fuer Startseite/Overlay (19.09.26): setzt n["linie"], liefert die Linien
    # als eigenes Feld. Nur lesen, nie blockieren. Kill-Switch: linien = {} setzen.
    try:
        from themenkette_shadow import linien_fuer_anzeige
        linien = linien_fuer_anzeige(proj_dir if proj_dir.exists() else Path("."), news_list)
    except Exception as e:
        logger.exception("Linien-Anzeige uebersprungen (Pipeline unbeeinflusst): %s", e)
        linien = {}
    # Automatische Dossiers je grosser Linie (27.09.26). Fail-open, siehe _linien_dossiers().
    # Frische (noch nicht archivierte) Ereignisse kommen ohne "z" aus themenkette_shadow -
    # Zusammenfassung per Link aus news_list nachziehen (Dossier + Overlay brauchen sie).
    try:
        _zsm = {n.get("link"): n.get("summary") for n in news_list if n.get("link") and n.get("summary")}
        for _l in linien.values():
            for _e in _l.get("e", []):
                if not _e.get("z") and _zsm.get(_e.get("l")):
                    _e["z"] = _zsm[_e["l"]]
    except Exception as e:
        logger.warning("Linien: Zusammenfassungen nicht nachgezogen: %s", e)
    try:
        _linien_dossiers(linien, post_cache)
        save_post_cache(_cfg_base, post_cache)
    except Exception as e:
        logger.exception("Linien-Dossiers uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Reportage-Kapitel (30.09.26): Kapiteltext + Bild je Ereignis, siehe _linien_kapitel().
    try:
        _feed_texte = {n.get("link"): n.get("feed_text") for n in alle_news
                       if n.get("link") and n.get("feed_text")}
        _linien_kapitel(linien, post_cache, news_list, _existing_archive, _feed_texte)
        save_post_cache(_cfg_base, post_cache)
    except Exception as e:
        logger.exception("Linien-Kapitel uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Anbieter je Meldung fuer die Top-Plaetze (16.11.26), siehe TOP_JE_ANBIETER. Vor den
    # Schlagzeilen, weil deren Kandidaten die Top-Plaetze enthalten. Nie blockierend.
    try:
        for _n in news_list:
            _n.pop("anbieter", None)
            _a = _top_anbieter(_n.get("title")) if TOP_JE_ANBIETER else []
            if _a:
                _n["anbieter"] = _a
        _oben = _top_auswahl(news_list)
        logger.info("Top-Plaetze (je Anbieter hoechstens %d): %s", TOP_JE_ANBIETER,
                    " | ".join("%s [%s]" % ((n.get("title") or "")[:50], ",".join(n.get("anbieter") or []))
                               for n in _oben))
    except Exception as e:
        logger.exception("Top-Anbieter uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Aufmacher-Wechsel (16.11.26), siehe AUFMACHER_WECHSEL_LAEUFE. Liest den Verlauf aus der
    # news.json des vorigen Laufs. Nie blockierend: im Fehlerfall bleibt der Aufmacher, wie er ist.
    _aufmacher_pause, _aufmacher_verlauf = "", []
    try:
        _vorige_nj = (proj_dir if proj_dir.exists() else Path(".")) / "news.json"
        _verlauf_alt = []
        if _vorige_nj.exists():
            _verlauf_alt = (json.loads(_vorige_nj.read_text(encoding="utf-8")) or {}).get("aufmacher_verlauf") or []
        _gepinnt = bool(set(featured_links or []) & {n.get("link") for n in news_list})
        _aufmacher_pause, _serie, _aufmacher_verlauf = _aufmacher_wechsel(
            news_list, _verlauf_alt, _gepinnt, datum)
        _oben2 = _top_auswahl(news_list, 2)
        if _aufmacher_pause and len(_oben2) > 1:
            logger.info("AUFMACHER-WECHSEL: Serie %d, '%s' (%s) -> '%s' (%s)", _serie,
                        (_oben2[0].get("title") or "")[:60], _oben2[0].get("score"),
                        (_oben2[1].get("title") or "")[:60], _oben2[1].get("score"))
        elif _oben2:
            logger.info("Aufmacher: Serie %d, kein Wechsel%s, '%s' (%s)%s", _serie,
                        " (gepinnt)" if _gepinnt else "", (_oben2[0].get("title") or "")[:60],
                        _oben2[0].get("score"),
                        (" vor %s" % _oben2[1].get("score")) if len(_oben2) > 1 else "")
    except Exception as e:
        _aufmacher_pause = ""
        logger.exception("Aufmacher-Wechsel uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Scampy-Post fuer jeden Top-Platz (17.11.26), siehe POSTS_FUER_TOP_PLAETZE. Erst hier steht
    # fest, welche Meldungen oben stehen. Nie blockierend: im Fehlerfall zeigt die Karte wie bisher
    # ihre eigene Zusammenfassung.
    if POSTS_FUER_TOP_PLAETZE:
        try:
            _oben_alle = [n for n in _top_auswahl(news_list) if n.get("link")]
            _fehlt = [n for n in _oben_alle if not (post_cache.get(n["link"]) or {}).get("teaser")]
            if _fehlt:
                logger.info("Top-Plaetze ohne Scampy-Post: %d, schreibe nach: %s", len(_fehlt),
                            " | ".join((n.get("title") or "")[:50] for n in _fehlt))
                # Meldungen aus dem Archiv fehlen in _summary_by_link: Titel und Zusammenfassung aus news_list
                _summ = dict(_summary_by_link)
                for n in _fehlt:
                    if not _summ.get(n["link"]):
                        _summ[n["link"]] = {"title_de": n.get("title", ""), "summary": n.get("summary", "")}
                _posts_erzeugen(_fehlt, [], _summ)
            _exportiert = {p.get("link") for p in posts_list}
            _neu_export = 0
            for n in _oben_alle:
                _pc = post_cache.get(n["link"]) or {}
                if n["link"] in _exportiert or not _pc.get("teaser"):
                    continue
                posts_list.append({
                    "teaser":     _pc.get("teaser", ""),
                    "erklaerung": _pc.get("erklaerung", ""),
                    "thread":     _pc.get("thread", []),
                    "link":       n["link"],
                    "story_id":   n.get("story_id") or link_to_cluster_info.get(n["link"], {}).get("story_id", ""),
                    "tor_ok":     (_pc.get("tor") or {}).get("ok"),
                })
                _neu_export += 1
            _ohne = sum(1 for n in _oben_alle if not (post_cache.get(n["link"]) or {}).get("teaser"))
            logger.info("Top-Plaetze mit Scampy-Post: %d von %d (%d nachgeschrieben, %d nachexportiert)",
                        len(_oben_alle) - _ohne, len(_oben_alle), len(_fehlt) - _ohne if _fehlt else 0,
                        _neu_export)
        except Exception as e:
            logger.exception("Top-Platz-Posts uebersprungen (Pipeline unbeeinflusst): %s", e)
    # Schlagzeile + Anriss fuer die Hero-Kandidaten (27.10.26), nie blockierend
    try:
        _schlagzeilen_anrisse(news_list, alle_news, featured_links, post_cache)
        save_post_cache(_cfg_base, post_cache)
    except Exception as e:
        logger.exception("Schlagzeilen uebersprungen (Pipeline unbeeinflusst): %s", e)
    # 15.11.26: Werbe-Links fuer generate_news_cards.py, damit eine schon vorhandene Karte
    # rausfliegt. Dazu Archiv-Eintraege, deren Verlagsadresse Werbung zeigt: update_archive
    # nimmt sie gleich danach raus, danach weiss sonst niemand mehr davon.
    if WERBUNG_LINKS:
        for _l, _h in history.items():
            if _ist_werbe_link({"link": _l, "link_verlag": (_h or {}).get("link_verlag")}):
                _WERBUNG_GEFUNDEN.add(_l)
    news_json_data = {
        "stand":    datum,
        "news":     news_list,
        "linien":   linien,
        "posts":    posts_list,
        "roundups": roundups_list,
        "feed_uebernahme": feed_uebernahme,
        "top_halt": top_halt_stat,
        "gn_aufloesung": dict(_gn_stat),
        "belegarchiv": beleg_stat,
        "briefing": _tagesbriefing(news_list, proj_dir if proj_dir.exists() else Path("."),
                                   heute, datum),
        "cluster_schatten": _cluster_treffer,
        "dub_jev": _dub_jev,
        "werbung_links": sorted(l for l in _WERBUNG_GEFUNDEN if l),
        "top_je_anbieter": TOP_JE_ANBIETER,
        "aufmacher_pause": _aufmacher_pause,
        "aufmacher_verlauf": _aufmacher_verlauf,
        "fallschirm": _fallschirm_neu,
    }
    if ARCHIV_TAGE_EXPORT:
        try:
            news_json_data["archiv_tage"] = _archiv_tage_zaehlen(
                proj_dir if proj_dir.exists() else Path("."), news_list)
            logger.info("Archiv-Tage: %d Tage, %d Meldungen", len(news_json_data["archiv_tage"]),
                        sum(news_json_data["archiv_tage"].values()))
        except Exception as e:
            logger.warning("Archiv-Tage uebersprungen (Pipeline unbeeinflusst): %s", e)

    # Meldungsseiten (28.10.26): eine Seite je Story fuer Google, siehe meldungsseiten.py.
    # Laeuft VOR news.json, weil es je Meldung das Feld "seite" setzt (Startseite verlinkt es).
    if MELDUNGSSEITEN_AKTIV:
        try:
            import meldungsseiten
            meldungsseiten.erzeuge(proj_dir if proj_dir.exists() else Path("."), news_json_data)
        except Exception as e:
            logger.exception("Meldungsseiten uebersprungen (Pipeline unbeeinflusst): %s", e)

    if proj_dir.exists():
        write_json_file(proj_dir / "news.json", news_json_data)
    else:
        write_json_file(Path("news.json"), news_json_data)
    try:                                   # 25.09.26 (D4), nie blockierend
        _verworfen_schreiben((proj_dir if proj_dir.exists() else Path(".")) / "verworfen.json",
                             _VERWORFEN_LISTE)
    except Exception as e:
        logger.info("verworfen.json nicht geschrieben: %s", e)

    # ── SSR / Pre-Rendering: aktuelle News als echtes HTML in index.html ──
    # (für Crawler & KI-Bots, die kein JavaScript ausführen)
    try:
        inject_ssr(proj_dir if proj_dir.exists() else Path("."), news_json_data)
    except Exception as e:
        logger.exception("SSR-Injektion fehlgeschlagen: %s", e)
    try:
        inject_admin_posts(proj_dir if proj_dir.exists() else Path("."), news_json_data)
    except Exception as e:
        logger.exception("Admin-Posts SSR fehlgeschlagen: %s", e)

    # ── archive.json kumulativ schreiben ──────────────────────────────────
    def update_archive(base_dir):
        archive_path = base_dir / "archive.json"
        try:
            if archive_path.exists():
                existing = json.loads(archive_path.read_text(encoding="utf-8"))
            else:
                existing = []
        except Exception:
            existing = []

        _cap_inflated_base_scores(existing)  # Einmal-Migration 04.07.26, s. Funktion

        # 14.11.26: Heise-Sammelsendungen, die vor dem Filter ins Archiv kamen, wieder
        # raus (nur dieses Muster, die alten Roundup-Muster koennten uebersetzte Titel treffen).
        _vorher = len(existing)
        existing = [e for e in existing if not _ist_heise_sammelsendung(e) and not _ist_tagessammlung(e)]
        if len(existing) < _vorher:
            logger.info("Archiv: %d Heise-Sammelsendung(en) oder Tagessammlung(en) entfernt", _vorher - len(existing))

        # 14.11.26: heise-Angebote (Werbung), die vor dem Filter ins Archiv kamen. Der
        # Archiv-Titel ist uebersetzt, darum zusaetzlich der Rohtitel aus summary-cache.json.
        if WERBUNG_HEISE:
            _roh = load_summary_cache(base_dir)
            _vorher = len(existing)
            existing = [e for e in existing
                        if not (_ist_heise_angebot(e.get("title"))
                                or _ist_heise_angebot((_roh.get(e.get("link")) or {}).get("title_orig")))]
            if len(existing) < _vorher:
                logger.info("Archiv: %d heise-Angebot(e) (Werbung) entfernt", _vorher - len(existing))

        # 15.11.26: Depot-Tipps des CNBC Investing Club, die vor dem Filter ins Archiv kamen.
        # archiv-monate bleibt unangetastet (Suche, Abdeckung), wie bei den Heise-Filtern.
        _vorher = len(existing)
        existing = [e for e in existing if not _ist_cnbc_club(e)]
        if len(existing) < _vorher:
            logger.info("Archiv: %d CNBC-Investing-Club-Beitrag/Beitraege entfernt", _vorher - len(existing))

        # 15.11.26: Werbe-Links (auch ueber link_verlag) und Podcasts/Newsletter, die vor dem
        # Filter ins Archiv kamen. Fuer Newsletter zaehlt nur der Rohtitel aus
        # summary-cache.json, nie der uebersetzte Archiv-Titel. archiv-monate bleibt unangetastet.
        _links_vorher = {e.get("link") for e in existing if isinstance(e, dict)}
        if WERBUNG_LINKS:
            _vorher = len(existing)
            existing = [e for e in existing if not _ist_werbe_link(e)]
            if len(existing) < _vorher:
                logger.info("Archiv: %d Werbe-Link(s) entfernt", _vorher - len(existing))
        if ROUNDUP_PODCAST_NEWSLETTER:
            _roh = load_summary_cache(base_dir)
            _vorher = len(existing)
            existing = [e for e in existing if not _ist_podcast_newsletter(
                e, (_roh.get(e.get("link")) or {}).get("title_orig") or "")]
            if len(existing) < _vorher:
                logger.info("Archiv: %d Podcast(s)/Newsletter entfernt", _vorher - len(existing))
        # Dublettenvermerke auf eine gerade entfernte Meldung streichen. Sonst zeigt der
        # Belegstrang fuer die echte Meldung einen Platzhalter statt der Meldung selbst
        # (15.11.: 14 Archiv-Meldungen zeigten auf "World in Brief", "Morning Bid" usw.).
        _entfernt = _links_vorher - {e.get("link") for e in existing if isinstance(e, dict)}
        _gestrichen = 0
        for e in existing:
            if isinstance(e, dict) and e.get("dub_von") and e["dub_von"] in _entfernt:
                e.pop("dub_von", None)
                _gestrichen += 1
        if _gestrichen:
            logger.info("Archiv: %d Dublettenvermerk(e) auf entfernte Meldungen gestrichen", _gestrichen)

        # Scoring-Fix (02.07.26): base_score-Heilung erreicht jetzt auch das
        # ARCHIV. Vorher heilte nur news.json (max(hist, raw) dort), aber
        # bestehende Archiv-Eintraege behielten ihren alten base_score fuer
        # immer - eine am Tag 0 schlecht bewertete Story (z.B. Fable-5-Relaunch
        # am 28.06.: base 5, weil Cluster fragmentiert + Primaerquelle gefiltert)
        # blieb im Archiv/in der Statistik dauerhaft vergiftet, und
        # build_history_map() las den giftigen Wert bei jedem Lauf neu ein.
        healed_by_link = {n["link"]: n for n in news_list if n.get("link")}
        for entry in existing:
            h = healed_by_link.get(entry.get("link"))
            if not h:
                continue
            try:
                if float(h.get("base_score", 0)) > float(entry.get("base_score", 0)):
                    entry["base_score"] = h["base_score"]
                    if h.get("label"):
                        entry["label"] = h["label"]
            except (TypeError, ValueError):
                pass
            # 15.11.26: Ursprungsquelle (siehe X_URSPRUNG_AKTIV) auch an alte Archiv-Eintraege.
            if h.get("link_ursprung"):
                for _feld in _X_URSPRUNG_FELDER:
                    entry[_feld] = h.get(_feld) or ""
            # Bild-Heilung (09.09.26): update_archive() legt nur NEUE Links an,
            # bestehende Eintraege wurden nie aktualisiert. Ein per Nachfass
            # gefundenes Bild landete deshalb zwar in news.json, aber nie im
            # Archiv - beim naechsten Lauf las build_history_map() wieder das
            # leere Feld ein und der Artikel war erneut ohne Bild. Genau daran
            # haben sich die 473 leeren Felder festgesetzt.
            if h.get("image") and not entry.get("image"):
                entry["image"] = h["image"]
            if h.get("img_try"):
                entry["img_try"] = h["img_try"]
            if h.get("link_verlag") and not entry.get("link_verlag"):
                entry["link_verlag"] = h["link_verlag"]
            # 19.11.26: update_archive() uebernimmt den Titel eines bekannten Links sonst nie.
            # Ein Titel mit fremden Buchstaben (siehe _fremde_buchstaben) bliebe darum im Archiv
            # und spaeter in archiv-monate stehen, auch wenn news.json laengst die saubere
            # Uebersetzung zeigt. Getauscht wird nur, wenn der neue Titel samt Text gar keine
            # fremden Buchstaben hat. Steht ein Zeichen schon im Original (etwa ein griechisches
            # Tau), hat der neue Titel es auch, und nichts aendert sich. news_list enthaelt nur
            # Meldungen, die der Sprach-Guard durchgelassen hat, also keinen englischen Rohtitel.
            if h.get("title") and _fremde_buchstaben((entry.get("title") or "") + " "
                                                     + (entry.get("summary") or "")) \
                    and not _fremde_buchstaben(h["title"] + " " + (h.get("summary") or "")):
                logger.info("Archiv: Titel mit fremden Buchstaben ersetzt: %s -> %s",
                            (entry.get("title") or "")[:70], h["title"][:70])
                entry["title"] = h["title"]
                if h.get("summary"):
                    entry["summary"] = h["summary"]
            # 15.11.26: Dublettenvermerk des aktuellen Laufs gilt, siehe ARCHIV_DUB_NACHZIEHEN.
            if ARCHIV_DUB_NACHZIEHEN:
                for _feld in ("dub_von", "dub_quellen"):
                    if h.get(_feld):
                        entry[_feld] = h[_feld]
                    else:
                        entry.pop(_feld, None)

        # 15.11.26: alte Vermerke der Meldungen, die nur noch im Archiv stehen, mit Jev
        # nachpruefen (siehe ARCHIV_DUB_JEV_MAX). Darf den Lauf nie kippen.
        try:
            _archiv_dub_nachpruefen(existing, set(healed_by_link), base_dir)
        except Exception as e:
            logger.warning("Archiv-Dublettenpruefung uebersprungen: %s", e)

        seen_links = {n["link"] for n in existing if n.get("link")}
        new_entries = [n for n in news_list if n.get("link") and n["link"] not in seen_links]
        # Neuestes vorne
        merged = new_entries + existing
        # Bug-Fix (26.06.26): Cap war bisher eine feste Anzahl (2000 Eintraege),
        # KEIN Zeit-Cutoff. Bei steigender Publishing-Rate waechst die Datei in
        # MB/Tag, und "10 Tage" war nie wirklich das Kriterium. Daniels Wunsch:
        # explizit 10 Tage. Fix: nach first_seen filtern statt nach Anzahl
        # abzuschneiden. ARCHIVE_MAX_AGE_DAYS bewusst getrennt von MAX_AGE_DAYS
        # (gilt fuer news.json/Startseite, 5 Tage) - das Archiv soll laenger
        # vorhalten als die Startseite, aber nicht unbegrenzt wachsen.
        ARCHIVE_MAX_AGE_DAYS = 10
        behalten = [
            n for n in merged
            if _days_since(n.get("first_seen")) <= ARCHIVE_MAX_AGE_DAYS
        ]
        # Sicherheits-Cap bleibt zusaetzlich bestehen (falls an einem Tag
        # ungewoehnlich viele Artikel durchlaufen) - 2000 ist jetzt ein reines
        # Notfall-Limit, kein normales Verhalten mehr.
        behalten = behalten[:2000]
        # Monatsarchiv (28.09.26, Daniels Wunsch): was aus archive.json faellt,
        # wird nicht mehr geloescht, sondern nach archiv-monate/YYYY-MM.json
        # verschoben. archive.json bleibt klein (Startseite/Archivseite laden es),
        # die Monatsdateien halten alle alten Links. Backfill Mai-Sept aus dem
        # Mirror ki_news_mirror_260926.git. Darf den Lauf nie kippen.
        try:
            _behalten_links = {n.get("link") for n in behalten}
            _monatsarchiv_ablegen(base_dir, [n for n in merged if n.get("link") not in _behalten_links])
        except Exception as e:
            logger.warning("Monatsarchiv uebersprungen (archive.json unberuehrt): %s", e)
        merged = behalten
        # NEU: Score-Verfall auf das GANZE Archiv neu anwenden, damit auch alte
        # Einträge in der Statistik-Seite über die Zeit absinken (idempotent aus
        # base_score + first_seen). Migriert alte Einträge ohne diese Felder.
        apply_decay_to_entries(merged)
        try:
            archive_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info("archive.json aktualisiert: %d Eintraege gesamt (Score-Verfall angewandt)", len(merged))
        except Exception as e:
            logger.exception("Fehler beim Schreiben archive.json: %s", e)

    if proj_dir.exists():
        update_archive(proj_dir)
    else:
        update_archive(Path("."))

    # ── Story-Registry SHADOW-MODE (20.07.26): loggt "haette angedockt" +
    #    fuehrt Story-Merges (Pass 1-3). Veraendert NICHTS am Kern-Pipeline-
    #    Output (Scoring/Karten/Telegram unberuehrt) - Kill-Switch = diesen
    #    Block entfernen. Details/Vertrag: story_registry_shadow.py.
    #    11.08.2026: laeuft jetzt VOR dem Entity-Graph-Schritt (statt danach),
    #    damit dessen Story-Zuordnung fuer den heutigen Lauf schon steht, wenn
    #    update_entity_graph() sie unten liest (link_to_story_map).
    #    30.09.26: noch weiter vorgezogen, vor _markiere_dubletten() (siehe dort).

    # ── Entity-Graph kumulativ fortschreiben (Phase 2, 16.07.26) ──────────
    # 11.08.2026: erste tatsaechliche LIVE-Nutzung der Shadow-Registry (bisher
    # reiner Logger). link_to_story_map() ist read-only, fail-safe (leeres
    # dict bei jedem Fehler -> update_entity_graph faellt automatisch auf sein
    # bisheriges Link-only-Verhalten zurueck, siehe Docstring dort). Kill-
    # Switch fuer NUR diesen Schritt: link_to_story wieder auf None setzen.
    try:
        from story_registry_shadow import link_to_story_map
        _link_to_story = link_to_story_map(proj_dir if proj_dir.exists() else Path("."))
    except Exception as e:
        logger.info("link_to_story_map nicht verfuegbar (%s) - Entity-Graph zaehlt wie bisher pro Link", e)
        _link_to_story = None
    update_entity_graph(proj_dir if proj_dir.exists() else Path("."), news_list, link_to_story=_link_to_story)

    # ── X-Beiträge: fehlende Vorschaubilder serverseitig ergänzen ──────────
    update_media_xpost_images(proj_dir if proj_dir.exists() else Path("."))

    # ── hashtags/hashtags.json aktualisieren ──────────────────────────────
    def update_hashtags(base_dir):
        """Extrahiert Hashtags aus Quellen + News-Titeln und mergt in hashtags.json."""
        hashtag_dir = base_dir / "hashtags"
        hashtag_path = hashtag_dir / "hashtags.json"
        try:
            hashtag_dir.mkdir(exist_ok=True)
            if hashtag_path.exists():
                existing_data = json.loads(hashtag_path.read_text(encoding="utf-8"))
                existing_tags = set(existing_data.get("tags", []))
            else:
                existing_tags = set()
        except Exception:
            existing_tags = set()

        # Basis-Tags aus Quellen
        source_tags = {
            "The Decoder": "#TheDecoder",
            "TechCrunch AI": "#TechCrunch",
            "Ars Technica": "#ArsTechnica",
            "MIT Tech Review": "#MITTechReview",
            "Heise": "#Heise",
        }
        # Keyword-Tags aus Nachrichtentiteln generieren
        keyword_map = {
            "openai": "#OpenAI", "chatgpt": "#ChatGPT", "gpt": "#GPT",
            "claude": "#Claude", "anthropic": "#Anthropic",
            "gemini": "#Gemini", "google": "#Google",
            "meta ai": "#MetaAI", "llama": "#Llama",
            "mistral": "#Mistral", "deepseek": "#DeepSeek",
            "nvidia": "#Nvidia", "gemma": "#Gemma",
            "agent": "#AIAgent", "llm": "#LLM",
            "roboter": "#Robotik", "automation": "#Automation",
            "sicherheit": "#AISafety", "datenschutz": "#Datenschutz",
        }
        new_tags = set()
        for n in alle_news:
            title_lower = n["title"].lower()
            # Quellen-Tag
            src_tag = source_tags.get(n.get("source", ""))
            if src_tag:
                new_tags.add(src_tag)
            # Keyword-Tags aus Titel
            for kw, tag in keyword_map.items():
                if kw in title_lower:
                    new_tags.add(tag)

        # Immer vorhandene Basis-Tags
        base_tags = {"#KI", "#AI", "#AINews", "#KünstlicheIntelligenz", "#LLM"}
        merged = sorted(base_tags | existing_tags | new_tags)

        try:
            hashtag_path.write_text(
                json.dumps({"tags": merged}, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            logger.info("hashtags.json aktualisiert: %d Tags", len(merged))
        except Exception as e:
            logger.exception("Fehler beim Schreiben hashtags.json: %s", e)

    if proj_dir.exists():
        update_hashtags(proj_dir)
    else:
        update_hashtags(Path("."))

    # ── HTML generieren ───────────────────────────────────────────────────────
    pfad = create_html(alle_news, parsed, summaries)

    # ── Modell-Registry fortschreiben (21.08.26) ──────────────────────────
    #    Fuettert das Registry-Panel in Archiv.html: Zuordnung Artikel ->
    #    Modell/Anbieter plus die vier Facetten je Artikel. Ohne diesen
    #    Schritt veralteten die Zuordnungen mit jedem Lauf um einen Tag und
    #    mussten von Hand nachgezogen werden.
    #
    #    Bewusst die letzte Handlung des Laufs: news.json steht seit 3307,
    #    Telegram lief bei 3102, hier kann nichts mehr kaputtgehen.
    #    Kill-Switch = diesen Block entfernen; die Website faellt dann auf den
    #    zuletzt gepushten Registry-Stand zurueck und bleibt bedienbar.
    #
    #    Auch SystemExit wird gefangen: die Bausteine unter registry_bau/ sind
    #    Kommandozeilenwerkzeuge und melden Fehler mit `raise SystemExit`, das
    #    ein blosses `except Exception` durchlaesst.
    try:
        from registry_bau.lauf import registry_schritt
        registry_schritt(proj_dir if proj_dir.exists() else Path("."), logger)
    except (Exception, SystemExit) as e:
        logger.exception("Registry-Schritt uebersprungen (Pipeline unbeeinflusst): %s", e)

    # ── Lauf-Bilanz (26.08.26, Begruendung bei _BATCH_VERSUCHE oben) ──────
    # Eine Zeile, aus der der taegliche Check ablesen kann, ob die
    # Modellliste noch traegt - ohne 500 Batch-Zeilen auszuzaehlen.
    try:
        _ok_gesamt = sum(_BATCH_OK.values())
        _traeger = ", ".join(
            "%s %dx" % (m, c) for m, c in sorted(_BATCH_OK.items(), key=lambda kv: -kv[1])
        ) or "keiner"
        logger.info(
            "BILANZ: Batches %d versucht / %d OK | Traeger: %s | Sprach-Guard verwarf %d Artikel | Sprach-ID: %s",
            _BATCH_VERSUCHE, _ok_gesamt, _traeger, _GUARD_VERWORFEN,
            "py3langid" if _LANGID is not None else "FALLBACK Wortlisten (py3langid fehlt)",
        )
        # Mindest-Stichprobe 8 (nachgebessert 26.08.26 abends): die erste
        # Fassung warnte schon bei "1 von 1" und "3 von 5". Bei so wenigen
        # Batches ist ein dominierendes Modell keine Aussage, sondern Zufall -
        # eine Warnung, die bei jedem ruhigen Lauf angeht, wird genauso
        # ueberlesen wie die stumme Actions-Ausgabe des Modell-Waechters.
        # Zusaetzlich von >50% auf >=70% angehoben: dass EIN Free-Slot die
        # Mehrheit traegt, ist bei acht Modellen mit Rate-Limit normal.
        # 26.12.26: Traegt Claude die Mehrheit, ist das gewollt (UEBERSETZUNG_CLAUDE), keine Warnung.
        _top = max(_BATCH_OK.items(), key=lambda kv: kv[1]) if _BATCH_OK else ("", 0)
        if _ok_gesamt >= 8 and _top[1] >= _ok_gesamt * 0.7 and _top[0] != UEBERSETZUNG_CLAUDE:
            logger.warning(
                "BILANZ-WARNUNG: %s traegt %d von %d erfolgreichen Batches - die Modellliste "
                "ist halb tot. modell_check.py pruefen und Free-Slots nachbesetzen.",
                _top[0], _top[1], _ok_gesamt,
            )
        # Lauf-Waechter (17.10.26): sichtbar machen, wenn die Uebersetzung wirklich ausfaellt.
        # Annotation im Actions-Lauf + Telegram an Daniel (Secret ist im Schritt vorhanden).
        # Der Lauf selbst wird NICHT rot: Er soll weiter veroeffentlichen, was da ist.
        _alarme = _waechter_pruefen(_BATCH_VERSUCHE, _BATCH_OK, _GUARD_GEPRUEFT, _GUARD_VERWORFEN)
        for _a in _alarme:
            logger.error("WAECHTER: %s", _a)
            print("::warning title=KI News Waechter::%s" % _a, flush=True)
        if _alarme and TELEGRAM_TOKEN:
            _telegram_send_message("\u26a0\ufe0f <b>KI News Waechter</b>\n" + "\n".join(_alarme)
                                   + "\nModelle/OpenRouter-Guthaben pruefen (modell_check.py).")
    except Exception as e:      # Bilanz darf den Lauf nie kippen
        logger.warning("Bilanz-Zeile fehlgeschlagen: %s", e)
    try:
        _guthaben_melden()
    except Exception as e:      # die Guthaben-Warnung auch nicht
        logger.warning("Guthaben-Warnung fehlgeschlagen: %s", type(e).__name__)

    logger.info("KI News Lauf abgeschlossen.")


# -------------------------
# Entry Point
# -------------------------
if __name__ == "__main__":
    main()
