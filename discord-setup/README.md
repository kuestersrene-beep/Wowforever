# Discord-Server der Gilde

Zwei Teile:

- **`server_einrichten.py`** – einmalig bzw. bei Änderungen ausführen. Legt Rollen, Kategorien,
  Kanäle, Berechtigungen und Infotexte an und gleicht vorhandene ab.
  `python server_einrichten.py --probelauf` zeigt vorher, was passieren würde.
- **`bot.py`** – läuft dauerhaft als Docker-Container (`discord-bot` in `docker-compose.yml`):
  - postet offizielle Blizzard-Blueposts zu WoW Forever (DE + US) alle 10 Minuten in `📰│patchnotes`
  - Bewerbungs-Tickets: Button in `📨│bewerbung-starten` → Formular → privater Kanal in `📨 TICKETS`.
    Offiziere können dort per Button als Trial aufnehmen oder schließen; beim Schließen
    landet ein Protokoll in `📂│bewerbungen-intern`.
  - Raid-Anmeldung (`raid.py`) gemeinsam mit der Gilden-Website, siehe unten.
  - Protokoll (`modlog.py`) in `🧾│mod-log`, siehe unten.
  - Rollen-Sync mit der Website (`rollensync.py`), siehe unten.
  - Willkommens-Nachricht per DM bis zum Release (`willkommen.py`), siehe unten.
  - Hinweis-Liste im Mod-Log, wer die Umfrage ausgefüllt hat, aber noch nicht im Server ist
    (`einladung.py`), siehe unten.
  - Kopfgeld-Brett in `💰│kopfgeld` (`kopfgeld.py`), siehe unten.

## Voraussetzungen im Discord Developer Portal

Unter **Bot** → *Privileged Gateway Intents* einschalten:
- **Message Content Intent** (für das Ticket-Protokoll)
- **Server Members Intent** (für `/raid fehlende` und das Protokoll: Beitritte, Rollen)

Damit das Protokoll auch zeigt, **wer** etwas geändert hat, braucht die Bot-Rolle auf dem Server das
Recht **Audit-Log anzeigen** (Servereinstellungen → Rollen → Rolle des Bots).

## Auf dem Server starten

```bash
cd wowforever
git pull
cat > discord-setup/.env << 'EOF'
DISCORD_TOKEN=dein-bot-token
# Für die Raid-Anmeldung (dieselben Werte wie in der .env der Website):
SUPABASE_URL=https://xxxxxxxxxxxx.supabase.co
SUPABASE_SERVICE_ROLE_KEY=dein-service-role-key
# Optional: Link zur Website in der Raid-Nachricht und der Willkommens-Nachricht
SITE_URL=https://deine-id.duckdns.org
# Optional: Bis zu diesem Tag bekommen neue Mitglieder die Willkommens-DM (Standard 2026-11-05)
RELEASE_DATUM=2026-11-05
# Optional: Zielkanal für die Fraktions-Entscheidung (Kanal-ID, Rechtsklick auf den Kanal ->
# "ID kopieren" - braucht den Entwicklermodus unter Discord-Einstellungen -> Erweitert).
# Ohne diese Angabe wird standardmäßig in 📢│ankündigungen gepostet.
FRAKTION_KANAL_ID=1563978707381653504
# Optional: Zielkanal für Kurzabstimmungen per Discord-Button. Ohne diese Angabe
# standardmäßig ebenfalls in 📢│ankündigungen.
KURZABSTIMMUNG_KANAL_ID=1563978707381653504
EOF
docker compose up -d --build discord-bot
docker compose logs -f discord-bot
```

Die bereits geposteten Blueposts merkt sich der Bot in `discord-setup/data/`.
Es darf immer nur **eine** Instanz des Bots laufen.

## Raid-Anmeldung (`raid.py`)

Ein Raid ist auf der Website (**Termine & Raids**) und im Discord **derselbe Termin** mit denselben
Anmeldungen. Voraussetzung: `supabase/schema.sql` ist eingespielt und `SUPABASE_URL` sowie
`SUPABASE_SERVICE_ROLE_KEY` stehen in `discord-setup/.env`. Fehlen sie, läuft der Bot ohne Raid-Teil.

**Für alle** – an der Raid-Nachricht in `🗓️│raid-planung`:

