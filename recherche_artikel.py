#!/usr/bin/env python3
"""Recherche-Artikel (29.10.26, Daniel): aus mehreren Quellen zur selben Story ein eigener
Hintergrundartikel, inklusive offizieller Herstellerseite und deren Video/X-Post.

Unterschied zu dossier_automat/release_automat: Hier schreibt ein Sprachmodell Fliesstext
(Daniels Entscheidung B, 29.10.). Dafuer gelten harte Pruefungen, und nur was ALLE besteht,
geht automatisch raus ("wenn nach der Pruefung, dann raus damit"):

  1. Nur Quellenmaterial: Der Prompt verbietet Vorwissen. Jede Zahl, jedes Datum, jede Rolle
     und jede Person mit Kontext-Label muss im Material stehen (tools/deckungspruefung.pruefe,
     dieselbe Pruefung wie fuer die Einordnungen), dazu Produkt-/Firmennamen mit Ziffer oder
     Binnen-Grossbuchstabe (GPT-6, DeepMind) und jede Entitaet aus entities.json.
  2. Stil: kein Gedanken-/Halbgeviertstrich, kein Semikolon, kein Ausrufezeichen, keine
     Wir-Perspektive, keine Verbotswoerter, hoechstens ein Weichmacher, Laengen-Rahmen.
  3. Belege: jeder Absatz nennt mindestens eine Quellennummer.
  4. Pruefer-Modell (PRUEFER_MODELLE, seit 30.10.): je Absatz gegen die Fundstellen seiner Quellen,
     Antwort = Liste nicht gedeckter Aussagen, leer = bestanden. Alle Modelle ausgefallen = nicht
     bestanden. Jev (TypeSafe) laeuft nur noch im Schatten mit (Werte im Register, kein Einfluss).

Bestanden -> recherche/<slug>.html (indexierbar, recherche/sitemap.xml), meldungsseiten.py
verlinkt den Artikel als "Hintergrund" auf der Meldungsseite (ab dem naechsten Lauf).
Nicht bestanden -> artikel/entwurf/recherche-<slug>.html (noindex) mit Pruefbericht, damit
Daniel sieht, woran es lag. Eine Story wird nur einmal versucht (keine Kostenschleife).

Erweiterung (01.11.26, Daniel: "wie im Dossier"): Berichten zu einem veroeffentlichten Artikel
UPDATE_MIN_NEUE_MEDIEN weitere Medien, schreibt das Modell ihn mit alten und neuen Quellen neu.
Dieselben Pruefungen; bestanden -> gleiche Adresse, Vermerk "Aktualisiert am ...", alte Fassung
im Register (versionen). Nicht bestanden -> die alte Fassung bleibt online, der Versuch landet als
artikel/entwurf/recherche-<slug>-update.html. Hoechstens ein Versuch je Artikel und Tag, zaehlt
ins Tageslimit; nach einem Fehlversuch erst wieder, wenn noch weitere Medien dazukommen.

Laufende Faelle (10.11.26, Daniel, Plan R3): Ein Fall, der sich ueber Tage hinzieht, bekommt EINEN
Artikel, der fortgeschrieben wird. Anker ist die Linie (n["linie"] in news.json, dazu Thema-Zuordnungen
aus themenketten.json), nicht die story_id, die jeden Lauf neu vergeben wird. Auch ein Entwurf wird
fortgeschrieben. Nach KETTE_MAX_TAGE beginnt ein neuer Teil, der auf
den alten verweist. Dazu eine Zeitleiste aus den Ereignissen der Linie.
Schalter KETTEN ("schatten" = nur ins Log, "an", "aus").

Format (10.11.26, Daniel, Plan R4): kleine Quellennummern statt dauernd "laut X", Quellen unten kompakt,
immer ein Bild mit "Bild: Quelle", Kasten "Auf einen Blick" mit den harten Zahlen. Schalter FORMAT_R4.

Anker (10.11.26, Digg-Fund): Ein veroeffentlichter Artikel haengt an den Quellen, die er zitiert, nicht an
allen Links seines Clusters. Eine heutige Story braucht 2 gemeinsame Links. Schalter ANKER_ZITIERT.

Einziger Schreiber von recherche/ und artikel/entwurf/recherche-*.html (I5).
R5 (30.11.26): liest r5_freigaben.json (Schreiber: check_insta_queue.py), siehe R5_FREIGABE.
Laeuft als eigener Workflow-Schritt nach hersteller_feed.py, continue-on-error (I8).
Kill-Switch: RECHERCHE_AKTIV = False.

Aufruf: python3 recherche_artikel.py [--story SID] [--nur-entwurf] [--dry-run]
"""
import argparse
import hashlib
import html
import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import meldungsseiten as ms

RECHERCHE_AKTIV = True
BASE = Path(__file__).resolve().parent
ORDNER = BASE / "recherche"
REGISTER = ORDNER / "index.json"
ENTWURF_DIR = BASE / "artikel" / "entwurf"
SITE = "https://ki-news.live"
try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # Windows ohne tzdata (lokaler Test)
    BERLIN = timezone(timedelta(hours=1))

MIN_QUELLEN = 3                  # verschiedene Medien je Story
MIN_QUELLEN_MIT_HERSTELLER = 2   # ... oder 2, wenn die Herstellerseite dazukommt
MIN_TEXTQUELLEN = 2              # davon mit lesbarem Text (>= 600 Zeichen)
MAX_PRO_TAG = 4                  # zaehlt auch Entwuerfe und Erweiterungen; 01.11. von 2 auf 4 (Daniel)
MAX_PRO_LAUF = 1
# X-Belege (10.11.26, Daniel, Plan R1): X-Posts der HuggingNews-Kette (themenketten.json, Rolle
# source/support) plus darin verlinkte Originalseiten als weitere Belege, Modul x_belege.py.
# "schatten" = nur messen und ins Log schreiben, kein Artikel aendert sich. "aus" = Kill-Switch.
# MIN_QUELLEN gilt weiter: X-Posts ersetzen keine Medien (Daniel: "mindestens drei oder vier Quellen").
# "an" (R2, 17.11.26): Auswertung 10. bis 17.11., 45 Schatten-Zeilen, 39 mit HuggingNews-Kette, kein Fehler,
# keine Zeitgrenze. 20 Kandidaten kamen von unter 2 auf mindestens 2 Textquellen. Regel A: Originalseiten mit
# Text zaehlen als eigene Quelle, alle X-Posts zusammen hoechstens als eine, und mindestens eine
# klassische Textquelle (Medium oder Originalseite) bleibt Pflicht. X-Posts und Originalseiten stehen in
# der Quellenliste, zaehlen aber nicht als Medien (Register "medien", Erweiterungen, Medienzahl).
X_BELEGE = "an"
X_SCHATTEN_ZEIT_S = 45           # Zeitgrenze fuer alle Kandidaten eines Laufs zusammen (Test 10.11.: 6 in 19 s)
# Laufende Faelle (10.11.26, Daniel, Plan R3): "ich möchte gerne, dass es endlich zusammenhängende
# Recherche-Artikel gibt, auch wenn die sich über Tage hinziehen". Anlass: Der Huang-Fall lag am 10.11.
# mit 39 Meldungen in 13 Storys, die story_id wechselt jeden Lauf, und es gab 3 Entwuerfe (08., 09.,
# 10.11.), weil nur veroeffentlichte Artikel erweitert wurden. Anker ist jetzt die Linie aus
# themenkette_shadow.linien_fuer_anzeige (HuggingNews-Kettenfamilie ab 3 Ereignissen, Zuordnungen mit
# Zwei-Modell-Votum), siehe linien_zuordnung. Meldungen ohne Linie laufen wie bisher ueber die story_id.
# "schatten" = nur ins Log, was R3 taete, sonst alles wie vorher. "an" = ein Artikel je Linie.
# "aus" = Kill-Switch, auch keine Log-Zeile.
KETTEN = "an"
# Ketten-IDs wechseln (17.11.26 gemessen): Der Huang-Fall lief vom 10. bis 17.11. ueber 10 IDs
# (7388b260, e06153aa, 710e19c7, dc0d1dc3, 4854f00a, 3d77848d, 240b67ce, 69a7170f, 6bfdb08c, f203dca9),
# weil themenketten.json die Familien jeden Lauf neu bildet. Ein Artikel mit Linie wurde aber nur ueber
# dieselbe ID gefunden. Replay 15. bis 17.11. (27 Laeufe) mit "an" ohne Fix: 12 Schreibplaetze, 11 davon
# Nvidia/Huang, verteilt auf 6 Artikel, die Apple-Gesundheitsstudie wartete 5 Laeufe. Mit Fix: 10 Plaetze,
# 7 davon Nvidia/Huang auf 4 Artikel, Apple, Kalifornien gegen OpenAI und Asiens Boersen kamen dran.
# KETTEN_UEBER_IDS = True: Ein Artikel wird auch ueber gemeinsame Links gefunden, egal unter welcher ID er
# entstand. Teilt eine Linie mindestens 2 Links mit einem Artikel, der heute schon geschrieben wurde, wird
# sie heute nicht noch einmal geschrieben. False = Verhalten wie bisher.
KETTEN_UEBER_IDS = True
KETTE_MAX_TAGE = 7               # so lange wird ein Artikel fortgeschrieben, dann beginnt ein neuer Teil.
                                 # Daniel 10.11.: Meldungen bleiben etwa eine Woche in der Pipeline, Dauer-
                                 # themen wie Rechenzentren bringen aber jeden Tag etwas Neues.
ZEITLEISTE_MAX = 10              # Ereignisse in der Zeitleiste (das erste bleibt immer drin)
KETTE_NEUE_QUELLEN = 3           # so viele Plaetze im Prompt bleiben bei langen Faellen fuer neue Medien frei
# Format (10.11.26, Daniel, Plan R4). Gemessen 10.11.: "laut X" 2 bis 12 Mal je Artikel, 7 von 13
# veroeffentlichten Artikeln ohne Bild, obwohl jeder davon eine Quelle mit gespiegeltem Bild hatte.
# - Medien nur noch im Satz, wenn sich Quellen widersprechen oder nur ein Medium etwas meldet.
# - Quellen unten als eine Zeile mit Nummern (Vorbild Notebookcheck), Pruefhinweis kleiner.
# - Bild: Karte, sonst Bild der Hauptmeldung, sonst Bild einer anderen Meldung desselben Falls, sonst
#   Herstellerbild. Nur gespiegelte Bilder (ki_news_media), darunter "Bild: <Medium>".
# - Kasten "Auf einen Blick": 3 bis 5 Zeilen mit harten Zahlen, je mit Quellennummer. Code und Pruefer
#   pruefen jede Zeile. Ein Fehler darin haelt den Artikel nicht an, dann faellt nur der Kasten weg.
# False = Kill-Switch, Prompt und Seite wie vor R4.
FORMAT_R4 = True
BLICK_MIN, BLICK_MAX = 3, 5      # Zeilen im Kasten, sonst kein Kasten
BLICK_ZEICHEN = 140              # hoechstens je Zeile
# Feeds ohne eigenen Verlag, wie SAMMEL_FEEDS in insta_caption.py. Ihr Bild nur, wenn kein Medium eins hat.
BILD_SAMMEL = {"AlignedNews", "Digg AI", "China AI Labs"}
# Anker (10.11.26, Digg-Fund). Das Register haelt unter "links" alle Links des Clusters beim Schreiben, nicht
# nur die zitierten Quellen. Am 10.11. mischte der Cluster Fable 5.2 mit Meta Muse Ember (WCCFtech schreibt
# ueber beide): 16 Links, 8 zitiert. Die Erweiterung am 11.11. haette 3 von 7 Quellen zu Meta genommen, und
# Digg und TechCrunch zaehlten als neu, obwohl sie schon im Cluster waren. Darum, nur fuer veroeffentlichte
# Artikel: Anker = zitierte Quellen ("quellen_links", bei aelteren Artikeln aus der Quellenliste der Seite),
# eine heutige Story braucht ANKER_MIN_LINKS gemeinsame Links (wie R3 in _eintrag_zur_linie), und ein Medium
# aus dem alten Cluster zaehlt nicht als neu. Entwuerfe bleiben bei allen Links.
# False = Kill-Switch, Verhalten wie vorher ("quellen_links" wird trotzdem gespeichert, liest dann keiner).
ANKER_ZITIERT = True
ANKER_MIN_LINKS = 2
# Nachzug (10.11.26, Daniels Video). Die Fable-5.2-Seite zeigte das Video der Meta-Muse-Ember-Karte. Deren
# Hauptlink (TechCrunch zu Meta) stand im gemischten Cluster, zitiert hat der Artikel ihn nicht. Darum zaehlt
# fuer die Karte nur noch, was der Artikel als Quelle nennt (KARTE_NUR_ZITIERT). Ausserdem stand dort der
# 09.11., weil "stand" UTC ist (00:55 Uhr Berliner Zeit = 23:55 UTC am Vortag). Und der Boersengang-Artikel
# vom 10.11. hatte kein Bild: Die Recherche laeuft im Workflow vor bilder_spiegel.py, neue Meldungen haben
# dann noch kein image_local. seiten_nachziehen() prueft darum zu Beginn jedes Laufs die fertigen Seiten:
# Datum, Video einer nicht zitierten Karte, fehlendes Bild (SEITEN_NACHZIEHEN).
# False = Kill-Switch, Verhalten wie vorher.
KARTE_NUR_ZITIERT = True
SEITEN_NACHZIEHEN = True
# Recherche auf der Startseite (20.11.26, Daniel): recherche/neueste.json traegt die zuletzt veroeffentlichte
# Recherche, index.html haengt sie als sechste Folie hinter die Top 5 (solange juenger als 48 Stunden).
# Das Register (recherche/index.json, gut 400 KB) ist fuer die Startseite zu gross.
# False = Kill-Switch: Die Datei wird nicht mehr erneuert, die Startseite laesst die Folie nach 48 Stunden weg.
# Sofort abschalten geht in index.html (RECHERCHE_FOLIE = false).
NEUESTE_FOLIE = True
# Fall-Verweis (11.12.26, Plan Recherche-Faelle, Verknuepfung): Hat fall_automat.py einen Artikel einem Fall als
# Kapitel zugeordnet (fall/index.json und fall/<kurz>.json), fuehrt der Kicker "Fall: <Name>" zur Fall-Seite. Unter dem Anriss steht ein Hinweis mit Kapitelnummer und, wenn es ein neueres Kapitel gibt, dessen Titel.
# fall_automat.py laeuft nach der Recherche, seiten_nachziehen() zieht beides darum zu Beginn jedes Laufs nach.
# False = Kill-Switch: Der naechste Lauf nimmt Kicker-Link und Hinweis aus allen Seiten wieder heraus.
FALL_VERWEIS = True
_FALL_START, _FALL_ENDE = "<!-- FALL:START -->", "<!-- FALL:END -->"
_FALL_STIL = """
.kicker a.kicker-fall{color:inherit;text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
.fallhinweis{border:1px solid var(--linie);border-top:3px solid var(--akzent);border-radius:4px;padding:.7rem 1rem;margin:0 0 1.25rem;font-size:.9375rem}
.fallhinweis p{margin:.25rem 0}
.fallhinweis .fallhinweis-kopf{margin-top:0;font-size:.8125rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--akzent)}
""".strip()
# Recherche-Band (11.12.26, Daniel: "1 dann 2", Plan Recherche-Faelle Schritt 1): recherche/startseite.json traegt
# die BAND_ANZAHL zuletzt veroeffentlichten oder erweiterten Recherchen. ki_news.py rendert daraus den Bereich
# "Recherche" unter dem Aufmacher ins HTML (SSR:RECHERCHE), index.html laedt die Datei beim Oeffnen neu.
# False = Kill-Switch: Die Datei wird nicht mehr erneuert. Den Bereich selbst schaltet RECHERCHE_BAND in ki_news.py ab.
STARTSEITE_BAND = True
BAND_ANZAHL = 4
# Bild aus dem Archiv (11.11.26). Nach dem Merge blieb der Boersengang-Artikel trotzdem ohne Bild. Ursache:
# ki_news.py schreibt news.json in jedem Lauf neu, ohne image_local. Das setzt erst bilder_spiegel.py am Ende
# des Laufs. Nur archive.json behaelt die Felder. Meldungen der letzten 5 Tage hatten darum bei der Recherche
# nie ein gespiegeltes Bild, aeltere schon. bilder_aus_archiv() uebernimmt die Felder aus dem Archiv.
# False = Kill-Switch, Verhalten wie vorher.
BILD_AUS_ARCHIV = True
UPDATE_MIN_NEUE_MEDIEN = 2       # so viele weitere Medien, dann wird ein Artikel erweitert
MAX_MEDIEN_JE_ARTIKEL = 7        # passt zu JEV_MAX_QUELLTEXT (7 Quellen a TEXT_JE_QUELLE)
# Grosslage (23.11.26, Daniel: "das müsste wohl gleich mal bearbeitet werden"). Die Huang-Rueckkehr (s017)
# hatte ab 15:55 UTC 14 Medien und bekam keine Recherche. Das Tageslimit war seit 09:10 UTC voll, 2 der 4
# Plaetze waren gescheiterte Versuche. Ohne Limit haette die Kette sie trotzdem fallen lassen: Ein
# gescheiterter Versuch am Exportkontroll-Artikel sperrte die Linie "heute schon geschrieben (gleicher Fall)".
# Auf der Startseite stand darum weiter der Artikel zum Kurssturz von 09:05 UTC.
# Eine neue Story mit mindestens GROSSLAGE_MEDIEN Medien geht jetzt vor die Linien, bekommt bei vollem Limit
# GROSSLAGE_EXTRA_PRO_TAG Platz dazu und bis zu GROSSLAGE_MAX_MEDIEN Quellen (Jev im Schatten kappt bei
# JEV_MAX_QUELLTEXT, das entscheidet nichts). Kill-Switch: GROSSLAGE_MEDIEN = 0, dann wie vorher.
GROSSLAGE_MEDIEN = 8
GROSSLAGE_EXTRA_PRO_TAG = 1
GROSSLAGE_MAX_MEDIEN = 10
# B (24.11.26, Daniel: "b bauen"). Die Huang-Rueckkehr (s002, 17 Medien) fiel am 23.11. um 19 UTC aus den
# Kandidaten, weil ein einziger Google-News-Link schon im Kurssturz-Artikel von 09:05 UTC stand. kandidaten()
# warf jede Story mit irgendeinem Register-Link raus. Eine Grosslage faellt jetzt nur noch raus, wenn sie mit
# einem Registereintrag mindestens ANKER_MIN_LINKS Links teilt (alle Links des Eintrags). Dann ist es derselbe
# Fall, und er laeuft ueber Erweiterung oder Linie. False = Kill-Switch, wie vorher.
GROSSLAGE_EINZELLINK = True
# Je-Lauf-Takt (24.11.26, Daniel: "wäre es nicht praktischer bei jedem Lauf eine Recherche anstoßen zu können
# und nur überspringen wenn nichts neues dazu kommt"). Bisher hoechstens MAX_PRO_TAG Versuche am Tag, und ein
# Artikel oder eine Linie, die heute schon dran war, blieb bis zum naechsten Tag gesperrt. Ein Entwurf ohne
# Linie bekam nie einen zweiten Versuch (Huang-Rueckkehr 24.11. 04 UTC, Amazon-Decart 06 UTC).
# JE_LAUF = True: Jeder Lauf darf einen Versuch machen (MAX_PRO_LAUF). Ein Artikel oder Entwurf kommt wieder
# dran, sobald seit dem letzten Versuch UPDATE_MIN_NEUE_MEDIEN weitere Medien dazukamen, auch am selben Tag.
# Ohne neue Medien wird er uebersprungen. MAX_PRO_TAG_JE_LAUF ist nur noch der Kostendeckel (8 Laeufe am Tag).
# Jeder Versuch steht mit seinem Tag in "versuche" (Tageszaehler), weil ein Eintrag jetzt mehrmals am Tag
# dran sein kann. False = Kill-Switch, Verhalten wie vorher.
JE_LAUF = True
MAX_PRO_TAG_JE_LAUF = 8
# Ein Artikel oder Entwurf hoechstens so oft am Tag, damit eine heisse Lage nicht alle Plaetze nimmt
# (Folge-Simulation 17. bis 24.11.: Anthropic-Boersengang sonst 6 Mal am 19.11., Huang-Linie 5 Mal am 17.11.).
MAX_JE_EINTRAG_TAG = 3
# Linien-Doppel (25.11.26, Daniel: "Ja, bauen"). Um 14 UTC schrieb die Linie aa3a6a45 ("Jensen Huang kehrt zu
# Nvidia zurueck") einen neuen Artikel zum Kursrueckgang. Alle 5 Links ihrer Meldungen standen schon im
# Huang-Artikel von 11 UTC (Linie a4cc4eae), der Inhalt war grossteils gleich. Die Linien-Zuordnung verglich nur
# die zitierten Links des Artikels (0 gemeinsam). Findet eine Linie ueber ID und zitierte Links keinen Eintrag,
# zaehlt jetzt: Stecken mindestens ANKER_MIN_LINKS Links ihrer heutigen Meldungen schon in einem Eintrag (alle
# Links), ist es derselbe Fall. Was vorher gefunden wurde, bleibt gleich. Verglichen werden nur die heutigen
# Meldungen, nicht die Familien-Links, sonst haengt sich jede Folge-Lage an den ersten Artikel des Themas
# (Nachspielung 17. bis 25.11.: Anthropic-Aktie unter Ausgabepreis an den Boersengang-Artikel).
# False = Kill-Switch, Verhalten wie vorher.
LINIE_ALLE_LINKS = True
# Hersteller-Anker (15.12.26, Daniel: "Ja", Plan PLAN_141226_Hersteller-Anker). Am 14.12. um 14 UTC schrieb die
# Linie 3ed5d53a einen zweiten Artikel zum Risikobericht von Anthropic (R5 49890406, Daniel: Nein). Den Fall gab
# es seit dem 12.12. unter der Linie 39f61305. Beide zitieren dieselbe Seite von Anthropic
# (news/risk-report-updates), sonst teilten sie keinen Link. Alle Regeln oben verlangen ANKER_MIN_LINKS Links.
# Findet eine Linie ueber ID, zitierte Links und alle Links keinen Eintrag, zaehlt jetzt als letzte Stufe auch
# eine einzelne Herstellerseite: Sie steht in den heutigen Meldungen der Linie (nicht in den Familien-Links), und
# der Eintrag zitiert sie (veroeffentlicht: zitierte Quellen, Entwurf: alle Links). Uebersichtsseiten, Doku,
# Preise und Changelogs zaehlen nicht. Was vorher gefunden wurde, bleibt gleich.
# Gemessen 15.12.: 22 von 144 Registereintraegen zitieren eine Herstellerseite, nur 2 Seiten zitieren mehrere
# (risk-report-updates: der Fall oben, gemini-4-carbon-is-now-available: Hydrogen- und Neon-Artikel, greift nur,
# wenn die Carbon-Seite selbst wieder in den Meldungen steht). Nachspielung 10.11. bis 15.12. (329 Laeufe, 1484
# Linien-Entscheidungen): Die Regel greift genau einmal, am 14.12. um 14 UTC (Artikel vom 12.12. fortschreiben,
# neu Bloomberg AI, CNBC, SiliconAngle). Alle anderen Entscheidungen bleiben gleich.
# False = Kill-Switch, Verhalten wie vorher.
HERSTELLER_ANKER = True
HERSTELLER_HOSTS = ("openai.com", "anthropic.com", "claude.com", "deepmind.google", "blog.google", "ai.meta.com",
                    "x.ai", "mistral.ai", "qwenlm.github.io", "kimi.com", "deepseek.com", "minimax.io",
                    "seed.bytedance.com", "z.ai", "nvidia.com", "microsoft.ai", "bfl.ai", "elevenlabs.io")
# Letzter Pfadteil einer Uebersicht (anthropic.com/news, openai.com/index/, x.ai/news ...)
_HERSTELLER_UEBERSICHT = {"news", "blog", "research", "index", "newsroom", "press", "stories", "engineering",
                          "company", "updates", "overview", "de", "en", "de-de", "en-us", "en-gb"}
# Pfadteile, die nie eine einzelne Ankuendigung sind (Doku, Preise, Richtlinien, Changelog)
_HERSTELLER_NICHT = {"docs", "pricing", "policies", "legal", "careers", "release-notes", "changelog"}
TEXT_JE_QUELLE = 3000            # Zeichen Quelltext je Quelle im Prompt
JEV_SCHWELLE = 0.8
JEV_MAX_AUFRUFE = 60             # Saetze je Artikel (Titel/Anriss + 4-6 Absaetze, real ~25-30)
JEV_MAX_QUELLTEXT = 24000        # 7 Quellen a TEXT_JE_QUELLE + Kopfzeilen, nichts kappen
# Bumpen, wenn sich die Jev-Pruefung aendert: Entwuerfe, die NUR an Jev gescheitert sind und
# mit einer aelteren Fassung geprueft wurden, bekommen einmal einen neuen Versuch.
PRUEFUNG_VERSION = 7             # 3: Fundstelle (29.10.), 4: Pruefer statt Jev, 5: Gemini-Pruefer (30.10.),
                                 # 6: Pruefer-Belege mit Quellentiteln und ganzen Saetzen (31.10.),
                                 # 7: Entitaeten-Aliasse als Wortanfang (01.11.)
                                 # R4 (10.11.) prueft zusaetzlich den Kasten "Auf einen Blick", bleibt aber
                                 # bei 7: Eine hoehere Zahl holte alte Entwuerfe wieder in die Kandidaten
                                 # (siehe kandidaten), und fuer den Artikeltext aendert sich nichts.
