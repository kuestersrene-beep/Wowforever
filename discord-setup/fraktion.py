"""Fraktions-Entscheidung im Discord – gemeinsam mit der Gilden-Website (Supabase).

Zwei Nachrichten, die sich bei jeder Änderung selbst bearbeiten (spätestens nach INTERVALL_SEKUNDEN):

- Öffentlich: welche Gildenentwürfe (siehe Website → Fraktionen) zur Wahl stehen bzw. welcher
  aktiviert wurde (Admin klickt auf der Website "Aufheben"). Solange offen nur versiegelte Balken
  und die Gesamtzahl der Stimmen, damit niemand beeinflusst wird; nach der Entscheidung das
  enthüllte Ergebnis. Zielkanal: FRAKTION_KANAL_ID aus .env, sonst 📢│ankündigungen.
- Nur Offiziere: der Stimmenstand je Entwurf aus guild_draft_votes, live wie auf der Website im
  Admin-Bereich. Zielkanal: FRAKTION_STIMMEN_KANAL_ID aus .env, sonst 🛡️│offiziers-chat.

Wo die öffentliche Nachricht steht, liegt in site_settings, die Offiziers-Nachricht merkt sich der
Bot in DATEN_ORDNER (fraktion_stimmen.json).

Nutzt dieselbe Datenbank-Verbindung wie raid.py (SUPABASE_* in .env), daher muss raid.einrichten()
vor fraktion.einrichten() und raid.starten() vor fraktion.starten() laufen (siehe bot.py).
Optional: SITE_URL (Link zur Website), FRAKTION_KANAL_ID, FRAKTION_STIMMEN_KANAL_ID.
"""
import hashlib
import json
import logging
import os
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import tasks

import raid

OFFIZIER_ROLLEN = ("Offizier", "Gildenmeister")

GILDEN_APP_KANAL = "📢│ankündigungen"
OFFIZIERS_KANAL = "🛡️│offiziers-chat"
INTERVALL_SEKUNDEN = 60
AKZENTFARBE = 0x8BE04E
FARBE_AKTIV = 0x2ECC71
FARBE_STIMMEN = 0xC0392B

log = logging.getLogger("gildenbot.fraktion")
bot: discord.Client | None = None
SITE_URL = ""
KANAL_ID = ""
STIMMEN_KANAL_ID = ""
DATEN = Path(os.environ.get("DATEN_ORDNER", Path(__file__).resolve().parent / "data"))
STIMMEN_DATEI = DATEN / "fraktion_stimmen.json"
OEFFENTLICH_DATEI = DATEN / "fraktion_oeffentlich.json"
letzte_signatur: str | None = None
letzte_stimmen_signatur: str | None = None


def kanal(kanal_id, standard_name):
    if kanal_id:
        gefunden = bot.get_channel(int(kanal_id))
        if gefunden:
            return gefunden
        log.warning("Kanal-ID %s nicht gefunden – weiche auf %s aus", kanal_id, standard_name)
    return discord.utils.get(bot.guild.text_channels, name=standard_name) if bot.guild else None


def lokal_lesen(datei):
    return json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else {}


def lokal_schreiben(datei, werte):
    datei.parent.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps(werte), encoding="utf-8")


def mehrzahl(anzahl):
    return f"{anzahl} {'Stimme' if anzahl == 1 else 'Stimmen'}"


def balken(anteil, breite=12):
    voll = round(anteil * breite)
    return "█" * voll + "░" * (breite - voll)


def stimmen_text(anzahl, gesamt):
    anteil = anzahl / gesamt if gesamt else 0
    return f"`{balken(anteil)}` **{mehrzahl(anzahl)}** · {round(anteil * 100)} %"


def mit_website_link(embed):
    if SITE_URL:
        embed.url = f"{SITE_URL}/fraktionen"
        embed.set_footer(text="Alle Details auf der Website")
    return embed


VERSIEGELT = "`▓▒░▓▒░▓▒░▓▒░` **🔒 ?? Stimmen** · ?? %"


