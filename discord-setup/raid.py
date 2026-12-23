"""Raid-Anmeldung im Discord – gemeinsam mit der Gilden-Website (Supabase).

Ein Termin ist auf der Website (Termine & Raids) und im Discord derselbe:
- Termine, die auf der Website angelegt werden, postet der Bot automatisch im Raid-Kanal.
- /raid neu legt Termine direkt aus Discord an (nur Raidleitung).
- Anmeldung per Button an der Raid-Nachricht: Tank / Heiler / DD / Vorläufig / Abmelden.
  Wer auf der Website einen Charakter hat (characters.discord_id), wird mit diesem angemeldet,
  alle anderen landen in discord_event_signups.
- Die Nachricht aktualisiert sich bei Änderungen (spätestens nach SYNC_SEKUNDEN),
  die Anmeldung schließt zur Startzeit, ERINNERUNG_MINUTEN vorher gibt es eine Erinnerung.
- /raid fehlende, /raid schliessen, /raid oeffnen, /raid absagen für die Raidleitung.

Braucht SUPABASE_URL und SUPABASE_SERVICE_ROLE_KEY in .env, sonst bleibt das Modul aus.
Optional: SITE_URL (Link zur Website), ZEITZONE (Standard Europe/Berlin).
Im Developer Portal muss zusätzlich der "Server Members Intent" an sein (für /raid fehlende).
"""
import base64
import hashlib
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks

# Kanal- und Rollennamen wie in server_einrichten.py
RAID_KANAL = "🗓️│raid-planung"
RAIDLEITUNG_ROLLEN = ("Raidleiter", "Offizier", "Gildenmeister")
RAIDER_ROLLE = "Raider"

SYNC_SEKUNDEN = 60
ERINNERUNG_MINUTEN = 60
NACHLAUF_STUNDEN = 6        # so lange nach Start wird die Nachricht noch aktualisiert
STANDARD_PLAETZE = 20

# Klassen wie auf der Website (lib/constants.ts, WOW_CLASSES)
KLASSEN = ["Krieger", "Paladin", "Jäger", "Schurke", "Priester", "Schamane", "Magier", "Hexenmeister", "Druide"]
# Klassen-Icons (emojis/<name>.png); der Bot lädt sie als eigene App-Emojis hoch, siehe emojis_laden
KLASSEN_ICONS = {
    "Krieger": "wow_krieger", "Paladin": "wow_paladin", "Jäger": "wow_jaeger", "Schurke": "wow_schurke",
    "Priester": "wow_priester", "Schamane": "wow_schamane", "Magier": "wow_magier",
    "Hexenmeister": "wow_hexenmeister", "Druide": "wow_druide",
}
# Skillungen je Klasse und Rolle wie auf der Website (lib/constants.ts, CLASS_SPECS)
SKILLUNGEN = {
    "Krieger": {"tank": ["Schutz"], "dd": ["Waffen", "Furor"]},
    "Paladin": {"tank": ["Schutz"], "heiler": ["Heilig"], "dd": ["Vergeltung"]},
    "Jäger": {"dd": ["Treffsicherheit", "Überleben", "Tierherrschaft"]},
    "Schurke": {"dd": ["Meucheln", "Kampf", "Täuschung"]},
    "Priester": {"heiler": ["Heilig", "Disziplin"], "dd": ["Schatten"]},
    "Schamane": {"heiler": ["Wiederherstellung"], "dd": ["Elementar", "Verstärkung"]},
    "Magier": {"dd": ["Arkan", "Feuer", "Frost"]},
    "Hexenmeister": {"dd": ["Gebrechen", "Dämonologie", "Zerstörung"]},
    "Druide": {"tank": ["Wächter"], "heiler": ["Wiederherstellung"], "dd": ["Gleichgewicht", "Wildheit"]},
}
# Kurzformen für den Raid-Post, damit Name und Skillung in eine Zeile passen
SKILLUNG_KURZ = {
    "Vergeltung": "Vergelter", "Treffsicherheit": "MM", "Überleben": "SV", "Tierherrschaft": "BM",
    "Disziplin": "Diszi", "Wiederherstellung": "Resto", "Elementar": "Ele", "Verstärkung": "Verstärker",
    "Dämonologie": "Dämo", "Zerstörung": "Destro", "Gleichgewicht": "Eule", "Wildheit": "Feral",
}
# Nah- oder Fernkampf bei DDs. Druide und Schamane hängen von der Spezialisierung ab.
FERNKAMPF_KLASSEN = {"Jäger", "Priester", "Magier", "Hexenmeister"}
NAHKAMPF_KLASSEN = {"Krieger", "Paladin", "Schurke"}
FERNKAMPF_SPECS = {"Gleichgewicht", "Elementar"}
NAHKAMPF_SPECS = {"Wildheit", "Verstärkung"}
ROLLEN = {"tank": ("🛡️", "Tank", "Tanks"), "heiler": ("💚", "Heiler", "Heiler"), "dd": ("⚔️", "DD", "DDs")}
STATUS = {"dabei": "Dabei", "vorlaeufig": "Vorläufig", "abgemeldet": "Abgemeldet"}

AKZENTFARBE = 0x8BE04E
FARBE_GESCHLOSSEN = 0x5D6470
FARBE_ABGESAGT = 0xA11F2B

log = logging.getLogger("gildenbot.raid")


# ============================== DATENBANK (Supabase REST) ==============================