# 29.10.26 im OpenRouter-Katalog geprueft. Sonnet zuerst (Deutsch, haelt Regeln), ~0,03 $ je
# Artikel bei <= 2 Artikeln am Tag. Hoechstens MAX_SCHREIBVERSUCHE Modelle je Story.
# 09.11.26 (Daniel): DeepSeek zuerst, Sonnet als Ersatz. Sonnet war seit 29.10. der groesste
# Posten bei OpenRouter (2 $/10 $ je Mio. Tokens, DeepSeek v4.1 Flash 0,05 $/0,57 $). Bis dahin
# 32 Versuche, 10 veroeffentlicht, alle von Sonnet. Gemini als zweites Modell hat in 8 Faellen
# keinen Artikel gerettet und fliegt deshalb raus. DeepSeek stand vorher an dritter Stelle und
# kam wegen MAX_SCHREIBVERSUCHE = 2 nie dran. Welches Modell schrieb, steht im Register (modell).
# Rueckweg: alte Liste ["anthropic/claude-sonnet-5.5", "google/gemini-3.8-flash", "deepseek/deepseek-v4.1-flash"]
# 26.12.26 (Daniel: "Ja, so bauen"): Claude zuerst, denn Claude-Anfragen zahlt jetzt das Claude-Guthaben
# (eigener Schluessel bei OpenRouter), nicht mehr das OpenRouter-Guthaben. Log 15.12. bis 23.12.: DeepSeek
# schrieb 51 Texte, 9 bestanden Regeln und Pruefer (18 %). Sonnet bekam 30 davon, 10 bestanden (33 %).
# Reihenfolge: Sonnet, bei Ablehnung Opus, zuletzt DeepSeek. DeepSeek haengt nicht an Claude: Ist das
# Claude-Guthaben leer oder faellt der Schluessel weg, antwortet OpenRouter mit einem Fehler und DeepSeek
# schreibt wie bisher. Etwas Guthaben muss auf OpenRouter trotzdem liegen, sonst lehnt es alles ab (402).
# Opus 5.6 ist hier noch ungemessen. Preise je Mio. Tokens: Sonnet 2 $/10 $, Opus 4 $/20 $.
# Kill-Switch: MODELLE = ["deepseek/deepseek-v4.1-flash", "anthropic/claude-sonnet-5.5"], MAX_SCHREIBVERSUCHE = 2
MODELLE = ["anthropic/claude-sonnet-5.5", "anthropic/claude-opus-5.6", "deepseek/deepseek-v4.1-flash"]
MAX_SCHREIBVERSUCHE = 3
# Der Schritt im Workflow darf 6 Minuten laufen, danach waere auch ein fertiger Text verloren. Laeuft das
# Skript schon laenger als SCHREIB_ZEIT Sekunden, faengt kein weiteres Modell mehr an.
SCHREIB_ZEIT = 200
_START = time.monotonic()
# Pruefer-Zweitversuch (24.11.26, Daniel "A bauen"): Bisher lief der Pruefer nur einmal nach der
# Schreibschleife. Hielt DeepSeek alle Regeln ein und der Pruefer fand etwas, wurde der Text sofort
# Entwurf und Sonnet kam nie dran. Fall 24.11. 04 UTC: Huang-Rueckkehr (Grosslage, 19 Medien), ein
# einziger Fund ("republikanischer Senator Jack Reed", Reed ist Demokrat). Register 10.11. bis 24.11.:
# 11 von 25 Entwuerfen scheiterten so (9 mit 1 Fund), beim Pruefer kam Sonnet 5 von 7, DeepSeek
# 10 von 21 durch. Jetzt schreibt nach einem Pruefer-Fund das naechste Modell neu, der Pruefer
# prueft erneut. Scheitert auch das, bleibt der beste Text, siehe _rang (seit 26.12.26, drei Schreiber).
# Kein Zweitversuch, wenn der Pruefer selbst ausfiel (kein Urteil). Kosten etwa 0,03 bis 0,05 $ je
# Fall. Log: PRUEFER-ZWEITVERSUCH, Register: pruefer.zweitversuch. Kill-Switch: False.
PRUEFER_ZWEITVERSUCH = True

# R5 klein, Freigabe per Telegram (30.11.26, Daniel: "du darfst das einbauen", Entscheidungsvorlage
# ENTSCHEIDUNG_301126_Uebersetzung-und-R5.md, Option 1). Bisher blieben Entwuerfe liegen, die der Pruefer
# angehalten hatte (50 seit Start, etwa 5 bis 6 je Woche), und niemand sah sie an. Jetzt geht jede neue
# Entwurfsfassung einmal per Telegram an Daniel: Titel, Anriss, Gruende der Pruefung, Vorschau-Link und
# drei antippbare Befehle (/r5ja_<code>, /r5nein_<code>, /r5vielleicht_<code>). Ein Tipp schickt den Befehl
# als normale Nachricht (kein callback_query, siehe check_insta_queue.py). check_insta_queue.py traegt die
# Wahl in R5_FREIGABEN ein (einziger Schreiber dort), dieser Schritt setzt sie im naechsten Lauf um:
#   ja: genau diese Fassung wird veroeffentlicht (recherche/<slug>.html, Sitemap, Uebersicht). Wurde der
#       Entwurf inzwischen neu geschrieben, passiert nichts, die neue Fassung kommt als eigene Nachricht.
#   nein: Status R5_VERWORFEN. Der Fall wird nicht fortgeschrieben und nicht neu angelegt.
#   vielleicht: bleibt Entwurf, nur vermerkt.
# Ja heisst "so veroeffentlichen", nicht "Pruefer aus". Die Seite sagt offen, dass die Pruefung Einwaende
# hatte (R5_VERMERK). Gesendet wird im Lauf nach dem Entwurf, dann ist die Vorschau schon online. Nur
# Fassungen ab R5_AB (die 50 alten Entwuerfe kommen nicht), hoechstens R5_MAX_JE_LAUF Nachrichten je Lauf.
# Register: Feld "r5" je Eintrag (Code, gesendete Fassung, Verlauf). Kill-Switch: R5_FREIGABE = False.
R5_FREIGABE = True
R5_AB = "2026-11-30T00:00"
R5_MAX_JE_LAUF = 3
R5_FREIGABEN = "r5_freigaben.json"
R5_VERWORFEN = "verworfen"
R5_VERMERK = ("Die automatische Prüfung hatte bei diesem Text Einwände. Die Redaktion hat ihn danach gelesen "
              "und zur Veröffentlichung freigegeben.")
R5_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or "9096438"
# R5 Hermes-Info (03.12.26, Daniel: "kann man die recherche anfrage auch mit als info schicken in den hermes chat?
# weil ja doch schon recht viel im ki news reinkommt und ich das kaum mitbekomme"). Jede R5-Anfrage geht
# zusaetzlich als kurze Info ueber den Hermes-Bot an Daniel. Nur ein Hinweis: Entschieden wird weiter im Chat mit
# R5_BOT, darum stehen in der Info keine /r5-Befehle (im Hermes-Chat kaemen sie beim Hermes-Agenten an). Die Info
# geht nur, wenn die Anfrage selbst ankam, einmal je Fassung, ohne Wiederholung. Ein Fehler aendert nichts an R5.
# Nur sendMessage, kein getUpdates, das Hermes-Gateway am Server wird also nicht gestoert. Ohne Secret
# HERMES_BOT_TOKEN (im Workflow als HERMES_TOKEN) passiert nichts. Kill-Switch: R5_HERMES = False.
R5_HERMES = True
R5_HERMES_CHAT_ID = os.environ.get("HERMES_CHAT_ID", "").strip() or R5_CHAT_ID
R5_BOT = "@ScampyNews24_bot"
# R5 Berichtigung (10.12.26, Daniel zum Huang-Entwurf: "Selbst vlt noch etwas ausarbeiten?" und "Ja bauen").
# Ein Entwurf mit kleinen Fehlern laesst sich vor der Freigabe berichtigen. Die Berichtigung steht in
# R5_KORREKTUREN (von Hand gepflegt, nur per PR, dieser Schritt liest nur), je Entwurf ein Eintrag unter seinem
# Slug: stand (genau die gepruefte Fassung), grund und ersetzen (Liste aus alt und neu, jedes alt genau einmal in
# Titel, Anriss, Absaetzen oder "Auf einen Blick", mit "alle": true auch mehrfach, neu "" streicht), dazu wahlweise
# quellen (Absatznummer ab 1 -> neue Belegnummern, nur Nummern, die auf der Seite schon stehen). Der naechste
# Lauf setzt sie einmal um: Register-Artikel und Entwurfsseite bekommen den neuen Text, der Entwurfskasten nennt
# die Berichtigung. Fuer R5 ist das eine neue Fassung (neuer Code, neue Nachricht, Ja auf den alten Code gilt
# nicht). Ja veroeffentlicht dann den berichtigten Text mit R5_VERMERK_BERICHTIGT. Alles oder nichts: passt ein
# alt, der Stand oder die Seite nicht, bleibt der Entwurf wie er war, das Register vermerkt den Fehler und Daniel
# bekommt einmal eine Nachricht. Kill-Switch: R5_KORREKTUR = False.
R5_KORREKTUR = True
R5_KORREKTUREN = "r5_korrekturen.json"
R5_VERMERK_BERICHTIGT = ("Die automatische Prüfung hatte bei diesem Text Einwände. Die Redaktion hat ihn danach "
                         "gelesen, berichtigt und zur Veröffentlichung freigegeben.")
# R5 direkt (17.12.26, Daniel: "Ja setz es um"). Bisher las nur die Insta-Queue Telegram, nach jedem KI-News-Lauf,
# umgesetzt wurde die Wahl erst im Lauf danach. Schrieb der Lauf dazwischen den Entwurf fort, verfiel das Ja
# (16./17.12., Code 215968bb: Ja 21:54 UTC, Entwurf 00:05 UTC fortgeschrieben, um 01:07 UTC veraltet). Jetzt liest
# r5_lauf die wartenden Nachrichten vorher selbst, nur lesend: getUpdates ab dem Offset aus R5_OFFSET (Schreiber
# bleibt check_insta_queue.py, I5), so wird keine Nachricht bestaetigt, die die Insta-Queue noch nicht verarbeitet
# hat. timeout 0 wie dort, kein allowed_updates (das bliebe beim Bot gespeichert). Es zaehlen nur R5-Befehle aus
# R5_CHAT_ID. Jede Wahl traegt ihre update_id, r5.erledigt verhindert eine zweite Umsetzung, wenn die Insta-Queue
# sie spaeter in R5_FREIGABEN eintraegt. Ein Fehler blockiert nie, dann bleibt der Weg ueber die Datei.
# Restluecke: ein Ja, das waehrend des Recherche-Schritts getippt wird (hoechstens 6 Minuten je Lauf).
# Kill-Switch: R5_DIREKT = False.
R5_DIREKT = True
R5_OFFSET = "insta_telegram_offset.json"
R5_BEFEHL = re.compile(r"^/r5(ja|nein|vielleicht)_([0-9a-f]{8})(?:@\w+)?$")   # wie R5_RE in check_insta_queue.py
# R5 sofort (18.12.26, Daniel: "Ja, schließen"). Eine neue Fassung ging bisher erst im naechsten Lauf raus (dann ist die
# Vorschau online). Bis dahin galt die alte Nachricht noch scheinbar, ein Ja darauf verfiel (17.12.: Klage um 06:06 UTC
# fortgeschrieben, neue Anfrage 73c85b56 erst 09:05 UTC). Jetzt geht die neue Anfrage noch im selben Lauf raus, gleich
# nach dem Fortschreiben, aber nur fuer Entwuerfe, zu denen schon eine Anfrage lief. Ganz neue Entwuerfe kommen wie
# bisher im Lauf danach. Die Vorschau zeigt die neue Fassung erst nach dem Hochladen (gemessen 17.12.: etwa 3 Minuten
# nach dem Fortschreiben), das steht in der Nachricht. Kill-Switch: R5_SOFORT = False.
R5_SOFORT = True
# R5 Ablauf (18.12.26, Daniel: "wenn nach 3 tagen das nicht veröffentlicht wurde kann man die ja dann verwerfen oder?"
# und "Ja, bauen"). Entwuerfe hatten keinen Verfall, ihre Anfrage blieb offen (18.12.: 9 von 12 offenen Anfragen 12 bis
# 18 Tage alt, ein Ja haette sie mit heutigem Datum veroeffentlicht). Jetzt gilt ein Entwurf R5_ABLAUF_STUNDEN nach
# seiner ersten Anfrage ohne Entscheidung als verworfen: Status R5_VERWORFEN wie bei Nein, im Verlauf "ablauf", dazu
# r5.abgelaufen. Die Frist beginnt neu bei einem Ja, das nicht umgesetzt werden konnte (veraltet, Fehler), und bei
# einer Berichtigung. Liegen lassen (/r5vielleicht) haelt den Entwurf ohne Frist. Das langsamste Ja bisher kam nach
# 63 Stunden (Claude Duet). Daniel bekommt je Lauf eine Sammelnachricht, erst danach wird verworfen (scheitert sie,
# versucht es der naechste Lauf). Ein spaeteres Ja auf so eine Anfrage gilt nicht mehr. Kill-Switch: R5_ABLAUF = False.
R5_ABLAUF = True
R5_ABLAUF_STUNDEN = 72
R5_ABLAUF_LISTE = 15             # so viele Titel stehen hoechstens in der Sammelnachricht

VERBOTEN = ["revolutionär", "bahnbrechend", "game-changer", "gamechanger", "disruptiv",
            "paradigmenwechsel", "nie dagewesen", "synergie", "nahtlos", "tiefgreifend",
            "vielschichtig", "facettenreich", "ganzheitlich", "richtungsweisend", "wegweisend",
            "zukunftsweisend", "spannend", "bleibt abzuwarten", "in einer welt", "zusammenfassend",
            "es ist wichtig zu beachten", "ehrlich gesagt", "offen gesagt", "verändert alles",
            "verändert die welt"]
WEICHMACHER = r"\b(?:möglicherweise|könnte\w*|eventuell|wirft die frage auf)\b"
WIR = r"\b(?:wir|uns|unser\w*)\b"

_FRAGE_SATZ = {
    "type": "noul",
    "instructions": "Ist jede Tatsachenbehauptung im Satz `satz` (Zahlen, Namen, Rollen, Daten, Ereignisse, "
                    "Zuschreibungen) durch `quellen` gedeckt? `kontext` ist der umgebende Absatz und dient "
                    "nur dem Verständnis (worauf sich \"er\", \"dagegen\" usw. beziehen), geprüft wird nur "
                    "`satz`. Übersetzung ins Deutsche und eigene Formulierung sind erlaubt. Ein Satz, der "
                    "nur einordnet, was die Quellen sagen oder nicht sagen (z. B. ein benannter Widerspruch), "
                    "ist gedeckt, wenn die Quellen das so hergeben.",
    "criteria": {
        "true": "Ja: alles steht so oder sinngemäß in den Quellen, Herstellerangaben sind als solche "
                "erkennbar.",
        "false": "Nein: mindestens eine Behauptung fehlt in den Quellen, ist verfälscht, übertrieben, "
                 "als Tatsache statt als Herstellerangabe dargestellt oder der falschen Quelle/Person "
                 "zugeschrieben.",
    },
}