| Button | Wirkung |
|---|---|
| 🛡️ Tank · 💚 Heiler · ⚔️ DD | Anmelden bzw. Rolle wechseln. Wer auf der Website einen Charakter mit dieser Rolle hat, wird mit ihm angemeldet (Main bevorzugt); alle anderen wählen beim ersten Mal ihre Klasse. |
| ❔ Vorläufig | Bestehende Anmeldung auf „vorläufig“ setzen |
| ✖️ Abmelden | Absagen – geht auch ohne vorherige Anmeldung |
| 🔄 Klasse & Skillung | Klasse und Skillung ändern. Wer mit einem Website-Charakter angemeldet ist, ändert hier dessen Skillung (gilt auch auf der Website). |

Die Nachricht zeigt oben Datum, Beginn und die Zahlen je Rolle, darunter die Tanks und alle anderen nach
Klasse (💚 heilt, ⚔️ macht Schaden) mit ihrer Skillung, ✅ bestätigt / 🪑 Bank (aus der Aufstellung auf der Website), Vorläufige und
Abgemeldete. Die Klassen-Icons aus `emojis/` (WoW-Klassen-Icons, © Blizzard Entertainment) lädt der Bot
beim ersten Start selbst als App-Emojis hoch. Zur Startzeit schließt die Anmeldung automatisch,
60 Minuten vorher erinnert der Bot alle Angemeldeten.

**Für Raidleiter, Offiziere und Gildenmeister:**

| Befehl | Wirkung |
|---|---|
| `/raid neu [wochen]` | Formular für einen neuen Raid (Titel, Beginn `TT.MM.JJJJ HH:MM`, Instanz, Plätze, Beschreibung); `wochen` legt eine wöchentliche Serie an |
| `/raid fehlende <termin> [erwaehnen]` | Alle mit der Rolle *Raider*, die sich noch nicht gemeldet haben; auf Wunsch im Raid-Kanal erwähnt |
| `/raid schliessen <termin>` / `/raid oeffnen <termin>` | Anmeldung vorzeitig schließen bzw. wieder öffnen |
| `/raid absagen <termin>` | Termin löschen; die Nachricht wird als abgesagt markiert |

Auf der Website angelegte Termine postet der Bot innerhalb einer Minute automatisch; Änderungen auf der
Website (Anmeldungen, Aufstellung, Bearbeiten, Löschen) erscheinen ebenso schnell im Discord.

## Klassen- und Rollenkanäle

`server_einrichten.py` legt die Kategorie **🧙 KLASSEN & ROLLEN** an: einen Kanal pro Klasse
(`🪓│krieger`, `🔨│paladin`, …) sowie `🛡️│tanks` und `💚│heiler`. Jeder Kanal ist **nur mit der
passenden Rolle** sichtbar (Klassenrolle bzw. `🛡️ Tank` / `💚 Heiler`). Wer keine dieser Rollen hat,
sieht die Kategorie gar nicht. Ausnahme: Rollen mit Administratorrecht (Gildenmeister) sehen alles.

Die Rolle **Class-Leader** (unter Raidleiter) sieht zusätzlich `🎓│class-leader` im Bereich
🛡️ OFFIZIERE – die übrigen Offizierskanäle bleiben für sie unsichtbar.

## Fraktions-Entscheidung (`fraktion.py`)

Läuft alle 60 Sekunden (teilt sich die Datenbank-Verbindung mit `raid.py`, braucht also
dieselben `SUPABASE_*`-Werte). Postet, welche Fraktion auf der Website (Startseite →
Fraktionen) zur Wahl steht, in den Kanal aus `FRAKTION_KANAL_ID` (z. B. ein öffentlicher
Ankündigungskanal) – ohne diese Angabe standardmäßig in `📢│ankündigungen`. Die Nachricht wird bei
jeder Änderung **bearbeitet**, nicht neu gepostet:

- Solange noch niemand auf „Aufheben" geklickt hat: beide Entwürfe mit Name, Tagline und
  Kurzbeschreibung.
- Sobald ein Admin eine Fraktion aktiviert: 🏆-Embed mit Name, Tagline, Kurzbeschreibung und
  Wappen als Vorschaubild, verlinkt auf die Website.

Die öffentliche Nachricht zeigt bewusst **keine Stimmen**. Den **Stimmenstand** (Balken, Anzahl,
Prozent, 👑 bei eindeutiger Führung) postet der Bot als zweite, sich selbst aktualisierende
Nachricht nur für Offiziere in `🛡️│offiziers-chat` – oder in den Kanal aus
`FRAKTION_STIMMEN_KANAL_ID`. Nach der Entscheidung wird daraus das Endergebnis. Wo diese Nachricht
steht, merkt sich der Bot in `discord-setup/data/fraktion_stimmen.json`.

