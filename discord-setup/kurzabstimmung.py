"""Kurzabstimmungen der Website auch per Discord-Buttons - z. B. "Wann raiden wir?"

Jede aktive Kurzabstimmung (quick_polls, von Admins im Website-Dashboard angelegt) bekommt eine
eigene, sich selbst aktualisierende Nachricht mit einem Button je Antwortoption. Ein Klick zählt
als Stimme in derselben Tabelle (quick_poll_votes) wie auf der Website - das Ergebnis ist überall
gleich, egal ob über Discord oder die Website abgestimmt wurde. Es können mehrere Abstimmungen
gleichzeitig aktiv sein, jede bekommt ihre eigene Nachricht.

Nur Discord-Mitglieder, die sich schon mindestens einmal mit Discord auf der Website eingeloggt
UND die Umfrage ausgefüllt haben (responses-Tabelle), können per Button abstimmen - andere werden
höflich auf die Website verwiesen. Der Bot kennt sonst ihre Website-Nutzer-ID nicht (dieselbe
Einschränkung wie bei Direktnachrichten, siehe einladung.py).

Zielkanal pro Abstimmung: was Admins im Website-Dashboard auswählen (quick_polls.target_channel_id,
Auswahl aus discord_channels - diese Liste hält dieser Bot selbst aktuell), sonst
KURZABSTIMMUNG_KANAL_ID aus .env, sonst 📢│ankündigungen. Ändert sich der Zielkanal nachträglich,
zieht die Nachricht um (alte wird gelöscht, neue im neuen Kanal gepostet).

Nutzt dieselbe Datenbank-Verbindung wie raid.py (SUPABASE_* in .env), daher muss raid.einrichten()
vor kurzabstimmung.einrichten() und raid.starten() vor kurzabstimmung.starten() laufen (siehe
bot.py).
"""
import hashlib
import json
import logging
import os

import discord
from discord.ext import tasks

import raid

GILDEN_APP_KANAL = "📢│ankündigungen"
INTERVALL_SEKUNDEN = 30
AKZENTFARBE = 0xC9A227

log = logging.getLogger("gildenbot.kurzabstimmung")
bot: discord.Client | None = None
SITE_URL = ""
KANAL_ID = ""
# poll_id -> zuletzt geposteter Signatur-Hash, verhindert unnötiges Bearbeiten.
signaturen: dict[str, str] = {}


def kanal(ziel_id=None):
    for kid in (ziel_id, KANAL_ID):
        if kid:
            gefunden = bot.get_channel(int(kid))
            if gefunden:
                return gefunden
            log.warning("Kanal-ID %s nicht gefunden", kid)
    return discord.utils.get(bot.guild.text_channels, name=GILDEN_APP_KANAL) if bot.guild else None


async def kanaele_speichern():
    """Hält discord_channels aktuell, damit das Admin-Dashboard einen Kanal per Name statt
    per roher ID auswählen lässt."""
    if not bot.guild:
        return
    zeilen = [{"id": str(c.id), "name": c.name, "position": c.position} for c in bot.guild.text_channels]
    if not zeilen:
        return
    await raid.db.einfuegen("discord_channels", zeilen, konflikt="id")
    ids = ",".join(f'"{z["id"]}"' for z in zeilen)
    await raid.db.loeschen("discord_channels", id=f"not.in.({ids})")


def balken(anteil, breite=12):
    voll = round(anteil * breite)
    return "█" * voll + "░" * (breite - voll)


async def website_user_id(discord_id):
    """Website-Nutzer-ID zu einer Discord-ID, falls die Person die Umfrage schon ausgefüllt hat."""
    treffer = await raid.db.lesen("responses", select="user_id", discord_id=f"eq.{discord_id}")
    return treffer[0]["user_id"] if treffer else None


def poll_embed(poll, optionen, stimmen):
    gesamt = len(stimmen)
    embed = discord.Embed(
        title=f"🗳️ {poll['question']}",
        description=f"Insgesamt **{gesamt}** {'Stimme' if gesamt == 1 else 'Stimmen'}",
        color=AKZENTFARBE,
    )
    for o in optionen:
        anzahl = sum(1 for s in stimmen if s["option_id"] == o["id"])
        anteil = anzahl / gesamt if gesamt else 0
        embed.add_field(name=o["label"][:256], value=f"`{balken(anteil)}` **{anzahl}** · {round(anteil * 100)} %",
                        inline=False)
    if SITE_URL:
        embed.url = SITE_URL + "/"
        embed.set_footer(text="Auch auf der Website abstimmbar")
    return embed


def knopf_ansicht(poll_id, optionen):
    ansicht = discord.ui.View(timeout=None)
    for o in optionen[:25]:
        ansicht.add_item(KurzAbstimmungsKnopf(poll_id, o["id"], o["label"]))
    return ansicht