def fraktion_embed(entwuerfe, stimmen):
    """Öffentliche Nachricht: solange offen nur versiegelte Balken und die Gesamtzahl,
    nach der Entscheidung das enthüllte Ergebnis."""
    gesamt = sum(stimmen.get(e["id"], 0) for e in entwuerfe)
    aktiv = next((e for e in entwuerfe if e.get("active")), None)
    if aktiv:
        teile = []
        if aktiv.get("tagline"):
            teile.append(f"*{aktiv['tagline']}*")
        if aktiv.get("summary"):
            teile.append(aktiv["summary"])
        # Knappes Ergebnis (höchstens 20 Prozentpunkte Abstand) bekommt einen erklärenden Satz
        werte = sorted((stimmen.get(e["id"], 0) for e in entwuerfe), reverse=True)
        if gesamt and len(werte) > 1 and (werte[0] - werte[1]) / gesamt <= 0.2:
            teile.append("Es war ein knappes Rennen – deshalb haben wir die Abstimmung bis zum Launch laufen "
                         "lassen, damit wirklich jeder mitentscheiden konnte. Hier ist das Ergebnis:")
        embed = discord.Embed(
            title=f"🏆 Entscheidung gefallen: {aktiv['name']}",
            description="\n\n".join(teile) or None,
            color=FARBE_AKTIV,
        )
        bild = aktiv.get("crest_url") or aktiv.get("image_url") or ""
        # Die Website speichert eigene Bilder als relativen Pfad, Discord braucht eine volle URL
        if bild.startswith("/") and SITE_URL:
            bild = SITE_URL + bild
        if bild.startswith("http"):
            embed.set_thumbnail(url=bild)
        if gesamt:
            embed.add_field(
                name=f"📜 Das Siegel ist gebrochen – {mehrzahl(gesamt)}",
                value="\n".join(f"**{e['name']}**\n{stimmen_text(stimmen.get(e['id'], 0), gesamt)}"
                                for e in entwuerfe)[:1024],
                inline=False,
            )
    else:
        embed = discord.Embed(
            title="🛡️ Gildenentwurf – Abstimmung läuft",
            description=(
                f"Bisher haben **{gesamt}** {'Held seinen' if gesamt == 1 else 'Helden ihren'} Wappenrock "
                "aufgehoben.\n\n"
                "Die Stimmen liegen **versiegelt** in Noggenfoggers Tresor 🔐 – niemand soll sich "
                "beeinflussen lassen. Sobald die Wahl entschieden ist, wird das Ergebnis **genau hier** "
                "enthüllt."
            ),
            color=AKZENTFARBE,
        )
        for e in entwuerfe:
            name = e["name"] + (f" – {e['tagline']}" if e.get("tagline") else "")
            embed.add_field(name=name[:256], value=VERSIEGELT, inline=False)
    return mit_website_link(embed)


def stimmen_embed(entwuerfe, stimmen):
    """Offiziers-Nachricht mit dem Stimmenstand je Entwurf."""
    gesamt = sum(stimmen.get(e["id"], 0) for e in entwuerfe)
    hoechste = max((stimmen.get(e["id"], 0) for e in entwuerfe), default=0)
    fuehrend = [e["id"] for e in entwuerfe if hoechste and stimmen.get(e["id"], 0) == hoechste]
    aktiv = next((e for e in entwuerfe if e.get("active")), None)
    embed = discord.Embed(
        title=f"📊 Endergebnis – gewählt: {aktiv['name']}" if aktiv else "📊 Gildenentwurf – Stimmenstand",
        description=f"🔒 Nur für Offiziere sichtbar · {'insgesamt' if aktiv else 'bisher'} **{mehrzahl(gesamt)}**",
        color=FARBE_AKTIV if aktiv else FARBE_STIMMEN,
        timestamp=discord.utils.utcnow(),
    )
    for e in entwuerfe:
        # Eindeutige Führung bekommt eine Krone, bei Gleichstand niemand
        krone = "👑 " if fuehrend == [e["id"]] else ""
        embed.add_field(name=(krone + e["name"])[:256], value=stimmen_text(stimmen.get(e["id"], 0), gesamt),
                        inline=False)
    mit_website_link(embed)
    embed.set_footer(text="Stand")
    return embed


