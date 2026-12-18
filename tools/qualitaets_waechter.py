#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qualitaets_waechter.py: prueft nach jedem Lauf die Seite so, wie Leser sie sehen.

23.11.26 (Daniel: "das nervt, das nacharbeiten. was können wir machen damit die qualtät endlich
mal stimmmig ist"). Bis dahin hat Daniel Fehler selbst gefunden, z. B. zwei Meldungen zum selben
Ereignis im Fokus oder ein neues Modell, das im Modellatlas nur als kleines Schild stand.

Geprueft wird:
  1. Fokus (window.__pxHeroTop): keine zwei Meldungen zum selben Ereignis. Zaehlt als gleich:
     gleiche Story, gleiche Linie, Doppel (dub_von), Jev-Titelurteil ab 0,7 im Cache
     jev_urteile.json, oder sehr aehnliche Originaltitel, zu denen Jev nichts gesagt hat.
  2. Liste der Startseite: kein Titel doppelt, kein Doppel (dub_von) als eigene Zeile.
  3. Modellatlas: Das neueste Modell jedes Herstellers steht sichtbar auf einer Karte oder einem
     Schild (nicht nur im Tooltip).
  4. OpenRouter: Modelle der letzten 14 Tage, die in registry/registry.json fehlen.
  5. HuggingNews: Storys ab 300 Tweets aus den letzten 24 Stunden, die der Finder
     (hn_finder_shadow.json) nicht bei uns gefunden hat. Es werden keine HN-Texte gespeichert.
  6. Recherche (30.11.26): Story mit mindestens 8 Medien, zu der kein veroeffentlichter
     Recherche-Artikel gehoert (recherche/index.json, ab 2 gemeinsamen Links wie in
     recherche_artikel.py). Nennt den Grund des letzten Entwurfs, wenn es einen gibt.

Gemeldet wird nur, was neu ist (Zustandsdatei). Ein Fund macht den Lauf nie rot. Rot heisst:
der Waechter selbst ist kaputt.

Aufruf:
  python tools/qualitaets_waechter.py                       Live-Seite ki-news.live
  python tools/qualitaets_waechter.py --lokal .             Dateien aus einem Ordner, ohne Netz-Seite
  Optionen: --zustand DATEI  --telegram  --warten SEKUNDEN

Kill-Switch: Im Actions-Tab den Workflow "Qualitaetswaechter" deaktivieren. Nur die
Telegram-Meldung abschalten: TELEGRAM_MELDEN = False.
Haengt eine Seite, laedt der Waechter sie einmal neu, abschalten: NEU_LADEN_SEKUNDEN = 0.
"""
import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

TELEGRAM_MELDEN = True
BASIS_URL = "https://ki-news.live"
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
JEV_GLEICH = 0.7            # wie CLUSTER_JEV_SCHWELLE in ki_news.py
TITEL_AEHNLICH = 0.6        # Dice der Originaltitel-Woerter, nur wenn Jev das Paar nicht kennt
OR_TAGE = 14
HN_MIN_TWEETS = 300
HN_STUNDEN = 24
ZUSTAND_TAGE = 7            # ein Fund, der so lange nicht mehr auftaucht, gilt danach wieder als neu
# Pruefung 6 (30.11.26): grosse Story ohne Recherche. Gemessen an 136 Laeufen vom 16. bis 30.11.:
# 5 Meldungen, alle echte Luecken (Huang-Rueckkehr 16.11. und 23.11., Kress 18.11., Boersengang 19.11.,
# Riemann 20.11.). Kill-Switch nur fuer diese Pruefung: GROSSLAGE_PRUEFEN = False.
GROSSLAGE_PRUEFEN = True
GROSSLAGE_MEDIEN = 8        # wie GROSSLAGE_MEDIEN in recherche_artikel.py
ANKER_MIN_LINKS = 2         # wie ANKER_MIN_LINKS in recherche_artikel.py
# Neu laden (18.12.26, Daniel: "Ja, bauen"). Am 18.12. brach der Waechter um 09:26 UTC rot ab, weil
# der Modellatlas 90 s lang keine Karte zeigte (erster Fehlschlag seit mindestens 40 Laeufen). Zur
# selben Zeit baute GitHub Pages die Seite neu, drei Commits kamen kurz nacheinander. Der Waechter
# wartet nur auf news.json, nicht auf das Ende des Neubaus. Der Neustart 5 Minuten spaeter war gruen,
# live kam der Atlas in 1,4 s. Neu: Haengt eine Seite, wird sie nach NEU_LADEN_SEKUNDEN einmal neu
# geladen. JS-Fehler des abgebrochenen Versuchs zaehlen nicht. Haengt sie wieder, bleibt der Lauf rot
# wie bisher. Kill-Switch: NEU_LADEN_SEKUNDEN = 0.
NEU_LADEN_SEKUNDEN = 60
SEITE_TIMEOUT_MS = 90000

ROOT = Path(__file__).resolve().parent.parent
STOPP = set("the a an of to in for and on with is its at by as from after over new says will has are be "
            "how why what this that it into about than more who now just".split())

JS_START = r"""async () => {
  const mehr = document.getElementById('pxk-news-more');
  for (let i = 0; i < 80 && mehr && !mehr.hidden; i++) { mehr.click(); await new Promise(r => setTimeout(r, 120)); }
  const zeilen = [...document.querySelectorAll('.pxz-t')].filter(e => e.checkVisibility()).map(e => e.textContent.trim());
  const feld = n => ({link: n.link || '', story_id: n.story_id || '', linie: n.linie || '', dub_von: n.dub_von || '',
                      title: n.title || '', title_orig: n.title_orig || '', source: n.source || '', score: n.score || 0});
  return {
    top: (window.__pxHeroTop || []).map(feld),
    news: (window.KI_NEWS || []).map(feld),
    zeilen
  };
}"""

JS_ATLAS = r"""() => [...document.querySelectorAll('section.px-maker')].map(sec => ({
  anbieter: (sec.querySelector('h2') || {}).textContent || '',
  kopf: ((sec.querySelector('.px-maker-latest') || {}).textContent || '').replace(/\s+/g, ' '),
  karten: [...sec.querySelectorAll('.px-gen')].map(g => ({
    name: (g.querySelector('.px-gen-name') || {}).textContent || '',
    datum: (g.querySelector('.px-gen-date') || {}).textContent || '',
    schilder: [...g.querySelectorAll('.px-stufe')].map(c => ({text: c.textContent, title: c.title}))
  }))
}))"""

DATUM = re.compile(r"\d{2}\.\d{2}\.\d{4}")


def log(*a):
    print(*a, flush=True)


def lade_json(pfad, leer=None):
    try:
        return json.loads(Path(pfad).read_text(encoding="utf-8"))
    except Exception:
        return leer


def hole(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "ki-news-qualitaetswaechter"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ── Seite laden ─────────────────────────────────────────────────────────────

def warte_auf_live(stand_repo, sekunden):
    """Wartet, bis die Live-Seite die news.json aus dem Repo ausliefert (GitHub Pages braucht etwas)."""
    ende = time.time() + sekunden
    while True:
        try:
            live = json.loads(hole("%s/news.json?w=%d" % (BASIS_URL, time.time())).decode("utf-8"))
            if live.get("stand") == stand_repo:
                return True, stand_repo
            stand_live = live.get("stand")
        except Exception as e:
            stand_live = "Fehler: %s" % e
        if time.time() >= ende:
            return False, stand_live
        time.sleep(30)


def seite_lesen(lokal):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        if lokal:
            host = "http://w%d.localhost:8765" % int(time.time() * 1000 % 1e9)

            def bediene(route):
                url = route.request.url
                if not url.startswith(host):
                    return route.abort()
                pfad = url[len(host):].split("?")[0].split("#")[0].lstrip("/") or "index.html"
                f = Path(lokal) / pfad
                if not f.is_file():
                    return route.fulfill(status=404, body="")
                typ = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
                return route.fulfill(status=200, content_type=typ, body=f.read_bytes())
            ctx.route("**/*", bediene)
            basis = host
        else:
            basis = BASIS_URL
        fehler = []
        page, eigene = lade_seite(ctx, basis + "/", ".pxz-t", "Startseite")
        page.wait_for_timeout(3000)
        start = page.evaluate(JS_START)
        fehler += eigene
        page.close()

        page, eigene = lade_seite(ctx, basis + "/modelle.html", ".px-gen", "Modellatlas", "attached")
        page.wait_for_timeout(1500)
        atlas = page.evaluate(JS_ATLAS)
        fehler += eigene
        browser.close()
    return start, atlas, fehler


def lade_seite(ctx, url, selektor, name, zustand="visible"):
    """Oeffnet url und wartet auf selektor. Haengt die Seite, wird sie nach NEU_LADEN_SEKUNDEN
    einmal neu geladen (siehe dort). Gibt die Seite und ihre JS-Fehler-Liste zurueck, die bis
    zum Schliessen weiter waechst. Haengt auch der zweite Versuch, geht der Fehler nach oben."""
    versuche = 2 if NEU_LADEN_SEKUNDEN > 0 else 1
    for versuch in range(1, versuche + 1):
        eigene = []
        page = ctx.new_page()
        page.on("pageerror", lambda e, liste=eigene: liste.append(name + ": " + str(e)[:160]))
        try:
            page.goto(url + "?w=%d" % (time.time() * 1000), wait_until="domcontentloaded",
                      timeout=SEITE_TIMEOUT_MS)
            page.wait_for_selector(selektor, state=zustand, timeout=SEITE_TIMEOUT_MS)
            return page, eigene
        except Exception as e:
            try:
                page.close()
            except Exception:
                pass
            if versuch == versuche:
                raise
            log("%s haengt (%s), neuer Versuch in %d s" % (name, str(e).splitlines()[0][:120],
                                                            NEU_LADEN_SEKUNDEN))
            time.sleep(NEU_LADEN_SEKUNDEN)


# ── Pruefungen ──────────────────────────────────────────────────────────────

def woerter(t):
    return {w for w in re.findall(r"[a-z0-9][a-z0-9\-\.]+", (t or "").lower()) if w not in STOPP and len(w) > 2}


def dice(a, b):
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def kurz(n, laenge=70):
    t = (n.get("title") or "").strip()
    return "%s: %s" % (n.get("source") or "?", t[:laenge] + ("..." if len(t) > laenge else ""))


def pruefe_fokus(top, news, jev):
    """Paare im Fokus, die dasselbe Ereignis zeigen."""
    funde = []
    urteile = (jev or {}).get("urteile") or {}
    mitglieder = {}
    for n in news:
        if n.get("story_id"):
            mitglieder.setdefault(n["story_id"], []).append(n)
    for i, a in enumerate(top):
        for b in top[i + 1:]:
            gruende = []
            if a["story_id"] and a["story_id"] == b["story_id"]:
                gruende.append("gleiche Story")
            if a["linie"] and a["linie"] == b["linie"]:
                gruende.append("gleiche Linie")
            if a["link"] and (a["dub_von"] == b["link"] or b["dub_von"] == a["link"]):
                gruende.append("Doppel (dub_von)")
            # Jev-Urteile ueber alle Meldungen beider Storys
            ma = mitglieder.get(a["story_id"]) or [a]
            mb = mitglieder.get(b["story_id"]) or [b]
            best, best_text, gefragt = None, None, False
            for x in ma:
                for y in mb:
                    k = "|".join(sorted([x["link"], y["link"]]))
                    u = urteile.get(k)
                    if u is None:
                        continue
                    gefragt = True
                    p = u.get("p") if isinstance(u, dict) else None
                    if p is not None and (best is None or p > best):
                        best = p
                        t = urteile.get("text|" + k)
                        best_text = t.get("p") if isinstance(t, dict) else None
            if best is not None and best >= JEV_GLEICH:
                gruende.append("Jev Titel p=%.2f%s" % (best, "" if best_text is None else ", Kurztext %.2f" % best_text))
            if not gefragt:
                d = dice(woerter(a["title_orig"] or a["title"]), woerter(b["title_orig"] or b["title"]))
                if d >= TITEL_AEHNLICH:
                    gruende.append("aehnliche Titel (%.2f), Jev hat das Paar nicht beurteilt" % d)
            if gruende:
                schluessel = "fokus:" + "|".join(sorted([a["link"], b["link"]]))
                funde.append({"art": "Fokus", "schluessel": schluessel,
                              "text": "Fokus %d und %d zeigen dasselbe Ereignis (%s): %s / %s" % (
                                  top.index(a) + 1, top.index(b) + 1, ", ".join(gruende), kurz(a), kurz(b))})
    return funde


def pruefe_liste(news, zeilen):
    funde = []
    gesehen = {}
    for z in zeilen:
        gesehen[z] = gesehen.get(z, 0) + 1
    for titel, zahl in gesehen.items():
        if zahl > 1:
            funde.append({"art": "Liste", "schluessel": "liste-gleich:" + titel[:120],
                          "text": "Titel steht %d-mal in der Liste: %s" % (zahl, titel[:90])})
    je_link = {n["link"]: n for n in news if n["link"]}
    sichtbar = set(zeilen)
    for n in news:
        ziel = je_link.get(n["dub_von"]) if n["dub_von"] else None
        if not ziel:
            continue
        tn, tz = n["title"].strip(), ziel["title"].strip()
        if tn != tz and tn in sichtbar and tz in sichtbar:
            funde.append({"art": "Liste", "schluessel": "liste-dub:" + n["link"],
                          "text": "Doppel steht als eigene Zeile: %s (Doppel von %s)" % (kurz(n), kurz(ziel))})
    return funde


def iso(d):
    t, m, j = d.split(".")
    return j + "-" + m + "-" + t


def pruefe_atlas(atlas):
    funde = []
    for a in atlas:
        sichtbar = set()
        for k in a["karten"]:
            sichtbar.update(DATUM.findall(k["datum"]))
            for s in k["schilder"]:
                sichtbar.update(DATUM.findall(s["text"]))
        stand = DATUM.findall(a["kopf"])
        if stand and stand[0] not in sichtbar:
            versteckt = [s["title"].split(" · ")[0] for k in a["karten"] for s in k["schilder"]
                         if stand[0] in s["title"]]
            funde.append({"art": "Modellatlas", "schluessel": "atlas:%s:%s" % (a["anbieter"], stand[0]),
                          "text": "Modellatlas %s: neuester Stand %s steht auf keiner Karte%s" % (
                              a["anbieter"], stand[0],
                              " (nur im Tooltip: %s)" % ", ".join(versteckt[:3]) if versteckt else "")})
    return funde


def pruefe_openrouter(registry, jetzt):
    """Neue OpenRouter-Modelle, die bei uns fehlen. Nur Modelle, die schon vor dem Registry-Bau da waren."""
    funde = []
    modelle = (registry or {}).get("modelle") or []
    if not modelle:
        return [{"art": "Fehler", "schluessel": "fehler:registry", "text": "registry/registry.json fehlt oder ist leer"}]
    bekannt = set()
    for m in modelle:
        bekannt.update(x for x in (m.get("s"), m.get("i")) if x)
    try:
        stand = dt.datetime.fromisoformat(registry.get("stand", "").replace("Z", "+00:00")).timestamp()
    except Exception:
        stand = jetzt
    daten = json.loads(hole(OPENROUTER_URL, timeout=60).decode("utf-8"))
    for x in daten.get("data") or []:
        if x.get("alias_target"):
            continue
        erstellt = x.get("created") or 0
        if not erstellt or erstellt < jetzt - OR_TAGE * 86400 or erstellt >= stand:
            continue
        mid = (x.get("id") or "").split(":")[0]
        if x.get("canonical_slug") in bekannt or x.get("id") in bekannt or mid in bekannt:
            continue
        funde.append({"art": "OpenRouter", "schluessel": "or:%s" % (x.get("canonical_slug") or x.get("id")),
                      "text": "OpenRouter-Modell fehlt in der Registry: %s (%s, seit %s)" % (
                          x.get("name") or x.get("id"), x.get("id"),
                          dt.datetime.fromtimestamp(erstellt, dt.timezone.utc).strftime("%d.%m.%Y"))})
    return funde


def pruefe_huggingnews(hn):
    """Grosse HN-Storys, die der Finder nicht bei uns gefunden hat. Keine HN-Titel in der Ausgabe."""
    funde = []
    if not hn:
        return funde
    try:
        stand = dt.datetime.fromisoformat(hn.get("stand", "").replace("Z", "+00:00"))
    except Exception:
        return funde
    for schluessel, s in (hn.get("storys") or {}).items():
        if (s.get("tweets") or 0) < HN_MIN_TWEETS or s.get("status") not in ("fehlt", "unklar"):
            continue
        try:
            zuletzt = dt.datetime.fromisoformat((s.get("zuletzt") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if (stand - zuletzt).total_seconds() > HN_STUNDEN * 3600:
            continue
        kandidat = s.get("titel_kandidat") or s.get("eigener_link") or ""
        funde.append({"art": "HuggingNews", "schluessel": "hn:" + schluessel,
                      "text": "HuggingNews-Story mit %d Tweets, Status %s%s" % (
                          s.get("tweets") or 0, s.get("status"),
                          (", naechster Kandidat bei uns (Wert %s): %s" % (s.get("titel_wert"), kandidat[:120]))
                          if kandidat else ", kein Kandidat bei uns"),
                      "privat": "HN-Schluessel " + schluessel[:80]})
    return funde


def pruefe_grosslage(news, register, zustand):
    """Storys mit mindestens GROSSLAGE_MEDIEN Medien ohne veroeffentlichten Recherche-Artikel.

    Medien zaehlen wie _medien() in recherche_artikel.py (verschiedene Quellen der Story). Ein Artikel gehoert
    zur Story ab ANKER_MIN_LINKS gemeinsamen Links (bei Artikeln mit nur einem Link reicht der eine).
    Die story_id wechselt je Lauf. Darum bekommt dieselbe Lage denselben Schluessel, sobald sie
    ANKER_MIN_LINKS Links mit einem schon gemeldeten Fund teilt (Links stehen in der Zustandsdatei).
    """
    funde = []
    storys = {}
    for n in news or []:
        if n.get("story_id") and n.get("link"):
            storys.setdefault(n["story_id"], []).append(n)
    eintraege = [(e, set(e.get("links") or [])) for e in (register or {}).values() if isinstance(e, dict)]
    bekannt = {k: set(v.get("links") or []) for k, v in (zustand or {}).items()
               if k.startswith("grosslage:") and isinstance(v, dict)}
    for glieder in storys.values():
        medien = {(g.get("source") or "").strip().lower() for g in glieder} - {""}
        if len(medien) < GROSSLAGE_MEDIEN:
            continue
        links = {l for g in glieder for l in (g.get("link"), g.get("link_verlag")) if l}

        def gemeinsam(el):
            n = len(links & el)
            return n if el and n >= min(ANKER_MIN_LINKS, len(el)) else 0

        if any(e.get("status") != "entwurf" and gemeinsam(el) for e, el in eintraege):
            continue
        entwuerfe = sorted(((gemeinsam(el), e.get("stand_aktualisiert") or e.get("stand") or e.get("datum") or "", e)
                            for e, el in eintraege if e.get("status") == "entwurf" and gemeinsam(el)),
                           key=lambda x: (x[1], x[0]), reverse=True)
        if entwuerfe:
            e = entwuerfe[0][2]
            gruende = [str(g) for g in (e.get("gruende") or [])]
            versuch = "letzter Entwurf %s UTC%s" % (
                entwuerfe[0][1][:16].replace("T", " "),
                (", Grund: %s%s" % (gruende[0][:140], " (+%d weitere)" % (len(gruende) - 1) if len(gruende) > 1 else ""))
                if gruende else "")
        else:
            versuch = "kein Versuch im Register"
        aeltester = min(glieder, key=lambda g: (g.get("first_seen") or "", g["link"]))
        schluessel = next((k for k, bl in bekannt.items() if len(links & bl) >= ANKER_MIN_LINKS),
                          "grosslage:" + aeltester["link"])
        bekannt.setdefault(schluessel, set()).update(links)
        rep = max(glieder, key=lambda g: g.get("score") or 0)
        funde.append({"art": "Recherche", "schluessel": schluessel, "links": sorted(links),
                      "text": "Story mit %d Medien ohne veroeffentlichte Recherche (%s): %s" % (
                          len(medien), versuch, kurz(rep))})
    return funde


# ── Zustand, Ausgabe, Telegram ──────────────────────────────────────────────

def zustand_abgleichen(pfad, funde, jetzt_iso, jetzt):
    zustand = lade_json(pfad, {}) if pfad else {}
    if not isinstance(zustand, dict):
        zustand = {}
    neu = []
    for f in funde:
        alt = zustand.get(f["schluessel"])
        if not alt:
            neu.append(f)
            alt = zustand[f["schluessel"]] = {"erst": jetzt_iso, "zuletzt": jetzt_iso}
        else:
            alt["zuletzt"] = jetzt_iso
        if f.get("links"):          # Pruefung 6: Links merken, damit dieselbe Lage im naechsten Lauf wiedererkannt wird
            alt["links"] = sorted(set(alt.get("links") or []) | set(f["links"]))[:400]
    grenze = jetzt - ZUSTAND_TAGE * 86400
    for k in list(zustand):
        try:
            z = dt.datetime.fromisoformat(zustand[k]["zuletzt"]).timestamp()
        except Exception:
            z = 0
        if z < grenze:
            del zustand[k]
    if pfad:
        Path(pfad).parent.mkdir(parents=True, exist_ok=True)
        Path(pfad).write_text(json.dumps(zustand, ensure_ascii=False, indent=1), encoding="utf-8")
    return neu


def zusammenfassung(funde, neu, kopf):
    zeilen = ["## Qualitaetswaechter", "", kopf, ""]
    if not funde:
        zeilen.append("Keine Funde.")
    neu_schl = {f["schluessel"] for f in neu}
    for f in funde:
        zeilen.append("- %s**%s**: %s" % ("NEU " if f["schluessel"] in neu_schl else "", f["art"], f["text"]))
    return "\n".join(zeilen) + "\n"


def telegram(neu, kopf):
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or "9096438"
    if not token:
        log("Telegram: kein TELEGRAM_TOKEN, nichts gesendet")
        return False
    teile = ["Qualitaetswaechter: %d neue%s Fund%s" % (len(neu), "r" if len(neu) == 1 else "", "" if len(neu) == 1 else "e"), kopf, ""]
    for f in neu[:12]:
        teile.append("- %s: %s%s" % (f["art"], f["text"], (" (%s)" % f["privat"]) if f.get("privat") else ""))
    if len(neu) > 12:
        teile.append("... und %d weitere" % (len(neu) - 12))
    lauf = os.environ.get("LAUF_URL", "")
    if lauf:
        teile += ["", lauf]
    daten = json.dumps({"chat_id": chat, "text": "\n".join(teile)[:4000],
                        "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=daten,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            ok = json.loads(r.read()).get("ok")
    except Exception as e:
        log("Telegram: Fehler %s" % type(e).__name__)
        return False
    log("Telegram: gesendet" if ok else "Telegram: ok=false")
    return bool(ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lokal", help="Ordner mit index.html, news.json usw. statt der Live-Seite")
    ap.add_argument("--zustand", help="JSON mit schon gemeldeten Funden")
    ap.add_argument("--telegram", action="store_true", help="neue Funde per Telegram melden")
    ap.add_argument("--warten", type=int, default=0, help="Sekunden warten, bis die Live-Seite den Repo-Stand hat")
    ap.add_argument("--ohne-netz", action="store_true", help="OpenRouter nicht abfragen")
    args = ap.parse_args()

    daten = Path(args.lokal) if args.lokal else ROOT
    jetzt = time.time()
    jetzt_iso = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    news_repo = lade_json(daten / "news.json", {}) or {}
    stand_repo = news_repo.get("stand", "")
    kopf = "Stand news.json %s" % stand_repo

    if not args.lokal and args.warten:
        gleich, stand_live = warte_auf_live(stand_repo, args.warten)
        if not gleich:
            kopf += ", Live-Seite zeigt noch %s (nach %d s Warten)" % (stand_live, args.warten)

    funde = []
    start, atlas, js_fehler = seite_lesen(str(daten) if args.lokal else None)
    for f in js_fehler[:5]:
        funde.append({"art": "JS-Fehler", "schluessel": "js:" + f[:100], "text": f})
    log("Fokus:", ["%s %s" % (n["story_id"], kurz(n, 50)) for n in start["top"]])

    pruefungen = [
        ("Fokus", lambda: pruefe_fokus(start["top"], start["news"], lade_json(daten / "jev_urteile.json", {}))),
        ("Liste", lambda: pruefe_liste(start["news"], start["zeilen"])),
        ("Modellatlas", lambda: pruefe_atlas(atlas)),
        ("HuggingNews", lambda: pruefe_huggingnews(lade_json(daten / "hn_finder_shadow.json", {}))),
    ]
    if GROSSLAGE_PRUEFEN:
        pruefungen.append(("Recherche", lambda: pruefe_grosslage(
            news_repo.get("news"), lade_json(daten / "recherche" / "index.json", {}),
            lade_json(args.zustand, {}) if args.zustand else {})))
    if not args.ohne_netz:
        pruefungen.append(("OpenRouter", lambda: pruefe_openrouter(lade_json(daten / "registry" / "registry.json", {}), jetzt)))
    for name, pruefe in pruefungen:
        try:
            erg = pruefe()
            log("%-12s %d Funde" % (name, len(erg)))
            funde += erg
        except Exception as e:
            log("%-12s Pruefung fehlgeschlagen: %s" % (name, e))
            funde.append({"art": "Fehler", "schluessel": "fehler:" + name,
                          "text": "Pruefung %s fehlgeschlagen: %s" % (name, str(e)[:160])})

    neu = zustand_abgleichen(args.zustand, funde, jetzt_iso, jetzt)
    text = zusammenfassung(funde, neu, kopf + ", %d Funde, davon %d neu" % (len(funde), len(neu)))
    log(text)
    ziel = os.environ.get("GITHUB_STEP_SUMMARY")
    if ziel:
        with open(ziel, "a", encoding="utf-8") as f:
            f.write(text)
    if neu and args.telegram and TELEGRAM_MELDEN:
        telegram(neu, kopf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