Welcher Kanal/welche Nachricht das ist, steht in `site_settings` (`faction_discord_channel_id`/
`faction_discord_message_id`), genau wie bei den Raidterminen.

`/fraktion erinnern` (nur Offiziere) schickt allen, die die Umfrage ausgefüllt haben, aber noch
nicht bei der Gildenabstimmung mitgewählt haben, eine kurze Erinnerungs-DM mit Link zur
Abstimmung – betrifft nur Personen, die bereits Mitglied des Servers sind (siehe `einladung.py`
zur technischen Einschränkung bei Nicht-Mitgliedern).

## Noch nicht im Discord (`einladung.py`)

Läuft alle 5 Minuten (teilt sich die Datenbank-Verbindung mit `raid.py`). Der Bot kann
niemandem eine Direktnachricht schicken, mit dem er keinen gemeinsamen Server teilt – das
trifft auf genau die Leute zu, die die Umfrage auf der Website ausgefüllt haben, aber noch
nicht dem Discord-Server beigetreten sind. Daher postet der Bot stattdessen in `🧾│mod-log`
eine Liste dieser Personen (Name, Discord-Erwähnung, ID), die bei jeder Änderung bearbeitet
statt neu gepostet wird – Offiziere, die die Person kennen, können sie dann persönlich
einladen (z. B. per privater Nachricht außerhalb Discords). Wo diese Nachricht steht, steht in
`site_settings` (`invite_discord_channel_id`/`invite_discord_message_id`).

## Kurzabstimmungen auch per Discord (`kurzabstimmung.py`)