def signatur(*teile):
    return hashlib.sha1(json.dumps(teile, sort_keys=True, default=str).encode()).hexdigest()


async def stimmen_zaehlen():
    """Stimmen je Entwurf aus guild_draft_votes (service_role sieht alle Zeilen trotz RLS)."""
    stimmen = {}
    for zeile in await raid.db.lesen("guild_draft_votes", select="draft_id"):
        stimmen[zeile["draft_id"]] = stimmen.get(zeile["draft_id"], 0) + 1
    return stimmen


async def posten_oder_bearbeiten(embed, kanal_id, nachricht_id, ziel):
    """Bearbeitet die gemerkte Nachricht oder postet neu. Gibt (kanal_id, nachricht_id) zurück,
    wenn neu gepostet wurde, sonst None."""
    if kanal_id and nachricht_id:
        alter_kanal = bot.get_channel(int(kanal_id))
        if alter_kanal:
            try:
                await alter_kanal.get_partial_message(int(nachricht_id)).edit(embed=embed)
                return None
            except discord.NotFound:
                log.info("Fraktions-Nachricht fehlt – poste neu")
    if not ziel:
        raise RuntimeError("Zielkanal für die Fraktions-Nachricht nicht gefunden")
    nachricht = await ziel.send(embed=embed)
    return str(ziel.id), str(nachricht.id)


async def oeffentlich_aktualisieren(entwuerfe, stimmen, erzwingen):
    global letzte_signatur
    sig = signatur([{k: e.get(k) for k in ("id", "name", "tagline", "summary", "crest_url", "image_url", "active")}
                    for e in entwuerfe], stimmen)
    if not erzwingen and sig == letzte_signatur:
        return
    einstellungen = await raid.db.lesen("site_settings", select="*", id="eq.1")
    einstellung = einstellungen[0] if einstellungen else {}
    # Ohne die Spalten aus supabase/schema.sql merkt sich der Bot die Nachricht lokal –
    # sonst würde er sie nicht wiederfinden und jede Minute neu posten.
    in_db = "faction_discord_message_id" in einstellung
    gemerkt = einstellung if in_db else lokal_lesen(OEFFENTLICH_DATEI)
    neu = await posten_oder_bearbeiten(fraktion_embed(entwuerfe, stimmen), gemerkt.get("faction_discord_channel_id"),
                                       gemerkt.get("faction_discord_message_id"),
                                       kanal(KANAL_ID, GILDEN_APP_KANAL))
    if neu:
        werte = {"faction_discord_channel_id": neu[0], "faction_discord_message_id": neu[1]}
        if in_db:
            await raid.db.aendern("site_settings", werte, id="eq.1")
        else:
            log.warning("site_settings ohne faction_discord_*-Spalten – supabase/schema.sql ausführen")
            lokal_schreiben(OEFFENTLICH_DATEI, werte)
    letzte_signatur = sig


async def stimmen_aktualisieren(entwuerfe, stimmen, erzwingen):
    global letzte_stimmen_signatur
    sig = signatur([(e["id"], e["name"], e.get("active")) for e in entwuerfe], stimmen)
    if not erzwingen and sig == letzte_stimmen_signatur:
        return
    gemerkt = lokal_lesen(STIMMEN_DATEI)
    neu = await posten_oder_bearbeiten(stimmen_embed(entwuerfe, stimmen), gemerkt.get("kanal_id"),
                                       gemerkt.get("nachricht_id"), kanal(STIMMEN_KANAL_ID, OFFIZIERS_KANAL))
    if neu:
        lokal_schreiben(STIMMEN_DATEI, {"kanal_id": neu[0], "nachricht_id": neu[1]})
    letzte_stimmen_signatur = sig