def _deckung():
    spec = importlib.util.spec_from_file_location("deckungspruefung", BASE / "tools" / "deckungspruefung.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _lade(pfad, leer):
    try:
        return json.loads(Path(pfad).read_text(encoding="utf-8"))
    except Exception:
        return leer


def _zahl(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _sauber(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


# ── Auswahl ──────────────────────────────────────────────────────────────────

def _alte_pruefung(e):
    """Entwurf, der nur an einer aelteren Jev-/Pruefer-/Entitaeten-Pruefung scheiterte: gilt nicht als erledigt."""
    return (e.get("status") == "entwurf" and e.get("pruefung", 1) < PRUEFUNG_VERSION
            and e.get("gruende") and all(g.startswith(("Jev", "Prüfer", "Entität")) for g in e["gruende"]))


def kandidaten(news, releases, register, nur_story=None):
    erledigt = {l for e in register.values() for l in e.get("links", []) if not _alte_pruefung(e)}
    storys = {}
    for n in news:
        if n.get("link") and n.get("story_id"):
            storys.setdefault(n["story_id"], []).append(n)
    out, anker = [], None
    for sid, glieder in storys.items():
        if nur_story and sid != nur_story:
            continue
        links = {l for g in glieder for l in ms._links(g)}
        medien = {(g.get("source") or "").strip().lower() for g in glieder} - {""}
        if links & erledigt:
            # B: Eine Grosslage mit einzelnen alten Links ist ein neuer Fall, erst ab ANKER_MIN_LINKS
            # gemeinsamen Links mit einem Eintrag derselbe (dann Erweiterung oder Linie)
            if not (GROSSLAGE_EINZELLINK and GROSSLAGE_MEDIEN and len(medien) >= GROSSLAGE_MEDIEN):
                continue
            if anker is None:            # alle Links des Clusters, nicht nur die zitierten: sonst kaeme eine
                # Grosslage derselben Linie als zweiter Artikel (Nachspielung 18.11.: "Verwaltungsrat plant keinen
                # neuen Einsatz" teilte 2 Links mit dem Sicherheitsausschuss-Artikel, aber nur 1 zitierten)
                anker = [a for a in (set(e.get("links") or []) for e in register.values() if not _alte_pruefung(e)) if a]
            if any(len(a & links) >= _mind_links(a) for a in anker):
                continue
        rel = _release_zu(releases, {sid}, links)
        if not (len(medien) >= MIN_QUELLEN or (rel and len(medien) >= MIN_QUELLEN_MIT_HERSTELLER)):
            continue
        rep = max(glieder, key=lambda x: _zahl(x.get("score")))
        out.append({"sid": sid, "rep": rep, "glieder": glieder, "links": sorted(links), "release": rel})
    out.sort(key=lambda k: _zahl(k["rep"].get("score")), reverse=True)
    return out


def _release_zu(releases, sids, links):
    return next((r for r in releases if r.get("story_id") in sids or r.get("news_link") in links), None)


def _medien(glieder):
    return {(g.get("source") or "").strip() for g in glieder} - {""}


def _grosslage(k):
    """Neue Story (keine Erweiterung, keine Linie) mit mindestens GROSSLAGE_MEDIEN Medien. Mit JE_LAUF auch
    der neue Versuch an einem Entwurf ohne Linie (Huang-Rueckkehr 24.11.: Entwurf mit 11 Quellen)."""
    neu_oder_entwurf = not k.get("update") or (JE_LAUF and k.get("entwurf"))
    return (bool(GROSSLAGE_MEDIEN) and neu_oder_entwurf and not k.get("linie")
            and len({m.lower() for m in _medien(k["glieder"])}) >= GROSSLAGE_MEDIEN)


def zitierte_links(slug, e):
    """Woran ein Registereintrag haengt. Veroeffentlicht und ANKER_ZITIERT: die Links der zitierten Quellen,
    aus dem Register ("quellen_links") oder aus der Quellenliste der Seite. Sonst alle Links des Clusters."""
    alle = set(e.get("links") or [])
    if not ANKER_ZITIERT or e.get("status") != "veroeffentlicht":
        return alle
    if e.get("quellen_links"):
        return set(e["quellen_links"])
    try:
        seite = (ORDNER / f"{slug}.html").read_text(encoding="utf-8")
    except OSError:
        return alle
    ol = re.search(r'<ol class="quellen[^"]*">(.*?)</ol>', seite, re.S)
    zitiert = {html.unescape(h) for h in re.findall(r'href="([^"]+)"', ol.group(1))} if ol else set()
    return zitiert or alle


def _mind_links(alt):
    """Gemeinsame Links, ab denen eine heutige Story zu einem Artikel gehoert (vorher: einer)."""
    return max(1, min(ANKER_MIN_LINKS, len(alt))) if ANKER_ZITIERT else 1


def _cluster_medien(e, nach_link):
    """Medien, die beim Schreiben schon im Cluster waren, auch nicht zitierte. Sie zaehlen nicht als neu."""
    if not ANKER_ZITIERT or e.get("status") != "veroeffentlicht":
        return set()
    return {m.lower() for m in _medien(nach_link[l] for l in e.get("links") or [] if l in nach_link)}


def erweiterungen(news, archiv, releases, register, heute):
    """Veroeffentlichte Artikel, zu deren Story inzwischen weitere Medien berichten. Die Story wird
    ueber die Links im Register gefunden: Das Clustering teilt sie spaeter oft anders auf (01.11.:
    die Cursor-Quellen lagen in s058 und s109, Golem nur noch im Archiv). Seit 10.11. ueber die
    zitierten Quellen, je Story ANKER_MIN_LINKS gemeinsame Links (siehe ANKER_ZITIERT)."""
    nach_link = {}
    for n in archiv + news:              # news zuletzt: aktuellere Felder gewinnen
        for l in ms._links(n):
            nach_link[l] = n
    storys = {}
    for n in news:
        if n.get("story_id"):
            storys.setdefault(n["story_id"], []).append(n)
    out = []
    for slug, e in register.items():
        fv = e.get("fehlversuch") or {}
        # JE_LAUF: auch Entwuerfe (neuer Versuch mit allen Quellen), und kein Tagesriegel. Ob genug neu ist,
        # entscheiden die Medien seit dem letzten Versuch (unten).
        entwurf = JE_LAUF and e.get("status") == "entwurf" and not _alte_pruefung(e)
        if e.get("status") != "veroeffentlicht" and not entwurf:
            continue
        if entwurf and _tage(e.get("datum"), heute) > KETTE_MAX_TAGE:
            continue                     # alter Entwurf: die Lage ist vorbei
        if not JE_LAUF and heute in (e.get("datum"), e.get("aktualisiert"), fv.get("datum")):
            continue
        if JE_LAUF and _versuche_heute(e, heute) >= MAX_JE_EINTRAG_TAG:
            continue
        alt = zitierte_links(slug, e)
        mind = _mind_links(alt)
        glieder, ids, sids = [], set(), set()
        treffer = [nach_link[l] for l in sorted(alt) if l in nach_link]
        for sid, g in storys.items():
            if len({l for n in g for l in ms._links(n)} & alt) >= mind:
                treffer += g
                sids.add(sid)
        for n in treffer:
            if id(n) not in ids:
                ids.add(id(n))
                glieder.append(n)
        medien_alt = {m.lower() for m in (e.get("medien") or
                                          _medien(g for g in glieder if set(ms._links(g)) & alt))}
        medien_alt |= _cluster_medien(e, nach_link)
        if entwurf:                      # alles, was beim letzten Versuch schon im Cluster war, ist nicht neu
            medien_alt |= {m.lower() for m in e.get("medien_linie") or []}
            medien_alt |= {m.lower() for m in _medien(nach_link[l] for l in e.get("links") or [] if l in nach_link)}
        neu = sorted(m for m in _medien(glieder) if m.lower() not in medien_alt)
        versucht = {m.lower() for m in fv.get("medien") or []}   # nach Fehlversuch: weitere Medien noetig
        if sum(m.lower() not in versucht for m in neu) < UPDATE_MIN_NEUE_MEDIEN:
            continue
        links = {l for g in glieder for l in ms._links(g)}
        rep = max((g for g in glieder if g.get("story_id") in sids) or glieder, key=lambda x: _zahl(x.get("score")))
        k = {"sid": rep.get("story_id") or e.get("story_id"), "rep": rep, "glieder": glieder,
             "links": sorted(links), "release": _release_zu(releases, sids, links),
             "update": slug, "alt_links": alt, "neu": neu}
        if entwurf:                      # wie R3: frisch schreiben, ohne "neu"-Marken und alte Quellen vorn
            k.update(alt_links=set(), entwurf=True)
        out.append(k)
    out.sort(key=lambda k: -len(k["neu"]))
    return out


def _versuche_heute(e, heute):
    """Versuche an einem Eintrag heute. Mit JE_LAUF kann ein Eintrag mehrmals am Tag dran sein, dann zaehlt
    "versuche" (ein Tag je Versuch), falls das mehr ist."""
    alt = ((e.get("datum") == heute) + (e.get("aktualisiert") == heute)
           + ((e.get("fehlversuch") or {}).get("datum") == heute))
    return max(alt, (e.get("versuche") or []).count(heute)) if JE_LAUF else alt


def heute_verbraucht(register, heute):
    """Neue Artikel, Entwuerfe, Erweiterungen und gescheiterte Erweiterungen von heute."""
    return sum(_versuche_heute(e, heute) for e in register.values())


def _versuch(e, heute, vorher):
    """JE_LAUF: Versuch mit Tag vermerken (fuer heute_verbraucht und MAX_JE_EINTRAG_TAG). vorher = Versuche
    heute vor diesem, so zaehlen auch Versuche von vor der Umstellung (ohne "versuche"). 20 Eintraege reichen."""
    if JE_LAUF:
        e["versuche"] = ([d for d in e.get("versuche") or [] if d != heute] + [heute] * (vorher + 1))[-20:]


# ── Laufende Faelle (Plan R3) ────────────────────────────────────────────────

def _tage(von, bis):
    try:
        return (datetime.strptime(str(bis)[:10], "%Y-%m-%d") - datetime.strptime(str(von)[:10], "%Y-%m-%d")).days
    except (TypeError, ValueError):
        return 0


def zeitleiste(linie):
    """Ereignisse der Linie von alt nach neu, ohne die, die das Dossier als abseits markiert hat.
    Hoechstens ZEITLEISTE_MAX, das erste Ereignis bleibt immer drin. Nur unsere eigenen Titel."""
    weg = set((linie.get("dossier") or {}).get("abseits") or [])
    liste = sorted((e for e in linie.get("e") or [] if e.get("k") not in weg and e.get("t") and e.get("d")),
                   key=lambda e: e["d"])
    if len(liste) > ZEITLEISTE_MAX:
        liste = liste[:1] + liste[-(ZEITLEISTE_MAX - 1):]
    return [{"d": e["d"][:10], "t": _sauber(e["t"]), "q": _sauber(e.get("q")), "l": e.get("l") or ""} for e in liste]


def _eintrag_zur_linie(register, lid, links, vergeben):
    """Registereintrag, der die Linie fortsetzt. Zuerst einer mit derselben Linie (der neueste Teil).
    Sonst einer von vor R3 mit gemeinsamen Links, mindestens 2 (bei Eintraegen mit 1 Link dieser),
    damit ein einzelner geerbter Link keinen fremden Artikel kapert. Dabei veroeffentlichte vor
    Entwuerfen, dann die meisten gemeinsamen Links, dann der neueste."""
    eigene = [(s, e) for s, e in register.items() if e.get("linie") == lid and s not in vergeben]
    if eigene:
        return max(eigene, key=lambda x: x[1].get("datum") or "")[0]
    alte = []
    for s, e in register.items():
        alt = zitierte_links(s, e)
        if s in vergeben or (e.get("linie") and not KETTEN_UEBER_IDS) or not alt:
            continue
        gemeinsam = len(alt & links)
        if gemeinsam >= min(2, len(alt)):
            alte.append(((e.get("status") == "veroeffentlicht", gemeinsam, e.get("datum") or ""), s))
    return max(alte)[1] if alte else None


def _heute_gleicher_fall(register, links, heute, vergeben):
    """Ein Artikel, der heute geschrieben oder in diesem Lauf vergeben wurde und mindestens 2 Links
    (bei 1 Link diesen) mit der Linie teilt. Dann ist es derselbe Fall unter neuer Ketten-ID."""
    for s, e in register.items():
        fv = e.get("fehlversuch") or {}
        if s not in vergeben and heute not in (e.get("datum"), e.get("aktualisiert"), fv.get("datum")):
            continue
        alt = zitierte_links(s, e)
        if alt and len(alt & links) >= min(2, len(alt)):
            return s
    return None


def _gleicher_fall_alle_links(register, links, vergeben):
    """LINIE_ALLE_LINKS: Eintrag, in dessen Links (alle, auch nicht zitierte) mindestens ANKER_MIN_LINKS der
    heutigen Meldungen einer Linie stecken. Zuerst einer, der in diesem Lauf schon vergeben ist, dann
    veroeffentlichte vor Entwuerfen, dann die meisten gemeinsamen Links, dann der neueste."""
    treffer = []
    for s, e in register.items():
        alle = set(e.get("links") or [])
        if not alle or (e.get("linie") and not KETTEN_UEBER_IDS):
            continue
        gemeinsam = len(alle & links)
        if gemeinsam >= min(ANKER_MIN_LINKS, len(alle)):
            treffer.append(((s in vergeben, e.get("status") == "veroeffentlicht", gemeinsam, e.get("datum") or ""), s))
    return max(treffer)[1] if treffer else None


def _herstellerseite(link):
    """HERSTELLER_ANKER: Link auf eine einzelne Seite eines Herstellers (Ankuendigung, Bericht), keine Uebersicht."""
    try:
        teile = urllib.parse.urlsplit(link or "")
    except ValueError:
        return False
    host = (teile.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in HERSTELLER_HOSTS):
        return False
    pfad = [s.lower() for s in teile.path.split("/") if s]
    return bool(pfad) and pfad[-1] not in _HERSTELLER_UEBERSICHT and not set(pfad) & _HERSTELLER_NICHT


def _gleicher_fall_hersteller(register, links, vergeben):
    """HERSTELLER_ANKER: Eintrag, der eine Herstellerseite aus den heutigen Meldungen einer Linie zitiert
    (veroeffentlicht: zitierte Quellen, Entwurf: alle Links). Reihenfolge wie bei _gleicher_fall_alle_links."""
    seiten = {l for l in links if _herstellerseite(l)}
    if not seiten:
        return None
    treffer = []
    for s, e in register.items():
        if e.get("linie") and not KETTEN_UEBER_IDS:
            continue
        gemeinsam = len(zitierte_links(s, e) & seiten)
        if gemeinsam:
            treffer.append(((s in vergeben, e.get("status") == "veroeffentlicht", gemeinsam, e.get("datum") or ""), s))
    return max(treffer)[1] if treffer else None


def linien_zuordnung(news, linien, themen):
    """Welche Meldung gehoert zu welcher Linie: {link: lid} und je Linie alle Links ihrer Kettenfamilie.
    n["linie"] kennt nur Ereignis-Zuordnungen und deren Cluster-Geschwister. Am 10.11. fehlte so die
    Huang-Story s017 (Reuters, FT, Economist), obwohl themenketten.json sie derselben Familie als
    "thema" zuordnet (auch Zwei-Modell-Votum). Darum zaehlt hier auch die eigene Thema-Zuordnung, und
    Cluster-Geschwister ohne eigene Zuordnung erben sie, wie in themenkette_shadow.linien_fuer_anzeige.
    Die Familien-Links finden ausserdem alte Artikel, deren Quellen schon im Archiv liegen."""
    zu = themen.get("zuordnung") or {}
    fv = themen.get("familie_von") or {}
    fam = {l: hashlib.md5(fv.get(z["kette"], z["kette"]).encode("utf-8")).hexdigest()[:8]
           for l, z in zu.items() if z.get("kette")}
    familie = {}
    for l, lid in fam.items():
        if lid in linien:
            familie.setdefault(lid, set()).add(l)
    zug, storys = {}, {}
    for n in news:
        if not n.get("link"):
            continue
        storys.setdefault(n.get("story_id"), []).append(n)
        if n.get("linie") in linien:
            zug[n["link"]] = n["linie"]
            continue
        eigene = {fam[l] for l in ms._links(n) if l in fam}
        if len(eigene) == 1 and next(iter(eigene)) in linien:
            zug[n["link"]] = next(iter(eigene))
    for sid, glieder in storys.items():
        lids = {zug[g["link"]] for g in glieder if g["link"] in zug}
        if sid and len(lids) == 1:
            for g in glieder:
                if g["link"] not in zug and not any(l in fam for l in ms._links(g)):
                    zug[g["link"]] = next(iter(lids))
    return zug, familie


def linien_plan(news, linien, releases, register, heute, zug, familie, archiv=()):
    """Plan R3: ein Eintrag je Linie mit Meldungen in news.json. "kandidat" ist der Kandidat fuer
    die Schreibschleife (neu oder Fortschreibung) oder None, dann sagt "grund" warum nicht.
    zug, familie: aus linien_zuordnung. archiv nur fuer _cluster_medien. Liest nichts aus dem Netz."""
    nach_link = {l: n for n in list(archiv) + list(news) for l in ms._links(n)}
    gruppen = {}
    for n in news:
        if n.get("link") in zug:
            gruppen.setdefault(zug[n["link"]], []).append(n)
    plan, vergeben = [], set()
    for lid, glieder in sorted(gruppen.items(), key=lambda x: (-len(x[1]), x[0])):
        linie = linien[lid]
        links = {l for g in glieder for l in ms._links(g)}
        bekannte = links | familie.get(lid, set()) | {e.get("l") for e in linie.get("e") or [] if e.get("l")}
        medien = _medien(glieder)
        sids = sorted({g.get("story_id") for g in glieder if g.get("story_id")})
        rel = _release_zu(releases, set(sids), links)
        rep = max(glieder, key=lambda x: _zahl(x.get("score")))
        p = {"lid": lid, "titel": (linie.get("dossier") or {}).get("titel") or ms._titel(rep),
             "ereignisse": linie.get("n") or len(linie.get("e") or []), "seit": linie.get("seit") or "",
             "sids": sids, "meldungen": len(glieder), "medien": sorted(medien), "slug": None,
             "aktion": "", "grund": "", "neu": [], "kandidat": None}
        plan.append(p)
        k = {"sid": "Linie " + lid, "rep": rep, "glieder": glieder, "links": sorted(links), "release": rel,
             "linie": lid, "zeitleiste": zeitleiste(linie), "medien_linie": sorted(medien)}
        heute_fall = None
        if KETTEN_UEBER_IDS:
            heute_fall = _heute_gleicher_fall(register, bekannte, heute, vergeben)
            # JE_LAUF: Der Fall von heute wird fortgeschrieben, wenn genug neue Medien kamen (unten).
            # In diesem Lauf schon vergeben bleibt gesperrt.
            if heute_fall and (not JE_LAUF or heute_fall in vergeben):
                p["slug"], p["grund"] = heute_fall, "heute schon geschrieben (gleicher Fall)"
                continue
        slug = heute_fall or _eintrag_zur_linie(register, lid, bekannte, vergeben)
        if not slug and LINIE_ALLE_LINKS:
            slug = _gleicher_fall_alle_links(register, links, vergeben)
            if slug:
                p["alle_links"] = True
                if slug in vergeben:
                    p["slug"], p["grund"] = slug, "gleicher Fall schon in diesem Lauf"
                    continue
        if not slug and HERSTELLER_ANKER:
            slug = _gleicher_fall_hersteller(register, links, vergeben)
            if slug:
                p["hersteller"] = True
                if slug in vergeben:
                    p["slug"], p["grund"] = slug, "gleicher Fall schon in diesem Lauf"
                    continue
        e = register.get(slug) if slug else None
        if e and _tage(e.get("datum"), heute) > KETTE_MAX_TAGE:
            vergeben.add(slug)
            k["vorgaenger"] = slug
            if e.get("status") == "veroeffentlicht":
                k["vorgaenger_info"] = {"pfad": e.get("pfad"), "titel": e.get("titel")}
            p["slug"], p["aktion"] = slug, "neuer Teil"
            e = None
        if e:
            vergeben.add(slug)
            p["slug"] = slug
            if e.get("status") == R5_VERWORFEN:
                p["grund"] = ("ohne Entscheidung verfallen (R5)" if (e.get("r5") or {}).get("abgelaufen")
                              else "von Daniel verworfen (R5)")
                continue
            fv = e.get("fehlversuch") or {}
            if not JE_LAUF and heute in (e.get("datum"), e.get("aktualisiert"), fv.get("datum")):
                p["grund"] = "heute schon geschrieben"
                continue
            if JE_LAUF and _versuche_heute(e, heute) >= MAX_JE_EINTRAG_TAG:
                p["grund"] = f"heute schon {MAX_JE_EINTRAG_TAG} Versuche"
                continue
            bekannt = {m.lower() for m in (e.get("medien") or []) + (e.get("medien_linie") or [])}
            bekannt |= _cluster_medien(e, nach_link)
            neu = sorted(m for m in medien if m.lower() not in bekannt)
            versucht = {m.lower() for m in fv.get("medien") or []}
            p["neu"] = neu
            if sum(m.lower() not in versucht for m in neu) < UPDATE_MIN_NEUE_MEDIEN:
                p["grund"] = f"nur {len(neu)} neue Medien"
                continue
            if e.get("status") == "veroeffentlicht":
                k.update(update=slug, alt_links=zitierte_links(slug, e), neu=neu)
            else:
                # Entwurf: wird frisch geschrieben, ohne "neu"-Marken und ohne Vorrang fuer alte Quellen
                k.update(update=slug, alt_links=set(), neu=neu, entwurf=True)
            p["aktion"], p["kandidat"] = "fortschreiben", k
            continue
        if not (len(medien) >= MIN_QUELLEN or (rel and len(medien) >= MIN_QUELLEN_MIT_HERSTELLER)):
            p["grund"] = f"nur {len(medien)} Medien"
            continue
        p["aktion"], p["kandidat"] = p["aktion"] or "neu", k
    return plan


def _in_linie(k, zug):
    return any(g.get("link") in zug for g in k["glieder"])


def ketten_logzeilen(plan, kand, erw, register, zug):
    """Was R3 taete, fuer den Schattenbetrieb. Je Linie eine Zeile."""
    zeilen = []
    for p in plan:
        einzel = [k["update"][:40] if k.get("update") else k["sid"]
                  for k in kand + erw if any(zug.get(g.get("link")) == p["lid"] for g in k["glieder"])]
        kopf = (f"[RECHERCHE] Ketten-Schatten {p['lid']} ({p['titel'][:60]}): {p['ereignisse']} Ereignisse seit "
                f"{ms._datum_de(p['seit'])}, {p['meldungen']} Meldungen in {len(p['sids'])} Storys, "
                f"{len(p['medien'])} Medien -> ")
        e = register.get(p["slug"]) if p["slug"] else {}
        wer = (f"{p['slug'][:50]} ({'Entwurf' if e.get('status') == 'entwurf' else 'Artikel'} vom "
               f"{ms._datum_de(e.get('datum') or '')}{', ueber alle Links' if p.get('alle_links') else ''}"
               f"{', ueber Herstellerseite' if p.get('hersteller') else ''})"
               ) if p["slug"] else ""
        if p["aktion"] == "fortschreiben":
            was = f"wuerde fortschreiben: {wer}, +{len(p['neu'])} Medien ({', '.join(p['neu'][:6])})"
        elif p["aktion"] == "neuer Teil" and p["kandidat"]:
            was = f"wuerde neuen Teil schreiben, {wer} ist aelter als {KETTE_MAX_TAGE} Tage"
        elif p["aktion"] == "neu":
            was = "wuerde neuen Artikel schreiben"
        else:
            was = f"nichts zu tun, {p['grund']}" + (f" ({wer})" if wer else "")
        was += f", statt {len(einzel)} Einzelkandidaten ({', '.join(einzel)})" if einzel else ""
        zeilen.append(kopf + was)
    return zeilen


def _absaetze(seite):
    """Nur Fliesstext-Absaetze (<p> ab 60 Zeichen, ohne Dubletten), keine Menues/Listen."""
    s = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|aside|form)[^>]*>.*?</\1>", " ", seite)
    out, gesehen = [], set()
    for roh in re.findall(r"(?is)<p[^>]*>(.*?)</p>", s):
        t = _sauber(html.unescape(re.sub(r"<[^>]+>", " ", roh)))
        if len(t) >= 60 and t not in gesehen:
            gesehen.add(t)
            out.append(t)
    return " ".join(out)


def _quelltext(m, dp):
    """Artikeltext. Zuerst frisch von der Seite (nur Absaetze, ohne Navigation): full_text in
    news.json ist der Seitenanfang und besteht oft nur aus Menues ("heise+ entdecken Suchen Abo")."""
    for url in (m.get("link_verlag"), m.get("link")):
        if not url or "news.google.com" in url:
            continue
        try:
            seite = dp._get(url)
        except Exception:
            seite = ""
        t = _absaetze(seite) if seite else ""
        if len(t) < dp.MIN_QUELLTEXT and seite:
            t = dp.text_aus_html(seite)
        if len(t) >= dp.MIN_QUELLTEXT and not _zustimmseite(t):
            return t
        break
    ft = m.get("full_text")
    return ft if isinstance(ft, str) and len(ft) >= dp.MIN_QUELLTEXT and not _zustimmseite(ft) else ""


def _zustimmseite(t):
    """Cookie-/Zustimm-Wand statt Artikel (30.10.: Golem lieferte nur "... der Nutzung aller Cookies
    zustimmen ..."; der Pruefer bemaengelte zu Recht, dass die "Quelle" nichts belegt)."""
    kopf = t[:1500].lower()
    return sum(kopf.count(w) for w in ("cookie", "zustimm", "einwillig", "tracking", "consent", "privacy center")) >= 4


def _lesbar(g):
    """Hat die Meldung eine Adresse, von der _quelltext lesen kann (nicht nur news.google.com)?"""
    return any(u and "news.google.com" not in u for u in (g.get("link_verlag"), g.get("link")))


def _reihe_linie(k, reihe, alt, neu):
    """R3: je Medium eine Meldung (die bisherige Quelle, sonst die neueste lesbare). Gibt
    es mehr Medien als MAX_MEDIEN_JE_ARTIKEL, behalten die bisherigen Quellen ihre Plaetze bis auf
    KETTE_NEUE_QUELLEN, die fuer neue Medien frei bleiben. Sonst kamen neue Medien bei langen Faellen
    nie in den Prompt. Lesbare Medien vor solchen, die nur ueber news.google.com kommen (Test 10.11.:
    Huang-Linie mit 15 Medien, 5 der 7 gewaehlten ohne Text), dann die neueren Meldungen. Ergebnis nach
    Datum, damit die Quellennummern dem Verlauf folgen."""
    def zeit(g):
        return g.get("first_seen") or g.get("date") or ""
    beste = {}
    neueste = sorted(reihe, key=zeit, reverse=True)
    for g in sorted(neueste, key=lambda x: (not set(ms._links(x)) & alt, not _lesbar(x))):
        m = (g.get("source") or "").strip().lower()
        if m and m not in beste:
            beste[m] = g
    def vorne(medien):                   # lesbar zuerst, darin die neueste Meldung zuerst
        medien = sorted(medien, key=lambda m: zeit(beste[m]), reverse=True)
        return sorted(medien, key=lambda m: not _lesbar(beste[m]))
    bisher = [m for m, g in beste.items() if set(ms._links(g)) & alt]
    neue = vorne(m for m in beste if m in neu and m not in bisher)
    frei = min(len(neue), KETTE_NEUE_QUELLEN)
    wahl = bisher[:MAX_MEDIEN_JE_ARTIKEL - frei] + neue[:frei]
    wahl += vorne(m for m in beste if m not in wahl)[:MAX_MEDIEN_JE_ARTIKEL - len(wahl)]
    return sorted((beste[m] for m in wahl),
                  key=lambda g: (g.get("first_seen") or g.get("date") or "", -_zahl(g.get("score"))))


def material(k, dp):
    """Nummerierte Quellen: je Medium die Meldung mit dem laengsten Text, dazu die Herstellerseite.
    Bei einer Erweiterung zuerst die Meldungen der bisherigen Fassung (alt_links)."""
    quellen, gesehen = [], set()
    alt = k.get("alt_links") or set()
    neu = {m.lower() for m in k.get("neu") or []}
    reihe = sorted(k["glieder"], key=lambda x: (not set(ms._links(x)) & alt, -len(x.get("full_text") or "")))
    if k.get("linie"):
        reihe = _reihe_linie(k, reihe, alt, neu)
    elif k.get("entwurf") and neu:
        # JE_LAUF: neuer Versuch an einem Entwurf ohne Linie. Bis zu KETTE_NEUE_QUELLEN neue Medien kommen nach
        # vorn, sonst fielen sie bei grossen Faellen aus dem Prompt (Test 24.11.: Huang-Entwurf als Grosslage
        # mit 21 Medien, die 10 laengsten Texte waren alle schon im Entwurf, +0 neue Medien)
        vorn = []
        for g in reihe:
            m = (g.get("source") or "").strip().lower()
            if m in neu and m not in vorn and len(vorn) < KETTE_NEUE_QUELLEN:
                vorn.append(m)
        reihe = sorted(reihe, key=lambda x: (x.get("source") or "").strip().lower() not in vorn)
    hoechstens = max(MAX_MEDIEN_JE_ARTIKEL, GROSSLAGE_MAX_MEDIEN) if _grosslage(k) else MAX_MEDIEN_JE_ARTIKEL
    for g in reihe:
        medium = (g.get("source") or "").strip()
        if not medium or medium.lower() in gesehen or len(gesehen) >= hoechstens:
            continue
        gesehen.add(medium.lower())
        text = _quelltext(g, dp)
        quellen.append({"medium": medium, "titel": _sauber(g.get("title")), "link": g.get("link_verlag") or g.get("link"),
                        "text": _sauber(" ".join(x for x in (g.get("summary"), text) if x))[:TEXT_JE_QUELLE],
                        "hat_text": len(text) >= dp.MIN_QUELLTEXT, "hersteller": False,
                        "neu": medium.lower() in neu and not k.get("entwurf")})   # R3: Entwurf ohne Marke
    r = k["release"]
    if r and r.get("url"):
        text = _quelltext({"link": r["url"]}, dp)
        quellen.append({"medium": f"{r.get('hersteller') or 'Hersteller'} (offizielle Seite)",
                        "titel": _sauber(r.get("titel_en") or r.get("titel")), "link": r["url"],
                        "text": _sauber(" ".join(x for x in (r.get("text_en") or r.get("text"), text) if x))[:TEXT_JE_QUELLE],
                        "hat_text": len(text) >= dp.MIN_QUELLTEXT, "hersteller": True})
    for i, q in enumerate(quellen, 1):
        q["nr"] = i
    return quellen


def karte_zur_story(k, base=BASE, quellen=None):
    """Karte nur, wenn ihr HAUPTlink zur Story gehoert und sie nicht aelter als die Story ist.
    Ueber Zusatz-Links haengen alte Karten an neuen Storys (29.10.: Chrome-Karte vom 25.10. am
    Gemini-4-Carbon-Link), darum nicht ms._karten_nach_link.
    Mit quellen (10.11.26, KARTE_NUR_ZITIERT): nur Meldungen, die der Artikel als Quelle nennt. Ein Cluster
    kann zwei Themen mischen, dann gehoert nicht jeder Hauptlink zum Artikel (Fable 5.2 mit Meta Muse Ember)."""
    roh = _lade(base / "cards.json", [])
    karten = roh if isinstance(roh, list) else roh.get("cards", [])
    if not k["glieder"]:
        return None
    erlaubt = set(k["links"])
    if quellen is not None and KARTE_NUR_ZITIERT:
        zitiert = {q["link"] for q in quellen if q.get("link")}
        erlaubt = zitiert | {l for g in k["glieder"] if set(ms._links(g)) & zitiert for l in ms._links(g)}
    ab = min((g.get("first_seen") or g.get("date") or "9999")[:10] for g in k["glieder"])
    for c in karten:
        links = c.get("links") or []
        links = [links] if isinstance(links, str) else links
        if links and links[0] in erlaubt and (c.get("date") or "")[:10] >= ab:
            return c
    return None


def bilder_aus_archiv(news, archiv):
    """BILD_AUS_ARCHIV (11.11.26): image_local und image_local_gross aus archive.json in die geladenen Meldungen
    von news.json uebernehmen, wenn sie dort fehlen. Aendert nur die Daten im Speicher, news.json bleibt."""
    if not BILD_AUS_ARCHIV or not isinstance(archiv, list):
        return 0
    nach = {}
    for a in archiv:
        if a.get("link") and (a.get("image_local") or "").startswith("https://"):
            nach.setdefault(a["link"], a)
    n = 0
    for e in news:
        a = nach.get(e.get("link"))
        if a is None or (e.get("image_local") or "").startswith("https://"):
            continue
        e["image_local"] = a["image_local"]
        if (a.get("image_local_gross") or "").startswith("https://"):
            e["image_local_gross"] = a["image_local_gross"]
        n += 1
    return n


def bild_zur_story(k, quellen):
    """R4: (gross, klein, Medium) des Bildes. Zuerst die Hauptmeldung, dann andere Meldungen desselben Falls,
    deren Medium als Quelle im Artikel steht (in Quellenreihenfolge), dann die uebrigen, zuletzt das Bild der
    Herstellerseite. Nur gespiegelte Bilder, keine fremden Adressen. 640er bleiben dauerhaft liegen, 1600er
    loescht bilder_spiegel.py nach BILDER_GROSS_TAGE.
    Sammel-Feeds (BILD_SAMMEL) kommen zuletzt: Ihr Bild stammt von einem fremden Verlag, den wir nicht kennen
    (Digg: link_verlag ist wieder digg.com). Darum dort "Bild: via Digg AI"."""
    nr = {q["medium"].strip().lower(): q["nr"] for q in quellen if not q["hersteller"]}
    sammel = {s.lower() for s in BILD_SAMMEL}
    kandidaten = [k["rep"]] + [g for g in k["glieder"] if g is not k["rep"]]
    def rang(g):
        s = (g.get("source") or "").strip().lower()
        return (s in sammel, g is not k["rep"], nr.get(s, 99))
    for g in sorted(kandidaten, key=rang):
        klein, gross = g.get("image_local") or "", g.get("image_local_gross") or ""
        if klein.startswith("https://") or gross.startswith("https://"):
            von = (g.get("source") or "").strip()
            return gross or klein, klein or gross, ("via " + von) if von.lower() in sammel else von
    r = k["release"] or {}
    if (r.get("poster") or "").startswith("https://"):
        return r["poster"], r["poster"], r.get("hersteller") or ""
    return "", "", ""


# ── Schreiben ────────────────────────────────────────────────────────────────

def prompt(quellen, alt=None, fall=False):
    """alt: die veroeffentlichte Fassung (Register "artikel"), wenn der Artikel erweitert wird.
    fall: Quellen einer Linie (Plan R3), nach Datum geordnet."""
    teile = []
    for q in quellen:
        # 01.11.: Bei "Medienbericht" schrieb Sonnet "Ein Medienbericht zitiert ..." statt des Mediums
        art = "Offizielle Herstellerseite" if q["hersteller"] else "Medium"
        if q.get("aus_x") == "posts":   # R2: Aussagen von Konten, nicht von einer Redaktion geprueft
            art = "Beiträge auf X, nur als Aussage des jeweiligen Kontos wiedergeben"
        elif q.get("aus_x"):
            art = "Originalseite, auf X verlinkt"
        if q.get("neu"):
            art += ", neu"
        teile.append(f"[{q['nr']}] {q['medium']} ({art})\nTitel: {q['titel']}\nText: {q['text']}")
    erweiterung = ""
    if alt:
        erweiterung = (
            "Es gibt schon eine veröffentlichte Fassung dieses Artikels (unten). Inzwischen berichten weitere "
            "Medien, ihre Quellen sind mit „neu“ markiert. Schreibe den Artikel neu: Ergänze, was die neuen "
            "Quellen hinzufügen, korrigiere, was sie überholen, und behalte, was weiterhin in den Quellen steht. "
            "Hat sich die Hauptnachricht geändert, darf sich auch der Titel ändern. Für die bisherige Fassung "
            "gelten dieselben Regeln: Nichts daraus übernehmen, was nicht in den Quellen steht. Die "
            "Quellennummern beziehen sich nur auf die Liste unten.\n\nBisherige Fassung:\n"
            f"Titel: {alt.get('titel', '')}\nAnriss: {alt.get('anriss', '')}\n"
            + "\n".join(x.get("text", "") for x in alt.get("absaetze") or []) + "\n\n")
    if fall:
        # R3: Fall ueber mehrere Tage. Daten stehen bewusst nicht im Quellenkopf, denn die Pruefung
        # sucht jede Zahl im Quelltext, ein Datum aus dem Kopf galte dort als nicht belegt.
        erweiterung = (
            "Die Quellen gehören zu einem Fall, der sich über mehrere Tage entwickelt hat. Sie sind nach "
            "Datum geordnet, die letzte ist die neueste. Der erste Absatz nennt die neueste Entwicklung. "
            "Danach erzählst du der Reihe nach, wie es dazu kam. Ein Datum nur, wenn es in einer Quelle "
            "steht.\n\n") + erweiterung
    medium_regel = "- Das Medium immer beim Namen nennen (\"laut TechRepublic\"), nie \"ein Medienbericht\" oder \"ein Bericht\".\n"
    blick_feld, blick_regel = "}\n", ""
    if FORMAT_R4:
        # R4: Die Nummern hinter dem Absatz zeigen die Herkunft. Namen nur, wo der Leser sie braucht.
        medium_regel = (
            "- Medien nicht im Satz nennen, die Quellennummern hinter dem Absatz zeigen die Herkunft. Den Namen nur, "
            "wenn sich Quellen widersprechen (\"Heise nennt 5 Dollar, Golem 4,99 Dollar\") oder wenn nur ein Medium "
            "etwas meldet, das die anderen nicht bestätigen, zum Beispiel mit eigenen Informanten (\"laut Reuters\"). "
            "Nie \"ein Medienbericht\" oder \"ein Bericht\".\n")
        blick_feld = (', "blick": [{"text": "kurze Zeile mit einer harten Zahl, höchstens 120 Zeichen", '
                      '"quellen": [1]}]}\n')
        blick_regel = (f" \"blick\": {BLICK_MIN} bis {BLICK_MAX} Zeilen mit den wichtigsten Zahlen (Preis, Betrag, "
                       "Datum, Anzahl), kein ganzer Satz nötig, zum Beispiel „Preis: 8 Dollar je Million Tokens“. "
                       "Jede Zahl genau wie in der Quelle, jede Zeile mit ihrer Quellennummer. Gibt es keine "
                       f"{BLICK_MIN} solchen Zahlen, eine leere Liste.")
    return (
        "Du schreibst für ki-news.live einen deutschen Hintergrundartikel zu einer KI-Meldung. "
        "Grundlage sind AUSSCHLIESSLICH die nummerierten Quellen unten.\n\n"
        "Regeln:\n"
        "- Nur Fakten, die in mindestens einer Quelle stehen. Kein Vorwissen, keine Vermutung. Keine Zahl, "
        "kein Datum, kein Name, keine Rolle, die nicht in den Quellen steht.\n"
        "- Zahlen als Ziffern, der Wert genau wie in der Quelle, nicht umrechnen, nicht runden. Aber deutsch "
        "geschrieben: Komma statt Dezimalpunkt, \"88,2 Prozent\" statt \"88.2%\", \"2 Dollar\" statt \"$2\", "
        "\"doppelt so hoch\" statt \"2x\", \"89 Punkte mehr\" statt \"+89\".\n"
        + medium_regel +
        "- Keine englischen Zitate. Englische Aussagen sinngemäß auf Deutsch wiedergeben, ohne Anführungszeichen.\n"
        "- Jede Person beim ersten Auftauchen mit Rolle in Klammern, z. B. \"Sundar Pichai (Chef Google)\", "
        "aber nur mit einer Rolle, die in einer Quelle steht. Zusätze wie \"ehemalig\", \"früher\", "
        "\"bisherig\", \"designiert\" nur, wenn die Quelle sie nennt.\n"
        "- Angaben des Herstellers (Benchmarks, Versprechen) als seine Angaben kennzeichnen (\"laut Google\"), "
        "nicht als Tatsache.\n"
        "- Widersprechen sich Quellen (andere Zahl, anderes Datum), das offen benennen.\n"
        "- Erster Absatz: der wichtigste konkrete Fakt, mit Zahl, wenn eine da ist. Letzter Absatz: was offen "
        "bleibt oder was das konkret bedeutet, ohne Beruhigungsfloskel.\n"
        "- Ton: nüchtern, konkret, skeptisch gegenüber Hype. Satzlänge variieren, auch mal ein kurzer Satz.\n"
        "- Verboten: Gedankenstrich, Semikolon, Ausrufezeichen, \"wir\"/\"uns\", Hashtags, Emojis, die Wörter "
        "revolutionär, bahnbrechend, Game-Changer, disruptiv, Paradigmenwechsel, nahtlos, tiefgreifend, "
        "wegweisend, spannend, und Floskeln wie \"es bleibt abzuwarten\", \"in einer Welt\", \"nicht nur ... "
        "sondern auch\". \"könnte\", \"möglicherweise\", \"eventuell\" höchstens einmal im ganzen Text.\n"
        "- Jeder Absatz nennt die Nummern der Quellen, auf denen er beruht.\n\n"
        "Antworte NUR mit gültigem JSON, ohne Erklärung. Anführungszeichen im Text nur als „ “, "
        "nie als gerades Anführungszeichen:\n"
        '{"titel": "ein Aussagesatz, höchstens 90 Zeichen, ohne Schlusspunkt", '
        '"anriss": "1 bis 2 Sätze, höchstens 260 Zeichen", '
        '"absaetze": [{"text": "250 bis 700 Zeichen", "quellen": [1, 2]}], '
        '"tags": ["höchstens 3 Schlagwörter"]'
        + blick_feld + "4 bis 6 Absätze." + blick_regel + "\n\n" + erweiterung + "Quellen:\n\n" + "\n\n".join(teile)
    )


def _anfrage(p, modell, key, reasoning, system="", temperature=0.3):
    nachrichten = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": p}]
    nutzlast = {"model": modell, "max_tokens": 8000, "messages": nachrichten, "usage": {"include": True}}
    if not modell.startswith("anthropic/"):   # Claude kennt laut OpenRouter-Katalog keine temperature
        nutzlast["temperature"] = temperature
    if reasoning:
        nutzlast["reasoning"] = reasoning
    req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions",
                                 data=json.dumps(nutzlast).encode(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "HTTP-Referer": "https://ki-news.live/", "X-Title": "KI News Recherche-Artikel"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def _fehlertext(e):
    """Haengt die Begruendung aus der Fehlerantwort an (e.text). 29.10. 16 UTC: Sonnet und Gemini
    lieferten beide HTTP 429, im Log stand nur der Code - nicht, ob Rate-Limit, Schluessel-Limit
    oder Anbieter. OpenRouter schickt {"error": {"message": ..., "metadata": ...}}, keine Geheimnisse."""
    try:
        roh = e.read().decode("utf-8", "replace")
        try:
            f = json.loads(roh).get("error") or {}
            text = " ".join(str(x) for x in (f.get("message"), f.get("metadata")) if x) or roh
        except ValueError:
            text = roh
    except Exception:
        text = ""
    e.text = _sauber(text)[:300]
    return e.text


def _schreib_reasoning(modell):
    # 10.11.26: DeepSeek v4.1 Flash haelt sich nicht an effort "low". Am 09.11. hat es zweimal alle
    # 8000 Tokens zum Denken verbraucht (reasoning_tokens 8000, finish_reason=length, 0 Zeichen Text),
    # dann musste Sonnet ran. Im OpenRouter-Katalog steht fuer DeepSeek reasoning.mandatory False,
    # fuer Sonnet und Opus True. Darum nur bei DeepSeek Denken aus, mit demselben Schalter wie Nemotron im
    # Pruefer. Rueckweg: hier wieder fuer alle {"effort": "low", "exclude": True} zurueckgeben.
    return {"enabled": False} if modell.startswith("deepseek/") else {"effort": "low", "exclude": True}


def _rang(artikel, fehler, modell, pinfo):
    """Reihenfolge, wenn mehrere Modelle geschrieben haben, kleiner ist besser (26.12.26, drei Schreiber).
    Bestanden, dann nur Pruefer-Funde, dann kein Pruefer-Urteil, dann Regelverstoesse, zuletzt ohne Titel.
    In derselben Stufe zaehlen weniger Funde, bei Gleichstand Claude vor DeepSeek."""
    if not artikel.get("titel"):
        stufe = 4
    elif not fehler:
        stufe = 0
    elif pinfo.get("modell"):
        stufe = 1
    else:
        stufe = 2 if pinfo else 3        # pinfo ohne Modell: alle Pruefer ausgefallen, leer: nie geprueft
    return stufe, len(fehler), not modell.startswith("anthropic/")


def schreibe(p, modell, key):
    # 29.10.26, erster Live-Lauf: Sonnet und Gemini lieferten keinen auswertbaren Text (0 Zeichen
    # Titel). Wie bei Nemotron/gpt-oss in ki_news.py: denkende Modelle verbrauchen das Budget fuers
    # Denken. Darum Denken drosseln und mehr Budget; lehnt ein Endpunkt den Parameter ab (HTTP 400),
    # einmal ohne. Leere/kaputte Antworten werden mit Grund protokolliert statt still verworfen.
    try:
        roh = _anfrage(p, modell, key, _schreib_reasoning(modell))
    except urllib.error.HTTPError as e:
        _fehlertext(e)
        if e.code != 400:
            raise
        print(f"[RECHERCHE] {modell}: HTTP 400 mit reasoning-Parameter ({e.text}), zweiter Versuch ohne")
        try:
            roh = _anfrage(p, modell, key, None)
        except urllib.error.HTTPError as e2:
            _fehlertext(e2)
            raise
    wahl = (roh.get("choices") or [{}])[0]
    antwort = (wahl.get("message") or {}).get("content") or ""
    if isinstance(antwort, list):          # manche Anbieter liefern Inhaltsbloecke
        antwort = "".join(b.get("text", "") for b in antwort if isinstance(b, dict))
    antwort = re.sub(r"^```(?:json)?\s*|\s*```$", "", antwort.strip())
    a = {}
    if "{" in antwort and "}" in antwort:
        try:
            a = json.loads(antwort[antwort.index("{"): antwort.rindex("}") + 1])
        except ValueError as e:
            print(f"[RECHERCHE] {modell}: JSON kaputt ({e}), Anfang: {antwort[:160]!r}")
    if not a:
        print(f"[RECHERCHE] {modell}: kein JSON. finish_reason={wahl.get('finish_reason')}, "
              f"{len(antwort)} Zeichen, usage={roh.get('usage')}, Anfang: {antwort[:160]!r}")
    else:
        # 10.11.26: Auch bei Erfolg Verbrauch zeigen. Bisher stand er nur im Fehlerfall im Log, so war
        # nicht zu sehen, wie knapp ein Artikel am 8000er-Budget lag und was der Schreiber kostet.
        u = roh.get("usage") or {}
        # 26.12.26: is_byok zeigt, dass der eigene Claude-Schluessel zahlte und nicht das OpenRouter-Guthaben.
        eigen = (f", eigener Schlüssel zahlte {(u.get('cost_details') or {}).get('upstream_inference_cost')} $"
                 if u.get("is_byok") else
                 ", ACHTUNG: OpenRouter-Guthaben zahlte" if modell.startswith("anthropic/") else "")
        print(f"[RECHERCHE] {modell}: {u.get('completion_tokens')} Tokens Ausgabe, davon "
              f"{(u.get('completion_tokens_details') or {}).get('reasoning_tokens')} Denken, {u.get('cost')} $"
              f"{eigen}")
    absaetze = [{"text": _zahlformat(_sauber(x.get("text"))), "quellen": [int(q) for q in x.get("quellen") or []
                                                                          if str(q).isdigit()]}
                for x in a.get("absaetze") or [] if isinstance(x, dict)]
    blick = [{"text": _zahlformat(_sauber(x.get("text"))).rstrip("."),
              "quellen": [int(q) for q in x.get("quellen") or [] if str(q).isdigit()]}
             for x in (a.get("blick") or [] if FORMAT_R4 else []) if isinstance(x, dict)]
    return {"titel": _zahlformat(_sauber(a.get("titel"))).rstrip("."), "anriss": _zahlformat(_sauber(a.get("anriss"))),
            "absaetze": absaetze, "tags": [_sauber(t) for t in (a.get("tags") or [])][:3], "blick": blick}


_ZAHL = r"\d+(?:[.,]\d+)*"
_GROESSE = r"(?:\s+(?:Millionen|Milliarden|Billionen|Mio\.|Mrd\.))?"


def _de_zahl(z):
    """88.2 -> 88,2 und 1,000 -> 1.000. Mehrdeutiges wie 1.500 bleibt stehen."""
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", z):
        return z.replace(",", ".")
    if re.fullmatch(r"\d+\.\d+", z) and not re.fullmatch(r"\d{1,3}\.\d{3}", z):
        return z.replace(".", ",")
    return z


def _zahlformat(t):
    """Prozent und Dollar deutsch schreiben, bevor geprueft wird (01.11.: Sonnet uebernahm "88.2%" und
    "$2" aus den Quellen). Die Deckungspruefung findet "88,2" auch als "88.2" in der Quelle.
    Versionen ("v5.0", "GPT-5.5") bleiben, weil kein % oder $ daran haengt."""
    t = re.sub(r"(?<![\w.,])(" + _ZAHL + r")\s?%", lambda m: _de_zahl(m.group(1)) + " Prozent", t)
    t = re.sub(r"(?<![\w$])(?:US)?\$\s?(" + _ZAHL + r")(" + _GROESSE + ")",
               lambda m: _de_zahl(m.group(1)) + m.group(2) + " Dollar", t)
    t = re.sub(r"(?<![\w.,])(" + _ZAHL + r")(" + _GROESSE + r")\s?\$",
               lambda m: _de_zahl(m.group(1)) + m.group(2) + " Dollar", t)
    return t


# ── Pruefen ──────────────────────────────────────────────────────────────────

def _volltext(a):
    return " ".join([a["titel"] + ".", a["anriss"]] + [x["text"] for x in a["absaetze"]])


def pruefe_text(a, quellen, dp, entities):
    """Harte Code-Pruefungen. Liefert die Liste der Verstoesse (leer = bestanden)."""
    fehler = []
    voll = _volltext(a)
    mat = " ".join(f"{q['medium']} {q['titel']} {q['text']}" for q in quellen)
    mat_l = mat.lower()

    if not a["titel"] or len(a["titel"]) > 100:
        fehler.append(f"Titel fehlt oder zu lang ({len(a['titel'])} Zeichen)")
    if not a["anriss"] or len(a["anriss"]) > 300:
        fehler.append(f"Anriss fehlt oder zu lang ({len(a['anriss'])} Zeichen)")
    if not 4 <= len(a["absaetze"]) <= 6:
        fehler.append(f"{len(a['absaetze'])} Absätze statt 4 bis 6")
    gueltig = {q["nr"] for q in quellen}
    for i, x in enumerate(a["absaetze"], 1):
        if not 120 <= len(x["text"]) <= 900:
            fehler.append(f"Absatz {i}: {len(x['text'])} Zeichen")
        if not x["quellen"] or not set(x["quellen"]) <= gueltig:
            fehler.append(f"Absatz {i}: Quellenangabe fehlt oder ungültig ({x['quellen']})")
    return fehler + _inhalt_fehler(voll, a["titel"], " ".join([a["anriss"]] + [x["text"] for x in a["absaetze"]]),
                                   mat, dp, entities)


# Englische Gegenstuecke der deutschen Themen-Aliasse, nur fuer die Material-Seite der Entitaetspruefung.
# 17.11.26 gemessen: 5 von 11 Huang-Versuchen seit 08.11. scheiterten nur an "Entität Exportkontrollen",
# weil der Artikel deutsch "Exportkontrollen" schreibt und die Quellen englisch "export controls".
# Bewusst hier und nicht in entities.json, die lesen noch vier andere Module.
ENTITAET_MATERIAL_EN = {
    "Exportkontrollen": r"export.?control|export.?restrict|export.?curb|export.?ban|export.?rule",
    "Energie": r"power.?consum|energy.?demand|power.?demand|electricity.?demand|energy.?consum",
    "Chips/GPUs": r"semiconductor|gpus",
    "Rechenzentren": r"datacent",
    "Robotik": r"robot",
    "Datenschutz": r"privacy|data.?protection|gdpr",
    "AGI": r"superintelligence",
}


def _inhalt_fehler(voll, titel, rest, mat, dp, entities):
    """Zeichen, Woerter, Zahlen, Namen, Personen und Entitaeten gegen das Material (aus pruefe_text, R4)."""
    fehler = []
    mat_l = mat.lower()
    for zeichen, name in (("—", "Gedankenstrich"), ("–", "Halbgeviertstrich"), (";", "Semikolon"),
                          ("!", "Ausrufezeichen"), ("#", "Hashtag")):
        if zeichen in voll:
            fehler.append(f"{name} im Text")
    vl = voll.lower()
    fehler += [f'Verbotswort "{w}"' for w in VERBOTEN if w in vl]
    if len(re.findall(WEICHMACHER, vl)) > 1:
        fehler.append("mehr als ein Weichmacher")
    if re.search(WIR, vl):
        fehler.append("Wir-Perspektive")

    # Zahlen, Daten, Rollen, Personen: dieselbe Pruefung wie fuer die Einordnungen
    for t in dp.pruefe({"title": titel, "summary": rest}, mat):
        fehler.append(f"{t['art']}: {t['befund']}")
    # Produkt-/Firmennamen mit Ziffer oder Binnen-Grossbuchstabe (GPT-6, DeepMind, H100). Deutsche
    # Kompositum-Endungen ("GPT-6-Modell", "H100-Chips") werden abgeschnitten, Bindestrich = Leerzeichen.
    mat_n = re.sub(r"[-\s]+", " ", mat_l)
    for tok in sorted(set(re.findall(r"[A-Za-zÄÖÜäöü0-9]+(?:[-.][A-Za-zÄÖÜäöü0-9]+)*", voll))):
        teile = tok.split("-")
        while len(teile) > 1 and re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]{2,}", teile[-1]):
            teile.pop()
        tok = "-".join(teile).rstrip(".")
        # Zahl mit deutscher Endung ("6-fach", "40-köpfige", "33-jährige"): die Zahl prueft dp.pruefe.
        if re.fullmatch(r"\d+(?:[.,]\d+)?(?:-[a-zäöüß]+)+", tok):
            continue
        if not re.search(r"[A-Za-z]", tok) or not (re.search(r"\d", tok) or re.search(r"[a-z][A-Z]", tok)):
            continue
        tl = re.sub(r"[-\s]+", " ", tok.lower())
        # Genitiv-s ("OpenAIs", "xAIs"): der Name ohne s reicht
        if tl not in mat_n and not (tl.endswith("s") and len(tl) > 3 and tl[:-1] in mat_n):
            fehler.append(f'Name "{tok}" nicht in den Quellen')
    # Personen mit Kontext-Label: "Vorname Nachname (Rolle)"
    for name in re.findall(r"\b([A-ZÄÖÜ][\w'-]+(?:\s+[A-ZÄÖÜ][\w'-]+){1,2})\s+\(", voll):
        if name.split()[-1].lower() not in mat_l:
            fehler.append(f'Person "{name}" nicht in den Quellen')
    for e in entities:
        # Aliasse sind Wortanfaenge ("rechenzentr|data cent"). 01.11.: Mit \b am Ende fand "data cent"
        # kein "data centers", der OpenAI-Entwurf scheiterte an "Rechenzentren".
        muster = [re.compile(r"(?i)\b(?:" + al + r")") for al in e.get("aliasse") or []]
        en = ENTITAET_MATERIAL_EN.get(e.get("id"))
        quell = muster + ([re.compile(r"(?i)\b(?:" + en + r")")] if en else [])
        if any(m.search(voll) for m in muster) and not any(m.search(mat) for m in quell):
            fehler.append(f'Entität "{e.get("id")}" nicht in den Quellen')
    return fehler


def pruefe_blick(a, quellen, dp, entities):
    """R4: Kasten "Auf einen Blick" mit denselben Code-Pruefungen wie der Text. Liefert die Verstoesse.
    Der Kasten ist eine Zugabe: Ein Verstoss haelt nicht den Artikel an, der Aufrufer laesst den Kasten weg."""
    blick = a.get("blick") or []
    if not blick:
        return []
    fehler = []
    if not BLICK_MIN <= len(blick) <= BLICK_MAX:
        fehler.append(f"{len(blick)} Zeilen statt {BLICK_MIN} bis {BLICK_MAX}")
    gueltig = {q["nr"] for q in quellen}
    for i, x in enumerate(blick, 1):
        if not x["text"] or len(x["text"]) > BLICK_ZEICHEN:
            fehler.append(f"Zeile {i}: {len(x['text'])} Zeichen")
        if not re.search(r"\d", x["text"]):
            fehler.append(f"Zeile {i}: keine Zahl")
        if not x["quellen"] or not set(x["quellen"]) <= gueltig:
            fehler.append(f"Zeile {i}: Quellenangabe fehlt oder ungültig ({x['quellen']})")
    text = ". ".join(x["text"] for x in blick)
    mat = " ".join(f"{q['medium']} {q['titel']} {q['text']}" for q in quellen)
    # Die Deckungspruefung laesst einstellige Zahlen aus (im Fliesstext meist Aufzaehlung). Im Kasten ist
    # jede Zahl die Aussage ("Preis: 8 Dollar"), darum hier auch die einstelligen gegen das Material.
    for i, x in enumerate(blick, 1):
        for m in re.finditer(r"(?<![\w.,-])\d(?![\w-]|[.,]\d)", x["text"]):
            if not re.search(r"(?<![\d.,])" + m.group(0) + r"(?![\d]|[.,]\d)", mat):
                fehler.append(f"Zeile {i}: {m.group(0)} nicht im Quelltext")
    return fehler + _inhalt_fehler(text, "", text, mat, dp, entities)


def _jev(text, kontext, quellen_text, key):
    body = json.dumps({"model": "jev-latest",
                       "state": {"satz": text[:1500], "kontext": kontext[:2500], "quellen": quellen_text[:JEV_MAX_QUELLTEXT]},
                       "questions": {"gedeckt": _FRAGE_SATZ}}).encode("utf-8")
    req = urllib.request.Request("https://api.typesafe.ai/v1/systemone", data=body,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return float(json.loads(r.read())["answers"]["gedeckt"]["noul"])


def _saetze(text):
    """Saetze; Kurzstuecke (z. B. nach "z. B.") haengen am vorigen Satz. Kein Schnitt nach
    Ziffer+Punkt: "bis zum 4. November 2026" wurde am 29.10. in zwei Saetze zerlegt."""
    out = []
    for s in re.split(r"(?<=[^\d\s][.!?])\s+(?=[A-ZÄÖÜ0-9„])", text.strip()):
        if out and len(s) < 25:
            out[-1] += " " + s
        elif s:
            out.append(s)
    return out


_STOPP = set("aber alle auch beim bereits damit dann dass dabei denn deren diese dieser dieses doch eine einem "
             "einen einer eines etwa gegen hatte haben jedoch kann laut mehr nach noch nicht nur oder rund sein "
             "seine seit sich sind soll sowie über unter viel vom von vor wird wurde zwei drei weil wenn wie "
             "zum zur zwischen dort hier dies diesem erst".split())


def _anker(satz, dp):
    """Was ein Beleg enthalten muss: Zahlen (mit Schreibvarianten), Namen, Inhaltswoerter."""
    zahlen = [dp._zahl_varianten(z) for z in dp._zahlen(satz)]
    namen = {w.lower() for w in re.findall(r"\b[A-Za-z][\w-]*(?:\d|[a-z][A-Z])[\w.-]*", satz)}
    # gross geschriebene Woerter ausser dem Satzanfang (Firmen, Produkte, Personen, Benchmarks)
    namen |= {w.lower() for w in re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]+\b", satz.split(" ", 1)[-1])
              if len(w) > 3 and w.lower() not in _STOPP}
    # Wortstamm (6 Zeichen): "Verfuegbarkeit" soll "verfuegbar" finden (30.10.: Heise-Satz "bald" verpasst)
    woerter = {w[:6] for w in re.findall(r"[a-zäöüß]{5,}", satz.lower()) if w not in _STOPP}
    # Woertliche Zitate zaehlen wie Zahlen (30.10.: „unsupported claims“ stand nur bei The Verge, die
    # Suche nahm wegen der vielen deutschen Woerter trotzdem Heise-Stellen)
    zahlen += [{z.strip().lower()} for z in re.findall(r"[„\"“]([^“”\"„]{3,60})[“”\"]", satz)]
    return zahlen, namen, woerter


def fundstelle(satz, quellen_liste, dp, vorher="", fenster=700, schritt=250, anzahl=3, bereiche=False):
    """Die Ausschnitte der genannten Quellen, die am meisten Zahlen/Namen/Woerter des Satzes
    enthalten (29.10.26, Daniels Entscheidung A). Jev fand wortgleiche Belege in 6.000 Zeichen
    Quelltext nicht zuverlaessig (Mistral: "62 Punkten" stand fast woertlich bei The Decoder,
    p=0,73). Mit dem passenden Ausschnitt muss es nur noch vergleichen, nicht suchen.
    vorher: der Satz davor, schwach gewichtet ("Das Modell liegt ... vorn" meint das Modell von
    eben). Liefert "" wenn kein Ausschnitt genug Treffer hat."""
    zahlen, namen, woerter = _anker(satz, dp)
    v_zahlen, v_namen, _ = _anker(vorher, dp) if vorher else ([], set(), set())
    kandidaten = []
    for q in quellen_liste:
        t = q["text"]
        for start in range(0, max(1, len(t) - fenster // 2), schritt):
            # Rand je 200 Zeichen: 30.10. endete der Ausschnitt kurz vor "in its European data centers"
            stueck = t[max(0, start - 200):start + fenster + 200]
            sl = stueck.lower()
            punkte = (3 * sum(any(v in stueck or v in sl for v in vs) for vs in zahlen)
                      + 2 * sum(n in sl for n in namen) + sum(w in sl for w in woerter)
                      + sum(any(v in stueck for v in vs) for vs in v_zahlen) + sum(n in sl for n in v_namen - namen))
            kandidaten.append((punkte, q["nr"], start, stueck))
    kandidaten.sort(key=lambda x: -x[0])
    if not kandidaten or kandidaten[0][0] < 4:
        return ""
    gewaehlt = []
    # Zwei Durchgaenge: erst der beste Ausschnitt JE QUELLE, dann weitere. 30.10.: Heise (16 Punkte)
    # belegte zwei der drei Plaetze, die Verge-Stelle mit dem woertlichen Zitat (12) fiel raus.
    for durchgang in (1, 2):
        for punkte, nr, start, stueck in kandidaten:
            if len(gewaehlt) >= anzahl or punkte < max(4, kandidaten[0][0] // 2):
                break
            if durchgang == 1 and any(nr == g[0] for g in gewaehlt):
                continue
            if any(nr == g[0] and abs(start - g[1]) < fenster for g in gewaehlt):
                continue                  # keine fast gleichen Ausschnitte doppelt
            gewaehlt.append((nr, start, stueck))
    if bereiche:                          # fuer pruefer_material: (Quelle, von, bis) zum Zusammenlegen
        return [(nr, max(0, start - 200), start + fenster + 200) for nr, start, _ in gewaehlt]
    nach_nr = {q["nr"]: q for q in quellen_liste}
    return "\n\n".join(f"[{nr}] {nach_nr[nr]['medium']}: …{stueck}…" for nr, start, stueck in gewaehlt)


# ── Pruefer-Modell (30.10.26, Daniels Entscheidung 1) ──────────────────────────
# Jev gab satzweise auch dann 0,1-0,6, wenn der Beleg fast woertlich im kurzen Ausschnitt stand
# (Gemini 30.10.: Exploitgym 0,62, "tagelang" 0,11). Jetzt entscheidet ein Sprachmodell: ein Aufruf
# je Artikel, je Absatz die Fundstellen, Antwort = Liste der NICHT gedeckten Aussagen. Leer = raus.
# Kette nur fuer Ausfaelle (Fehler, leer, kaputtes/unvollstaendiges JSON). Ein echtes Urteil
# "nicht gedeckt" ist endgueltig, es wird nicht beim naechsten Modell nachgefragt.
# Nemotron Ultra free (Daniels Wunsch) traegt laut ki_news.log die Uebersetzung (107 OK, 0x 429 im
# Log-Fenster 30.10.), als Pruefer aber ungemessen. Backup gemini-3.8-flash: Sieger der Oberklasse im
# Richter-Vergleich 02.10. (KIVault ox-analyse/MESSUNG_021026_Richter-Stabilitaet.md: 39/38 von 41,
# 0 Fehlurteile, 3 s). Reihenfolge nach tools/pruefer_vergleich.py (Workflow "Pruefer-Vergleich").
# 30.10. gemessen (Workflow "Pruefer-Vergleich", 2 echte Entwuerfe, 5 eingebaute Fehler x 2 Runden):
#   gemini-3.8-flash 10/10 (6 s, ~0,5 Cent/Artikel), claude-haiku-5.5 10/10 (13 s), gpt-6-luna 9/10,
#   qwen3.7-plus 9/10 (84 s), nemotron-3-ultra:free 7/10 - uebersah die vertauschte Zuordnung in beiden
#   Runden und hielt im Pipeline-Lauf 30.10. einen sauberen Artikel an ("halbiert" sei nicht dasselbe
#   wie "um das Zweifache reduziert"). Darum Gemini vorn, Haiku als Backup, Nemotron nicht.
PRUEFER_MODELLE = ["google/gemini-3.8-flash", "anthropic/claude-haiku-5.5"]
PRUEFER_BELEG_JE_ABSATZ = 8000            # 30.10.: 5000 schnitt den Verge-Beleg ab
_PRUEFER_SYSTEM = ("Du bist Faktenprüfer für eine deutsche Nachrichtenseite. Du prüfst Absätze ausschließlich gegen "
                   "die mitgelieferten Belegstellen (deutsch oder englisch). Kein Vorwissen benutzen.")


def _pruefer_reasoning(modell):
    # wie ki_news.py: Nemotron denkt sonst das Budget leer und liefert kaputtes JSON
    return {"enabled": False} if modell.startswith("nvidia/") else {"effort": "low", "exclude": True}


_SATZENDE = r"(?<=[^\d\s])[.!?][\"“”’)]?"   # wie _saetze: "4. November" ist kein Satzende


def _satzgrenzen(t, von, bis, rand=400):
    """Bereich auf ganze Saetze erweitern (je hoechstens rand Zeichen). 31.10.: Der Beleg endete bei
    TechCrunch mitten im Satz ("And Anthropic's planned…", "reached out to …"), Gemini meldete beide
    Aussagen als nicht gedeckt, obwohl sie im Quelltext standen."""
    von, bis = max(0, von), min(len(t), bis)
    if von:
        enden = [m.end() for m in re.finditer(_SATZENDE + r"\s", t[max(0, von - rand):von])]
        if enden:
            von = max(0, von - rand) + enden[-1]
    m = re.search(_SATZENDE + r"(?=\s|$)", t[bis:bis + rand])
    if m:
        bis += m.end()
    return von, bis


def pruefer_material(a, quellen, dp):
    """[(id, text, belege)] - P0 = Titel+Anriss (alle Quellen), P1.. = Absaetze (ihre Quellen)."""
    nach_nr = {q["nr"]: q for q in quellen}

    def belege(text, nrs, grenze=PRUEFER_BELEG_JE_ABSATZ):
        """Fundstellen aller Saetze, je Quelle ueberlappende Bereiche zusammengelegt. 30.10.: Ohne das
        belegten doppelte Ausschnitte den Platz, "European data centers" fiel hinter die Grenze."""
        liste = [nach_nr[n] for n in nrs if n in nach_nr]
        saetze = _saetze(text)
        roh = []
        for satz, vorher in zip(saetze, [""] + saetze[:-1]):
            roh += (fundstelle(satz, liste, dp, vorher, bereiche=True)
                    or fundstelle(text, liste, dp, anzahl=4, bereiche=True) or [])
        gemerged = []
        for nr, von, bis in sorted({(nr, *_satzgrenzen(nach_nr[nr]["text"], von, bis)) for nr, von, bis in roh}):
            if gemerged and gemerged[-1][0] == nr and von <= gemerged[-1][2]:
                gemerged[-1][2] = max(gemerged[-1][2], bis)
            else:
                gemerged.append([nr, von, bis])
        # Titel der Quellen: der Schreiber sieht sie im Prompt, der Pruefer sah sie nicht. 31.10.: "fast
        # 12 Stunden" stand bei Ars Technica nur in der Ueberschrift, Gemini hielt den Artikel an.
        titel = [f"[{q['nr']}] {q['medium']}, Titel: {q['titel']}" for q in liste if q.get("titel")]
        stellen = [f"[{nr}] {nach_nr[nr]['medium']}: {'…' if von else ''}{nach_nr[nr]['text'][von:bis]}"
                   f"{'…' if bis < len(nach_nr[nr]['text']) else ''}" for nr, von, bis in gemerged]
        return "\n".join(titel + stellen)[:grenze]

    kopf = f"{a['titel']}. {a['anriss']}"
    absaetze = [(f"P{i}", x["text"], belege(x["text"], x["quellen"])) for i, x in enumerate(a["absaetze"], 1)]
    # Titel/Anriss fassen den Artikel zusammen ("die Preisangaben widersprechen sich"): eigene
    # Fundstellen plus die aller Absaetze. 30.10.: Ohne das fehlten die Preise, Fehlalarm bei 4 Modellen.
    alles = " ".join([kopf] + [x["text"] for x in a["absaetze"]])
    # R4: jede Zeile des Kastens "Auf einen Blick" gegen die Belege ihrer Quellen
    blick = [(f"B{i}", x["text"], belege(x["text"], x["quellen"])) for i, x in enumerate(a.get("blick") or [], 1)]
    return [("P0", kopf, belege(alles, list(nach_nr), 2 * PRUEFER_BELEG_JE_ABSATZ))] + absaetze + blick


def pruefer_prompt(teile):
    return ("Prüfe jeden Absatz: Steht jede Tatsachenbehauptung (Zahl, Name, Rolle, Datum, Ereignis, Zuschreibung "
            "an eine Quelle wie \"laut Heise\") so oder sinngemäß in den Belegen DIESES Absatzes? Übersetzung und eigene "
            "Formulierung sind erlaubt. Einordnende Sätze (\"die Quellen widersprechen sich\") sind gedeckt, wenn die "
            "Belege das hergeben. Antworte NUR mit JSON: {\"<id>\": [\"zitierte nicht gedeckte Aussage: kurzer Grund\"], "
            "...}. Leere Liste, wenn alles gedeckt ist. Jede id muss vorkommen.\n\n"
            + "\n\n".join(f"### {i}\nAbsatz: {t}\nBelege:\n{b or '(keine Belegstelle gefunden)'}" for i, t, b in teile))


def pruefer_urteil(teile, modell, key):
    """{id: [nicht gedeckte Aussagen]} + Nutzungsdaten. ValueError, wenn die Antwort unbrauchbar ist."""
    p = pruefer_prompt(teile)
    try:
        roh = _anfrage(p, modell, key, _pruefer_reasoning(modell), _PRUEFER_SYSTEM, 0)
    except urllib.error.HTTPError as e:
        _fehlertext(e)
        if e.code != 400:
            raise
        roh = _anfrage(p, modell, key, None, _PRUEFER_SYSTEM, 0)
    wahl = (roh.get("choices") or [{}])[0]
    text = (wahl.get("message") or {}).get("content") or ""
    if isinstance(text, list):
        text = "".join(b.get("text", "") for b in text if isinstance(b, dict))
    try:
        urteil = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        raise ValueError(f"kein JSON (finish_reason={wahl.get('finish_reason')}, Anfang {text[:120]!r})")
    # R4: Fehlt eine Kastenzeile (B..), gilt das Urteil trotzdem, nur der Kasten faellt weg
    fehlt = [i for i, _, _ in teile if not isinstance(urteil.get(i), list) and not i.startswith("B")]
    if fehlt:
        raise ValueError(f"unvollständig, fehlt {fehlt}")
    return {i: ([_sauber(x) for x in urteil[i] if _sauber(x)] if isinstance(urteil.get(i), list)
                else ["vom Prüfer nicht beurteilt"]) for i, _, _ in teile}, roh.get("usage") or {}


def pruefe_llm(a, quellen, dp, key, modelle=None):
    """Liefert (fehler, info). Fehler leer = bestanden. Alle Modelle ausgefallen = nicht bestanden."""
    import time
    teile = pruefer_material(a, quellen, dp)
    info = {"ausfaelle": []}
    for modell in modelle or PRUEFER_MODELLE:
        start = time.time()
        try:
            urteil, usage = pruefer_urteil(teile, modell, key)
        except Exception as e:
            grund = f"{modell}: {type(e).__name__} {getattr(e, 'code', '')} {getattr(e, 'text', '') or e}"
            print(f"[RECHERCHE] Prüfer ausgefallen: {grund[:300]}")
            info["ausfaelle"].append(grund[:200])
            continue
        info.update(modell=modell, sekunden=round(time.time() - start, 1), kosten=usage.get("cost"))
        namen = {"P0": "Titel/Anriss"}
        fehler = [f"Prüfer: {namen.get(i, 'Absatz ' + i[1:])}: {x[:200]}" for i, liste in urteil.items()
                  if not i.startswith("B") for x in liste]
        kasten = [f"Zeile {i[1:]}: {x[:200]}" for i, liste in urteil.items() if i.startswith("B") for x in liste]
        if kasten:                       # R4: nur der Kasten faellt weg, der Artikel nicht
            a["blick"] = []
            info["blick_weg"] = kasten
            print(f"[RECHERCHE] Kasten Auf einen Blick faellt weg (Prüfer): {kasten[:3]}")
        return fehler, info
    return ["Prüfer: kein Modell lieferte ein Urteil"], info


def pruefe_jev(a, quellen, key, dp=None):
    """Jev je SATZ gegen die vollstaendigen Quellen seines Absatzes (Titel+Anriss: alle Quellen).
    Liefert (fehler, werte).

    29.10.26, erster echter Artikel (Gemini 4 Carbon): Je Absatz lag Jev bei 0,14-0,73, obwohl
    jede geprueft Aussage in den Quellen stand. Zwei Gruende: Der Quelltext wurde bei 12.000
    Zeichen gekappt (Absatz 1 nannte 6 Quellen a 3.000, Heise mit "vier Wochen" fehlte), und ein
    dichter Absatz mit fuenf Zahlen aus drei Quellen bekommt bei der kleinsten Unsicherheit einen
    niedrigen Wert. Satzweise sieht Jev genau das Material, das auch das Schreibmodell hatte,
    und der Pruefbericht nennt den Satz, der nicht gedeckt ist. Schwelle bleibt JEV_SCHWELLE.
    Ab PRUEFUNG_VERSION 3 (Daniels Entscheidung A): statt ganzer Quellen nur die Fundstelle
    (siehe fundstelle()); satzweise mit ganzen Quellen fand Jev woertliche Belege nicht."""
    if not key:
        return ["Jev: kein TYPESAFE_API_KEY"], []
    nach_nr = {q["nr"]: q for q in quellen}

    def qtext(nrs):
        return "\n\n".join(f"[{n}] {nach_nr[n]['medium']}: {nach_nr[n]['titel']}. {nach_nr[n]['text']}"
                           for n in nrs if n in nach_nr)

    def belege(satz, vorher, absatz, nrs):
        """Fundstelle des Satzes; ohne eigene Zahlen/Namen (reine Einordnung wie "Hier
        widersprechen sich die Quellen") die Fundstellen des ganzen Absatzes; sonst alles."""
        if dp is not None:
            liste = [nach_nr[n] for n in nrs if n in nach_nr]
            fs = fundstelle(satz, liste, dp, vorher) or fundstelle(absatz, liste, dp, anzahl=4)
            if fs:
                return fs
        return qtext(nrs)

    def zerlegt(text):
        s = _saetze(text)
        return zip(s, [""] + s[:-1])

    kopf = f"{a['titel']}. {a['anriss']}"
    teile = [("Titel/Anriss", s, kopf, belege(s, v, kopf, list(nach_nr))) for s, v in zerlegt(kopf)]
    for i, x in enumerate(a["absaetze"], 1):
        teile += [(f"Absatz {i}", s, x["text"], belege(s, v, x["text"], x["quellen"]))
                  for s, v in zerlegt(x["text"])]
    if len(teile) > JEV_MAX_AUFRUFE:
        return [f"Jev: {len(teile)} Sätze, mehr als {JEV_MAX_AUFRUFE} Prüfungen"], []
    fehler, werte = [], []
    for name, satz, kontext, qt in teile:
        try:
            p = _jev(satz, kontext, qt, key)
        except Exception as e:
            return fehler + [f"Jev nicht erreichbar ({type(e).__name__})"], werte
        werte.append(round(p, 2))
        if p < JEV_SCHWELLE:
            fehler.append(f'Jev: {name} nicht gedeckt (p={p:.2f}): "{satz[:140]}"')
    return fehler, werte


# ── Seite ────────────────────────────────────────────────────────────────────

_CSS_EXTRA = """
.kicker{font-size:.8125rem;color:var(--akzent);text-transform:uppercase;letter-spacing:.04em;font-weight:600}
sup a{text-decoration:none;font-size:.75em;margin-left:1px}
ol.quellen{padding-left:1.25rem;font-size:.9375rem}
ol.quellen li{margin:.35rem 0}
.offiziell{border:1px solid var(--linie);border-radius:4px;padding:.9rem 1rem;margin:1.5rem 0}
.offiziell h2{margin-top:0}
.pruefung{background:var(--grund);border:1px solid var(--linie);border-radius:4px;padding:.75rem 1rem;font-size:.875rem}
.entwurf{border:2px solid #b45309;border-radius:4px;padding:.75rem 1rem;margin-bottom:1.25rem;font-size:.9375rem}
.yt{margin:0 0 1rem}
ol.zeitleiste{list-style:none;margin:1rem 0 1.5rem .35rem;padding:0 0 0 1.25rem;border-left:2px solid var(--linie)}
ol.zeitleiste li{position:relative;margin:0 0 1rem;font-size:.9375rem}
ol.zeitleiste li::before{content:"";position:absolute;left:calc(-1.25rem - 6px);top:.3rem;width:10px;height:10px;border-radius:50%;background:var(--akzent)}
ol.zeitleiste time{display:block;font-size:.8125rem;font-weight:600;color:var(--akzent)}
ol.zeitleiste .meta{display:block;margin:0;font-size:.8125rem}
.blick{border-left:3px solid var(--akzent);background:var(--grund);border-radius:0 4px 4px 0;padding:.65rem 1rem;margin:1rem 0 1.25rem}
.blick h2{margin:0 0 .35rem;font-size:1rem}
.blick ul{margin:0;padding-left:1.1rem}
.blick li{margin:.2rem 0;font-size:.9375rem}
figure figcaption{font-size:.75rem;color:var(--grau);margin-top:.3rem}
ol.quellen.kompakt{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:.25rem 1.1rem;font-size:.875rem}
ol.quellen.kompakt li{margin:0}
ol.quellen.kompakt .nr{color:var(--grau)}
.pruefung.klein{font-size:.8125rem;padding:.5rem .75rem}
""".strip()


_CSS_LISTE = """
ul.recherchen{list-style:none;padding:0;margin:1.5rem 0}
ul.recherchen li{border-top:1px solid var(--linie);padding:1rem 0}
ul.recherchen .meta{margin:0}
ul.recherchen h2{margin:.25rem 0 .35rem}
ul.recherchen h2 a{color:var(--tinte);text-decoration:none}
ul.recherchen h2 a:hover{color:var(--akzent)}
ul.recherchen p.text{margin:0}
""".strip()


_faelle_cache = {}


def faelle_laden(base=None):
    """Faelle aus fall/index.json, je mit Linien und Kapiteln aus fall/<kurz>.json. [] ohne Daten oder bei Fehlern."""
    base = base or BASE
    schluessel = str(base)
    if schluessel in _faelle_cache:
        return _faelle_cache[schluessel]
    faelle = []
    try:
        index = json.loads((base / "fall" / "index.json").read_text(encoding="utf-8"))
        for f in (index.get("faelle") or []) if isinstance(index, dict) else []:
            kurz = str((f or {}).get("kurz") or "")
            seite = str(f.get("seite") or "")
            if not re.fullmatch(r"[a-z0-9-]+", kurz) or seite != f"/fall/{kurz}.html" or not f.get("name"):
                continue
            try:
                d = json.loads((base / "fall" / f"{kurz}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d = {}
            kapitel = [k for k in (d.get("kapitel") or []) if isinstance(k, dict) and k.get("pfad")]
            faelle.append({"name": str(f["name"]).strip(), "seite": seite, "linien": set(d.get("linien") or []),
                           "kapitel": kapitel})
    except (OSError, ValueError, AttributeError) as ex:
        if not isinstance(ex, FileNotFoundError):
            print(f"[RECHERCHE] Faelle nicht lesbar: {type(ex).__name__} {ex}")
    _faelle_cache[schluessel] = faelle
    return faelle


def fall_zu(pfad, faelle):
    """(Fall, Kapitel), wenn fall_automat.py den Artikel einem Fall als Kapitel zugeordnet hat, sonst (None, None).
    Nicht ueber die Linie: Der Automat lehnt Artikel aus Fall-Linien auch ab (Gaming-GPUs, SpaceX, Nemotron).
    Ein neuer Artikel bekommt den Verweis darum erst im naechsten Lauf, nach seiner Zuordnung."""
    if not FALL_VERWEIS:
        return None, None
    for f in faelle:
        for k in f["kapitel"]:
            if k.get("pfad") == pfad:
                return f, k
    return None, None


def fall_hinweis(fall, kapitel, pfad):
    """Bereich unter dem Anriss, immer mit Markern, ohne Fall leer."""
    if not fall:
        return _FALL_START + _FALL_ENDE
    esc = html.escape
    n = len(fall["kapitel"])
    nr = (kapitel or {}).get("nr")
    kopf = "Laufender Fall" + (f" · Kapitel {nr} von {n}" if isinstance(nr, int) and n else "")
    teile = [f'<aside class="fallhinweis"><p class="fallhinweis-kopf">{kopf}</p>',
             f'<p><strong>{esc(fall["name"])}</strong>. Alle Kapitel und die Zeitleiste aller Meldungen zum Fall: '
             f'<a href="{esc(fall["seite"])}">zur Fall-Seite ›</a></p>']
    neu = fall["kapitel"][0] if fall["kapitel"] else None
    if neu and neu.get("pfad") != pfad and neu.get("titel"):
        tag = str(neu.get("datum") or "")[:10]
        teile.append(f'<p>Neuestes Kapitel{" vom " + ms._datum_de(tag) if tag else ""}: '
                     f'<a href="{esc(neu["pfad"])}">{esc(neu["titel"])}</a></p>')
    return _FALL_START + "".join(teile) + "</aside>" + _FALL_ENDE


def _kicker_fall(fall):
    return (f'<a class="kicker-fall" href="{html.escape(fall["seite"])}">Fall: {html.escape(fall["name"])}</a> · '
            if fall else "")


def fall_nachziehen(seite, pfad, linie, faelle):
    """Kicker, Hinweis und Stil einer fertigen Seite auf den Stand der Faelle bringen. Ohne Treffer bleibt sie gleich."""
    fall, kapitel = fall_zu(pfad, faelle)

    def kicker(m):
        if fall:
            return '<p class="kicker">Recherche · ' + _kicker_fall(fall)
        if "kicker-fall" in m.group(0):
            return '<p class="kicker">Recherche · ' + ("Laufender Fall · " if linie else "")
        return m.group(0)

    neu = re.sub(r'<p class="kicker">Recherche · (?:Laufender Fall · |<a class="kicker-fall" href="[^"]*">[^<]*</a> · )?',
                 kicker, seite, count=1)
    bereich = fall_hinweis(fall, kapitel, pfad)
    a, b = neu.find(_FALL_START), neu.find(_FALL_ENDE)
    if a >= 0 and b > a:
        neu = neu[:a] + bereich + neu[b + len(_FALL_ENDE):]
    elif fall:
        m = re.search(r'<p class="anriss">.*?</p>', neu, flags=re.S)
        if m:
            neu = neu[:m.end()] + bereich + neu[m.end():]
    if fall and '<style id="fall-stil">' not in neu and "</head>" in neu:
        neu = neu.replace("</head>", f'<style id="fall-stil">{_FALL_STIL}</style>\n</head>', 1)
    return neu


def _youtube_id(u):
    m = re.search(r"(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([\w-]{11})", u or "")
    return m.group(1) if m else ""


def _tag_berlin(zeit):
    """Kalendertag in Berlin (10.11.26). "stand" ist UTC: 23:55 UTC am 09.11. ist in Berlin schon der 10.11.,
    so steht der Tag auch im Register ("datum"), in der Uebersicht und in der Sitemap."""
    s = zeit or ""
    if len(s) > 10:
        try:
            t = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            return t.astimezone(BERLIN).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return s[:10]


def _figur(karte, bild, bild_klein, bild_von):
    """Video der Karte, sonst Bild (R4). Leer, wenn es beides nicht gibt. Auch fuer seiten_nachziehen()."""
    esc = html.escape
    video = (karte or {}).get("mp4_url") or ""
    if video:
        p = (karte or {}).get("poster_url") or ""
        pp = f' poster="{esc(p)}"' if p else ""
        # Kartenformat: width/height reservieren den Platz, bis das Poster geladen ist. Sonst springt
        # der Text darunter beim ersten Aufruf weg (Layout-Sprung 0,22).
        return (f'<figure><video controls playsinline preload="none" width="840" height="1320"{pp}>'
                f'<source src="{esc(video)}" type="video/mp4"/></video></figure>')
    if bild:
        # R4: 640er als src, weil er dauerhaft bleibt. Fehlt der 1600er spaeter, faellt das Bild auf src zurueck.
        ss = (f' srcset="{esc(bild_klein)} 640w, {esc(bild)} 1600w" sizes="(max-width: 46rem) 100vw, 46rem"'
              ' onerror="this.onerror=null;this.removeAttribute(\'srcset\')"') if bild != bild_klein else ""
        cap = f"<figcaption>Bild: {esc(bild_von)}</figcaption>" if bild_von else ""
        return f'<figure><img src="{esc(bild_klein)}"{ss} alt="" loading="lazy"/>{cap}</figure>'
    return ""


def rendere(a, k, quellen, karte, slug, stand, entwurf, bericht, erschienen=None, vermerk=""):
    """erschienen: Zeitpunkt der ersten Fassung (bei einer Erweiterung), vermerk: "Aktualisiert ..."."""
    esc = html.escape
    rep, r = k["rep"], k["release"]
    pfad = f"/recherche/{slug}.html"
    url = SITE + pfad
    bild = rep.get("image_local_gross") or rep.get("image_local") or (r or {}).get("poster") or ""
    bild_klein, bild_von = bild, ""
    if FORMAT_R4:
        bild, bild_klein, bild_von = bild_zur_story(k, quellen)
    robots = "noindex, nofollow" if entwurf else "index, follow, max-image-preview:large"
    n_medien = sum(1 for q in quellen if _ist_medium(q))
    erschienen = erschienen or stand
    datum = _tag_berlin(erschienen)
    ld = {"@context": "https://schema.org", "@type": "NewsArticle", "headline": a["titel"][:110],
          "description": a["anriss"][:200], "inLanguage": "de", "datePublished": erschienen, "dateModified": stand,
          "mainEntityOfPage": url, "isBasedOn": [q["link"] for q in quellen if q.get("link")],
          "author": {"@type": "Organization", "name": "KI News", "url": SITE + "/"},
          "publisher": {"@type": "Organization", "name": "KI News", "url": SITE + "/",
                        "logo": {"@type": "ImageObject", "url": SITE + "/s-logo.png"}}}
    if bild:
        ld["image"] = [bild]
    ld_txt = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    teile = [
        "<!DOCTYPE html>", '<html lang="de">', "<head>", '<meta charset="utf-8"/>',
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>',
        f"<title>{esc(a['titel'])} · KI News</title>",
        f'<meta name="description" content="{esc(a["anriss"][:200])}"/>',
        f'<meta name="robots" content="{robots}"/>',
    ]
    if not entwurf:
        teile.append(f'<link rel="canonical" href="{url}"/>')
    teile += [
        '<link rel="icon" type="image/png" href="/s-logo.png"/>',
        '<meta property="og:type" content="article"/>',
        f'<meta property="og:title" content="{esc(a["titel"])}"/>',
        f'<meta property="og:description" content="{esc(a["anriss"][:200])}"/>',
        f'<meta property="og:url" content="{url}"/>', '<meta property="og:locale" content="de_DE"/>',
    ]
    if bild:
        teile += [f'<meta property="og:image" content="{esc(bild)}"/>',
                  '<meta name="twitter:card" content="summary_large_image"/>']
    teile += [
        '<meta name="twitter:site" content="@ScampyKI"/>',
        '<link rel="preload" href="/assets/fonts/Fraunces-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
        '<link rel="preload" href="/assets/fonts/WorkSans-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
        '<link rel="stylesheet" href="/assets/ki-fonts.css"/>',
        ms._ICONS,
        f"<script>{ms._THEME_JS}</script>",
        f"<style>{ms._CSS}\n{_CSS_EXTRA}</style>",
        f'<script type="application/ld+json">{ld_txt}</script>',
        f'<style id="fall-stil">{_FALL_STIL}</style>',
        "</head>", "<body>",
        ms._KOPF,
        "<main>", "<article>",
    ]
    if entwurf:
        teile.append('<div class="entwurf"><strong>Entwurf, nicht veröffentlicht.</strong> Die automatische '
                     'Prüfung hat diesen Text angehalten:<ul>' +
                     "".join(f"<li>{esc(b)}</li>" for b in bericht) + "</ul></div>")
    fall, fall_kap = fall_zu(pfad, faelle_laden())
    teile += [
        f'<p class="kicker">Recherche · '
        + (_kicker_fall(fall) if fall else ("Laufender Fall · " if k.get("linie") else ""))
        + f'{n_medien} Quellen' + (" + Herstellerseite" if r else "") + "</p>",
        f'<p class="meta"><time datetime="{datum}">{ms._datum_de(datum)}</time>'
        + (f" · {esc(vermerk)}" if vermerk else "") + "</p>",
        f"<h1>{esc(a['titel'])}</h1>",
        f'<p class="anriss">{esc(a["anriss"])}</p>',
        fall_hinweis(fall, fall_kap, pfad),
    ]
    vg = k.get("vorgaenger_info") or {}
    if vg.get("pfad"):
        teile.append(f'<p class="quelle">Vorgeschichte: <a href="{esc(vg["pfad"])}">{esc(vg.get("titel") or "")}</a></p>')
    blick = (a.get("blick") or []) if FORMAT_R4 else []
    if blick:
        # R4: Zahlen und Nummern kommen aus dem geprueften Artikel (pruefe_blick, Pruefer B1..)
        teile.append('<aside class="blick"><h2>Auf einen Blick</h2><ul>' + "".join(
            f"<li>{esc(x['text'])}" + "".join(f'<sup><a href="#q{n}">[{n}]</a></sup>' for n in x["quellen"])
            + "</li>" for x in blick) + "</ul></aside>")
    if (karte or {}).get("mp4_url") or FORMAT_R4:
        figur = _figur(karte, bild, bild_klein, bild_von)
        if figur:
            teile.append(figur)
    elif bild:
        teile.append(f'<figure><img src="{esc(bild)}" alt="" loading="lazy"/></figure>')
    for x in a["absaetze"]:
        belege = "".join(f'<sup><a href="#q{n}">[{n}]</a></sup>' for n in x["quellen"])
        teile.append(f"<p>{esc(x['text'])}{belege}</p>")

    if r and r.get("url"):
        teile.append('<section class="offiziell">')
        teile.append(f"<h2>Offiziell von {esc(r.get('hersteller') or 'Hersteller')}</h2>")
        yt = _youtube_id(r.get("video_url"))
        if yt:
            teile.append(f'<div class="yt" data-yt="{esc(yt)}"></div>')
        elif (r.get("video_url") or "").startswith("https://"):
            pp = f' poster="{esc(r["poster"])}"' if (r.get("poster") or "").startswith("https://") else ""
            teile.append(f'<figure><video controls playsinline preload="none"{pp}>'
                         f'<source src="{esc(r["video_url"])}"/></video></figure>')
        teile.append(f'<p><a href="{esc(r["url"])}" rel="noopener" target="_blank">'
                     f'{esc(r.get("titel") or r.get("titel_en") or r["url"])}</a></p>')
        if (r.get("x_url") or "").startswith("https://x.com/"):
            teile.append(f'<blockquote class="twitter-tweet"><a href="{esc(r["x_url"])}">'
                         f'Beitrag von {esc(r.get("hersteller") or "")} auf X</a></blockquote>')
        teile.append("</section>")

    leiste = k.get("zeitleiste") or []
    if len(leiste) >= 2:
        # R3: Zeitleiste aus den Ereignissen der Linie. Titel, Datum und Medium kommen aus news.json und
        # archive.json (wie im Dossier), nicht vom Sprachmodell.
        teile.append('<section class="verlauf"><h2>So hat sich der Fall entwickelt</h2><ol class="zeitleiste">')
        for e in leiste:
            t = esc(e["t"])
            if e["l"].startswith("https://"):
                t = f'<a href="{esc(e["l"])}" rel="noopener" target="_blank">{t}</a>'
            teile.append(f'<li><time datetime="{esc(e["d"])}">{ms._datum_de(e["d"])}</time>{t}'
                         + (f'<span class="meta">{esc(e["q"])}</span>' if e["q"] else "") + "</li>")
        teile.append("</ol></section>")

    teile.append("<h2>Quellen</h2>")
    if FORMAT_R4:
        # R4: eine Zeile wie bei Notebookcheck, der Titel steht im title-Attribut
        teile.append('<ol class="quellen kompakt">' + "".join(
            f'<li id="q{q["nr"]}"><span class="nr">[{q["nr"]}]</span> <a href="{esc(q["link"] or "")}" '
            f'title="{esc(q["titel"])}" rel="noopener" target="_blank">{esc(q["medium"])}</a></li>'
            for q in quellen) + "</ol>")
    else:
        teile.append('<ol class="quellen">' + "".join(
            f'<li id="q{q["nr"]}">{esc(q["medium"])}: <a href="{esc(q["link"] or "")}" rel="noopener" '
            f'target="_blank">{esc(q["titel"])}</a></li>' for q in quellen) + "</ol>")
    if rep.get("seite"):
        teile.append(f'<p class="quelle">Zur Kurzmeldung: <a href="{esc(rep["seite"])}">{esc(ms._titel(rep))}</a></p>')
    teile.append("</article>")
    if FORMAT_R4:
        teile.append(
            '<p class="pruefung klein">So entsteht dieser Text: Ein Sprachmodell fasst die verlinkten Quellen '
            'zusammen. Vorher prüft die Automatik, dass jede Zahl, jedes Datum und jeder Name in einer Quelle steht '
            'und jeder Absatz von seinen Quellen gedeckt ist. Maßgeblich sind die Originalquellen.</p>')
    else:
        teile.append(
            '<p class="pruefung">So entsteht dieser Text: Ein Sprachmodell hat die oben verlinkten Quellen '
            'zusammengefasst. Vor der Veröffentlichung wurde automatisch geprüft, dass jede Zahl, jedes Datum '
            'und jeder Name in mindestens einer Quelle steht und dass jeder Absatz durch die genannten Quellen '
            'gedeckt ist. Fehler sind trotzdem möglich, maßgeblich sind die Originalquellen.</p>')
    teile += [
        "</main>",
        ms._FUSS,
        '<script src="/assets/ki-embed.js"></script>',
        "<script>(function(){if(!window.KIEmbed)return;document.querySelectorAll('[data-yt]').forEach("
        "function(el){el.innerHTML=KIEmbed.youtube(el.getAttribute('data-yt'),{label:'VIDEO'});});})();</script>",
        "</body>", "</html>", "",
    ]
    return "\n".join(teile)


def sitemap(register):
    zeilen = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    daten = [e.get("aktualisiert") or e["datum"] for e in register.values() if e.get("status") == "veroeffentlicht"]
    if daten:
        zeilen.append(f"  <url><loc>{SITE}/recherche/</loc><lastmod>{max(daten)}</lastmod></url>")
    for e in sorted(register.values(), key=lambda x: x["pfad"]):
        if e.get("status") == "veroeffentlicht":
            zeilen.append(f"  <url><loc>{SITE}{e['pfad']}</loc>"
                          f"<lastmod>{e.get('aktualisiert') or e['datum']}</lastmod></url>")
    zeilen += ["</urlset>", ""]
    ms._schreiben_wenn_neu(ORDNER / "sitemap.xml", "\n".join(zeilen))


def uebersicht(register):
    """recherche/index.html: die veroeffentlichten Artikel, neueste zuerst. Entwuerfe stehen hier nie."""
    esc = html.escape
    fertig = sorted((e for e in register.values() if e.get("status") == "veroeffentlicht"),
                    key=lambda e: e.get("stand_aktualisiert") or e.get("stand") or e.get("datum") or "", reverse=True)
    beschreibung = ("Hintergrundtexte zu Nachrichten, über die mehrere Medien berichtet haben. "
                    "Jeder Text nennt seine Quellen.")
    zeilen = []
    for e in fertig:
        medien = len(e.get("medien") or [])
        quellen = e.get("quellen") or 0
        meta = f'<time datetime="{esc(e["datum"][:10])}">{ms._datum_de(e["datum"])}</time> · '
        meta += f"{medien} Quellen + Herstellerseite" if 0 < medien < quellen else f"{quellen} Quellen"
        if e.get("aktualisiert"):
            meta += f' · aktualisiert am {ms._datum_de(e["aktualisiert"])}'
        zeilen.append(f'<li><p class="meta">{meta}</p><h2><a href="{esc(e["pfad"])}">{esc(e["titel"])}</a></h2>'
                      f'<p class="text">{esc(e.get("anriss") or "")}</p></li>')
    seite = [
        "<!DOCTYPE html>", '<html lang="de">', "<head>", '<meta charset="utf-8"/>',
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>',
        "<title>Recherche · KI News</title>",
        f'<meta name="description" content="{beschreibung}"/>',
        '<meta name="robots" content="index, follow"/>',
        f'<link rel="canonical" href="{SITE}/recherche/"/>',
        '<link rel="icon" type="image/png" href="/s-logo.png"/>',
        '<meta property="og:type" content="website"/>',
        '<meta property="og:title" content="Recherche · KI News"/>',
        f'<meta property="og:description" content="{beschreibung}"/>',
        f'<meta property="og:url" content="{SITE}/recherche/"/>', '<meta property="og:locale" content="de_DE"/>',
        '<meta name="twitter:site" content="@ScampyKI"/>',
        '<link rel="preload" href="/assets/fonts/Fraunces-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
        '<link rel="preload" href="/assets/fonts/WorkSans-Variable.woff2" as="font" type="font/woff2" crossorigin/>',
        '<link rel="stylesheet" href="/assets/ki-fonts.css"/>',
        ms._ICONS,
        f"<script>{ms._THEME_JS}</script>",
        f"<style>{ms._CSS}\n{_CSS_EXTRA}\n{_CSS_LISTE}</style>",
        "</head>", "<body>", ms._KOPF, "<main>",
        "<h1>Recherche</h1>",
        f'<p class="anriss">{beschreibung}</p>',
        '<ul class="recherchen">' + "".join(zeilen) + "</ul>" if zeilen
        else "<p>Noch keine Recherche veröffentlicht.</p>",
        '<p class="pruefung">So entstehen diese Texte: Ein Sprachmodell fasst die im Artikel verlinkten Quellen '
        'zusammen. Vor der Veröffentlichung wird automatisch geprüft, dass jede Zahl, jedes Datum und jeder Name '
        'in mindestens einer Quelle steht und dass jeder Absatz durch die genannten Quellen gedeckt ist. Fehler '
        'sind trotzdem möglich, maßgeblich sind die Originalquellen.</p>',
        "</main>", ms._FUSS, "</body>", "</html>", "",
    ]
    ms._schreiben_wenn_neu(ORDNER / "index.html", "\n".join(seite))


# Kopf einer Recherche-Seite bis zur Stelle, an der rendere() Video oder Bild einsetzt
_KOPF_SEITE = re.compile(r'<p class="anriss">.*?</p>(?:\n<p class="quelle">Vorgeschichte: .*?</p>)?'
                         r'(?:\n<aside class="blick">.*?</aside>)?', re.S)


def _bild_nachziehen(seite, e, karten, nach_link):
    """Eine fertige Seite (R4): Video einer Karte, deren Hauptlink nicht zitiert ist, kommt raus. Fehlt Video
    oder Bild, kommt es rein, so wie rendere() es heute waehlen wuerde. Sonst bleibt die Seite gleich."""
    m = _KOPF_SEITE.search(seite)
    if not m:
        return seite
    fig = re.match(r'\n<figure>.*?</figure>', seite[m.end():], re.S)
    if fig and "<video" not in fig.group(0):
        return seite                                  # Bild ist da
    ol = re.search(r'<ol class="quellen[^"]*">(.*?)</ol>', seite, re.S)
    reihe = ([html.unescape(h) for h in re.findall(r'href="([^"]+)"', ol.group(1))] if ol
             else list(e.get("quellen_links") or []))
    if fig:
        src = re.search(r'<source src="([^"]+)"', fig.group(0))
        alt = next((c for c in karten if src and c.get("mp4_url") == html.unescape(src.group(1))), None)
        haupt = (alt or {}).get("links") or [""]
        haupt = [haupt] if isinstance(haupt, str) else haupt
        if alt is None or haupt[0] in reihe:
            return seite                              # Karte unbekannt oder zitiert: bleibt
    glieder, quellen = [], []
    for l in reihe:
        g = nach_link.get(l)
        if g is None or any(g is x for x in glieder):
            continue
        glieder.append(g)
        quellen.append({"medium": (g.get("source") or "").strip(), "nr": len(glieder), "hersteller": False,
                        "link": l})
    figur = ""
    if glieder:
        k = {"rep": glieder[0], "glieder": glieder, "release": None,
             "links": sorted({l for g in glieder for l in ms._links(g)})}
        figur = _figur(karte_zur_story(k, quellen=quellen), *bild_zur_story(k, quellen))
        if "figure figcaption{" not in seite:      # Seite von vor R4: ohne CSS fuer die Bildzeile, darum ohne
            figur = re.sub(r"<figcaption>.*?</figcaption>", "", figur)
    rest = seite[m.end() + (fig.end() if fig else 0):]
    return seite[:m.end()] + ("\n" + figur if figur else "") + rest


def seiten_nachziehen(register, base=BASE):
    """Zu Beginn jedes Laufs (SEITEN_NACHZIEHEN): fertige Seiten bekommen das Berliner Datum aus dem Register
    und, mit FORMAT_R4, Video oder Bild wie oben. Schreibt nur geaenderte Seiten, ein Fehler blockiert nie (I8)."""
    if not SEITEN_NACHZIEHEN or not register:
        return 0
    try:
        roh = _lade(base / "cards.json", [])
        karten = roh if isinstance(roh, list) else roh.get("cards", [])
        archiv = _lade(base / "archive.json", [])
        aktuell = _lade(base / "news.json", {}).get("news") or []
        bilder_aus_archiv(aktuell, archiv)
        meldungen = aktuell + (archiv if isinstance(archiv, list) else [])
        nach_link = {}
        for n in meldungen:
            for l in ms._links(n):
                nach_link.setdefault(l, n)
        geaendert = 0
        faelle = faelle_laden(base)
        for slug, e in sorted(register.items()):
            if e.get("status") != "veroeffentlicht":
                continue
            pfad = base / "recherche" / f"{slug}.html"
            try:
                seite = pfad.read_text(encoding="utf-8")
            except OSError:
                continue
            neu = seite
            tag = (e.get("datum") or "")[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", tag):
                neu = re.sub(r'<p class="meta"><time datetime="[^"]*">[^<]*</time>',
                             f'<p class="meta"><time datetime="{tag}">{ms._datum_de(tag)}</time>', neu, count=1)
            if FORMAT_R4:
                neu = _bild_nachziehen(neu, e, karten, nach_link)
            neu = fall_nachziehen(neu, f"/recherche/{slug}.html", e.get("linie"), faelle)
            if neu != seite and ms._schreiben_wenn_neu(pfad, neu):
                geaendert += 1
                print(f"[RECHERCHE] Seite nachgezogen: recherche/{slug}.html")
        return geaendert
    except Exception as ex:
        print(f"[RECHERCHE] Nachzug: {type(ex).__name__} {ex}")
        return 0


def neueste_datei(register, ordner=ORDNER):
    """recherche/neueste.json fuer die Startseite (NEUESTE_FOLIE): die zuletzt veroeffentlichte oder erweiterte
    Recherche, gleiche Reihenfolge wie die Uebersicht. Das Bild ist das og:image der Seite (1600 px).
    True, wenn geschrieben wurde."""
    fertig = [e for e in register.values() if e.get("status") == "veroeffentlicht" and e.get("pfad")]
    if not NEUESTE_FOLIE or not fertig:
        return False
    e = max(fertig, key=lambda x: x.get("stand_aktualisiert") or x.get("stand") or x.get("datum") or "")
    bild = ""
    try:
        seite = (ordner / Path(e["pfad"]).name).read_text(encoding="utf-8")
        m = re.search(r'<meta property="og:image" content="([^"]+)"', seite)
        bild = html.unescape(m.group(1)) if m else ""
    except OSError:
        pass
    daten = {
        "titel": e.get("titel") or "",
        "anriss": e.get("anriss") or "",
        "pfad": e["pfad"],
        "datum": e.get("aktualisiert") or e.get("datum") or "",
        "stand": e.get("stand_aktualisiert") or e.get("stand") or "",
        "quellen": e.get("quellen") or 0,
        "medien": len(e.get("medien") or []),
        "linie": e.get("linie") or "",
        "bild": bild,
    }
    return ms._schreiben_wenn_neu(ordner / "neueste.json", json.dumps(daten, ensure_ascii=False, indent=1) + "\n")


def _og_bild(e, ordner=ORDNER):
    """og:image der fertigen Seite (1600 px), leer, wenn es keins gibt."""
    try:
        seite = (ordner / Path(e["pfad"]).name).read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r'<meta property="og:image" content="([^"]+)"', seite)
    return html.unescape(m.group(1)) if m else ""


def startseite_datei(register, ordner=ORDNER):
    """recherche/startseite.json fuer das Recherche-Band der Startseite (STARTSEITE_BAND): die BAND_ANZAHL
    zuletzt veroeffentlichten oder erweiterten Recherchen, gleiche Reihenfolge wie die Uebersicht.
    erst = Veroeffentlichung, letzt = letzte Erweiterung. Keine Laufzeit in der Datei, damit sie nur bei einer
    Aenderung neu geschrieben wird. True, wenn geschrieben wurde."""
    fertig = [e for e in register.values()
              if isinstance(e, dict) and e.get("status") == "veroeffentlicht" and e.get("pfad")]
    if not STARTSEITE_BAND or not fertig:
        return False
    fertig.sort(key=lambda x: x.get("stand_aktualisiert") or x.get("stand") or x.get("datum") or "", reverse=True)
    artikel = [{
        "titel": e.get("titel") or "",
        "anriss": e.get("anriss") or "",
        "pfad": e["pfad"],
        "erst": e.get("stand") or "",
        "letzt": e.get("stand_aktualisiert") or e.get("stand") or "",
        "quellen": e.get("quellen") or 0,
        "linie": e.get("linie") or "",
        "bild": _og_bild(e, ordner),
    } for e in fertig[:BAND_ANZAHL]]
    daten = {"stand": max(a["letzt"] for a in artikel), "artikel": artikel}
    return ms._schreiben_wenn_neu(ordner / "startseite.json", json.dumps(daten, ensure_ascii=False, indent=1) + "\n")


def oeffentliche_listen(register):
    """Uebersicht, Sitemap und neueste.json. Laeuft auch ohne neuen Artikel, ein Fehler hier kostet keinen Artikel."""
    if not register:
        return
    try:
        sitemap(register)
        uebersicht(register)
    except Exception as e:
        print(f"[RECHERCHE] Uebersicht/Sitemap: {type(e).__name__} {e}")
    try:
        if neueste_datei(register):
            print("[RECHERCHE] recherche/neueste.json erneuert")
    except Exception as e:
        print(f"[RECHERCHE] neueste.json: {type(e).__name__} {e}")
    try:
        if startseite_datei(register):
            print("[RECHERCHE] recherche/startseite.json erneuert")
    except Exception as e:
        print(f"[RECHERCHE] startseite.json: {type(e).__name__} {e}")


# ── R5: Freigabe per Telegram ────────────────────────────────────────────────

def _r5_kurz(slug, stand):
    return hashlib.sha1(f"{slug}|{stand}".encode("utf-8")).hexdigest()[:8]


def _tg_senden(token_env, chat_id, text, name):
    """Eine Telegram-Nachricht. True nur, wenn Telegram ok meldet, None ohne Token (lokal, Test, Secret fehlt),
    sonst False. Wirft nie. Der Token steht nie im Log, nur Fehlerart und HTTP-Code."""
    token = os.environ.get(token_env, "").strip()
    if not token:
        return None
    try:
        daten = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:4000],
                                        "disable_web_page_preview": "true"}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=daten)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read()).get("ok") is True
    except Exception as e:
        print(f"[RECHERCHE] {name}: {type(e).__name__} {getattr(e, 'code', '')}".rstrip())
        return False


def _r5_telegram(text):
    """Eine Nachricht an Daniel ueber den ki-news-Bot. True nur, wenn Telegram ok meldet."""
    return _tg_senden("TELEGRAM_TOKEN", R5_CHAT_ID, text, "R5 Telegram") is True


def _r5_hermes(text):
    """Die Info an Daniel ueber den Hermes-Bot. True, False oder None (ohne HERMES_TOKEN)."""
    return _tg_senden("HERMES_TOKEN", R5_HERMES_CHAT_ID, text, "R5 Hermes")


def _r5_updates(offset):
    """getUpdates ab offset + 1, wie check_insta_queue.py. None ohne Token. Wirft bei Fehlern, der Token steht in
    keiner Meldung (der Aufrufer schreibt nur Fehlerart und HTTP-Code ins Log)."""
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        return None
    frage = urllib.parse.urlencode({"offset": offset + 1, "timeout": 0})
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates?{frage}", timeout=20) as r:
        doc = json.loads(r.read())
    if doc.get("ok") is not True:
        raise ValueError("Telegram meldet nicht ok")
    return doc.get("result") or []


def r5_direkt_lesen(base=BASE, holen=None):
    """R5_DIREKT: Daniels R5-Befehle, die in Telegram warten, im Format von R5_FREIGABEN (kurz, wahl, update_id,
    zeit). Nur lesen, der Offset bleibt, wie die Insta-Queue ihn hinterliess. holen(offset) ersetzt in Tests den
    Abruf. Wirft nie, im Zweifel eine leere Liste."""
    if not R5_DIREKT:
        return []
    doc = _lade(base / R5_OFFSET, {})
    try:
        offset = int(doc.get("last_update_id") or 0) if isinstance(doc, dict) else 0
    except (TypeError, ValueError):
        offset = 0
    try:
        updates = (holen or _r5_updates)(offset)
    except Exception as e:
        print(f"[RECHERCHE] R5 direkt: {type(e).__name__} {getattr(e, 'code', '')}".rstrip()
              + ", es bleibt der Weg ueber die Insta-Queue")
        return []
    if updates is None:
        print("[RECHERCHE] R5 direkt: ohne TELEGRAM_TOKEN, es bleibt der Weg ueber die Insta-Queue")
        return []
    out = []
    for u in updates if isinstance(updates, list) else []:
        msg = u.get("message") if isinstance(u, dict) else None
        text = msg.get("text") if isinstance(msg, dict) else None
        m = R5_BEFEHL.match(text.strip()) if isinstance(text, str) else None
        if not m or type(u.get("update_id")) is not int:
            continue
        chat = msg.get("chat")
        if str(chat.get("id", "") if isinstance(chat, dict) else "") != R5_CHAT_ID:
            print("[RECHERCHE] R5 direkt: Befehl aus fremdem Chat ignoriert")
            continue
        try:
            zeit = datetime.fromtimestamp(int(msg.get("date")), timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        except (TypeError, ValueError, OverflowError, OSError):
            zeit = ""
        out.append({"kurz": m.group(2), "wahl": m.group(1), "update_id": u["update_id"], "zeit": zeit,
                    "direkt": True})
    print(f"[RECHERCHE] R5 direkt: {len(updates) if isinstance(updates, list) else 0} wartende Telegram-Nachrichten, "
          f"{len(out)} R5-Befehle")
    return out


def _r5_zeit(stand):
    try:
        t = datetime.fromisoformat((stand or "").replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(BERLIN).strftime("%d.%m. %H:%M") + " Uhr Berliner Zeit"
    except ValueError:
        return stand or ""


def _r5_korr_id(e):
    """Kennung der umgesetzten Berichtigung, wenn sie zur aktuellen Fassung gehoert, sonst None."""
    k = e.get("korrektur") or {}
    return k.get("id") if k.get("angewendet") and k.get("stand") == e.get("stand") else None


def _r5_fassung(e):
    """Die Fassung, die Daniel sieht: der Stand, nach einer Berichtigung mit deren Kennung. Ohne Berichtigung
    gleich dem Stand, Codes bleiben also wie bisher."""
    kid = _r5_korr_id(e)
    return f"{e.get('stand')}|k{kid}" if kid else e.get("stand")


def _korr_kennung(k):
    return hashlib.sha1(json.dumps(k, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:8]


def _korr_text(a, ersetzen, quellen=None, anzahl=0):
    """Wendet die Ersetzungen (und neue Belegnummern je Absatz) auf eine Kopie des Artikels an. anzahl: Quellen
    auf der Seite. ValueError mit Grund, wenn etwas nicht passt."""
    neu = json.loads(json.dumps(a))
    felder = ([(neu, "titel"), (neu, "anriss")] + [(x, "text") for x in neu.get("absaetze") or []]
              + [(x, "text") for x in neu.get("blick") or []])
    if not all(isinstance(d.get(f), str) for d, f in felder):
        raise ValueError("Artikel im Register unvollstaendig")
    stellen = 0
    for i, r in enumerate(ersetzen, 1):
        alt, ers = (r.get("alt"), r.get("neu")) if isinstance(r, dict) else (None, None)
        if not isinstance(alt, str) or not alt or not isinstance(ers, str):
            raise ValueError(f"Ersetzung {i}: alt oder neu fehlt")
        treffer = sum(d[f].count(alt) for d, f in felder)
        if treffer == 0 or (treffer > 1 and not r.get("alle")):
            raise ValueError(f"Ersetzung {i}: alt steht {treffer}-mal im Text")
        for d, f in felder:
            d[f] = d[f].replace(alt, ers)
        stellen += treffer
    for d, f in felder:
        d[f] = re.sub(r" {2,}", " ", d[f]).strip()
        if not d[f]:
            raise ValueError("ein Textteil waere danach leer")
    if not isinstance(quellen or {}, dict):
        raise ValueError("quellen ist keine Zuordnung")
    for nr, q in sorted((quellen or {}).items()):
        i = int(nr) - 1 if str(nr).isdigit() else -1
        if not 0 <= i < len(neu.get("absaetze") or []):
            raise ValueError(f"Quellen: Absatz {nr} gibt es nicht")
        if (not isinstance(q, list) or not q or len(set(q)) != len(q)
                or not all(type(n) is int and 1 <= n <= anzahl for n in q)):
            raise ValueError(f"Quellen fuer Absatz {nr}: nur Nummern von 1 bis {anzahl}")
        if neu["absaetze"][i].get("quellen") != q:
            neu["absaetze"][i]["quellen"] = q
            stellen += 1
    return neu, stellen


def _korr_seite(seite, a, neu, grund):
    """Setzt den berichtigten Text in die Entwurfsseite, genau an den Stellen, die rendere() aus dem Artikel
    gemacht hat (title, description, og, JSON-LD, h1, Anriss, Blick, Absaetze), und nennt die Berichtigung im
    Entwurfskasten. ValueError, wenn ein Stueck nicht genau einmal auf der Seite steht."""
    esc = html.escape

    def belege(q):
        return "".join(f'<sup><a href="#q{n}">[{n}]</a></sup>' for n in q)

    paare = [(f"<title>{esc(a['titel'])} · KI News</title>", f"<title>{esc(neu['titel'])} · KI News</title>"),
             (f'<meta name="description" content="{esc(a["anriss"][:200])}"/>',
              f'<meta name="description" content="{esc(neu["anriss"][:200])}"/>'),
             (f'<meta property="og:title" content="{esc(a["titel"])}"/>',
              f'<meta property="og:title" content="{esc(neu["titel"])}"/>'),
             (f'<meta property="og:description" content="{esc(a["anriss"][:200])}"/>',
              f'<meta property="og:description" content="{esc(neu["anriss"][:200])}"/>'),
             (f"<h1>{esc(a['titel'])}</h1>", f"<h1>{esc(neu['titel'])}</h1>"),
             (f'<p class="anriss">{esc(a["anriss"])}</p>', f'<p class="anriss">{esc(neu["anriss"])}</p>')]
    paare += [(f"<p>{esc(x['text'])}{belege(x['quellen'])}</p>", f"<p>{esc(y['text'])}{belege(y['quellen'])}</p>")
              for x, y in zip(a.get("absaetze") or [], neu.get("absaetze") or [])]
    paare += [(f"<li>{esc(x['text'])}{belege(x['quellen'])}</li>", f"<li>{esc(y['text'])}{belege(y['quellen'])}</li>")
              for x, y in zip(a.get("blick") or [], neu.get("blick") or [])]
    for alt, ers in paare:
        if alt != ers:
            if seite.count(alt) != 1:
                raise ValueError(f"Seite passt nicht zum Register ({html.unescape(alt)[:60]})")
            seite = seite.replace(alt, ers)
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', seite, re.S)
    if not m:
        raise ValueError("JSON-LD nicht gefunden")
    ld = json.loads(m.group(1).replace("<\\/", "</"))
    ld["headline"], ld["description"] = neu["titel"][:110], neu["anriss"][:200]
    seite = seite[:m.start(1)] + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + seite[m.end(1):]
    i = seite.find('<div class="entwurf">')
    j = seite.find("</ul></div>\n", i) if i >= 0 else -1
    if j < 0:
        raise ValueError("Entwurfskasten nicht gefunden")
    return seite[:j] + f"<li>Von der Redaktion berichtigt: {esc(grund)}</li>" + seite[j:]


def r5_korrigieren(register, jetzt_iso, base=BASE, senden=None):
    """Liest R5_KORREKTUREN und setzt jede neue Berichtigung genau einmal um (Kennung in korrektur bzw.
    korrektur_fehler). Unbekannte, veroeffentlichte und verworfene Eintraege bleiben unberuehrt.
    True, wenn sich das Register aenderte."""
    if not R5_KORREKTUR:
        return False
    senden = senden or _r5_telegram
    doc = _lade(base / R5_KORREKTUREN, {})
    alle = doc.get("korrekturen") if isinstance(doc, dict) else None
    if not isinstance(alle, dict):
        return False
    geaendert = False
    for slug, k in sorted(alle.items()):
        e = register.get(slug)
        if not isinstance(k, dict) or not isinstance(e, dict) or e.get("status") != "entwurf":
            continue
        kid = _korr_kennung(k)
        if kid in ((e.get("korrektur") or {}).get("id"), (e.get("korrektur_fehler") or {}).get("id")):
            continue
        titel = (e.get("titel") or slug)[:150]
        grund = str(k.get("grund") or "ohne Angabe")[:300]
        try:
            if k.get("stand") != e.get("stand"):
                raise ValueError("der Entwurf wurde inzwischen neu geschrieben")
            if not isinstance(k.get("ersetzen") or [], list) or not (k.get("ersetzen") or k.get("quellen")):
                raise ValueError("keine Ersetzungen")
            a = e.get("artikel") or {}
            pfad = base / (e.get("pfad") or "").lstrip("/")
            alt_seite = pfad.read_text(encoding="utf-8")
            anzahl = len(set(re.findall(r'<li id="q(\d+)"', alt_seite)))      # Quellen auf der Seite
            neu, stellen = _korr_text(a, k.get("ersetzen") or [], k.get("quellen"), anzahl)
            seite = _korr_seite(alt_seite, a, neu, grund)
        except Exception as ex:
            e["korrektur_fehler"] = {"id": kid, "stand": k.get("stand"), "zeit": jetzt_iso,
                                     "fehler": f"{type(ex).__name__}: {ex}"[:200]}
            geaendert = True
            print(f"[RECHERCHE] R5 Berichtigung: {slug[:60]} nicht umgesetzt ({type(ex).__name__}: {ex})")
            senden(f"⚠️ Die Berichtigung für »{titel}« ließ sich nicht umsetzen ({ex}). Der Entwurf bleibt, wie er war.")
            continue
        ms._schreiben_wenn_neu(pfad, seite)
        e["artikel"] = neu
        e["titel"], e["anriss"] = neu["titel"], neu["anriss"]
        e["korrektur"] = {"id": kid, "stand": e.get("stand"), "grund": grund, "angewendet": jetzt_iso,
                          "stellen": stellen}
        geaendert = True
        print(f"[RECHERCHE] R5 Berichtigung: {slug[:60]} umgesetzt ({stellen} Stellen, Kennung {kid})")
    return geaendert


def r5_nachricht(slug, e, kurz, sofort=False):
    """sofort (R5_SOFORT): neue Fassung im selben Lauf, die Vorschau ist noch nicht hochgeladen."""
    gruende = [str(g) for g in e.get("gruende") or []]
    zeilen = ["📝 Recherche-Entwurf wartet auf deine Freigabe", "", e.get("titel") or slug]
    if e.get("anriss"):
        zeilen += ["", e["anriss"]]
    if sofort:
        zeilen += ["", "🔄 Eben neu geschrieben. Für die frühere Anfrage zu diesem Entwurf gilt Ja nicht mehr, "
                       "bitte hier entscheiden."]
    berichtigt = bool(_r5_korr_id(e))
    if berichtigt:
        zeilen += ["", f"✏️ Von der Redaktion berichtigt: {(e.get('korrektur') or {}).get('grund') or ''}"]
    zeilen += ["", ("Die Prüfung hatte vor der Berichtigung angehalten:" if berichtigt else "Die Prüfung hat angehalten:")
               if gruende else "Die Prüfung hat angehalten, ohne Grund im Register."]
    zeilen += [f"• {g[:300]}" for g in gruende[:4]]
    if len(gruende) > 4:
        zeilen.append(f"• und {len(gruende) - 4} weitere")
    zeilen += ["", f"{e.get('quellen') or 0} Quellen, Stand {_r5_zeit(e.get('stand'))}",
               f"Vorschau: {SITE}{e.get('pfad') or ''}"]
    if sofort:
        zeilen += ["Die Vorschau zeigt diese Fassung erst in einigen Minuten, wenn der Lauf sie hochgeladen hat (bitte "
                   "neu laden). Dann stehen oben im Entwurfskasten dieselben Einwände wie hier."]
    zeilen += ["", f"Veröffentlichen: /r5ja_{kurz}",
               f"Verwerfen: /r5nein_{kurz}",
               f"Liegen lassen: /r5vielleicht_{kurz}"]
    if R5_ABLAUF:
        zeilen += ["", f"Ohne Entscheidung wird der Entwurf {R5_ABLAUF_STUNDEN // 24} Tage nach der ersten Anfrage "
                       "verworfen. Liegen lassen hält ihn ohne Frist."]
    return "\n".join(zeilen)


def r5_hermes_nachricht(slug, e, offen, neue_fassung):
    """Kurze Info fuer den Hermes-Chat, ohne /r5-Befehle (die gelten nur im Chat mit R5_BOT)."""
    gruende = [str(g) for g in e.get("gruende") or []]
    zeilen = ["ℹ️ ki-news: Ein Recherche-Entwurf wartet auf deine Freigabe", "", e.get("titel") or slug]
    if neue_fassung:
        zeilen += ["", "Das ist eine neue Fassung. Für die frühere Anfrage gilt Ja nicht mehr."]
    if _r5_korr_id(e):
        zeilen += [f"Von der Redaktion berichtigt: {(e.get('korrektur') or {}).get('grund') or ''}"]
    if gruende:
        weitere = f" (und {len(gruende) - 1} weitere)" if len(gruende) > 1 else ""
        zeilen += ["", f"Die Prüfung hat angehalten: {gruende[0][:200]}{weitere}"]
    zeilen += ["", f"Vorschau: {SITE}{e.get('pfad') or ''}",
               f"Entscheiden im Chat mit {R5_BOT}: https://t.me/{R5_BOT.lstrip('@')}"]
    if offen > 1:
        zeilen.append(f"Dort warten gerade {offen} Entwürfe auf dich.")
    return "\n".join(zeilen)


def _r5_offen(register):
    """Entwuerfe, zu denen eine Anfrage ging und noch keine Entscheidung umgesetzt ist (vielleicht zaehlt mit)."""
    return sum(1 for e in register.values()
               if isinstance(e, dict) and e.get("status") == "entwurf" and (e.get("r5") or {}).get("kurz"))


def _r5_hermes_info(register, slug, e, kurz, jetzt_iso, hermes):
    """Schickt die Info zur eben gesendeten Fassung. Wirft nie, Ergebnis nur im Log und in r5.hermes."""
    try:
        ok = hermes(r5_hermes_nachricht(slug, e, _r5_offen(register), bool(e["r5"].get("frueher"))))
    except Exception as ex:
        print(f"[RECHERCHE] R5 Hermes: {type(ex).__name__}")
        return
    if ok is None:
        print("[RECHERCHE] R5 Hermes: ohne HERMES_TOKEN, keine Info")
    elif ok:
        e["r5"]["hermes"] = jetzt_iso
        print(f"[RECHERCHE] R5 Hermes: Info gesendet (Code {kurz})")
    else:
        print(f"[RECHERCHE] R5 Hermes: Info nicht gesendet (Code {kurz}), es gibt keine Wiederholung")


def r5_senden(register, jetzt_iso, senden=None, hermes=None, nur=None, sofort=False):
    """Neue Entwurfsfassungen (ab R5_AB, aelteste zuerst, hoechstens R5_MAX_JE_LAUF) an Daniel. Vermerkt im
    Eintrag unter "r5", welche Fassung mit welchem Code ging. Danach je Fassung die Hermes-Info (R5_HERMES).
    nur: nur diese Slugs. sofort: Aufruf am Ende des Laufs (R5_SOFORT), die Nachricht sagt, dass die Vorschau
    noch hochgeladen wird. True, wenn sich das Register aenderte."""
    senden = senden or _r5_telegram
    hermes = hermes or _r5_hermes
    offen = sorted((e.get("stand"), s) for s, e in register.items()
                   if isinstance(e, dict) and e.get("status") == "entwurf" and e.get("pfad") and e.get("stand")
                   and e["stand"][:16] >= R5_AB and (e.get("r5") or {}).get("stand") != _r5_fassung(e)
                   and (nur is None or s in nur))
    geaendert = False
    for _, slug in offen[:R5_MAX_JE_LAUF]:
        e = register[slug]
        stand = _r5_fassung(e)
        kurz = _r5_kurz(slug, stand)
        if not senden(r5_nachricht(slug, e, kurz, sofort=sofort)):
            print(f"[RECHERCHE] R5: Nachricht zu {slug[:60]} nicht gesendet, der naechste Lauf versucht es wieder")
            break
        alt = e.get("r5") or {}
        frueher = (alt.get("frueher") or []) + ([alt["kurz"]] if alt.get("kurz") else [])
        e["r5"] = {"kurz": kurz, "stand": stand, "gesendet": jetzt_iso, "frueher": frueher[-10:],
                   "erledigt": alt.get("erledigt") or [], "verlauf": alt.get("verlauf") or [],
                   "erst": alt.get("erst") or alt.get("gesendet") or jetzt_iso}    # erste Anfrage, fuer R5_ABLAUF
        if sofort:
            e["r5"]["sofort"] = True
        geaendert = True
        print(f"[RECHERCHE] R5: Entwurf zur Freigabe gesendet: {slug[:60]} (Code {kurz}"
              + (", sofort nach dem Fortschreiben" if sofort else "") + ")")
        if R5_HERMES:
            _r5_hermes_info(register, slug, e, kurz, jetzt_iso, hermes)
    if len(offen) > R5_MAX_JE_LAUF:
        print(f"[RECHERCHE] R5: {len(offen) - R5_MAX_JE_LAUF} weitere Entwuerfe warten auf den naechsten Lauf")
    return geaendert


def r5_veroeffentlichen(slug, e, jetzt_iso, heute, base=BASE):
    """Ja: Aus der Entwurfsseite wird recherche/<slug>.html. Text, Quellen und Bild bleiben, es aendern sich
    nur robots, canonical, Datum und der Entwurfskasten (wie rendere() mit entwurf=False), dazu R5_VERMERK.
    ValueError, wenn die Seite nicht so aussieht wie erwartet. Die Entwurfsseite bleibt liegen (noindex)."""
    seite = (base / (e.get("pfad") or "").lstrip("/")).read_text(encoding="utf-8")
    alt_robots = '<meta name="robots" content="noindex, nofollow"/>'
    if seite.count(alt_robots) != 1:
        raise ValueError("robots-Zeile nicht gefunden")
    neu = seite.replace(alt_robots, '<meta name="robots" content="index, follow, max-image-preview:large"/>\n'
                        f'<link rel="canonical" href="{SITE}/recherche/{slug}.html"/>')
    neu, n = re.subn(r'<div class="entwurf">.*?</ul></div>\n', "", neu, count=1, flags=re.S)
    if n != 1:
        raise ValueError("Entwurfskasten nicht gefunden")
    neu = re.sub(r'"datePublished": "[^"]*"', f'"datePublished": "{jetzt_iso}"', neu, count=1)
    neu = re.sub(r'"dateModified": "[^"]*"', f'"dateModified": "{jetzt_iso}"', neu, count=1)
    neu = re.sub(r'<p class="meta"><time datetime="[^"]*">[^<]*</time>',
                 f'<p class="meta"><time datetime="{heute}">{ms._datum_de(heute)}</time>', neu, count=1)
    vermerk = R5_VERMERK_BERICHTIGT if (_r5_korr_id(e) and R5_VERMERK) else R5_VERMERK
    if vermerk:
        neu = neu.replace("</article>\n", f'</article>\n<p class="pruefung klein">{html.escape(vermerk)}</p>\n', 1)
    ziel = base / "recherche" / f"{slug}.html"
    ziel.parent.mkdir(exist_ok=True)
    ms._schreiben_wenn_neu(ziel, neu)


def r5_anwenden(register, jetzt_iso, heute, base=BASE, senden=None, direkt=None):
    """Liest R5_FREIGABEN (Schreiber: check_insta_queue.py), dazu die direkt aus Telegram gelesenen Befehle
    (direkt, siehe R5_DIREKT), und setzt jede Wahl genau einmal um (update_id in r5.erledigt). Codes frueherer
    Fassungen zaehlen auch, dann gilt ja nicht (veraltet), nein schon.
    Jede Umsetzung meldet sich bei Daniel. True, wenn sich das Register aenderte."""
    senden = senden or _r5_telegram
    doc = _lade(base / R5_FREIGABEN, {})
    liste = doc.get("entscheidungen") if isinstance(doc, dict) else None
    liste = (liste if isinstance(liste, list) else []) + list(direkt or [])
    if not liste:
        return False
    nach_kurz = {}
    for s, e in register.items():
        r5 = (e.get("r5") or {}) if isinstance(e, dict) else {}
        for k in [r5.get("kurz")] + list(r5.get("frueher") or []):
            if k:
                nach_kurz.setdefault(k, s)
    geaendert = False
    for d in sorted((d for d in liste if isinstance(d, dict) and isinstance(d.get("update_id"), int)),
                    key=lambda d: d["update_id"]):
        wahl, kurz, uid = d.get("wahl"), d.get("kurz"), d["update_id"]
        slug = nach_kurz.get(kurz)
        if wahl not in ("ja", "nein", "vielleicht") or not slug:
            continue
        e = register[slug]
        r5 = e["r5"]
        if uid in (r5.get("erledigt") or []):
            continue
        titel = (e.get("titel") or slug)[:150]
        aktuell = r5.get("kurz") == kurz and _r5_fassung(e) == r5.get("stand")
        if e.get("status") == "veroeffentlicht":
            ergebnis = "schon veroeffentlicht"
            text = f"ℹ️ »{titel}« ist schon veröffentlicht, es ändert sich nichts. {SITE}{e.get('pfad') or ''}"
        elif e.get("status") == R5_VERWORFEN and r5.get("abgelaufen"):
            ergebnis = "schon verfallen"
            text = f"ℹ️ »{titel}« ist ohne Entscheidung verfallen ({_r5_zeit(r5['abgelaufen'])}), es ändert sich nichts."
        elif e.get("status") == R5_VERWORFEN:
            ergebnis = "schon verworfen"
            text = f"ℹ️ »{titel}« ist schon verworfen, es ändert sich nichts."
        elif wahl == "nein":
            e["status"] = R5_VERWORFEN
            ergebnis = "verworfen"
            text = f"🗑️ Verworfen: »{titel}«. Der Fall wird nicht weiter geschrieben."
        elif wahl == "vielleicht":
            ergebnis = "bleibt liegen"
            text = (f"⏸️ Bleibt liegen{' ohne Frist' if R5_ABLAUF else ''}: »{titel}«. "
                    "Kommt eine neue Fassung, schicke ich sie dir.")
        elif not aktuell:
            ergebnis = "veraltet"
            text = (f"⚠️ »{titel}« wurde inzwischen "
                    + ("berichtigt" if _r5_korr_id(e) else "neu geschrieben")
                    + ", darum ist nichts veröffentlicht. Die neue Fassung kommt als eigene Nachricht, bitte dort entscheiden.")
        else:
            try:
                r5_veroeffentlichen(slug, e, jetzt_iso, heute, base)
            except Exception as ex:
                ergebnis = f"Fehler {type(ex).__name__}: {ex}"[:200]
                text = f"❌ »{titel}« konnte nicht veröffentlicht werden ({type(ex).__name__}). Der Entwurf bleibt."
            else:
                e.update(status="veroeffentlicht", pfad=f"/recherche/{slug}.html", datum=heute, stand=jetzt_iso,
                         gruende=[], freigabe={"wahl": "ja", "zeit": d.get("zeit") or "", "umgesetzt": jetzt_iso,
                                               "entwurf_stand": r5.get("stand"), "berichtigt": _r5_korr_id(e),
                                               "gruende_vorher": e.get("gruende") or []})
                # wie entwurf_fortschreiben: Erscheinungsdatum = heute, "aktualisiert" faellt weg
                # (sonst "aktualisiert am" in der Uebersicht und doppelt im Tageslimit)
                e.pop("aktualisiert", None)
                ergebnis = "veroeffentlicht"
                text = f"✅ Veröffentlicht: »{titel}«\n{SITE}/recherche/{slug}.html\n(online, sobald dieser Lauf fertig ist)"
        r5["erledigt"] = ((r5.get("erledigt") or []) + [uid])[-20:]
        r5["verlauf"] = ((r5.get("verlauf") or []) + [dict({"wahl": wahl, "kurz": kurz, "zeit": d.get("zeit") or "",
                                                            "umgesetzt": jetzt_iso, "ergebnis": ergebnis},
                                                           **({"direkt": True} if d.get("direkt") else {}))])[-10:]
        geaendert = True
        print(f"[RECHERCHE] R5: {wahl} fuer {slug[:60]} (Code {kurz}"
              + (", direkt aus Telegram" if d.get("direkt") else "") + f") -> {ergebnis}")
        senden(text)
    return geaendert


def _r5_dt(wert):
    try:
        t = datetime.fromisoformat(str(wert or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _r5_frist_beginn(e):
    """Beginn der Frist fuer R5_ABLAUF: die erste Anfrage, spaeter ein Ja, das nicht umgesetzt werden konnte
    (veraltet, Fehler), oder eine Berichtigung. None, wenn keine Zeit lesbar ist."""
    r5 = e.get("r5") or {}
    zeiten = [r5.get("erst") or r5.get("gesendet"), (e.get("korrektur") or {}).get("angewendet")]
    zeiten += [v.get("umgesetzt") for v in r5.get("verlauf") or [] if isinstance(v, dict) and v.get("wahl") == "ja"]
    zeiten = [t for t in map(_r5_dt, zeiten) if t]
    return max(zeiten) if zeiten else None


def r5_ablauf(register, jetzt, senden=None):
    """R5_ABLAUF: Entwuerfe, deren Anfrage seit R5_ABLAUF_STUNDEN ohne Entscheidung offen ist, werden verworfen.
    Zuerst geht eine Sammelnachricht an Daniel, nur wenn sie ankam, aendert sich das Register (sonst versucht es
    der naechste Lauf). True, wenn sich das Register aenderte."""
    if not R5_ABLAUF:
        return False
    senden = senden or _r5_telegram
    faellig = []
    for s, e in register.items():
        r5 = (e.get("r5") or {}) if isinstance(e, dict) else {}
        if not r5.get("kurz") or e.get("status") != "entwurf":
            continue
        if any(isinstance(v, dict) and v.get("wahl") == "vielleicht" for v in r5.get("verlauf") or []):
            continue                                       # Liegen lassen: ohne Frist
        beginn = _r5_frist_beginn(e)
        if beginn and (jetzt - beginn).total_seconds() >= R5_ABLAUF_STUNDEN * 3600:
            faellig.append((beginn, s))
    if not faellig:
        return False
    faellig.sort()
    tage = R5_ABLAUF_STUNDEN // 24
    zeilen = [f"⏳ Nach {tage} Tagen ohne Entscheidung verworfen ("
              + (f"{len(faellig)} Recherche-Entwürfe" if len(faellig) > 1 else "1 Recherche-Entwurf") + "):", ""]
    for beginn, s in faellig[:R5_ABLAUF_LISTE]:
        zeilen.append(f"• {(register[s].get('titel') or s)[:120]} (Anfrage vom "
                      f"{beginn.astimezone(BERLIN).strftime('%d.%m.')})")
    if len(faellig) > R5_ABLAUF_LISTE:
        zeilen.append(f"• und {len(faellig) - R5_ABLAUF_LISTE} weitere")
    zeilen += ["", "Ein Ja auf diese Anfragen gilt nicht mehr. Bringen neue Meldungen einen Fall zurück, entsteht "
                   f"frühestens {KETTE_MAX_TAGE} Tage nach dem Entwurf ein neuer Teil. Liegen lassen hält einen "
                   "Entwurf ohne Frist."]
    if not senden("\n".join(zeilen)):
        print(f"[RECHERCHE] R5 Ablauf: {len(faellig)} Entwuerfe faellig, Nachricht nicht gesendet, "
              "der naechste Lauf versucht es wieder")
        return False
    jetzt_iso = jetzt.isoformat()
    for beginn, s in faellig:
        e = register[s]
        r5 = e["r5"]
        e["status"] = R5_VERWORFEN
        r5["abgelaufen"] = jetzt_iso
        r5["verlauf"] = ((r5.get("verlauf") or []) + [{"wahl": "ablauf", "kurz": r5["kurz"], "zeit": "",
                                                        "umgesetzt": jetzt_iso, "ergebnis": "abgelaufen"}])[-10:]
        print(f"[RECHERCHE] R5 Ablauf: {s[:60]} (Code {r5['kurz']}, Frist seit {beginn.isoformat()}) -> verworfen")
    return True


def r5_sofort(register, slugs, jetzt=None, senden=None, hermes=None):
    """R5_SOFORT: am Ende des Laufs die neuen Fassungen der Entwuerfe in slugs senden (nur solche, zu denen schon
    eine Anfrage lief, das prueft der Aufrufer). Gespeichert wird mit dem Register am Ende von main. Wirft nie (I8),
    scheitert das Senden, schickt r5_lauf die Fassung im naechsten Lauf wie bisher."""
    jetzt = jetzt or datetime.now(timezone.utc).replace(microsecond=0)
    try:
        return r5_senden(register, jetzt.isoformat(), senden, hermes, nur=set(slugs), sofort=True)
    except Exception as e:
        print(f"[RECHERCHE] R5 sofort: {type(e).__name__} {e}")
        return False


def r5_lauf(register, jetzt=None, base=BASE, register_pfad=REGISTER, holen=None):
    """Zu Beginn jedes Laufs: erst Berichtigungen, dann Daniels Wahl umsetzen (aus R5_FREIGABEN und direkt aus
    Telegram, R5_DIREKT), dann Anfragen ohne Entscheidung verfallen lassen (R5_ABLAUF), dann neue Fassungen senden.
    Alles vor dem Fortschreiben, so gilt ein Ja, das vor dem Lauf getippt wurde, noch fuer die Fassung, die Daniel
    gesehen hat. Schreibt das Register, wenn sich etwas aenderte.
    Ein Fehler blockiert nie (I8). holen: Ersatz fuer den Telegram-Abruf in Tests."""
    if not R5_FREIGABE or not register:
        return False
    jetzt = jetzt or datetime.now(timezone.utc).replace(microsecond=0)
    jetzt_iso, heute = jetzt.isoformat(), jetzt.astimezone(BERLIN).strftime("%Y-%m-%d")
    geaendert = False
    try:
        geaendert = r5_korrigieren(register, jetzt_iso, base)       # zuerst: ein altes Ja gilt dann nicht mehr
    except Exception as e:
        print(f"[RECHERCHE] R5 Berichtigung: {type(e).__name__} {e}")
    direkt = []
    try:
        direkt = r5_direkt_lesen(base, holen)
    except Exception as e:
        print(f"[RECHERCHE] R5 direkt: {type(e).__name__}")
    try:
        geaendert = r5_anwenden(register, jetzt_iso, heute, base, direkt=direkt) or geaendert
    except Exception as e:
        print(f"[RECHERCHE] R5 Freigaben: {type(e).__name__} {e}")
    try:
        geaendert = r5_ablauf(register, jetzt) or geaendert         # nach der Wahl, vor neuen Anfragen
    except Exception as e:
        print(f"[RECHERCHE] R5 Ablauf: {type(e).__name__} {e}")
    try:
        geaendert = r5_senden(register, jetzt_iso) or geaendert
    except Exception as e:
        print(f"[RECHERCHE] R5 Senden: {type(e).__name__} {e}")
    if geaendert:
        try:
            register_pfad.parent.mkdir(exist_ok=True)
            ms._schreiben_wenn_neu(register_pfad, json.dumps(register, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        except Exception as e:
            print(f"[RECHERCHE] R5 Register: {type(e).__name__} {e}")
    return geaendert


# ── Ablauf ───────────────────────────────────────────────────────────────────

def erweitere(e, k, artikel, quellen, fehler, bestanden, modell, pinfo, jev_werte, stand, heute, dry_run=False):
    """Erweiterung eines veroeffentlichten Artikels (e = sein Registereintrag, wird geaendert).
    Bestanden: gleiche Adresse, alte Fassung nach e["versionen"]. Sonst bleibt die Seite, wie sie ist."""
    slug = k["update"]
    neu = [q["medium"] for q in quellen if q.get("neu")]
    vermerk = f"Aktualisiert am {ms._datum_de(heute)}, weitere Quellen: {', '.join(neu)}"
    seite = rendere(artikel, k, quellen, karte_zur_story(k, quellen=quellen), slug, stand, not bestanden,
                    fehler or ["Testlauf mit --nur-entwurf"], erschienen=e.get("stand") or e.get("datum"),
                    vermerk=vermerk)
    ziel = (ORDNER / f"{slug}.html") if bestanden else (ENTWURF_DIR / f"recherche-{slug}-update.html")
    print(f"[RECHERCHE] Erweiterung {'veroeffentlicht' if bestanden else 'entwurf'}: "
          f"{ziel.relative_to(BASE).as_posix()} (+{len(neu)} Medien: {', '.join(neu)}, {len(quellen)} Quellen)")
    if dry_run:
        print(json.dumps(artikel, ensure_ascii=False, indent=1))
        return
    ms._schreiben_wenn_neu(ziel, seite)
    if k.get("linie"):
        e["linie"] = k["linie"]          # R3: ab jetzt haengt der Artikel an der Linie
    if not bestanden:
        e["fehlversuch"] = {"datum": heute, "medien": k["neu"], "gruende": fehler,
                            "pfad": f"/artikel/entwurf/recherche-{slug}-update.html"}
        return
    e["versionen"] = (e.get("versionen") or []) + [
        {f: e.get(f) for f in ("datum", "aktualisiert", "titel", "anriss", "quellen", "modell", "links", "artikel")}]
    e.update(titel=artikel["titel"], anriss=artikel["anriss"], artikel=artikel, aktualisiert=heute,
             quellen=len(quellen), medien=[q["medium"] for q in quellen if _ist_medium(q)],
             links=sorted(set(k["links"]) | set(e.get("links") or [])), modell=modell, pruefer=pinfo,
             jev=jev_werte, gruende=[], pruefung=PRUEFUNG_VERSION, stand_aktualisiert=stand,
             quellen_links=[q["link"] for q in quellen if q.get("link")])
    if k.get("medien_linie"):
        e["medien_linie"] = k["medien_linie"]
    e.pop("fehlversuch", None)


def entwurf_fortschreiben(e, k, artikel, quellen, fehler, bestanden, modell, pinfo, jev_werte, stand, heute,
                          dry_run=False):
    """R3: Ein Entwurf derselben Linie wird mit allen Quellen neu geschrieben, unter derselben Adresse.
    Bestanden: wird veroeffentlicht (recherche/<slug>.html). Sonst ersetzt der neue Entwurf den alten,
    und der naechste Versuch braucht wieder UPDATE_MIN_NEUE_MEDIEN weitere Medien (medien_linie).
    Die alte Fassung kommt nach e["versionen"]."""
    slug = k["update"]
    weitere = {m.lower() for m in k.get("neu") or []}
    neu = [q["medium"] for q in quellen if q["medium"].lower() in weitere]
    seite = rendere(artikel, k, quellen, karte_zur_story(k, quellen=quellen), slug, stand, not bestanden,
                    fehler or ["Testlauf mit --nur-entwurf"])
    ziel = (ORDNER / f"{slug}.html") if bestanden else (ENTWURF_DIR / f"recherche-{slug}.html")
    print(f"[RECHERCHE] Entwurf fortgeschrieben, {'veroeffentlicht' if bestanden else 'weiter Entwurf'}: "
          f"{ziel.relative_to(BASE).as_posix()} (+{len(neu)} Medien" + (f": {', '.join(neu)}" if neu else "")
          + f", {len(quellen)} Quellen)")
    if dry_run:
        print(json.dumps(artikel, ensure_ascii=False, indent=1))
        return
    ms._schreiben_wenn_neu(ziel, seite)
    e["versionen"] = (e.get("versionen") or []) + [
        {f: e.get(f) for f in ("datum", "aktualisiert", "status", "titel", "anriss", "quellen", "modell",
                               "links", "gruende", "artikel")}]
    e.update(titel=artikel["titel"], anriss=artikel["anriss"], artikel=artikel, aktualisiert=heute,
             quellen=len(quellen), medien=[q["medium"] for q in quellen if _ist_medium(q)],
             medien_linie=k.get("medien_linie") or [], links=sorted(set(k["links"]) | set(e.get("links") or [])),
             modell=modell, pruefer=pinfo, jev=jev_werte, gruende=fehler, pruefung=PRUEFUNG_VERSION, stand=stand,
             quellen_links=[q["link"] for q in quellen if q.get("link")])
    if k.get("linie"):
        e["linie"] = k["linie"]
    if bestanden:
        # Erscheinungsdatum = heute (Uebersicht, Sitemap, KETTE_MAX_TAGE). "aktualisiert" faellt weg,
        # sonst zaehlte der Artikel im Tageslimit doppelt. Das Datum des Entwurfs steht in versionen.
        e.update(status="veroeffentlicht", pfad=f"/recherche/{slug}.html", datum=heute)
        e.pop("aktualisiert", None)
    e.pop("fehlversuch", None)


def _ist_medium(q):
    """Medium im Sinne von MIN_QUELLEN: keine Herstellerseite, kein X-Beleg (R2)."""
    return not q["hersteller"] and not q.get("aus_x")


def _x_quellen(k, quellen, dp, xs):
    """Plan R2 (X_BELEGE = "an"): haengt verlinkte Originalseiten mit Text als eigene Quellen an und die
    X-Posts als EINE Sammelquelle. Liefert (quellen, mit_text) nach Regel A. Fehler blockieren nie (I8)."""
    mit_text = sum(1 for q in quellen if q["hat_text"])
    try:
        import x_belege
        if xs.get("ende") is None:
            xs["ende"] = time.monotonic() + X_SCHATTEN_ZEIT_S
            xs["themen"] = _lade(BASE / "themenketten.json", {})
        if time.monotonic() > xs["ende"]:
            print(f"[RECHERCHE] X-Belege {k['sid']}: Zeitgrenze {X_SCHATTEN_ZEIT_S} s erreicht")
            return quellen, mit_text
        erg = x_belege.sammeln(k, xs["themen"], os.environ.get("HUGGINGNEWS_API_KEY", "").strip(),
                               dp, _quelltext, xs["ende"], xs["cache"])
        print(x_belege.logzeile(k["sid"], erg, mit_text,
                                x_belege.bewertung(erg, mit_text, MIN_TEXTQUELLEN, dp.MIN_QUELLTEXT))
              .replace("X-Schatten", "X-Belege").replace("wuerde schreiben", "Regeln"))
    except Exception as e:
        print(f"[RECHERCHE] X-Belege {k.get('sid')}: Fehler {type(e).__name__}, weiter ohne")
        return quellen, mit_text
    neu = list(quellen)
    for o in erg["originale"]:
        if o.get("hat_text") and o.get("text"):
            neu.append({"medium": o.get("domain") or "Originalseite",
                        "titel": f"verlinkt im X-Beitrag von @{o.get('von')}" if o.get("von") else "verlinkt auf X",
                        "link": o["link"], "text": _sauber(o["text"])[:TEXT_JE_QUELLE], "hat_text": True,
                        "hersteller": False, "aus_x": "original", "neu": False})
    posts = erg["posts"]
    if posts:
        konten = list(dict.fromkeys("@" + p["handle"] for p in posts if p.get("handle")))
        neu.append({"medium": "X", "titel": f"{len(posts)} Beiträge auf X ({', '.join(konten[:4])})",
                    "link": posts[0].get("url") or "",
                    "text": _sauber(" ".join(f"@{p['handle']}: {p['text']}" for p in posts))[:TEXT_JE_QUELLE],
                    "hat_text": erg["zeichen"] >= dp.MIN_QUELLTEXT, "hersteller": False, "aus_x": "posts",
                    "neu": False})
    for i, q in enumerate(neu, 1):
        q["nr"] = i
    klassisch = sum(1 for q in neu if q["hat_text"] and q.get("aus_x") != "posts")
    x = 1 if any(q["hat_text"] and q.get("aus_x") == "posts" for q in neu) else 0
    return neu, klassisch + (x if klassisch >= 1 else 0)


def _x_schatten(k, mit_text, dp, xs):
    """Plan R1: misst, was X-Belege an den Textquellen aendern wuerden, und schreibt es nur ins Log.
    Fehler und Zeitgrenze blockieren nie (I8)."""
    try:
        import x_belege
        if xs.get("ende") is None:
            xs["ende"] = time.monotonic() + X_SCHATTEN_ZEIT_S
            xs["themen"] = _lade(BASE / "themenketten.json", {})
        if time.monotonic() > xs["ende"]:
            print(f"[RECHERCHE] X-Schatten {k['sid']}: Zeitgrenze {X_SCHATTEN_ZEIT_S} s erreicht")
            return
        erg = x_belege.sammeln(k, xs["themen"], os.environ.get("HUGGINGNEWS_API_KEY", "").strip(),
                               dp, _quelltext, xs["ende"], xs["cache"])
        print(x_belege.logzeile(k["sid"], erg, mit_text,
                                x_belege.bewertung(erg, mit_text, MIN_TEXTQUELLEN, dp.MIN_QUELLTEXT)))
    except Exception as e:
        print(f"[RECHERCHE] X-Schatten {k.get('sid')}: Fehler {type(e).__name__}, weiter ohne")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--story", help="nur diese story_id (Test)")
    ap.add_argument("--nur-entwurf", action="store_true", help="auch bestandene Texte nur als Entwurf")
    ap.add_argument("--dry-run", action="store_true", help="nichts schreiben, nur berichten")
    args = ap.parse_args()
    if not RECHERCHE_AKTIV:
        print("[RECHERCHE] aus (RECHERCHE_AKTIV = False)")
        return 0
    key = os.environ.get("OPENROUTER_KEY", "").strip()
    jev_key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key:
        print("[RECHERCHE] kein OPENROUTER_KEY, nichts zu tun")
        return 0

    news_doc = _lade(BASE / "news.json", {})
    news = news_doc.get("news") or []
    linien = news_doc.get("linien") or {}
    archiv = _lade(BASE / "archive.json", [])
    if BILD_AUS_ARCHIV:
        print(f"[RECHERCHE] Bilder aus dem Archiv: {bilder_aus_archiv(news, archiv)} Meldungen")
    releases = _lade(BASE / "hersteller.json", {}).get("releases") or []
    entities = _lade(BASE / "entities.json", {}).get("entities") or []
    register = _lade(REGISTER, {})
    if not args.dry_run:
        r5_lauf(register)                # R5: Daniels Freigaben, neue Entwuerfe an Telegram (vor dem Tageslimit)
        seiten_nachziehen(register)
        oeffentliche_listen(register)
    jetzt = datetime.now(timezone.utc).replace(microsecond=0)
    heute = jetzt.astimezone(BERLIN).strftime("%Y-%m-%d")
    verbraucht = heute_verbraucht(register, heute)
    limit = MAX_PRO_TAG_JE_LAUF if JE_LAUF else MAX_PRO_TAG
    frei = limit - verbraucht
    nur_gross = False                    # Limit voll, nur noch der Zusatzplatz fuer eine Grosslage
    if frei <= 0 and not args.story:
        if GROSSLAGE_MEDIEN and verbraucht < limit + GROSSLAGE_EXTRA_PRO_TAG:
            nur_gross, frei = True, limit + GROSSLAGE_EXTRA_PRO_TAG - verbraucht
        else:
            print(f"[RECHERCHE] Tageslimit {limit} erreicht")
            return 0

    dp = _deckung()
    kand = kandidaten(news, releases, register, args.story)
    erw = [] if args.story else erweiterungen(news, archiv if isinstance(archiv, list) else [],
                                               releases, register, heute)
    if nur_gross:
        kand, erw = [k for k in kand if _grosslage(k)], [k for k in erw if _grosslage(k)]
        if not kand and not erw:
            print(f"[RECHERCHE] Tageslimit {limit} erreicht, keine Grosslage (>= {GROSSLAGE_MEDIEN} Medien)")
            return 0
    if KETTEN in ("schatten", "an") and not args.story and not nur_gross:
        try:
            zug, familie = linien_zuordnung(news, linien, _lade(BASE / "themenketten.json", {}))
            plan = linien_plan(news, linien, releases, register, heute, zug, familie,
                               archiv if isinstance(archiv, list) else [])
        except Exception as e:          # I8: R3 darf den Schritt nie aufhalten
            print(f"[RECHERCHE] Ketten: Fehler {type(e).__name__}, weiter ohne")
            plan = None
        if plan is not None and KETTEN == "schatten":
            for zeile in ketten_logzeilen(plan, kand, erw, register, zug):
                print(zeile)
        elif plan is not None:
            # Storys und Erweiterungen, die zu einer Linie gehoeren, laufen nur noch ueber die Linie.
            # Laufende Faelle zuerst (Daniel 10.11.), je Linie hoechstens einmal am Tag.
            vergeben = {p["slug"] for p in plan if p["slug"]}
            lk = [p["kandidat"] for p in plan if p["kandidat"]]
            for zeile in ketten_logzeilen(plan, kand, erw, register, zug):
                print(zeile.replace("Ketten-Schatten", "Kette").replace("wuerde ", ""))
            # Grosslage bleibt drin, auch wenn sie zu einer Linie gehoert (Huang-Rueckkehr 23.11.)
            kand = lk + [k for k in kand if not _in_linie(k, zug) or _grosslage(k)]
            erw = [k for k in erw if not _in_linie(k, zug) and k["update"] not in vergeben]
    gross = sorted((k for k in kand + erw if _grosslage(k)), key=lambda k: -len(_medien(k["glieder"])))
    if gross:
        kand = gross + [k for k in kand if not _grosslage(k)]
        erw = [k for k in erw if not _grosslage(k)]
        print(f"[RECHERCHE] GROSSLAGE: " + ", ".join(f"{k['sid']} {len(_medien(k['glieder']))} Medien "
                                                      f"({ms._titel(k['rep'])[:60]})"
                                                      + (f" neuer Versuch an {k['update'][:40]}" if k.get("update") else "")
                                                      for k in gross)
              + (", Platz ueber dem Tageslimit" if nur_gross else ""))
    print(f"[RECHERCHE] {len(kand)} Kandidaten (>= {MIN_QUELLEN} Medien oder Herstellerseite + "
          f"{MIN_QUELLEN_MIT_HERSTELLER}), {len(erw)} Erweiterungen "
          f"({', '.join(k['update'][:40] + ' +' + '/'.join(k['neu']) for k in erw)}), frei heute: {frei}")
    versucht = 0
    sofort = set()                       # R5_SOFORT: fortgeschriebene Entwuerfe, zu denen schon eine Anfrage lief
    xs = {"ende": None, "cache": {}}   # X-Schatten (Plan R1), ein Zeitbudget je Lauf
    for k in kand + erw:                 # neue Storys zuerst
        if versucht >= (1 if args.story else min(MAX_PRO_LAUF, frei)):
            break
        quellen = material(k, dp)
        mit_text = sum(1 for q in quellen if q["hat_text"])
        if X_BELEGE == "schatten":
            _x_schatten(k, mit_text, dp, xs)
        elif X_BELEGE == "an":
            quellen, mit_text = _x_quellen(k, quellen, dp, xs)
        if mit_text < MIN_TEXTQUELLEN:
            print(f"[RECHERCHE] {k['sid']} uebersprungen: nur {mit_text} Quellen mit Text "
                  f"({ms._titel(k['rep'])[:60]})")
            continue
        versucht += 1
        alt = register[k["update"]] if k.get("update") else None
        vorher = _versuche_heute(alt, heute) if alt else 0
        # Ein Entwurf (R3) wird frisch geschrieben: Sein Text hat die Pruefung nicht bestanden.
        p = prompt(quellen, alt.get("artikel") if alt and alt.get("status") == "veroeffentlicht" else None,
                   fall=bool(k.get("linie")))
        artikel, fehler, modell, jev_werte, pinfo = None, ["kein Modell lieferte Text"], "", [], {}
        schreiber = MODELLE[:MAX_SCHREIBVERSUCHE]
        texte, ausfaelle = [], []        # texte: (artikel, fehler, modell, pinfo) je geschriebenem Text
        erst = None                      # Pruefer-Zweitversuch: erster Text, der nur am Pruefer scheiterte
        versuche = 0
        for nr, modell in enumerate(schreiber, 1):
            if nr > 1 and time.monotonic() - _START > SCHREIB_ZEIT:
                print(f"[RECHERCHE] Zeit fast um ({time.monotonic() - _START:.0f} s), {modell} schreibt nicht mehr")
                break
            versuche, pinfo = nr, {}
            try:
                artikel = schreibe(p, modell, key)
            except Exception as e:
                print(f"[RECHERCHE] {modell}: {type(e).__name__} {getattr(e, 'code', '')} {getattr(e, 'text', '')}".rstrip())
                ausfaelle.append(f"{modell}: {type(e).__name__}")
                continue
            fehler = pruefe_text(artikel, quellen, dp, entities)
            print(f"[RECHERCHE] {modell}: {len(fehler)} Verstoesse {fehler[:4]}")
            kasten = pruefe_blick(artikel, quellen, dp, entities)
            if kasten:                   # R4: nur der Kasten faellt weg
                artikel["blick"] = []
                print(f"[RECHERCHE] {modell}: Kasten Auf einen Blick faellt weg {kasten[:4]}")
            if fehler:
                texte.append((artikel, fehler, modell, pinfo))
                continue
            fehler, pinfo = pruefe_llm(artikel, quellen, dp, key)
            print(f"[RECHERCHE] Prüfer {pinfo.get('modell')} ({pinfo.get('sekunden')} s, {pinfo.get('kosten')} $) -> "
                  f"{'bestanden' if not fehler else fehler}")
            texte.append((artikel, fehler, modell, pinfo))
            if not (fehler and PRUEFER_ZWEITVERSUCH and pinfo.get("modell") and nr < len(schreiber)):
                break
            erst = erst or (nr, modell, fehler)
            print(f"[RECHERCHE] PRUEFER-ZWEITVERSUCH: {modell} hat {len(fehler)} Prüfer-Fund(e), "
                  f"{schreiber[nr]} schreibt neu")
        if texte:                        # der beste Text zaehlt, bei Gleichstand der spaetere
            artikel, fehler, modell, pinfo = min(reversed(texte), key=lambda x: _rang(*x))
        else:
            artikel, fehler = None, ausfaelle or fehler
        if len(texte) > 1:
            print(f"[RECHERCHE] {len(texte)} Texte geschrieben, genommen wird der von {modell}")
        if erst and versuche > erst[0]:
            pinfo = dict(pinfo, zweitversuch={"erst": erst[1], "erst_funde": erst[2][:5],
                                               "behalten": modell, "bestanden": not fehler})
            print(f"[RECHERCHE] PRUEFER-ZWEITVERSUCH: {'bestanden' if not fehler else 'nicht bestanden'}, "
                  f"Text von {modell}")
        if artikel and pinfo and jev_key:  # Jev nur noch zum Vergleich, entscheidet nicht (30.10.)
            jev_fehler, jev_werte = pruefe_jev(artikel, quellen, jev_key, dp)
            print(f"[RECHERCHE] Jev (Schatten) {jev_werte}: {len(jev_fehler)} Saetze unter {JEV_SCHWELLE}")
        if not artikel or not artikel["titel"]:
            print(f"[RECHERCHE] {k['sid']}: kein verwertbarer Text, {fehler}")
            if alt and not args.dry_run:
                alt["fehlversuch"] = {"datum": heute, "medien": k["neu"], "gruende": fehler}
                _versuch(alt, heute, vorher)
            continue

        bestanden = not fehler and not args.nur_entwurf
        stand = jetzt.isoformat()
        if alt:
            weiter = erweitere if alt.get("status") == "veroeffentlicht" else entwurf_fortschreiben
            hatte_anfrage = bool((alt.get("r5") or {}).get("kurz"))
            weiter(alt, k, artikel, quellen, fehler, bestanden, modell, pinfo, jev_werte, stand, heute,
                   args.dry_run)
            if not args.dry_run:
                _versuch(alt, heute, vorher)
                if weiter is entwurf_fortschreiben and hatte_anfrage and alt.get("status") == "entwurf":
                    sofort.add(k["update"])
            continue
        slug = ms._slug(artikel["titel"])
        while slug in register:
            slug += "-2"
        karte = karte_zur_story(k, quellen=quellen)
        seite = rendere(artikel, k, quellen, karte, slug, stand, not bestanden,
                        fehler or ["Testlauf mit --nur-entwurf"])
        ziel = (ORDNER / f"{slug}.html") if bestanden else (ENTWURF_DIR / f"recherche-{slug}.html")
        eintrag = {"pfad": f"/recherche/{slug}.html" if bestanden else f"/artikel/entwurf/recherche-{slug}.html",
                   "titel": artikel["titel"], "anriss": artikel["anriss"], "datum": heute,
                   "status": "veroeffentlicht" if bestanden else "entwurf", "story_id": k["sid"],
                   "quellen": len(quellen), "modell": modell, "jev": jev_werte, "pruefer": pinfo, "gruende": fehler,
                   "links": k["links"], "pruefung": PRUEFUNG_VERSION, "stand": stand,
                   "medien": [q["medium"] for q in quellen if _ist_medium(q)], "artikel": artikel,
                   "quellen_links": [q["link"] for q in quellen if q.get("link")]}
        if k.get("linie"):              # R3: Anker fuer das Fortschreiben
            eintrag.update(linie=k["linie"], medien_linie=k.get("medien_linie") or [])
            if k.get("vorgaenger"):
                eintrag["vorgaenger"] = k["vorgaenger"]
        print(f"[RECHERCHE] {eintrag['status']}: {eintrag['pfad']} ({len(quellen)} Quellen)")
        if args.dry_run:
            print(json.dumps(artikel, ensure_ascii=False, indent=1))
            continue
        ms._schreiben_wenn_neu(ziel, seite)
        _versuch(eintrag, heute, 0)
        register[slug] = eintrag

    if not args.dry_run and sofort and R5_FREIGABE and R5_SOFORT:
        r5_sofort(register, sofort)
    if not args.dry_run and versucht:
        ORDNER.mkdir(exist_ok=True)
        ms._schreiben_wenn_neu(REGISTER, json.dumps(register, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        oeffentliche_listen(register)
    return 0


if __name__ == "__main__":
    sys.exit(main())
