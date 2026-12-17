#!/usr/bin/env python3
"""
Liest Telegram-Post-Codes ("ip:<card_id>") ab und postet die passende Card
auf Instagram. Laeuft per Cron (insta_queue.yml) - kein Dauer-Server, kein
Webhook.

Fund vom 24.07.26: Urspruenglich lief das ueber einen Inline-Button mit
callback_data. Telegram wirft callback_query-Updates aber binnen unter einer
Minute aus der getUpdates-Warteschlange - der Cron (alle 2h) hat dadurch
praktisch jeden Klick verpasst (live verifiziert: Update war da, 40s spaeter
weg). Normale Nachrichten bleiben dagegen nachweislich >10 Min stehen. Fix:
Der Button ist jetzt ein Custom-Keyboard-Button, der beim Tippen den Code
als GANZ NORMALE Nachricht schickt. Callback_query wird zur Sicherheit
trotzdem noch mitgelesen (falls irgendwo noch ein alter Inline-Button
rumliegt), ist aber nicht mehr der Haupt-Pfad.

Ablauf:
  1. getUpdates ab letztem verarbeiteten update_id (offset-Datei).
  2. Jede Nachricht/callback_query mit Text/Data "ip:<card_id-Praefix>" ->
     Card in cards.json suchen (gleiche Praefix-Logik wie post_to_insta.py).
  3. Feedback an Daniel: answerCallbackQuery bei Klick, sonst sendMessage.
  4. Card auf Instagram posten (gleiche Graph-API-Calls wie post_to_insta.py).
  5. offset-Datei aktualisieren, damit der Code nicht doppelt verarbeitet wird.

Env-Variablen:
  TELEGRAM_TOKEN   (Secret)
  TELEGRAM_CHAT_ID (optional) Default 9096438. Nur Codes aus diesem Chat zaehlen
                   (NUR_EIGENER_CHAT, seit 30.11.26).
  IG_USER_ID       (Secret)
  IG_ACCESS_TOKEN  (Secret)
  SITE_BASE        (optional) Default https://ki-news.live
"""
import os
import re
import sys
import json
import time
from datetime import datetime, timezone
import requests

TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "9096438").strip()
IG = os.environ.get("IG_USER_ID", "").strip()
IG_TOKEN = os.environ.get("IG_ACCESS_TOKEN", "").strip()
SITE_BASE = os.environ.get("SITE_BASE", "https://ki-news.live").rstrip("/")

GRAPH = "https://graph.instagram.com/v23.0"
OFFSET_FILE = "insta_telegram_offset.json"
CARDS_FILE = "cards.json"

CB_PREFIX = "ip:"

# R5 (30.11.26): Freigabe von Recherche-Entwuerfen. recherche_artikel.py schickt je Entwurf antippbare
# Befehle (/r5ja_<code>, /r5nein_<code>, /r5vielleicht_<code>). Ein Tipp schickt den Befehl als normale
# Nachricht. Dieses Skript traegt die Wahl in R5_DATEI ein (einziger Schreiber, I5), umgesetzt wird sie
# im naechsten KI-News-Lauf von recherche_artikel.py. Nur Nachrichten aus TELEGRAM_CHAT_ID zaehlen, denn
# die Codes stehen im oeffentlichen Register. Kill-Switch: R5_AN = False (Befehle werden ignoriert).
# Seit 17.12.26 (R5_DIREKT in recherche_artikel.py) liest der KI-News-Lauf wartende Befehle auch selbst, nur
# lesend, und setzt sie sofort um. Steht die update_id dann schon im Register unter r5.erledigt, traegt dieses
# Skript die Wahl trotzdem ein, schickt aber kein zweites "Notiert" (r5_umgesetzt).
R5_AN = True
R5_DATEI = "r5_freigaben.json"
R5_REGISTER = os.path.join("recherche", "index.json")
R5_MAX = 300
R5_RE = re.compile(r"^/r5(ja|nein|vielleicht)_([0-9a-f]{8})(?:@\w+)?$")
R5_ANTWORT = {
    "ja": "Notiert: veröffentlichen",
    "nein": "Notiert: verwerfen",
    "vielleicht": "Notiert: liegen lassen",
}