Läuft alle 30 Sekunden (teilt sich die Datenbank-Verbindung mit `raid.py`). Jede aktive
Kurzabstimmung der Website (Admin-Dashboard → Kurzabstimmungen, z. B. "Wann raiden wir diese
Woche?") bekommt eine eigene, sich selbst aktualisierende Nachricht mit einem Button je
Antwortoption. Den Zielkanal wählt man beim Anlegen direkt im Admin-Dashboard aus einer
Kanal-Liste aus (der Bot hält `discord_channels` dafür aktuell) – ohne Auswahl landet die
Nachricht im Kanal aus `KURZABSTIMMUNG_KANAL_ID`, sonst standardmäßig in `📢│ankündigungen`. Ändert
man den Kanal nachträglich, zieht die Nachricht automatisch um. Ein Klick zählt als dieselbe
Stimme wie auf der Website (`quick_poll_votes`) – das Ergebnis ist überall gleich. Es können
mehrere Abstimmungen gleichzeitig laufen, jede mit eigener Nachricht.

Abstimmen per Button kann nur, wer schon mindestens einmal die Umfrage auf der Website ausgefüllt
hat (der Bot muss die zugehörige Website-ID kennen) – alle anderen bekommt eine kurze, nur für sie
sichtbare Nachricht mit dem Hinweis, das einmal nachzuholen. Wo die Nachricht zu einer Abstimmung
steht, steht in `quick_polls` (`discord_channel_id`/`discord_message_id`).

## Protokoll (`modlog.py`)

Der Bot schreibt in `🧾│mod-log`:

| Ereignis | Inhalt |
|---|---|
| 📥 Beigetreten / 📤 Verlassen / 👢 Rauswurf | Mitglied, Alter des Discord-Kontos (⚠️ bei unter 7 Tagen), letzte Rollen |
| 🔨 Gebannt / ♻️ Entbannt | Mitglied, durch wen |
| 🎭 Rollen geändert | erhaltene und entfernte Rollen, durch wen |
| ✏️ Spitzname / ⏳ Timeout | vorher/nachher bzw. Dauer, durch wen |
| 🗑️ Nachricht gelöscht / 📝 bearbeitet | Kanal, Inhalt (vorher/nachher), Anhänge – nur Nachrichten, die der Bot seit seinem Start gesehen hat; Bot-Nachrichten werden ignoriert |
| 📁 Kanal / 🏷️ Rolle angelegt, gelöscht, umbenannt | Name, geänderte Rechte, durch wen |

## Rollen-Sync mit der Website (`rollensync.py`)

Läuft alle 2 Minuten (braucht wie die Raid-Anmeldung `SUPABASE_URL` und `SUPABASE_SERVICE_ROLE_KEY`).

**Website → Discord:** Wer auf der Website Charaktere eingetragen hat, bekommt im Discord automatisch
die passenden **Klassenrollen** und **🛡️ Tank / 💚 Heiler / ⚔️ Schaden** – von Main und Twinks. Wer
(noch) keinen Charakter hat, bekommt die 1. Klassenwahl und die Rolle aus der Umfrage. Dadurch öffnen
sich die Kanäle in 🧙 KLASSEN & ROLLEN von selbst. Für diese Mitglieder ist die Website maßgeblich:
Klassen- oder Spielrollen, die dort nicht stehen, nimmt der Bot wieder weg. Mitglieder ohne jede
Angabe auf der Website werden nicht angefasst.

**Discord → Website:** Die Rang-Rollen (Gildenmeister, Offizier, Raidleiter, Class-Leader, Raider,
Mitglied, Trial, Gast) landen in der Tabelle `discord_members`. Wer **Offizier** oder
**Gildenmeister** ist, ist damit automatisch Admin auf der Website.

## Willkommens-Nachricht (`willkommen.py`)

Bis zum Release (`RELEASE_DATUM`, Standard **2026-11-05**) schickt der Bot jedem neuen Mitglied eine
**Direktnachricht**: Begrüßung, Countdown bis zum Start, Link zur Website mit der Bitte, **Berufe und
Verfügbarkeit** einzutragen, und die gerade **laufenden Kurzabstimmungen** der Website. Ab dem
Release-Tag ist Schluss.

Neue Mitglieder haben noch keine Rolle. Die Nachricht verlinkt deshalb **nur Kanäle, die ohne Rolle
sichtbar sind** – `👋│willkommen` (aktuelle Infos), `📜│regeln`, `📋│bewerbung-info` und
`📨│bewerbung-starten`. Der Bot prüft das vor jedem Link; Kanäle, die eine Rolle brauchen, nennt er nur
als Text. Aktuelle Infos für Neue gehören also in `👋│willkommen`.

- `/willkommen` schickt dir die Nachricht zur Vorschau selbst – jederzeit.
- Als Status zeigt der Bot einen Countdown („⚔️ Noch 10 Tage bis WoW Forever“), am Release-Tag
  „🎉 WoW Forever ist live!“ und danach „Spielt WoW Forever“.
- Hat jemand Direktnachrichten von Server-Mitgliedern abgeschaltet, steht ein Hinweis im `🧾│mod-log`.

## Gold-Neuigkeiten (`goldnews.py`)

Der gold-radar-worker der Website sammelt neue Items im AH, Blueposts, foreverchanges-Patchnotes und den
KI-Wochenbericht. Nichts davon geht von selbst raus: unter `/admin/gold-radar` gibt der Betreiber jede Meldung für
Discord frei. Marin schaut jede Minute nach und postet jede freigegebene Meldung einmal als Embed, mit den betroffenen
Items, ihren Preisen und Links zu Wowhead.

- Zielkanal: der Gold-News-Kanal der Gilde (ID `1566824983471198360`, fest in `goldnews.py`). Ein anderer Kanal:
  `GOLD_NEWS_KANAL_ID=<Kanal-ID>` in `discord-setup/.env`. Findet Marin keinen von beiden, nimmt er `💰│gold-news`.
- Braucht wie die Raid-Anmeldung `SUPABASE_URL` und `SUPABASE_SERVICE_ROLE_KEY`; `SITE_URL` setzt einen Link zum
  Goldkalender darunter.
- In der `.env` der Website bleibt `GOLD_RADAR_NEWS_WEBHOOK` leer, sonst postet zusätzlich der Worker.

## Kopfgeld-Brett (`kopfgeld.py`)
- Marin hält oben in `💰│kopfgeld` einen Post mit dem Button **Kopfgeld aussetzen** aktuell (legt ihn beim Start an).
- Formular: Spieler, Klasse, Volk, letztes bekanntes Level, Summe. Daraus wird ein Steckbrief mit Thread für Sichtungen.
- **Erledigt melden**: Marin wartet 15 Minuten auf einen Screenshot des Klickenden im Thread, hängt ihn an den
  Steckbrief, markiert ihn als erledigt, erinnert den Auftraggeber ans Bezahlen und schließt den Thread.
- **Zurückziehen**: nur Auftraggeber oder Offiziere.
- Im Kanal schreibt nur Marin; Mitglieder dürfen in den Threads schreiben (`"threads": "mitglied"` in
  `server_einrichten.py`). Keine Datenbank nötig: der Auftraggeber steht in der custom_id der Buttons.
