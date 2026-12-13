"""Richtet den Gilden-Discord ein: Rollen, Kategorien, Kanäle, Berechtigungen, Infotexte.

Aufruf:
    python server_einrichten.py --probelauf      zeigt nur an, was passieren würde
    python server_einrichten.py                  legt alles an
    python server_einrichten.py --aufraeumen     löscht zusätzlich Kanäle, die nicht in der Struktur stehen
    python server_einrichten.py --boost          nur die Boost-Vorteile (Banner, Einladungsbild, Rollen-Icons,
                                                 Emojis, Sprachqualität); Kanäle und Rechte bleiben unberührt

Das Skript ist wiederholbar: Vorhandene Rollen/Kanäle mit gleichem Namen werden übersprungen.
Token und optional GUILD_ID stehen in der Datei .env neben diesem Skript.
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ============================== KONFIGURATION ==============================

GILDENNAME = "Black Cocoon"   # leer lassen = Servername bleibt wie er ist
# Server-Icon (leer lassen = Icon bleibt): Pfad relativ zu diesem Skript
SERVER_ICON = ""   # das Icon pflegt der Server-Owner selbst in Discord – nicht vom Skript setzen lassen
AKZENTFARBE = 0x8BE04E   # Farbe der Info-Boxen (Giftgrün wie die Website)

# Boost-Vorteile: werden nur gesetzt, wenn der Server die Stufe dafür hat (sonst übersprungen)
SERVER_BANNER = "../public/images/factions/black-cocoon-discord-banner.jpg"   # über der Kanalliste, ab Stufe 2
EINLADUNG_BILD = "../public/images/factions/black-cocoon-discord-splash.jpg"  # Hintergrund der Einladungsseite, ab Stufe 1
SPRACHQUALITAET = 256000   # Bitrate der Sprachkanäle (Stufe 0: 96000, 1: 128000, 2: 256000, 3: 384000)
AFK_QUALITAET = 64000      # im AFK-Kanal redet niemand
# Symbol neben dem Namen im Chat (ab Stufe 2); Discord zeigt nur das der höchsten Rolle mit Symbol
ROLLEN_ICONS = {
    "Gildenmeister": "👑", "Offizier": "🛡️", "Raidleiter": "📯", "Class-Leader": "📘",
    "Raider": "⚔️", "Mitglied": "🕷️", "Trial": "🔰", "Hatchling": "🥚",
}
# Eigene Emojis: Name -> Bild (PNG, 128 x 128)
EMOJIS = {
    "cocoon": "../public/images/factions/black-cocoon-emoji-cocoon.png",
    "wappen": "../public/images/factions/black-cocoon-emoji-wappen.png",
}

# Berechtigungs-Bits laut Discord-API
P = {
    "INVITE": 1 << 0, "KICK": 1 << 1, "BAN": 1 << 2, "ADMIN": 1 << 3, "MANAGE_CHANNELS": 1 << 4,
    "REACT": 1 << 6, "AUDIT_LOG": 1 << 7, "PRIORITY_SPEAKER": 1 << 8, "STREAM": 1 << 9,
    "VIEW": 1 << 10, "SEND": 1 << 11, "MANAGE_MESSAGES": 1 << 13, "EMBED": 1 << 14,
    "ATTACH": 1 << 15, "HISTORY": 1 << 16, "MENTION_EVERYONE": 1 << 17, "EXT_EMOJI": 1 << 18,
    "CONNECT": 1 << 20, "SPEAK": 1 << 21, "MUTE": 1 << 22, "DEAFEN": 1 << 23, "MOVE": 1 << 24,
    "VAD": 1 << 25, "CHANGE_NICK": 1 << 26, "MANAGE_NICKS": 1 << 27, "APP_COMMANDS": 1 << 31,
    "MANAGE_EVENTS": 1 << 33, "MANAGE_THREADS": 1 << 34, "PUBLIC_THREADS": 1 << 35,
    "PRIVATE_THREADS": 1 << 36, "EXT_STICKERS": 1 << 37, "THREAD_SEND": 1 << 38,
    "ACTIVITIES": 1 << 39, "TIMEOUT": 1 << 40, "SOUNDBOARD": 1 << 42, "CREATE_EVENTS": 1 << 44,
    "VOICE_MSG": 1 << 46, "POLLS": 1 << 49,
}


def perms(*namen):
    wert = 0
    for n in namen:
        wert |= P[n]
    return wert


# Grundrechte für @everyone (keine Einladungen, kein @everyone-Ping)
BASIS = perms("VIEW", "SEND", "HISTORY", "REACT", "EMBED", "ATTACH", "EXT_EMOJI", "EXT_STICKERS",
              "CONNECT", "SPEAK", "VAD", "STREAM", "APP_COMMANDS", "PUBLIC_THREADS", "THREAD_SEND",
              "CHANGE_NICK", "ACTIVITIES", "SOUNDBOARD", "VOICE_MSG", "POLLS")

# Rollen von oben (höchste) nach unten
ROLLEN = [
    {"name": "Gildenmeister", "farbe": 0xE6B33C, "anzeigen": True, "rechte": perms("ADMIN")},
    {"name": "Offizier", "farbe": 0xC0392B, "anzeigen": True,
     "rechte": perms("KICK", "BAN", "MANAGE_MESSAGES", "MANAGE_NICKS", "MOVE", "MUTE", "DEAFEN",
                     "MANAGE_THREADS", "TIMEOUT", "AUDIT_LOG", "MANAGE_EVENTS", "CREATE_EVENTS",
                     "MENTION_EVERYONE", "PRIORITY_SPEAKER", "INVITE", "PRIVATE_THREADS")},
    {"name": "Raidleiter", "farbe": 0xE67E22, "anzeigen": True,
     "rechte": perms("MOVE", "MUTE", "PRIORITY_SPEAKER", "MENTION_EVERYONE", "CREATE_EVENTS",
                     "MANAGE_EVENTS", "INVITE")},
    {"name": "Class-Leader", "farbe": 0x1ABC9C, "anzeigen": True, "rechte": perms("INVITE")},
    {"name": "Raider", "farbe": 0x3498DB, "anzeigen": True, "rechte": perms("INVITE")},
    {"name": "Mitglied", "farbe": 0x2ECC71, "anzeigen": True, "rechte": perms("INVITE")},
    {"name": "Trial", "farbe": 0x95A5A6, "anzeigen": True, "rechte": 0},
    # Neu in der Gilde (im Spiel eingeladen), Probezeit bis zur Beförderung zum Mitglied
    {"name": "Hatchling", "farbe": 0xA6D67E, "anzeigen": True, "rechte": 0},
    {"name": "Gast", "farbe": 0x607D8B, "anzeigen": True, "rechte": 0},
    # Spielrollen
    {"name": "🛡️ Tank", "farbe": 0, "anzeigen": False, "rechte": 0},
    {"name": "💚 Heiler", "farbe": 0, "anzeigen": False, "rechte": 0},
    {"name": "⚔️ Schaden", "farbe": 0, "anzeigen": False, "rechte": 0},
    # Klassen, Farben wie CLASS_COLORS in der Web-App
    {"name": "Krieger", "farbe": 0xC79C6E, "anzeigen": False, "rechte": 0},
    {"name": "Paladin", "farbe": 0xF58CBA, "anzeigen": False, "rechte": 0},
    {"name": "Jäger", "farbe": 0xABD473, "anzeigen": False, "rechte": 0},
    {"name": "Schurke", "farbe": 0xFFF569, "anzeigen": False, "rechte": 0},
    {"name": "Priester", "farbe": 0xF0EBE0, "anzeigen": False, "rechte": 0},
    {"name": "Schamane", "farbe": 0x2459FF, "anzeigen": False, "rechte": 0},
    {"name": "Magier", "farbe": 0x69CCF0, "anzeigen": False, "rechte": 0},
    {"name": "Hexenmeister", "farbe": 0x9482C9, "anzeigen": False, "rechte": 0},
    {"name": "Druide", "farbe": 0xFF7D0A, "anzeigen": False, "rechte": 0},
    # Ohne Rechte und unsichtbar – nur als Kennzeichen für externe Dienste; jedes Mitglied hat sie
    {"name": "Beta-Tester", "farbe": 0, "anzeigen": False, "rechte": 0},
]

# Wer darf was sehen / schreiben
GRUPPEN = {
    "alle": None,
    "gast": ["Gast", "Hatchling", "Trial", "Mitglied", "Raider", "Raidleiter", "Offizier", "Gildenmeister"],
    "mitglied": ["Hatchling", "Trial", "Mitglied", "Raider", "Raidleiter", "Offizier", "Gildenmeister"],
    "raid": ["Raidleiter", "Offizier", "Gildenmeister"],
    "offizier": ["Offizier", "Gildenmeister"],
    # Class-Leader sehen ihren Kanal im Offiziersbereich, sonst nichts davon
    "classleader": ["Class-Leader", "Offizier", "Gildenmeister"],
    # Spielrollen-Kanäle: nur mit der jeweiligen Rolle sichtbar
    "tank": ["🛡️ Tank"],
    "heiler": ["💚 Heiler"],
    # Raid-Kanäle: Raidkader, Trials zum Reinschnuppern und die Leitung (ohne einfache Mitglieder)
    "raidkader": ["Trial", "Raider", "Raidleiter", "Offizier", "Gildenmeister"],
    "gildenmeister": ["Gildenmeister"],
}

# Kanäle ohne Kategorie, die bleiben und nie aufgeräumt werden (von Hand bzw. für externe Dienste angelegt)
AUSSERHALB = {"📈│blackwater-terminal"}

# Ein Kanal pro Klasse, nur mit der gleichnamigen Klassenrolle sichtbar (Rollen siehe ROLLEN)
KLASSEN_KANAELE = [
    ("Krieger", "🪓│krieger"), ("Paladin", "🔨│paladin"), ("Jäger", "🏹│jäger"),
    ("Schurke", "🗡️│schurke"), ("Priester", "✨│priester"), ("Schamane", "⚡│schamane"),
    ("Magier", "🔮│magier"), ("Hexenmeister", "😈│hexenmeister"), ("Druide", "🐻│druide"),
]
for _klasse, _ in KLASSEN_KANAELE:
    GRUPPEN[_klasse] = [_klasse]

# sicht = wer die Kategorie sieht; schreiben = nur diese Gruppe darf schreiben (sonst alle Sichtbaren)
STRUKTUR = [
    # Neue Leute ohne Rang sehen: willkommen, regeln, ankündigungen, patchnotes, die Bewerbung und die
    # Taverne (für Bewerbungsgespräche). Alles andere erst ab Gast bzw. Trial.
    {"name": "📜 INFORMATION", "sicht": "gast", "schreiben": "offizier", "kanaele": [
        {"name": "👋│willkommen", "thema": "Herzlich willkommen! Lies dich hier kurz ein.", "text": "willkommen", "sicht": "alle"},
        {"name": "📜│regeln", "thema": "Die Regeln unserer Gemeinschaft – bitte lesen.", "text": "regeln", "sicht": "alle"},
        {"name": "📢│ankündigungen", "thema": "Wichtige Neuigkeiten der Gildenleitung.", "sicht": "alle"},
        {"name": "🎭│rollen", "thema": "Ränge und Rollen im Überblick.", "text": "rollen"},
        {"name": "📰│patchnotes", "thema": "Updates und Änderungen am Spiel.", "sicht": "alle"},
    ]},
    {"name": "📝 BEWERBUNG", "sicht": "alle", "kanaele": [
        {"name": "📋│bewerbung-info", "thema": "So bewirbst du dich für unseren Raidkader.", "schreiben": "offizier", "text": "bewerbung"},
        {"name": "📨│bewerbung-starten", "thema": "Raid-Bewerbung: Klick auf den Button, um sie zu starten.", "schreiben": "offizier"},
    ]},
    {"name": "💬 COMMUNITY", "sicht": "gast", "kanaele": [
        {"name": "💬│allgemein", "thema": "Quatschen über alles rund um die Gilde."},
        {"name": "😂│memes-screenshots", "thema": "Humor erwünscht – im Rahmen der Regeln."},
        {"name": "🔗│links-und-guides", "thema": "Nützliche Seiten, Addons und Guides."},
    ]},
    {"name": "⚔️ GILDE", "sicht": "mitglied", "kanaele": [
        {"name": "📌│gilden-infos", "thema": "Feste Infos: Raidzeiten, Bank, Ansprechpartner.", "schreiben": "offizier"},
        {"name": "📅│raid-ankündigungen", "thema": "Wichtige Infos der Raidleitung.", "schreiben": "raid"},
        {"name": "🗓️│raid-planung", "thema": "Raidtermine mit Anmeldung per Button und Absprachen rund um Raids."},
        {"name": "🤝│gruppensuche", "thema": "Mitspieler für Dungeons, Quests und mehr finden."},
    ]},
    {"name": "🩸 PVP", "sicht": "mitglied", "kanaele": [
        {"name": "⚔️│pvp-treffpunkt", "thema": "Schlachtfelder, World-PvP und Angriffe auf feindliche Städte."},
        {"name": "🚨│hilferufe", "thema": "Wirst du gegankt? Ort posten – wer kann, kommt helfen!"},
        # Steckbriefe postet nur Marin (kopfgeld.py); Sichtungen und Kill-Screenshots kommen in die Threads
        {"name": "💰│kopfgeld", "thema": "Kopfgeld auf Spieler der Allianz aussetzen – Kill per Screenshot melden.",
         "schreiben": "offizier", "threads": "mitglied"},
        {"name": "⚔️ Schlachtfeld 1", "typ": "voice"},
        {"name": "⚔️ Schlachtfeld 2", "typ": "voice"},
        {"name": "🔥 World-PvP", "typ": "voice"},
    ]},
    {"name": "🐉 RAID", "sicht": "raidkader", "kanaele": [
        {"name": "🐉 Raid 1", "typ": "voice"},
        {"name": "🐉 Raid 2", "typ": "voice"},
        {"name": "🎤 Raidleitung", "typ": "voice", "sicht": "raid"},
    ]},
    # Jeder Kanal ist nur mit der passenden Rolle sichtbar; die Kategorie selbst sehen Mitglieder,
    # Discord blendet sie aber aus, solange man keinen der Kanäle darin sehen kann.
    {"name": "🧙 KLASSEN & ROLLEN", "sicht": "mitglied", "kanaele": [
        {"name": "🛡️│tanks", "thema": "Austausch unter Tanks: Ausrüstung, Taktiken, Absprachen.", "sicht": "tank"},
        {"name": "💚│heiler", "thema": "Austausch unter Heilern: Ausrüstung, Heilzuteilung, Absprachen.",
         "sicht": "heiler"},
    ] + [
        {"name": kanal, "thema": f"Alles rund um die Klasse {klasse}: Skillung, Rotation, Ausrüstung.",
         "sicht": klasse}
        for klasse, kanal in KLASSEN_KANAELE
    ]},
    {"name": "🔊 SPRACHKANÄLE", "sicht": "gast", "kanaele": [
        {"name": "🍺 Taverne", "typ": "voice", "sicht": "alle"},
        {"name": "🍺 Taverne 2", "typ": "voice"},
        {"name": "🍺 Taverne 3", "typ": "voice"},
        {"name": "🗡️ Dungeon 1", "typ": "voice", "limit": 5},
        {"name": "🗡️ Dungeon 2", "typ": "voice", "limit": 5},
        {"name": "💤 AFK", "typ": "voice", "afk": True},
    ]},
    # Gruppen mit Leuten außerhalb der Gilde: ohne Rang sichtbar und nutzbar
    {"name": "🎲 PUG", "sicht": "alle", "kanaele": [
        {"name": "📋│pug-planer", "thema": "Gruppen mit Spielern außerhalb der Gilde planen: Was, wann, "
                                         "welche Rollen fehlen noch?"},
        {"name": "🎲 PUG-Gruppe", "typ": "voice"},
    ]},
    {"name": "🛡️ OFFIZIERE", "sicht": "offizier", "kanaele": [
        {"name": "🛡️│offiziers-chat", "thema": "Interne Absprachen der Gildenleitung."},
        {"name": "📂│bewerbungen-intern", "thema": "Besprechung eingegangener Bewerbungen."},
        {"name": "📈│raid-auswertung", "thema": "Logs, Teilnahme, Verbesserungen."},
        {"name": "🎓│class-leader", "thema": "Absprachen der Class-Leader mit der Gildenleitung.",
         "sicht": "classleader"},
        {"name": "🧾│mod-log", "thema": "Automatisches Protokoll des Bots: Beitritte, Rollen, Änderungen.",
         "sicht": "gildenmeister"},
        {"name": "🛡️ Offiziersrat", "typ": "voice"},
    ]},
    # Hier legt bot.py die privaten Bewerbungskanäle an; deren Kanäle räumt dieses Skript nie auf
    {"name": "📨 TICKETS", "sicht": "offizier", "dynamisch": True, "kanaele": []},
]

# ============================== INFOTEXTE ==============================


def infotexte(gilde, k, r):
    """k = Kanal-ID nach Kanalname, r = Rollen-ID nach Rollenname."""
    def kanal(name):
        return f"<#{k[name]}>" if name in k else f"#{name}"

    def rolle(name):
        return f"<@&{r[name]}>" if name in r else f"@{name}"

    return {
        "willkommen": {
            "title": f"⚔️ Willkommen bei {gilde}!",
            "description": (
                f"Schön, dass du da bist! Wir sind **{gilde}**, eine Horde-Gilde in **World of Warcraft Forever** "
                "(PvP-EU).\n\n"
                "**In die Gilde** – Du bist im Spiel schon bei uns oder möchtest dazu? Sprich einfach einen von uns "
                f"im Spiel an. Hier im Discord gibt dir ein {rolle('Offizier')} dann den Rang {rolle('Hatchling')} "
                "(Neuzugang), und der Rest des Servers öffnet sich. Eine Bewerbung brauchst du dafür nicht. "
                f"Nach etwa zwei Wochen wirst du {rolle('Mitglied')}.\n\n"
                f"**In den Raid** – Für unseren Raidkader bewirbst du dich in {kanal('📨│bewerbung-starten')}. "
                f"Wie das abläuft, steht in {kanal('📋│bewerbung-info')}.\n\n"
                f"Lies bitte auch kurz die {kanal('📜│regeln')}. Dauert es zu lange? "
                "Schreib einfach einem Offizier eine Direktnachricht."
            ),
        },
        "regeln": {
            "title": "📜 Unsere Regeln",
            "description": (
                "**1. Respekt** – Wir gehen freundlich miteinander um. Beleidigungen, Rassismus, Sexismus und "
                "Hetze haben hier keinen Platz.\n\n"
                "**2. Kein Spam & keine Werbung** – Keine Fremdwerbung, kein Flooding, keine Kettenbriefe.\n\n"
                "**3. Passende Kanäle** – Bitte nutze die Kanäle für ihr jeweiliges Thema.\n\n"
                "**4. Kein NSFW** – Anstößige oder verstörende Inhalte sind verboten.\n\n"
                "**5. Verbindlichkeit** – Raid-Anmeldungen sind verbindlich. Wenn du absagen musst, sag rechtzeitig Bescheid.\n\n"
                f"**6. Loot** – Es gelten die Loot-Regeln der Gildenleitung (siehe {kanal('📌│gilden-infos')}). "
                "Loot-Diskussionen gehören nicht in den Raid.\n\n"
                f"**7. Leitung** – Anweisungen von {rolle('Offizier')} und {rolle('Raidleiter')} sind zu folgen. "
                "Kritik gerne sachlich per Direktnachricht.\n\n"
                "**8. Interna bleiben intern** – Gildeninterne Informationen werden nicht nach außen getragen.\n\n"
                "Es gelten außerdem die Discord-Richtlinien und die Regeln des Spiels. "
                "Verstöße können zu Verwarnung, Timeout oder Ausschluss führen."
            ),
        },
        "rollen": {
            "title": "🎭 Ränge & Rollen",
            "description": (
                f"{rolle('Gildenmeister')} – Leitung der Gilde\n"
                f"{rolle('Offizier')} – Organisation, Bewerbungen und Moderation\n"
                f"{rolle('Raidleiter')} – Planung und Leitung der Raids\n"
                f"{rolle('Class-Leader')} – Ansprechpartner für eine Klasse\n"
                f"{rolle('Raider')} – Fester Bestandteil des Raidkaders\n"
                f"{rolle('Trial')} – Raid-Probezeit nach erfolgreicher Bewerbung\n"
                f"{rolle('Mitglied')} – In der Gilde, aber (noch) nicht im Raidkader\n"
                f"{rolle('Hatchling')} – Neu in der Gilde, Probezeit von etwa zwei Wochen\n"
                f"{rolle('Gast')} – Freunde und Besucher der Gilde\n\n"
                "**Vom Mitglied zum Raider**\n"
                f"Wer mit uns raiden möchte, bewirbt sich in {kanal('📨│bewerbung-starten')}. Nach einem kurzen "
                f"Gespräch startest du als {rolle('Trial')}, nach der Probezeit wirst du {rolle('Raider')}.\n\n"
                "**Spielrolle & Klasse**\n"
                "Teile einem Offizier deine Klasse und Rolle (Tank, Heiler, Schaden) mit – "
                "du bekommst dann die passenden Rollen. So sehen alle auf einen Blick, wer was spielt.\n"
                "Mit deiner Klassenrolle (und als Tank oder Heiler) öffnet sich der passende Kanal "
                f"in **🧙 KLASSEN & ROLLEN**, z. B. {kanal('🪓│krieger')} oder {kanal('🛡️│tanks')}."
            ),
        },
        "bewerbung": {
            "title": "📋 Bewerbung für den Raidkader",
            "description": (
                "**In die Gilde kommst du ohne Bewerbung** – sprich einfach einen von uns im Spiel an.\n\n"
                f"Die Bewerbung ist für alle, die **mit uns raiden** möchten. Klick in {kanal('📨│bewerbung-starten')} "
                "auf **Bewerbung starten** und füll das kurze Formular aus. Wir fragen nach:\n\n"
                "• Charaktername, Klasse und Skillung\n"
                "• Rolle (Tank / Heiler / Schaden)\n"
                "• Spielerfahrung\n"
                "• Wann du Zeit hast\n"
                "• Ein paar Worte über dich\n\n"
                "Danach bekommst du einen **privaten Kanal**, den nur du und unsere Offiziere sehen. "
                "Gerne auch zu einem kurzen Gespräch in **🍺 Taverne**. "
                f"Nach der Aufnahme startest du als {rolle('Trial')} im Raidkader."
            ),
        },
    }

# ============================== TECHNIK ==============================

API = "https://discord.com/api/v10"
HIER = Path(__file__).resolve().parent
PROBELAUF = "--probelauf" in sys.argv
AUFRAEUMEN = "--aufraeumen" in sys.argv
NUR_BOOST = "--boost" in sys.argv
TOKEN = ""
_fake_id = 0


def env_lesen():
    werte = {}
    datei = HIER / ".env"
    if not datei.exists():
        sys.exit("Datei .env fehlt.")
    for zeile in datei.read_text(encoding="utf-8").splitlines():
        if "=" in zeile and not zeile.strip().startswith("#"):
            key, _, val = zeile.partition("=")
            werte[key.strip()] = val.strip().strip('"').strip("'")
    return werte


def api(methode, pfad, daten=None, optional=False):
    """optional=True: bei einem Discord-Fehler nur warnen und None zurückgeben statt abzubrechen."""
    global _fake_id
    if PROBELAUF and methode != "GET":
        _fake_id += 1
        return {"id": f"neu{_fake_id}"}
    body = json.dumps(daten).encode() if daten is not None else None
    req = urllib.request.Request(API + pfad, data=body, method=methode, headers={
        "Authorization": f"Bot {TOKEN}",
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (gilden-setup, 1.0)",
        "X-Audit-Log-Reason": "Gilden-Einrichtung",
    })
    for _ in range(6):
        try:
            with urllib.request.urlopen(req) as antwort:
                text = antwort.read()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            inhalt = e.read().decode(errors="replace")
            if e.code == 429:
                time.sleep(json.loads(inhalt).get("retry_after", 1) + 0.2)
                continue
            if e.code == 401:
                sys.exit("Token ungültig. Bitte in .env prüfen (ggf. im Developer Portal neu erzeugen).")
            if optional:
                print(f"  ! Discord-Fehler {e.code} bei {methode} {pfad} – übersprungen")
                return None
            sys.exit(f"Discord-Fehler {e.code} bei {methode} {pfad}:\n{inhalt}")
    sys.exit(f"Zu viele Rate-Limits bei {methode} {pfad}")


def overwrites(guild_id, rollen_ids, sicht, schreiben, threads=None):
    """threads: Gruppe, die trotz Schreibsperre in vorhandenen Threads schreiben darf."""
    ow = {guild_id: [0, 0]}  # id -> [allow, deny]

    def setze(rid, allow=0, deny=0):
        eintrag = ow.setdefault(rid, [0, 0])
        eintrag[0] |= allow
        eintrag[1] |= deny

    if GRUPPEN[sicht]:
        setze(guild_id, deny=P["VIEW"])
        for name in GRUPPEN[sicht]:
            setze(rollen_ids[name], allow=P["VIEW"])
    if schreiben:
        schreib_bits = perms("SEND", "PUBLIC_THREADS", "PRIVATE_THREADS", "THREAD_SEND")
        setze(guild_id, deny=schreib_bits)
        for name in GRUPPEN[schreiben]:
            setze(rollen_ids[name], allow=schreib_bits)
    if threads:
        for name in GRUPPEN[threads]:
            setze(rollen_ids[name], allow=P["THREAD_SEND"])
    return [{"id": rid, "type": 0, "allow": str(a), "deny": str(d)} for rid, (a, d) in ow.items()]


def rechte_abgleichen(kanal, soll, einzug):
    """Setzt die Berechtigungen eines vorhandenen Kanals, falls sie von der Struktur abweichen."""
    def norm(liste):
        return {(o["id"], int(o["allow"]), int(o["deny"])) for o in liste
                if int(o["allow"]) or int(o["deny"])}

    if norm(kanal.get("permission_overwrites", [])) == norm(soll):
        print(f"{einzug}= {kanal['name']} (existiert)")
        return
    api("PATCH", f"/channels/{kanal['id']}", {"permission_overwrites": soll})
    print(f"{einzug}~ {kanal['name']} (Sichtbarkeit/Rechte angepasst)")


def rollen_sortieren(gid, rollen_ids):
    """Bringt die Rollen in die Reihenfolge von ROLLEN (oberste zuerst).

    Discord legt jede neue Rolle ganz unten an (direkt über @everyone). Deshalb stellt das Skript die
    Reihenfolge danach ausdrücklich her. Rollen, die nicht in ROLLEN stehen (z. B. die Bot-Rolle),
    bleiben, wo sie sind; unsere Rollen bekommen die Positionen direkt über @everyone.
    """
    if PROBELAUF and any(str(i).startswith("neu") for i in rollen_ids.values()):
        print("  ~ Reihenfolge wird nach dem Anlegen geprüft")
        return
    aktuell = {r["id"]: r["position"] for r in api("GET", f"/guilds/{gid}/roles")}
    eigene = [rollen_ids[r["name"]] for r in ROLLEN]                # oben -> unten
    ist = sorted(eigene, key=lambda rid: -aktuell.get(rid, 0))
    if ist == eigene:
        print("  = Reihenfolge (stimmt)")
        return
    soll = [{"id": rid, "position": len(eigene) - i} for i, rid in enumerate(eigene)]
    if PROBELAUF:
        print("  ~ Reihenfolge würde korrigiert: " + " > ".join(r["name"] for r in ROLLEN[:8]) + " > …")
        return
    if api("PATCH", f"/guilds/{gid}/roles", soll, optional=True) is not None:
        print("  ↕ Reihenfolge korrigiert: " + " > ".join(r["name"] for r in ROLLEN[:8]) + " > …")
    else:
        print("  ! Reihenfolge konnte nicht gesetzt werden – die Bot-Rolle muss ganz oben stehen")


def bild(pfad):
    datei = HIER / pfad
    art = "jpeg" if datei.suffix.lower() in (".jpg", ".jpeg") else "png"
    return f"data:image/{art};base64," + base64.b64encode(datei.read_bytes()).decode()


def boost_vorteile(gid):
    """Banner, Einladungsbild, Rollen-Icons, Emojis und Sprachqualität, soweit die Boost-Stufe sie erlaubt."""
    guild = api("GET", f"/guilds/{gid}")
    f = set(guild.get("features", []))
    stufe = guild.get("premium_tier", 0)
    print(f"\nBoost-Vorteile (Stufe {stufe}, {guild.get('premium_subscription_count', 0)} Boosts):")

    bilder = {}
    if SERVER_BANNER and "BANNER" in f:
        bilder["banner"] = bild(SERVER_BANNER)
    if EINLADUNG_BILD and "INVITE_SPLASH" in f:
        bilder["splash"] = bild(EINLADUNG_BILD)
    if bilder:
        api("PATCH", f"/guilds/{gid}", bilder)
        namen = {"banner": "Server-Banner", "splash": "Einladungsbild"}
        print("  ~ " + " und ".join(namen[k] for k in bilder) + " gesetzt")

    if ROLLEN_ICONS and "ROLE_ICONS" in f:
        for r in api("GET", f"/guilds/{gid}/roles"):
            soll = ROLLEN_ICONS.get(r["name"])
            if soll and (r.get("unicode_emoji") != soll or r.get("icon")):
                api("PATCH", f"/guilds/{gid}/roles/{r['id']}", {"unicode_emoji": soll, "icon": None}, optional=True)
                print(f"  ~ {soll} {r['name']}")

    vorhandene = {e["name"] for e in api("GET", f"/guilds/{gid}/emojis")}
    for name, pfad in EMOJIS.items():
        if name not in vorhandene:
            api("POST", f"/guilds/{gid}/emojis", {"name": name, "image": bild(pfad)}, optional=True)
            print(f"  + Emoji :{name}:")

    erlaubt = {0: 96000, 1: 128000, 2: 256000}.get(stufe, 384000)
    afk = guild.get("afk_channel_id")
    for c in api("GET", f"/guilds/{gid}/channels"):
        if c["type"] != 2:
            continue
        soll = min(AFK_QUALITAET if c["id"] == afk else SPRACHQUALITAET, erlaubt)
        if c.get("bitrate") != soll:
            api("PATCH", f"/channels/{c['id']}", {"bitrate": soll}, optional=True)
            print(f"  ~ 🔊 {c['name']}: {c.get('bitrate', 0) // 1000} → {soll // 1000} kbps")


def main():
    global TOKEN
    env = env_lesen()
    TOKEN = env.get("DISCORD_TOKEN", "")
    if not TOKEN:
        sys.exit("In .env fehlt DISCORD_TOKEN.")

    guilds = api("GET", "/users/@me/guilds")
    if env.get("GUILD_ID"):
        guild = next((g for g in guilds if g["id"] == env["GUILD_ID"]), None)
        if not guild:
            sys.exit("Der Bot ist nicht auf dem Server mit dieser GUILD_ID.")
    elif len(guilds) == 1:
        guild = guilds[0]
    else:
        sys.exit(f"Der Bot ist auf {len(guilds)} Servern. Bitte GUILD_ID in .env eintragen.")
    gid = guild["id"]
    gilde = GILDENNAME or guild["name"]
    print(f"{'PROBELAUF – es wird nichts geändert' if PROBELAUF else 'Einrichtung'} für Server: {guild['name']}\n")
    if NUR_BOOST:
        boost_vorteile(gid)
        print("\nFertig." if not PROBELAUF else "\nProbelauf beendet – nichts wurde geändert.")
        return

    # Rollen: von unten nach oben anlegen, damit die oberste zuletzt (= ganz oben) landet
    vorhandene_rollen = {r["name"]: r["id"] for r in api("GET", f"/guilds/{gid}/roles")}
    rollen_ids = {}
    print("Rollen:")
    for rolle in reversed(ROLLEN):
        if rolle["name"] in vorhandene_rollen:
            rollen_ids[rolle["name"]] = vorhandene_rollen[rolle["name"]]
            print(f"  = {rolle['name']} (existiert)")
            continue
        neu = api("POST", f"/guilds/{gid}/roles", {
            "name": rolle["name"], "color": rolle["farbe"], "hoist": rolle["anzeigen"],
            "mentionable": rolle["anzeigen"], "permissions": str(rolle["rechte"]),
        })
        rollen_ids[rolle["name"]] = neu["id"]
        print(f"  + {rolle['name']}")
    rollen_sortieren(gid, rollen_ids)
    print("  ~ @everyone: Grundrechte angepasst (keine Einladungen, kein @everyone-Ping)")
    api("PATCH", f"/guilds/{gid}/roles/{gid}", {"permissions": str(BASIS)})

    # Kanäle
    vorhanden = api("GET", f"/guilds/{gid}/channels")
    kanal_ids, neue_kanaele, afk_id, behalten = {}, set(), None, set()
    print("\nKanäle:")
    for kat in STRUKTUR:
        kat_ow = overwrites(gid, rollen_ids, kat["sicht"], kat.get("schreiben"))
        treffer = next((c for c in vorhanden if c["type"] == 4 and c["name"] == kat["name"]), None)
        if treffer:
            kat_id = treffer["id"]
            rechte_abgleichen(treffer, kat_ow, "  ")
        else:
            kat_id = api("POST", f"/guilds/{gid}/channels",
                         {"name": kat["name"], "type": 4, "permission_overwrites": kat_ow})["id"]
            print(f"  + {kat['name']}")
        behalten.add(kat_id)
        if kat.get("dynamisch"):
            behalten.update(c["id"] for c in vorhanden if c.get("parent_id") == kat_id)

        for k in kat["kanaele"]:
            voice = k.get("typ") == "voice"
            treffer = next((c for c in vorhanden if c.get("parent_id") == kat_id and c["name"] == k["name"]), None)
            k_ow = overwrites(gid, rollen_ids, k.get("sicht", kat["sicht"]), k.get("schreiben", kat.get("schreiben")),
                              k.get("threads"))
            if treffer:
                cid = treffer["id"]
                rechte_abgleichen(treffer, k_ow, "      ")
            else:
                daten = {"name": k["name"], "type": 2 if voice else 0, "parent_id": kat_id,
                         "permission_overwrites": k_ow}
                if voice:
                    daten["user_limit"] = k.get("limit", 0)
                else:
                    daten["topic"] = k.get("thema", "")
                    daten["rate_limit_per_user"] = k.get("slowmode", 0)
                cid = api("POST", f"/guilds/{gid}/channels", daten)["id"]
                neue_kanaele.add(k["name"])
                print(f"      + {'🔊' if voice else '#'} {k['name']}")
            kanal_ids[k["name"]] = cid
            behalten.add(cid)
            if k.get("afk"):
                afk_id = cid

    # Alte Kanäle (z. B. Discord-Standardkanäle)
    alte = [c for c in vorhanden if c["id"] not in behalten and c["name"] not in AUSSERHALB]
    if alte:
        print("\nKanäle, die nicht zur Struktur gehören:")
        for c in alte:
            if AUFRAEUMEN:
                api("DELETE", f"/channels/{c['id']}")
                print(f"  - {c['name']} (gelöscht)")
            else:
                print(f"  ? {c['name']} (bleibt; mit --aufraeumen löschen)")

    # Server-Einstellungen
    einstellungen = {
        "verification_level": 1,            # E-Mail muss bestätigt sein
        "default_message_notifications": 1,  # nur Erwähnungen
        "explicit_content_filter": 2,        # Medien aller Mitglieder prüfen
        "afk_timeout": 900,
        "system_channel_id": kanal_ids["👋│willkommen"],
    }
    if afk_id:
        einstellungen["afk_channel_id"] = afk_id
    if GILDENNAME:
        einstellungen["name"] = GILDENNAME
    icon = Path(__file__).parent / SERVER_ICON if SERVER_ICON else None
    if icon and icon.exists():
        einstellungen["icon"] = "data:image/png;base64," + base64.b64encode(icon.read_bytes()).decode()
    api("PATCH", f"/guilds/{gid}", einstellungen)
    print("\nServer-Einstellungen: Name, Icon, Verifizierung, Benachrichtigungen, Inhaltsfilter, AFK-Kanal gesetzt.")
    boost_vorteile(gid)

    # Infotexte posten bzw. die eigene, bereits gepostete Nachricht aktualisieren
    texte = infotexte(gilde, kanal_ids, rollen_ids)
    bot_id = api("GET", "/users/@me")["id"]
    print("\nInfotexte:")
    for kat in STRUKTUR:
        for k in kat["kanaele"]:
            if not k.get("text"):
                continue
            cid = kanal_ids[k["name"]]
            embed = dict(texte[k["text"]], color=AKZENTFARBE)
            alt = None
            if k["name"] not in neue_kanaele:
                alt = next((m for m in api("GET", f"/channels/{cid}/messages?limit=50")
                            if m["author"]["id"] == bot_id and m.get("embeds")), None)
            if alt is None:
                api("POST", f"/channels/{cid}/messages", {"embeds": [embed]})
            elif all(alt["embeds"][0].get(f) == embed[f] for f in ("title", "description", "color")):
                print(f"  = {k['name']} (unverändert)")
                continue
            else:
                api("PATCH", f"/channels/{cid}/messages/{alt['id']}", {"embeds": [embed]})
                print(f"  ✎ {k['name']} (aktualisiert)")
                continue
                print(f"  ✉ {k['name']}")

    print("\nFertig." if not PROBELAUF else "\nProbelauf beendet – nichts wurde geändert.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