class Datenbank:
    """Schmaler Zugriff auf die Supabase-REST-API mit dem service_role Key."""

    def __init__(self, url, schluessel):
        self.basis = url.rstrip("/") + "/rest/v1/"
        self.kopf = {"apikey": schluessel, "Authorization": f"Bearer {schluessel}",
                     "Content-Type": "application/json"}
        self.session: aiohttp.ClientSession | None = None

    async def _anfrage(self, methode, tabelle, params=None, daten=None, prefer=None):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        kopf = dict(self.kopf)
        if prefer:
            kopf["Prefer"] = prefer
        async with self.session.request(methode, self.basis + tabelle, params=params,
                                        data=json.dumps(daten) if daten is not None else None,
                                        headers=kopf) as antwort:
            text = await antwort.text()
            if antwort.status >= 400:
                raise RuntimeError(f"Supabase {methode} {tabelle}: {antwort.status} {text[:300]}")
            return json.loads(text) if text else None

    async def lesen(self, tabelle, **filter):
        return await self._anfrage("GET", tabelle, params=filter) or []

    async def einfuegen(self, tabelle, zeilen, konflikt=None):
        params = {"on_conflict": konflikt} if konflikt else None
        prefer = "return=representation" + (",resolution=merge-duplicates" if konflikt else "")
        return await self._anfrage("POST", tabelle, params=params, daten=zeilen, prefer=prefer) or []

    async def aendern(self, tabelle, werte, **filter):
        await self._anfrage("PATCH", tabelle, params=filter, daten=werte, prefer="return=minimal")

    async def loeschen(self, tabelle, **filter):
        await self._anfrage("DELETE", tabelle, params=filter, prefer="return=minimal")


db: Datenbank | None = None
bot: discord.Client | None = None
ZONE = ZoneInfo("Europe/Berlin")
SITE_URL = ""
# Zuletzt gerenderter Stand je Termin, damit Nachrichten nur bei Änderungen bearbeitet werden.
signaturen: dict[str, str] = {}


def jetzt():
    return datetime.now(timezone.utc)