async def nachricht_aktualisieren(erzwingen=False):
    entwuerfe = await raid.db.lesen("guild_drafts", select="*", order="sort_order.asc,created_at.asc")
    if not entwuerfe:
        return
    stimmen = await stimmen_zaehlen()
    # Getrennt abgesichert: Ein Fehler bei der einen Nachricht hält die andere nicht auf
    for teil in (oeffentlich_aktualisieren, stimmen_aktualisieren):
        try:
            await teil(entwuerfe, stimmen, erzwingen)
        except Exception:
            log.exception("%s fehlgeschlagen", teil.__name__)


@tasks.loop(seconds=INTERVALL_SEKUNDEN)
async def abgleichen():
    try:
        await nachricht_aktualisieren()
    except Exception:
        log.exception("Fraktions-Abgleich fehlgeschlagen")


@abgleichen.before_loop
async def vor_dem_abgleich():
    await bot.wait_until_ready()


# ============================== /fraktion erinnern ==============================

def ist_offizier(member):
    return member.guild_permissions.administrator or any(r.name in OFFIZIER_ROLLEN for r in member.roles)


fraktion_befehle = app_commands.Group(name="fraktion", description="Gildenabstimmung", guild_only=True)


@fraktion_befehle.command(name="erinnern", description="Erinnert per DM alle, die noch nicht abgestimmt haben")
async def fraktion_erinnern(interaction: discord.Interaction):
    if not ist_offizier(interaction.user):
        await interaction.response.send_message("Das dürfen nur Offiziere.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)

    antworten = await raid.db.lesen(
        "responses", select="user_id,discord_id,display_name,first_name,participation")
    stimmen = {s["user_id"] for s in await raid.db.lesen("guild_draft_votes", select="user_id")}
    faellig = [a for a in antworten if a["participation"] != "nein" and a["user_id"] not in stimmen]

    link = f"{SITE_URL}/fraktionen" if SITE_URL else "der Website unter Fraktionen"
    erreicht, nicht_erreichbar, nicht_im_server = [], [], 0
    for person in faellig:
        try:
            mitglied = await interaction.guild.fetch_member(int(person["discord_id"]))
        except (discord.NotFound, ValueError):
            nicht_im_server += 1
            continue
        name = person.get("first_name") or mitglied.display_name
        text = (
            f"👋 Hey {name}! Kurze Erinnerung von Marin: bei der **Gildenabstimmung** (welche Fraktion "
            f"wir spielen) hast du noch nicht mitgewählt. Dauert nur eine Minute – schau auf {link} vorbei."
        )
        try:
            await mitglied.send(text)
            erreicht.append(mitglied)
        except discord.Forbidden:
            nicht_erreichbar.append(mitglied)

    teile = [f"📬 {len(erreicht)} Erinnerung(en) verschickt."]
    if nicht_erreichbar:
        teile.append(f"⚠️ {len(nicht_erreichbar)} nicht erreichbar (Direktnachrichten deaktiviert): "
                     + ", ".join(m.mention for m in nicht_erreichbar))
    if nicht_im_server:
        teile.append(f"ℹ️ {nicht_im_server} nicht (mehr) im Server.")
    await interaction.followup.send("\n".join(teile), ephemeral=True,
                                    allowed_mentions=discord.AllowedMentions.none())


# ============================== EINBINDEN (aus bot.py) ==============================

def einrichten(client: discord.Client):
    """In setup_hook aufrufen."""
    global bot, SITE_URL, KANAL_ID, STIMMEN_KANAL_ID
    bot = client
    SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
    KANAL_ID = os.environ.get("FRAKTION_KANAL_ID", "").strip()
    STIMMEN_KANAL_ID = os.environ.get("FRAKTION_STIMMEN_KANAL_ID", "").strip()
    if not hasattr(client, "tree"):
        client.tree = app_commands.CommandTree(client)
    client.tree.add_command(fraktion_befehle)


async def starten(client: discord.Client):
    """In on_ready aufrufen, NACH raid.starten() (teilt sich dessen Datenbank-Verbindung)."""
    if raid.db is None or not client.guild:
        return
    if not abgleichen.is_running():
        abgleichen.start()