async def nachricht_aktualisieren(poll, erzwingen=False):
    optionen = await raid.db.lesen("quick_poll_options", select="id,label,sort_order",
                                    poll_id=f"eq.{poll['id']}", order="sort_order.asc")
    if not optionen:
        return
    stimmen = await raid.db.lesen("quick_poll_votes", select="option_id", poll_id=f"eq.{poll['id']}")
    sig = hashlib.sha1(json.dumps(
        {"frage": poll["question"], "optionen": optionen, "stimmen": stimmen}, sort_keys=True, default=str
    ).encode()).hexdigest()
    if not erzwingen and signaturen.get(poll["id"]) == sig:
        return

    embed = poll_embed(poll, optionen, stimmen)
    ansicht = knopf_ansicht(poll["id"], optionen)

    ziel = kanal(poll.get("target_channel_id"))
    if not ziel:
        log.warning("Kanal für Kurzabstimmung nicht gefunden")
        return

    if poll.get("discord_channel_id") and poll.get("discord_message_id"):
        if str(ziel.id) == poll["discord_channel_id"]:
            alter_kanal = bot.get_channel(int(poll["discord_channel_id"]))
            if alter_kanal:
                try:
                    await alter_kanal.get_partial_message(int(poll["discord_message_id"])).edit(
                        embed=embed, view=ansicht)
                    signaturen[poll["id"]] = sig
                    return
                except discord.NotFound:
                    log.info("Kurzabstimmungs-Nachricht fehlt – poste neu")
        else:
            # Zielkanal wurde im Dashboard geändert - alte Nachricht entfernen, neu posten.
            alter_kanal = bot.get_channel(int(poll["discord_channel_id"]))
            if alter_kanal:
                try:
                    await alter_kanal.get_partial_message(int(poll["discord_message_id"])).delete()
                except (discord.NotFound, discord.Forbidden):
                    pass

    nachricht = await ziel.send(embed=embed, view=ansicht)
    await raid.db.aendern(
        "quick_polls", {"discord_channel_id": str(ziel.id), "discord_message_id": str(nachricht.id)},
        id=f"eq.{poll['id']}")
    signaturen[poll["id"]] = sig


@tasks.loop(seconds=INTERVALL_SEKUNDEN)
async def abgleichen():
    try:
        await kanaele_speichern()
    except Exception:
        log.exception("Kanalliste speichern fehlgeschlagen")
    try:
        polls = await raid.db.lesen("quick_polls", select="*", active="eq.true")
        aktive_ids = {p["id"] for p in polls}
        for alt in list(signaturen):
            if alt not in aktive_ids:
                signaturen.pop(alt, None)  # Abstimmung beendet - Nachricht bleibt stehen, wird nicht mehr bearbeitet
        for poll in polls:
            await nachricht_aktualisieren(poll)
    except Exception:
        log.exception("Kurzabstimmungs-Abgleich fehlgeschlagen")


@abgleichen.before_loop
async def vor_dem_abgleich():
    await bot.wait_until_ready()


class KurzAbstimmungsKnopf(discord.ui.DynamicItem[discord.ui.Button],
                           template=r"kurz:(?P<option_id>[0-9a-f-]{36})"):
    """Button an einer Kurzabstimmungs-Nachricht. Die Antwort-ID steckt in der custom_id,
    daher bleibt der Button auch nach einem Neustart des Bots klickbar."""

    def __init__(self, poll_id, option_id, label):
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.secondary,
                                           custom_id=f"kurz:{option_id}"))
        self.poll_id, self.option_id, self.text_label = poll_id, option_id, label

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        option_id = match["option_id"]
        treffer = await raid.db.lesen("quick_poll_options", select="poll_id,label", id=f"eq.{option_id}")
        if not treffer:
            return cls(None, option_id, "?")
        return cls(treffer[0]["poll_id"], option_id, treffer[0]["label"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not self.poll_id:
            await interaction.followup.send("Diese Abstimmung gibt es nicht mehr.", ephemeral=True)
            return

        treffer = await raid.db.lesen("quick_polls", select="*", id=f"eq.{self.poll_id}")
        if not treffer or not treffer[0]["active"]:
            await interaction.followup.send("Diese Abstimmung ist nicht mehr aktiv.", ephemeral=True)
            return
        poll = treffer[0]

        user_id = await website_user_id(interaction.user.id)
        if not user_id:
            seite = f"{SITE_URL}/umfrage" if SITE_URL else "der Website"
            await interaction.followup.send(
                "Dafür brauchst du erst einen Account auf der Website – füll einmal die Umfrage auf "
                f"{seite} aus (Login mit Discord), danach kannst du hier mitstimmen.", ephemeral=True)
            return

        await raid.db.einfuegen(
            "quick_poll_votes", {"poll_id": self.poll_id, "user_id": user_id, "option_id": self.option_id},
            konflikt="poll_id,user_id",
        )
        await nachricht_aktualisieren(poll, erzwingen=True)
        await interaction.followup.send(f"✅ Deine Stimme für **{self.text_label}** wurde gezählt.", ephemeral=True)


# ============================== EINBINDEN (aus bot.py) ==============================

def einrichten(client: discord.Client):
    """In setup_hook aufrufen."""
    global bot, SITE_URL, KANAL_ID
    bot = client
    SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
    KANAL_ID = os.environ.get("KURZABSTIMMUNG_KANAL_ID", "").strip()
    client.add_dynamic_items(KurzAbstimmungsKnopf)


async def starten(client: discord.Client):
    """In on_ready aufrufen, NACH raid.starten() (teilt sich dessen Datenbank-Verbindung)."""
    if raid.db is None or not client.guild:
        return
    if not abgleichen.is_running():
        abgleichen.start()