def zeit(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def ist_raidleitung(member):
    return member.guild_permissions.administrator or any(r.name in RAIDLEITUNG_ROLLEN for r in member.roles)


def raid_kanal():
    return discord.utils.get(bot.guild.text_channels, name=RAID_KANAL) if bot.guild else None


def ziel_kanal(termin):
    """Der auf der Website gewählte Kanal (events.target_channel_id, z. B. der PUG-Planer),
    sonst der Raid-Kanal."""
    kid = termin.get("target_channel_id")
    if kid and str(kid).isdigit():
        kanal = bot.get_channel(int(kid))
        if isinstance(kanal, discord.TextChannel):
            return kanal
        log.warning("Kanal %s für %s nicht gefunden – nehme %s", kid, termin.get("title"), RAID_KANAL)
    return raid_kanal()


async def termin_laden(eid):
    zeilen = await db.lesen("events", id=f"eq.{eid}", select="*")
    return zeilen[0] if zeilen else None


async def anmeldungen_laden(eid):
    return await db.lesen("event_signups_overview", event_id=f"eq.{eid}", select="*", order="updated_at.asc")


def anmeldung_offen(termin):
    return not termin.get("signups_closed") and jetzt() < zeit(termin["starts_at"])


# ============================== DARSTELLUNG ==============================

klassen_emojis: dict[str, str] = {}     # Klasse -> "<:wow_krieger:123>", gefüllt von emojis_laden


async def emojis_laden(client):
    """Klassen-Icons als App-Emojis bereitstellen (gehören dem Bot, belegen keine Emoji-Plätze am Server).
    Fehlende werden hochgeladen. Klappt das nicht, steht im Post stattdessen der Klassenname."""
    pfad = "/applications/{application_id}/emojis"
    try:
        antwort = await client.http.request(discord.http.Route("GET", pfad, application_id=client.application_id))
        vorhanden = {e["name"]: e["id"] for e in antwort["items"]}
        for klasse, name in KLASSEN_ICONS.items():
            if name not in vorhanden:
                bild = base64.b64encode((Path(__file__).parent / "emojis" / f"{name}.png").read_bytes()).decode()
                neu = await client.http.request(
                    discord.http.Route("POST", pfad, application_id=client.application_id),
                    json={"name": name, "image": f"data:image/png;base64,{bild}"})
                vorhanden[name] = neu["id"]
            klassen_emojis[klasse] = f"<:{name}:{vorhanden[name]}>"
    except (discord.HTTPException, OSError):
        log.exception("Klassen-Icons konnten nicht geladen werden")


def skillungen(klasse, rolle):
    return SKILLUNGEN.get(klasse, {}).get(rolle, [])


def skillung(a):
    """Gespeicherte Skillung; gibt es für Klasse und Rolle nur eine, dann diese."""
    moeglich = skillungen(a.get("class"), a.get("role"))
    if a.get("spec"):
        return a["spec"]
    return moeglich[0] if len(moeglich) == 1 else None


def zeile(a, symbol):
    """Ein Spieler in der Aufstellung: Symbol, Einteilung (falls vorhanden), Name, Skillung."""
    marke = {"bestaetigt": "✅ ", "bank": "🪑 "}.get(a.get("roster_slot"), "")
    spec = skillung(a)
    return (f"{symbol} {marke}**{discord.utils.escape_markdown(a['character_name'])}**"
            + (f" · {SKILLUNG_KURZ.get(spec, spec)}" if spec else "")).strip()


def mit_klasse(a):
    """Spieler mit Klassen-Icon; ohne Icon mit ausgeschriebener Klasse."""
    symbol = klassen_emojis.get(a.get("class"), "")
    return zeile(a, symbol) + (f" ({a['class']})" if a.get("class") and not symbol else "")


def feldwert(eintraege, trenner="\n"):
    """Einträge verbinden, ohne das Discord-Limit von 1024 Zeichen je Feld zu reißen."""
    text = ""
    for i, eintrag in enumerate(eintraege):
        neu = text + (trenner if text else "") + eintrag
        if len(neu) > 1000:
            return f"{text}{trenner}… +{len(eintraege) - i}"
        text = neu
    return text or "–"


def spalten(bloecke):
    """Blöcke in Lesereihenfolge auf zwei möglichst gleich hohe Spalten verteilen."""
    hoehe = [b.count("\n") + 2 for b in bloecke]
    schnitt = min(range(1, len(bloecke) + 1), key=lambda i: max(sum(hoehe[:i]), sum(hoehe[i:])))
    return bloecke[:schnitt], bloecke[schnitt:]


def kampfart(a):
    klasse, spec = a.get("class"), skillung(a)
    if klasse in FERNKAMPF_KLASSEN or spec in FERNKAMPF_SPECS:
        return "Fern"
    if klasse in NAHKAMPF_KLASSEN or spec in NAHKAMPF_SPECS:
        return "Nah"
    return None


def aufstellung(dabei):
    """Textblöcke der Aufstellung: Tanks für sich, alle anderen nach Klasse, Heiler zuerst."""
    gruppen = []
    tanks = [a for a in dabei if a.get("role") == "tank"]
    if tanks:
        gruppen.append(("🛡️", "Tanks", [mit_klasse(a) for a in tanks]))
    for klasse in [*KLASSEN, None]:
        spieler = [a for a in dabei if a.get("role") != "tank"
                   and (a.get("class") if a.get("class") in KLASSEN else None) == klasse]
        if spieler:
            spieler.sort(key=lambda a: a.get("role") != "heiler")
            gruppen.append((klassen_emojis.get(klasse, ""), klasse or "Ohne Klasse",
                            [zeile(a, ROLLEN[a["role"]][0] if a.get("role") in ROLLEN else "▫️") for a in spieler]))
    return [feldwert([f"{symbol} __{name}__ ({len(zeilen)})".strip(), *zeilen]) for symbol, name, zeilen in gruppen]


def raid_embed(termin, anmeldungen, abgesagt=False):
    start = int(zeit(termin["starts_at"]).timestamp())
    offen = anmeldung_offen(termin) and not abgesagt
    dabei = [a for a in anmeldungen if a["status"] == "dabei"]
    vorlaeufig = [a for a in anmeldungen if a["status"] == "vorlaeufig"]
    abgemeldet = [a for a in anmeldungen if a["status"] == "abgemeldet"]

    teile = [f"🗓️ <t:{start}:F> · <t:{start}:R>"]
    if termin.get("instance"):
        teile.append(f"📍 {termin['instance']}")
    if termin.get("description"):
        teile.append("\n" + termin["description"][:1500])
    if not abgesagt:
        zahl = {rolle: sum(a.get("role") == rolle for a in dabei) for rolle in ROLLEN}
        arten = [kampfart(a) for a in dabei if a.get("role") == "dd"]
        verteilung = ", ".join(f"{arten.count(art)} {art}" for art in ("Nah", "Fern") if art in arten)
        teile.append(f"\n👥 **{len(dabei)}/{termin['max_size']} dabei**  ·  🛡️ {zahl['tank']}  ·  💚 {zahl['heiler']}  ·  "
                     f"⚔️ {zahl['dd']}" + (f" ({verteilung})" if verteilung else ""))
    embed = discord.Embed(
        title=("❌ ABGESAGT – " if abgesagt else "") + termin["title"],
        description="\n".join(teile),
        color=FARBE_ABGESAGT if abgesagt else (AKZENTFARBE if offen else FARBE_GESCHLOSSEN),
    )
    if SITE_URL and not abgesagt:
        embed.url = f"{SITE_URL}/termine/{termin['id']}"

    # Zwei Spalten mit mehreren Blöcken je Feld: breit genug für Name und Skillung. Passt eine Spalte
    # nicht in ein Feld (1024 Zeichen), kommt ein weiteres Spaltenpaar darunter.
    stapel = [aufstellung(dabei)]
    paar = 0
    while stapel:
        bloecke = stapel.pop(0)
        if not bloecke:
            continue
        links, rechts = ("\n\n".join(teil) for teil in spalten(bloecke))
        if max(len(links), len(rechts)) > 1024:
            mitte = len(bloecke) // 2
            stapel[:0] = [bloecke[:mitte], bloecke[mitte:]]
            continue
        if paar:
            embed.add_field(name="\u200b", value="\u200b", inline=False)
        embed.add_field(name="\u200b", value=links)
        embed.add_field(name="\u200b", value=rechts or "\u200b")
        paar += 1

    if vorlaeufig:
        embed.add_field(name=f"❔ Vorläufig ({len(vorlaeufig)})",
                        value=feldwert([mit_klasse(a) for a in vorlaeufig], ", "), inline=False)
    if abgemeldet:
        embed.add_field(name=f"✖️ Abgemeldet ({len(abgemeldet)})",
                        value=feldwert([discord.utils.escape_markdown(a["character_name"]) for a in abgemeldet], ", "),
                        inline=False)

    if abgesagt:
        fuss = "Dieser Termin wurde abgesagt."
    elif offen:
        fuss = "Klick unten auf deine Rolle, um dich anzumelden"
    else:
        fuss = "Anmeldung geschlossen"
    if any(a.get("roster_slot") for a in dabei):
        fuss += "  ·  ✅ bestätigt  🪑 Bank"
    embed.set_footer(text=fuss)
    return embed


def raid_ansicht(termin):
    offen = anmeldung_offen(termin)
    ansicht = discord.ui.View(timeout=None)
    for aktion in ("tank", "heiler", "dd", "vorlaeufig", "ab", "klasse"):
        knopf = RaidKnopf(aktion, termin["id"])
        knopf.item.disabled = not offen
        ansicht.add_item(knopf)
    return ansicht


def signatur(termin, anmeldungen):
    roh = json.dumps([
        {k: termin.get(k) for k in ("title", "instance", "description", "starts_at", "max_size", "signups_closed",
                                       "target_channel_id")},
        anmeldung_offen(termin),
        sorted((a["discord_id"], a["status"], a.get("role"), a.get("class"), a.get("spec"),
                a["character_name"], a.get("roster_slot")) for a in anmeldungen),
    ], sort_keys=True, default=str)
    return hashlib.sha1(roh.encode()).hexdigest()


async def nachricht_aktualisieren(termin, erzwingen=False):
    """Postet den Termin im Zielkanal (siehe ziel_kanal) bzw. bearbeitet die vorhandene Nachricht."""
    anmeldungen = await anmeldungen_laden(termin["id"])
    sig = signatur(termin, anmeldungen)
    if not erzwingen and signaturen.get(termin["id"]) == sig and termin.get("discord_message_id"):
        return
    embed, ansicht = raid_embed(termin, anmeldungen), raid_ansicht(termin)

    kanal = ziel_kanal(termin)
    # Gepingt wird nur beim allerersten Posten, nicht beim Umziehen oder Neuposten.
    erstmals = not termin.get("discord_message_id")
    if termin.get("discord_message_id") and termin.get("discord_channel_id"):
        alter_kanal = bot.get_channel(int(termin["discord_channel_id"]))
        alte_nachricht = alter_kanal.get_partial_message(int(termin["discord_message_id"])) if alter_kanal else None
        # Steht die Nachricht in einem anderen Kanal als dem Zielkanal (früherer Raid-Kanal oder auf
        # der Website umgestellt), wird sie für kommende Termine umgezogen (alte löschen, neu posten).
        # Sonst nur bearbeiten.
        umziehen = (kanal and alter_kanal and alter_kanal.id != kanal.id
                    and jetzt() < zeit(termin["starts_at"]))
        if alte_nachricht and umziehen:
            try:
                await alte_nachricht.delete()
            except discord.HTTPException:
                pass
            log.info("Raid %s nach %s umgezogen", termin["title"], kanal.name)
        elif alte_nachricht:
            try:
                await alte_nachricht.edit(embed=embed, view=ansicht)
                signaturen[termin["id"]] = sig
                return
            except discord.NotFound:
                log.info("Nachricht zu %s fehlt – poste neu", termin["title"])

    if not kanal:
        log.warning("Kanal %s nicht gefunden", RAID_KANAL)
        return
    ping = termin.get("ping") if erstmals else None
    nachricht = await kanal.send(
        content=f"@{ping}" if ping in ("here", "everyone") else None, embed=embed, view=ansicht,
        allowed_mentions=discord.AllowedMentions(everyone=bool(ping)))
    await db.aendern("events", {"discord_channel_id": str(kanal.id), "discord_message_id": str(nachricht.id)},
                     id=f"eq.{termin['id']}")
    termin["discord_channel_id"], termin["discord_message_id"] = str(kanal.id), str(nachricht.id)
    signaturen[termin["id"]] = sig


async def als_abgesagt_markieren(termin):
    if not (termin.get("discord_message_id") and termin.get("discord_channel_id")):
        return
    kanal = bot.get_channel(int(termin["discord_channel_id"]))
    if kanal:
        try:
            await kanal.get_partial_message(int(termin["discord_message_id"])).edit(
                embed=raid_embed(termin, [], abgesagt=True), view=None)
        except discord.NotFound:
            pass
    signaturen.pop(termin["id"], None)


# ============================== ANMELDEN ==============================

async def website_charaktere(discord_id):
    return await db.lesen("characters", discord_id=f"eq.{discord_id}", select="id,user_id,name,class,role,spec,is_main")


def bester_charakter(charaktere, rolle=None):
    passend = [c for c in charaktere if rolle is None or c["role"] == rolle]
    return next((c for c in passend if c["is_main"]), passend[0] if passend else None)


async def vorhandene_anmeldung(eid, discord_id):
    return next((a for a in await anmeldungen_laden(eid) if a["discord_id"] == discord_id), None)


async def website_anmelden(eid, charakter, status, discord_id):
    await db.einfuegen("event_signups", {"event_id": eid, "user_id": charakter["user_id"],
                                         "character_id": charakter["id"], "status": status},
                       konflikt="event_id,user_id")
    # Doppelte Discord-only-Anmeldung derselben Person entfernen
    await db.loeschen("discord_event_signups", event_id=f"eq.{eid}", discord_id=f"eq.{discord_id}")


async def discord_anmelden(eid, member, rolle, klasse, status, charaktere, **weitere):
    await db.einfuegen("discord_event_signups", {
        "event_id": eid, "discord_id": str(member.id), "display_name": member.display_name,
        "avatar_url": member.display_avatar.url, "class": klasse, "role": rolle, "status": status, **weitere,
    }, konflikt="event_id,discord_id")
    # Falls die Person über einen Website-Charakter angemeldet war: diese Anmeldung entfernen
    for user_id in {c["user_id"] for c in charaktere}:
        await db.loeschen("event_signups", event_id=f"eq.{eid}", user_id=f"eq.{user_id}")


async def gespeichertes_profil(discord_id):
    zeilen = await db.lesen("discord_profiles", discord_id=f"eq.{discord_id}", select="*")
    return zeilen[0] if zeilen else {}


_spec_spalten = False


async def spec_speicherbar():
    """Gibt es die spec-Spalten für reine Discord-Anmeldungen schon (supabase/schema.sql)?
    Ohne sie läuft die Anmeldung wie bisher, nur ohne Frage nach der Skillung."""
    global _spec_spalten
    if not _spec_spalten:
        try:
            for tabelle in ("discord_profiles", "discord_event_signups"):
                await db.lesen(tabelle, select="spec", limit="1")
            _spec_spalten = True
        except RuntimeError:
            log.warning("Spalte spec fehlt in Supabase – Skillung für Discord-Anmeldungen ist aus.")
    return _spec_spalten


async def anmelden(interaction: discord.Interaction, eid: str, aktion: str, klasse: str | None = None):
    """Führt einen Klick auf einen Raid-Button aus. Antwortet immer ephemer."""
    termin = await termin_laden(eid)
    if not termin:
        return await interaction.followup.send("Diesen Termin gibt es nicht mehr.", ephemeral=True)
    if not anmeldung_offen(termin):
        return await interaction.followup.send("Die Anmeldung für diesen Termin ist geschlossen.", ephemeral=True)

    member, did = interaction.user, str(interaction.user.id)
    charaktere = await website_charaktere(did)
    bisher = await vorhandene_anmeldung(eid, did)
    frage = None        # Auswahlmenü, falls die Skillung noch fehlt

    if aktion in ROLLEN:
        charakter = bester_charakter(charaktere, aktion)
        if charakter:
            await website_anmelden(eid, charakter, "dabei", did)
            text = f"✅ Angemeldet als **{charakter['name']}** ({charakter['class']}, {ROLLEN[aktion][1]})."
            if not skillung(charakter) and skillungen(charakter["class"], aktion):
                frage = SkillungsAuswahl(eid, charakter["class"], aktion, charakter["id"])
        else:
            profil = await gespeichertes_profil(did)
            klasse = klasse or profil.get("class")
            if not klasse:
                return await interaction.followup.send("Welche Klasse spielst du? (Nur beim ersten Mal)",
                                                       view=KlassenAuswahl(eid, aktion), ephemeral=True)
            weitere = {}
            if await spec_speicherbar():
                moeglich = skillungen(klasse, aktion)
                spec = profil.get("spec") if profil.get("spec") in moeglich else (
                    moeglich[0] if len(moeglich) == 1 else None)
                weitere["spec"] = spec
                if moeglich and not spec:
                    frage = SkillungsAuswahl(eid, klasse, aktion)
            await discord_anmelden(eid, member, aktion, klasse, "dabei", charaktere, **weitere)
            text = f"✅ Angemeldet als **{ROLLEN[aktion][1]}** ({klasse})."
            if charaktere:
                text += f"\nHinweis: Auf der Website hast du keinen Charakter mit der Rolle {ROLLEN[aktion][1]}."

    elif aktion in ("vorlaeufig", "ab"):
        status = "vorlaeufig" if aktion == "vorlaeufig" else "abgemeldet"
        if bisher and bisher["source"] == "web" and charaktere:
            charakter = next((c for c in charaktere if c["id"] == bisher["character_id"]), None) \
                or bester_charakter(charaktere)
            await website_anmelden(eid, charakter, status, did)
        elif bisher:
            await discord_anmelden(eid, member, bisher.get("role"), bisher.get("class"), status, charaktere)
        elif bester_charakter(charaktere):
            await website_anmelden(eid, bester_charakter(charaktere), status, did)
        elif status == "abgemeldet":
            await discord_anmelden(eid, member, None, (await gespeichertes_profil(did)).get("class"), status,
                                   charaktere)
        else:
            return await interaction.followup.send("Klick zuerst auf deine Rolle (Tank, Heiler oder DD), "
                                                   "dann auf Vorläufig.", ephemeral=True)
        text = "❔ Du bist als **vorläufig** eingetragen." if status == "vorlaeufig" else "✖️ Du bist **abgemeldet**."

    else:
        return await klasse_aendern(interaction, eid, bisher, charaktere)

    await nachricht_aktualisieren(termin, erzwingen=True)
    if frage:
        await interaction.followup.send(text + "\nWelche Skillung spielst du?", view=frage, ephemeral=True)
    else:
        await interaction.followup.send(text, ephemeral=True)


async def klasse_aendern(interaction, eid, bisher, charaktere):
    """Button „Klasse & Skillung“: beim Website-Charakter nur die Skillung, sonst Klasse und Skillung."""
    if bisher and bisher["source"] == "web":
        charakter = next((c for c in charaktere if c["id"] == bisher["character_id"]), None)
        if charakter:
            rolle = ROLLEN[charakter["role"]][1]
            kopf = f"Du bist mit **{charakter['name']}** ({charakter['class']}, {rolle}) angemeldet."
            if len(skillungen(charakter["class"], charakter["role"])) < 2:
                return await interaction.followup.send(
                    f"{kopf}\nAls {rolle} gibt es für diese Klasse nur eine Skillung. Für eine andere Rolle klick am "
                    "Raid auf Tank, Heiler oder DD. Die Klasse des Charakters änderst du auf der Website.",
                    ephemeral=True)
            return await interaction.followup.send(
                f"{kopf}\nWelche Skillung spielst du? Sie wird auch auf der Website geändert.",
                view=SkillungsAuswahl(eid, charakter["class"], charakter["role"], charakter["id"], charakter["spec"]),
                ephemeral=True)
    profil = await gespeichertes_profil(str(interaction.user.id))
    klasse = (bisher or {}).get("class") or profil.get("class")
    if klasse in KLASSEN and await spec_speicherbar():
        ansicht = SkillungsAuswahl(eid, klasse, None, aktuell=(bisher or {}).get("spec") or profil.get("spec"))
        ansicht.add_item(KlassenAuswahl(eid, None).children[0])
        return await interaction.followup.send(
            f"Deine Klasse ist **{klasse}**. Wähl deine Skillung – oder unten eine andere Klasse.",
            view=ansicht, ephemeral=True)
    await interaction.followup.send("Welche Klasse spielst du?", view=KlassenAuswahl(eid, None), ephemeral=True)


class RaidKnopf(discord.ui.DynamicItem[discord.ui.Button],
                template=r"raid:(?P<aktion>tank|heiler|dd|vorlaeufig|ab|klasse):(?P<eid>[0-9a-f-]{36})"):
    """Button an der Raid-Nachricht. Die Termin-ID steckt in der custom_id, daher bleiben die
    Buttons auch nach einem Neustart des Bots klickbar."""

    STIL = {
        "tank": ("Tank", "🛡️", discord.ButtonStyle.primary, 0),
        "heiler": ("Heiler", "💚", discord.ButtonStyle.success, 0),
        "dd": ("DD", "⚔️", discord.ButtonStyle.danger, 0),
        "vorlaeufig": ("Vorläufig", "❔", discord.ButtonStyle.secondary, 1),
        "ab": ("Abmelden", "✖️", discord.ButtonStyle.secondary, 1),
        "klasse": ("Klasse & Skillung", "🔄", discord.ButtonStyle.secondary, 1),
    }

    def __init__(self, aktion, eid):
        label, emoji, stil, reihe = self.STIL[aktion]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=stil, row=reihe,
                                           custom_id=f"raid:{aktion}:{eid}"))
        self.aktion, self.eid = aktion, eid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["aktion"], match["eid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await anmelden(interaction, self.eid, self.aktion)
        except Exception:
            log.exception("Anmeldung fehlgeschlagen")
            await interaction.followup.send("Das hat leider nicht geklappt – bitte versuch es gleich noch einmal.",
                                            ephemeral=True)


class KlassenAuswahl(discord.ui.View):
    """Ephemere Klassenwahl. Merkt sich die Klasse und führt danach die Anmeldung aus."""

    def __init__(self, eid, rolle):
        super().__init__(timeout=180)
        self.eid, self.rolle = eid, rolle
        auswahl = discord.ui.Select(placeholder="Klasse wählen",
                                    options=[discord.SelectOption(label=k) for k in KLASSEN])
        auswahl.callback = self.gewaehlt
        self.add_item(auswahl)

    async def gewaehlt(self, interaction: discord.Interaction):
        klasse = interaction.data["values"][0]
        await interaction.response.defer(ephemeral=True, thinking=True)
        mit_spec = await spec_speicherbar()
        # Neue Klasse: die alte Skillung passt nicht mehr
        leer = {"spec": None} if mit_spec else {}
        await db.einfuegen("discord_profiles", {"discord_id": str(interaction.user.id), "class": klasse, **leer},
                           konflikt="discord_id")
        if self.rolle:
            await anmelden(interaction, self.eid, self.rolle, klasse)
            return
        # Nur Klasse geändert: eine bestehende Discord-Anmeldung übernimmt die neue Klasse
        bisher = await vorhandene_anmeldung(self.eid, str(interaction.user.id))
        if bisher and bisher["source"] == "discord":
            await db.aendern("discord_event_signups", {"class": klasse, **leer},
                             event_id=f"eq.{self.eid}", discord_id=f"eq.{interaction.user.id}")
            termin = await termin_laden(self.eid)
            if termin:
                await nachricht_aktualisieren(termin, erzwingen=True)
        hinweis = ("" if not bisher or bisher["source"] == "discord" else
                   "\nDu bist mit einem Website-Charakter angemeldet – dessen Klasse änderst du auf der Website.")
        text = f"🔄 Klasse gespeichert: **{klasse}**.{hinweis}"
        if mit_spec and not hinweis:
            return await interaction.followup.send(f"{text}\nWelche Skillung spielst du?",
                                                   view=SkillungsAuswahl(self.eid, klasse, None), ephemeral=True)
        await interaction.followup.send(text, ephemeral=True)


class SkillungsAuswahl(discord.ui.View):
    """Ephemere Wahl der Skillung. Mit charakter_id wird der Website-Charakter geändert, sonst das
    Discord-Profil und die Anmeldung. Ohne rolle stehen alle Skillungen der Klasse zur Wahl; die
    Anmeldung wechselt dann zur Rolle der gewählten Skillung."""

    def __init__(self, eid, klasse, rolle, charakter_id=None, aktuell=None):
        super().__init__(timeout=180)
        self.eid, self.klasse, self.charakter_id = eid, klasse, charakter_id
        auswahl = discord.ui.Select(placeholder="Skillung wählen", options=[
            discord.SelectOption(label=spec, value=f"{r}:{spec}", emoji=ROLLEN[r][0], description=ROLLEN[r][1],
                                 default=spec == aktuell)
            for r, specs in SKILLUNGEN[klasse].items() if rolle in (None, r) for spec in specs])
        auswahl.callback = self.gewaehlt
        self.add_item(auswahl)

    async def gewaehlt(self, interaction: discord.Interaction):
        rolle, spec = interaction.data["values"][0].split(":", 1)
        did = str(interaction.user.id)
        await interaction.response.defer(ephemeral=True, thinking=True)
        if self.charakter_id:
            await db.aendern("characters", {"spec": spec}, id=f"eq.{self.charakter_id}", discord_id=f"eq.{did}")
        else:
            await db.einfuegen("discord_profiles", {"discord_id": did, "class": self.klasse, "spec": spec},
                               konflikt="discord_id")
        termin = await termin_laden(self.eid)
        if termin and anmeldung_offen(termin):
            if not self.charakter_id:
                await db.aendern("discord_event_signups", {"class": self.klasse, "spec": spec, "role": rolle},
                                 event_id=f"eq.{self.eid}", discord_id=f"eq.{did}")
            await nachricht_aktualisieren(termin, erzwingen=True)
        await interaction.followup.send(f"🔄 Gespeichert: **{self.klasse} · {spec}** ({ROLLEN[rolle][1]}).",
                                        ephemeral=True)


# ============================== /raid-BEFEHLE ==============================

class RaidFormular(discord.ui.Modal, title="Neuer Raid"):
    titel = discord.ui.TextInput(label="Titel", placeholder="z. B. Raid-Abend", max_length=120)
    datum = discord.ui.TextInput(label="Beginn (TT.MM.JJJJ HH:MM)", placeholder="31.10.2026 20:00", max_length=16)
    instanz = discord.ui.TextInput(label="Instanz (optional)", required=False, max_length=120)
    plaetze = discord.ui.TextInput(label="Plätze", default=str(STANDARD_PLAETZE), max_length=2)
    beschreibung = discord.ui.TextInput(label="Beschreibung (optional)", style=discord.TextStyle.paragraph,
                                        required=False, max_length=1000)

    def __init__(self, wochen, ping=None):
        super().__init__()
        self.wochen = wochen
        self.ping = ping

    async def on_submit(self, interaction: discord.Interaction):
        try:
            lokal = datetime.strptime(self.datum.value.strip(), "%d.%m.%Y %H:%M")
        except ValueError:
            return await interaction.response.send_message(
                "Das Datum bitte so angeben: **31.10.2026 20:00**", ephemeral=True)
        try:
            plaetze = max(1, min(40, int(self.plaetze.value)))
        except ValueError:
            plaetze = STANDARD_PLAETZE
        await interaction.response.defer(ephemeral=True, thinking=True)

        serie = str(uuid.uuid4()) if self.wochen > 1 else None
        # Wiederholung in Ortszeit, damit die Uhrzeit über die Zeitumstellung hinweg gleich bleibt
        zeilen = [{
            "series_id": serie, "title": self.titel.value.strip(), "instance": self.instanz.value.strip() or None,
            "description": self.beschreibung.value.strip() or None, "max_size": plaetze,
            "starts_at": (lokal + timedelta(weeks=i)).replace(tzinfo=ZONE).astimezone(timezone.utc).isoformat(),
            # Bei Serien pingt nur der erste Termin
            **({"ping": self.ping} if self.ping and i == 0 else {}),
        } for i in range(self.wochen)]
        termine = await db.einfuegen("events", zeilen)
        for termin in termine:
            await nachricht_aktualisieren(termin, erzwingen=True)
        await interaction.followup.send(
            f"✅ {len(termine)} Termin(e) angelegt und in {raid_kanal().mention if raid_kanal() else RAID_KANAL} "
            "gepostet. Sie stehen auch auf der Website unter Termine & Raids.", ephemeral=True)


async def kommende_termine(interaction: discord.Interaction, eingabe: str):
    seit = (jetzt() - timedelta(hours=NACHLAUF_STUNDEN)).isoformat()
    termine = await db.lesen("events", select="id,title,starts_at", starts_at=f"gte.{seit}",
                             order="starts_at.asc", limit="25")
    auswahl = []
    for t in termine:
        name = f"{zeit(t['starts_at']).astimezone(ZONE):%d.%m. %H:%M} – {t['title']}"
        if eingabe.lower() in name.lower():
            auswahl.append(app_commands.Choice(name=name[:100], value=t["id"]))
    return auswahl


raid_befehle = app_commands.Group(name="raid", description="Raid-Termine und Anmeldungen", guild_only=True)


async def nur_raidleitung(interaction):
    if not ist_raidleitung(interaction.user):
        await interaction.response.send_message("Das dürfen nur Raidleiter, Offiziere und der Gildenmeister.",
                                                ephemeral=True)
        return False
    return True


@raid_befehle.command(name="neu", description="Neuen Raid-Termin anlegen und posten")
@app_commands.describe(wochen="Wöchentlich wiederholen: Anzahl Wochen inkl. diesem Termin (1 = einmalig)",
                       ping="Beim Posten @here oder @everyone pingen")
@app_commands.choices(ping=[app_commands.Choice(name="@here (wer online ist)", value="here"),
                            app_commands.Choice(name="@everyone (alle)", value="everyone")])
async def raid_neu(interaction: discord.Interaction, wochen: app_commands.Range[int, 1, 12] = 1,
                   ping: app_commands.Choice[str] | None = None):
    if await nur_raidleitung(interaction):
        await interaction.response.send_modal(RaidFormular(wochen, ping.value if ping else None))


@raid_befehle.command(name="fehlende", description="Raider auflisten, die sich noch nicht gemeldet haben")
@app_commands.describe(termin="Raid-Termin", erwaehnen="Fehlende im Raid-Kanal erwähnen")
@app_commands.autocomplete(termin=kommende_termine)
async def raid_fehlende(interaction: discord.Interaction, termin: str, erwaehnen: bool = False):
    if not await nur_raidleitung(interaction):
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    eintrag = await termin_laden(termin)
    rolle = discord.utils.get(interaction.guild.roles, name=RAIDER_ROLLE)
    if not eintrag or not rolle:
        return await interaction.followup.send("Termin oder Rolle „Raider“ nicht gefunden.", ephemeral=True)
    gemeldet = {a["discord_id"] for a in await anmeldungen_laden(termin)}
    fehlende = [m for m in rolle.members if not m.bot and str(m.id) not in gemeldet]
    if not fehlende:
        return await interaction.followup.send("🎉 Alle Raider haben sich gemeldet.", ephemeral=True)
    liste = ", ".join(m.mention for m in fehlende)
    if erwaehnen and raid_kanal():
        start = int(zeit(eintrag["starts_at"]).timestamp())
        await raid_kanal().send(f"📣 Noch keine Rückmeldung zu **{eintrag['title']}** (<t:{start}:F>): {liste}\n"
                                "Bitte meldet euch an der Raid-Nachricht an oder ab.",
                                allowed_mentions=discord.AllowedMentions(users=True))
    await interaction.followup.send(f"Noch nicht gemeldet ({len(fehlende)}): {liste}"
                                    + ("\n(Im Raid-Kanal erwähnt.)" if erwaehnen else ""),
                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def anmeldung_umschalten(interaction, termin, geschlossen):
    if not await nur_raidleitung(interaction):
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    await db.aendern("events", {"signups_closed": geschlossen}, id=f"eq.{termin}")
    eintrag = await termin_laden(termin)
    if eintrag:
        await nachricht_aktualisieren(eintrag, erzwingen=True)
    await interaction.followup.send("🔒 Anmeldung geschlossen." if geschlossen else "🔓 Anmeldung wieder offen.",
                                    ephemeral=True)


@raid_befehle.command(name="schliessen", description="Anmeldung zu einem Raid vorzeitig schließen")
@app_commands.autocomplete(termin=kommende_termine)
async def raid_schliessen(interaction: discord.Interaction, termin: str):
    await anmeldung_umschalten(interaction, termin, True)


@raid_befehle.command(name="oeffnen", description="Geschlossene Anmeldung wieder öffnen")
@app_commands.autocomplete(termin=kommende_termine)
async def raid_oeffnen(interaction: discord.Interaction, termin: str):
    await anmeldung_umschalten(interaction, termin, False)


@raid_befehle.command(name="absagen", description="Raid absagen (Termin und Anmeldungen werden gelöscht)")
@app_commands.autocomplete(termin=kommende_termine)
async def raid_absagen(interaction: discord.Interaction, termin: str):
    if not await nur_raidleitung(interaction):
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    eintrag = await termin_laden(termin)
    if not eintrag:
        return await interaction.followup.send("Diesen Termin gibt es nicht mehr.", ephemeral=True)
    await db.loeschen("events", id=f"eq.{termin}")
    await als_abgesagt_markieren(eintrag)
    await interaction.followup.send(f"❌ **{eintrag['title']}** wurde abgesagt.", ephemeral=True)


# ============================== ABGLEICH ==============================

# Termine, deren Nachricht der Bot verwaltet: id -> zuletzt bekannte Zeile (für "abgesagt",
# falls der Termin auf der Website gelöscht wird). Überlebt keinen Neustart – dann werden
# gelöschte Termine nicht mehr nachträglich als abgesagt markiert.
bekannte_termine: dict[str, dict] = {}


@tasks.loop(seconds=SYNC_SEKUNDEN)
async def abgleichen():
    try:
        seit = (jetzt() - timedelta(hours=NACHLAUF_STUNDEN)).isoformat()
        termine = await db.lesen("events", select="*", starts_at=f"gte.{seit}", order="starts_at.asc")
        aktuelle = {t["id"] for t in termine}

        for termin in termine:
            await nachricht_aktualisieren(termin)
            bekannte_termine[termin["id"]] = termin
            await erinnern(termin)

        # Auf der Website gelöschte Termine als abgesagt markieren
        for eid in [e for e in bekannte_termine if e not in aktuelle]:
            termin = bekannte_termine.pop(eid)
            if jetzt() < zeit(termin["starts_at"]) and not await termin_laden(eid):
                await als_abgesagt_markieren(termin)
    except Exception:
        log.exception("Raid-Abgleich fehlgeschlagen")


async def erinnern(termin):
    start = zeit(termin["starts_at"])
    if termin.get("reminder_sent") or not (timedelta(0) < start - jetzt() <= timedelta(minutes=ERINNERUNG_MINUTEN)):
        return
    kanal = bot.get_channel(int(termin["discord_channel_id"])) if termin.get("discord_channel_id") else None
    if not kanal:
        return
    ids = {a["discord_id"] for a in await anmeldungen_laden(termin["id"]) if a["status"] in ("dabei", "vorlaeufig")}
    if ids:
        await kanal.send(f"⏰ **{termin['title']}** startet <t:{int(start.timestamp())}:R>! "
                         + " ".join(f"<@{i}>" for i in ids),
                         reference=discord.MessageReference(message_id=int(termin["discord_message_id"]),
                                                            channel_id=kanal.id, fail_if_not_exists=False),
                         allowed_mentions=discord.AllowedMentions(users=True))
    await db.aendern("events", {"reminder_sent": True}, id=f"eq.{termin['id']}")


@abgleichen.before_loop
async def vor_dem_abgleich():
    await bot.wait_until_ready()


# ============================== EINBINDEN (aus bot.py) ==============================

def einrichten(client: discord.Client):
    """In setup_hook aufrufen: Buttons registrieren und /raid-Befehle anlegen."""
    global bot, db, ZONE, SITE_URL
    bot = client
    url, schluessel = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not (url and schluessel):
        log.warning("SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY fehlen – Raid-Anmeldung ist aus.")
        return
    db = Datenbank(url, schluessel)
    ZONE = ZoneInfo(os.environ.get("ZEITZONE", "Europe/Berlin"))
    SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
    client.add_dynamic_items(RaidKnopf)
    client.tree = app_commands.CommandTree(client)
    client.tree.add_command(raid_befehle)


async def starten(client: discord.Client):
    """In on_ready aufrufen: /raid-Befehle für den Server veröffentlichen und Abgleich starten."""
    if db is None or not client.guild:
        return
    # Nur auf diesem Server registrieren (erscheint sofort, nicht erst nach bis zu einer Stunde)
    client.tree.copy_global_to(guild=client.guild)
    await client.tree.sync(guild=client.guild)
    if not klassen_emojis:
        await emojis_laden(client)
    if not abgleichen.is_running():
        abgleichen.start()