def load_offset() -> int:
    try:
        with open(OFFSET_FILE, encoding="utf-8") as f:
            return json.load(f).get("last_update_id", 0)
    except Exception:
        return 0


def save_offset(update_id: int) -> None:
    with open(OFFSET_FILE, "w", encoding="utf-8") as f:
        json.dump({"last_update_id": update_id}, f, indent=2)


def get_updates(offset: int) -> list:
    url = f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates"
    resp = requests.get(url, params={"offset": offset + 1, "timeout": 0}, timeout=20).json()
    if not resp.get("ok"):
        print(f"FEHLER getUpdates: {resp}")
        return []
    return resp.get("result", [])


def answer_callback(callback_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{TG_TOKEN}/answerCallbackQuery"
    try:
        requests.post(url, data={"callback_query_id": callback_id, "text": text[:200]}, timeout=15)
    except Exception as e:
        print(f"WARN answerCallbackQuery: {e}")


def send_message(text: str) -> None:
    """Feedback per normaler Nachricht - Ersatz fuer answerCallbackQuery,
    wenn der Code per Custom-Keyboard/Handeingabe als Message ankam."""
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": text[:4096]}, timeout=15)
    except Exception as e:
        print(f"WARN sendMessage: {e}")


def find_card(prefix: str) -> dict | None:
    if not os.path.exists(CARDS_FILE):
        return None
    with open(CARDS_FILE, encoding="utf-8") as f:
        cards = json.load(f)
    for c in cards:
        cid = c.get("id", "")
        if prefix == cid or cid.startswith(prefix) or prefix in cid:
            return c
    return None


def r5_titel(kurz: str) -> str | None:
    """Titel des Entwurfs zum Code aus recherche/index.json (nur lesen). None, wenn unbekannt."""
    try:
        with open(R5_REGISTER, encoding="utf-8") as f:
            reg = json.load(f)
        for slug, e in reg.items():
            r5 = (e.get("r5") or {}) if isinstance(e, dict) else {}
            if r5.get("kurz") == kurz or kurz in (r5.get("frueher") or []):
                return e.get("titel") or slug
    except Exception as e:
        print(f"WARN R5-Register: {e.__class__.__name__}")
    return None


def r5_umgesetzt(kurz: str, update_id) -> bool:
    """True, wenn ein KI-News-Lauf diese Wahl schon direkt aus Telegram umgesetzt hat (update_id im Register
    unter r5.erledigt des Eintrags mit diesem Code). Nur lesen, im Zweifel False."""
    try:
        with open(R5_REGISTER, encoding="utf-8") as f:
            reg = json.load(f)
        for e in reg.values():
            r5 = (e.get("r5") or {}) if isinstance(e, dict) else {}
            if r5.get("kurz") == kurz or kurz in (r5.get("frueher") or []):
                return update_id in (r5.get("erledigt") or [])
    except Exception as e:
        print(f"WARN R5-Register: {e.__class__.__name__}")
    return False


def r5_speichern(neu: list) -> None:
    """Haengt neue Entscheidungen an R5_DATEI an (hoechstens R5_MAX)."""
    try:
        with open(R5_DATEI, encoding="utf-8") as f:
            doc = json.load(f)
        alt = doc.get("entscheidungen") if isinstance(doc, dict) else []
    except FileNotFoundError:
        alt = []
    if not isinstance(alt, list):
        alt = []
    with open(R5_DATEI, "w", encoding="utf-8") as f:
        json.dump({"hinweis": "Freigaben fuer Recherche-Entwuerfe (R5). Schreiber: check_insta_queue.py, "
                              "umgesetzt von recherche_artikel.py im naechsten KI-News-Lauf.",
                   "entscheidungen": (alt + neu)[-R5_MAX:]}, f, ensure_ascii=False, indent=1)


def post_card_to_instagram(card: dict) -> str:
    """Identische Logik wie post_to_insta.py: Container -> warten -> publish."""
    # 26.09.26: Medien koennen absolut im Repo ki_news_media liegen
    # 20.10.26: 9:16-Video (mp4_hoch_url) bevorzugen, wenn erreichbar; sonst wie bisher die Website-Karte
    _abs = lambda u: u if u.startswith("http") else f"{SITE_BASE}/{u.lstrip('/')}"
    video_url = _abs(card['mp4_url'])
    if card.get('mp4_hoch_url'):
        try:
            if requests.head(_abs(card['mp4_hoch_url']), timeout=15, allow_redirects=True).status_code == 200:
                video_url = _abs(card['mp4_hoch_url'])
        except requests.RequestException:
            pass
    try:  # 19.10.26 (G3): Einordnung + Quelle, bei jedem Fehler nur die Ueberschrift
        from insta_caption import caption as _insta_caption
        caption = _insta_caption(card)
    except Exception as e:
        print(f"WARN insta_caption: {e.__class__.__name__} - nur Ueberschrift")
        caption = card.get("headline", "")

    data = requests.post(
        f"{GRAPH}/{IG}/media",
        data={"media_type": "REELS", "video_url": video_url,
              "caption": caption, "access_token": IG_TOKEN},
        timeout=60,
    ).json()
    creation_id = data.get("id")
    if not creation_id:
        return f"FEHLER Container: {data}"

    status = ""
    for _ in range(30):
        time.sleep(3)
        status = requests.get(
            f"{GRAPH}/{creation_id}",
            params={"fields": "status_code", "access_token": IG_TOKEN}, timeout=30,
        ).json().get("status_code", "")
        if status == "FINISHED":
            break
        if status == "ERROR":
            return "FEHLER: Verarbeitung fehlgeschlagen (Format/URL)."
    else:
        return "FEHLER: Timeout - Video nicht rechtzeitig verarbeitet."

    pub = requests.post(
        f"{GRAPH}/{IG}/media_publish",
        data={"creation_id": creation_id, "access_token": IG_TOKEN}, timeout=60,
    ).json()
    if not pub.get("id"):
        return f"FEHLER Publish: {pub}"
    return f"OK: Gepostet auf scampy_ki! Media-ID: {pub['id']}"


# 30.11.26: Insta-Codes ("ip:...") zaehlen nur noch aus TELEGRAM_CHAT_ID, dem Chat, in den die Karten mit dem
# Knopf gehen. Vorher konnte jeder, der dem Bot schreibt, mit einem Code einen Insta-Post ausloesen. Die
# Karten-IDs stehen oeffentlich in cards.json, und find_card nimmt auch Teilstuecke. Ein leerer Code ("ip:")
# wird ebenfalls ignoriert, er passte bisher auf die erste Karte. Kill-Switch: NUR_EIGENER_CHAT = False.
NUR_EIGENER_CHAT = True


def aus_eigenem_chat(upd: dict) -> bool:
    """True, wenn Nachricht oder Klick aus TELEGRAM_CHAT_ID kommt. Beim alten Inline-Knopf zaehlt der Chat
    der Nachricht mit dem Knopf, fehlt diese, der Absender."""
    msg = upd.get("message")
    if msg:
        chat = (msg.get("chat") or {}).get("id", "")
    else:
        cq = upd.get("callback_query") or {}
        chat = ((cq.get("message") or {}).get("chat") or {}).get("id") or (cq.get("from") or {}).get("id", "")
    return str(chat) == TELEGRAM_CHAT_ID


def main() -> None:
    if not TG_TOKEN:
        print("FEHLER: TELEGRAM_TOKEN fehlt.")
        sys.exit(1)

    offset = load_offset()
    if not os.path.exists(OFFSET_FILE):
        save_offset(offset)  # Datei existiert dann auf jeden Fall (git add im Workflow braucht das)

    updates = get_updates(offset)
    if not updates:
        print("Keine neuen Telegram-Updates.")
        return

    highest_id = offset
    processed = 0
    r5_neu = []

    for upd in updates:
        highest_id = max(highest_id, upd.get("update_id", highest_id))

        # Haupt-Pfad: normale Nachricht mit Code (Custom-Keyboard-Tap oder
        # manuell eingetippt/kopiert). Fallback: alter Inline-Button.
        prefix = None
        callback_id = None

        msg = upd.get("message")
        msg_text = msg.get("text") if msg else None

        # R5: Freigabe-Befehl fuer einen Recherche-Entwurf (siehe R5_AN oben)
        r5 = R5_RE.match(msg_text.strip()) if R5_AN and isinstance(msg_text, str) else None
        if r5:
            if str((msg.get("chat") or {}).get("id", "")) != TELEGRAM_CHAT_ID:
                print("R5: Befehl aus fremdem Chat ignoriert.")
                continue
            wahl, kurz = r5.group(1), r5.group(2)
            titel = r5_titel(kurz)
            zeit = datetime.fromtimestamp(msg.get("date") or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
            r5_neu.append({"kurz": kurz, "wahl": wahl, "update_id": upd.get("update_id"), "zeit": zeit})
            print(f"R5: {wahl} fuer Code {kurz} ({'bekannt' if titel else 'nicht im Register'})")
            if titel and r5_umgesetzt(kurz, upd.get("update_id")):
                print(f"R5: Code {kurz} hat ein KI-News-Lauf schon direkt umgesetzt und gemeldet, keine zweite Antwort.")
            elif titel:
                send_message(f"{R5_ANTWORT[wahl]}: »{titel[:150]}«. Der nächste KI-News-Lauf setzt das um "
                             "und meldet sich hier.")
            else:
                send_message(f"Code {kurz} notiert, aber im Register nicht gefunden. Vielleicht wurde der "
                             "Entwurf inzwischen neu geschrieben, dann kommt die neue Fassung als eigene Nachricht.")
            continue

        if isinstance(msg_text, str) and msg_text.startswith(CB_PREFIX):
            prefix = msg_text[len(CB_PREFIX):]
        else:
            cq = upd.get("callback_query")
            if cq:
                data = cq.get("data", "")
                if data.startswith(CB_PREFIX):
                    prefix = data[len(CB_PREFIX):]
                    callback_id = cq.get("id", "")

        if prefix is None:
            continue
        if NUR_EIGENER_CHAT and not aus_eigenem_chat(upd):
            print("Insta-Code aus fremdem Chat ignoriert.")
            continue
        if not prefix.strip():
            print("Leerer Insta-Code ignoriert.")
            continue

        def feedback(text: str) -> None:
            if callback_id:
                answer_callback(callback_id, text)
            else:
                send_message(text)

        print(f"Insta-Klick erkannt: Praefix='{prefix}'")

        if not IG or not IG_TOKEN:
            feedback("FEHLER: IG-Secrets fehlen im Workflow.")
            print("FEHLER: IG_USER_ID/IG_ACCESS_TOKEN nicht gesetzt.")
            continue

        card = find_card(prefix)
        if not card:
            feedback("FEHLER: Card nicht in cards.json gefunden.")
            print(f"FEHLER: Keine Card zu Praefix '{prefix}' gefunden.")
            continue

        feedback("📤 Wird gerade gepostet...")
        result = post_card_to_instagram(card)
        print(result)
        feedback(result[:200])
        processed += 1

    if r5_neu:
        # Vor dem Offset speichern. Scheitert das, geht der Offset trotzdem weiter: ein verlorener Klick
        # ist harmloser als ein doppelter Insta-Post beim naechsten Lauf. Daniel bekommt Bescheid.
        try:
            r5_speichern(r5_neu)
            print(f"R5: {len(r5_neu)} Freigabe(n) in {R5_DATEI} notiert.")
        except Exception as e:
            print(f"FEHLER R5-Datei: {e.__class__.__name__} {e}")
            send_message("R5: Deine Freigabe konnte nicht gespeichert werden. Bitte den Befehl noch einmal tippen.")
    save_offset(highest_id)
    print(f"Fertig. {processed} Insta-Post(s) verarbeitet, offset={highest_id}.")


if __name__ == "__main__":
    main()
