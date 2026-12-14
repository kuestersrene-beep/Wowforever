"use server";

import { randomUUID } from "node:crypto";
import { revalidatePath } from "next/cache";
import { createClient, createAdminClient } from "@/lib/supabase/server";
import { getDiscordId, isAdmin } from "@/lib/admin";
import { MAX_REPEAT_WEEKS, ROSTER_SLOTS, SIGNUP_STATUSES } from "@/lib/constants";
import { notifyEventCreated, postRoster } from "@/lib/discord";
import type { EventSignupRow, GuildEvent, RosterSlot, SignupStatus } from "@/lib/types";

function revalidateEvents() {
  revalidatePath("/termine", "layout");
}

async function requireUser() {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();

  if (!user) {
    throw new Error("Nicht angemeldet.");
  }
  return { supabase, user };
}

async function requireAdmin() {
  const { user } = await requireUser();
  if (!(await isAdmin(getDiscordId(user)))) {
    throw new Error("Nicht berechtigt.");
  }
}

// Discord-Kanal aus dem Formular (ID aus discord_channels); leer = Raid-Kanal.
function channelFrom(formData: FormData): string | null {
  const id = String(formData.get("target_channel_id") ?? "").trim();
  return /^\d{5,25}$/.test(id) ? id : null;
}

// Ping beim ersten Discord-Post; alles andere = kein Ping.
function pingFrom(formData: FormData): "here" | "everyone" | null {
  const ping = String(formData.get("ping") ?? "");
  return ping === "here" || ping === "everyone" ? ping : null;
}

// ---------- Admin: Termine anlegen/löschen ----------

export async function createEvent(formData: FormData) {
  await requireAdmin();

  const title = String(formData.get("title") ?? "").trim().slice(0, 120);
  const instance = String(formData.get("instance") ?? "").trim().slice(0, 120) || null;
  const description =
    String(formData.get("description") ?? "").trim().slice(0, 1000) || null;
  // starts_at kommt bereits als ISO-Strings (UTC) aus dem Browser, einer
  // pro Woche - dort sind Uhrzeit und Zeitumstellung schon berücksichtigt
  // (siehe components/events/EventCreateForm.tsx).
  const startDates = formData
    .getAll("starts_at")
    .slice(0, MAX_REPEAT_WEEKS)
    .map((v) => new Date(String(v)));
  const maxSize = Math.min(40, Math.max(1, Number(formData.get("max_size")) || 40));

  if (
    !title ||
    startDates.length === 0 ||
    startDates.some((d) => Number.isNaN(d.getTime()))
  ) {
    throw new Error("Titel und Beginn sind erforderlich.");
  }

  const repeatWeeks = startDates.length;
  const seriesId = repeatWeeks > 1 ? randomUUID() : null;
  const targetChannelId = channelFrom(formData);
  const ping = pingFrom(formData);
  const rows = startDates.map((startsAt, i) => ({
    series_id: seriesId,
    title,
    instance,
    description,
    starts_at: startsAt.toISOString(),
    max_size: maxSize,
    // Nur mitschicken, wenn ein Kanal gewählt ist: so klappt das Anlegen
    // auch, solange die Spalte in der Datenbank noch fehlt.
    ...(targetChannelId ? { target_channel_id: targetChannelId } : {}),
    // Bei einer Serie nur der erste Termin, sonst pingt jede Woche einzeln.
    ...(ping && i === 0 ? { ping } : {}),
  }));

  // service_role Key nötig, weil "events" für normale Nutzer:innen nur
  // eine select-Policy hat (siehe supabase/schema.sql).
  const adminSupabase = createAdminClient();
  const { data, error } = await adminSupabase
    .from("events")
    .insert(rows)
    .select("*")
    .order("starts_at", { ascending: true })
    .returns<GuildEvent[]>();

  if (error) {
    throw new Error(`Speichern fehlgeschlagen: ${error.message}`);
  }

  if (data?.[0]) {
    await notifyEventCreated(data[0], repeatWeeks);
  }

  revalidateEvents();
}

// Bearbeitet genau einen Termin (auch wenn er zu einer Serie gehört).
// Anmeldungen und Aufstellung bleiben erhalten.
export async function updateEvent(formData: FormData) {
  await requireAdmin();

  const eventId = String(formData.get("event_id") ?? "");
  const title = String(formData.get("title") ?? "").trim().slice(0, 120);
  const instance = String(formData.get("instance") ?? "").trim().slice(0, 120) || null;
  const description =
    String(formData.get("description") ?? "").trim().slice(0, 1000) || null;
  // Wie beim Anlegen: ISO-String aus dem Browser (dessen Zeitzone gilt).
  const startsAt = new Date(String(formData.get("starts_at") ?? ""));
  const maxSize = Math.min(40, Math.max(1, Number(formData.get("max_size")) || 40));

  if (!eventId || !title || Number.isNaN(startsAt.getTime())) {
    throw new Error("Titel und Beginn sind erforderlich.");
  }

  const targetChannelId = channelFrom(formData);
  // Ein vorher gewählter Kanal darf auch wieder geleert werden.
  const hadChannel = formData.get("had_channel") === "1";

  const adminSupabase = createAdminClient();
  const { error } = await adminSupabase
    .from("events")
    .update({
      title,
      instance,
      description,
      starts_at: startsAt.toISOString(),
      max_size: maxSize,
      ...(targetChannelId || hadChannel ? { target_channel_id: targetChannelId } : {}),
    })
    .eq("id", eventId);

  if (error) {
    throw new Error(`Speichern fehlgeschlagen: ${error.message}`);
  }

  revalidateEvents();
}

export async function deleteEvent(eventId: string, wholeSeries: boolean) {
  await requireAdmin();

  const adminSupabase = createAdminClient();
  const { data: event } = await adminSupabase
    .from("events")
    .select("*")
    .eq("id", eventId)
    .maybeSingle<GuildEvent>();

  if (!event) return;

  // Bei einer Serie nur diesen und alle späteren Termine löschen -
  // vergangene Abende bleiben als Historie erhalten.
  const query =
    wholeSeries && event.series_id
      ? adminSupabase
          .from("events")
          .delete()
          .eq("series_id", event.series_id)
          .gte("starts_at", event.starts_at)
      : adminSupabase.from("events").delete().eq("id", eventId);

  const { error } = await query;
  if (error) {
    throw new Error(`Löschen fehlgeschlagen: ${error.message}`);
  }

  revalidateEvents();
}

// ---------- Mitglieder: an-/abmelden ----------

export async function saveSignup(formData: FormData) {
  const { supabase, user } = await requireUser();

  const eventId = String(formData.get("event_id") ?? "");
  const characterId = String(formData.get("character_id") ?? "");
  const status = String(formData.get("status") ?? "") as SignupStatus;
  const comment = String(formData.get("comment") ?? "").trim().slice(0, 200) || null;

  if (!eventId || !characterId || !SIGNUP_STATUSES.includes(status)) {
    throw new Error("Bitte Charakter und Status wählen.");
  }

  // Ob der Charakter wirklich der eigenen Person gehört, prüft die
  // RLS-Policy "insert/update own signup" in der Datenbank.
  const { error } = await supabase.from("event_signups").upsert({
    event_id: eventId,
    user_id: user.id,
    character_id: characterId,
    status,
    comment,
  });

  if (error) {
    throw new Error(`Speichern fehlgeschlagen: ${error.message}`);
  }

  // Falls die Person sich vorher nur über Discord angemeldet hatte, diese
  // Anmeldung entfernen - sonst stünde sie doppelt in der Liste.
  await removeDiscordOnlySignup(eventId, getDiscordId(user));

  revalidateEvents();
}

// ---------- Admin: Charaktere für Raidplanung direkt eintragen ----------

// Admins tragen damit einen beliebigen Charakter (nicht nur den eigenen)
// in einen Termin ein - für die Kaderplanung, ohne dass die Person sich
// vorher selbst anmelden muss.
export async function adminSaveSignup(formData: FormData) {
  await requireAdmin();

  const eventId = String(formData.get("event_id") ?? "");
  const characterId = String(formData.get("character_id") ?? "");
  const status = String(formData.get("status") ?? "") as SignupStatus;
  const comment = String(formData.get("comment") ?? "").trim().slice(0, 200) || null;

  if (!eventId || !characterId || !SIGNUP_STATUSES.includes(status)) {
    throw new Error("Bitte Charakter und Status wählen.");
  }

  const adminSupabase = createAdminClient();
  const { data: character } = await adminSupabase
    .from("characters")
    .select("user_id, discord_id")
    .eq("id", characterId)
    .maybeSingle<{ user_id: string; discord_id: string }>();

  if (!character) {
    throw new Error("Charakter nicht gefunden.");
  }

  const { error } = await adminSupabase.from("event_signups").upsert({
    event_id: eventId,
    user_id: character.user_id,
    character_id: characterId,
    status,
    comment,
  });

  if (error) {
    throw new Error(`Speichern fehlgeschlagen: ${error.message}`);
  }

  await removeDiscordOnlySignup(eventId, character.discord_id);
  revalidateEvents();
}

export async function adminRemoveSignup(eventId: string, userId: string) {
  await requireAdmin();

  const adminSupabase = createAdminClient();
  const { error } = await adminSupabase
    .from("event_signups")
    .delete()
    .eq("event_id", eventId)
    .eq("user_id", userId);

  if (error) {
    throw new Error(`Löschen fehlgeschlagen: ${error.message}`);
  }

  await adminSupabase.from("event_roster").delete().eq("event_id", eventId).eq("user_id", userId);

  revalidateEvents();
}

async function removeDiscordOnlySignup(eventId: string, discordId: string | null) {
  if (!discordId) return;
  await createAdminClient()
    .from("discord_event_signups")
    .delete()
    .eq("event_id", eventId)
    .eq("discord_id", discordId);
}

export async function removeSignup(eventId: string) {
  const { supabase, user } = await requireUser();

  const { error } = await supabase
    .from("event_signups")
    .delete()
    .eq("event_id", eventId)
    .eq("user_id", user.id);

  if (error) {
    throw new Error(`Löschen fehlgeschlagen: ${error.message}`);
  }

  // Auch die eigene Einteilung entfernen, sonst wäre man bei einer
  // erneuten Anmeldung sofort wieder bestätigt. event_roster hat keine
  // Policies, daher service_role - aber nur für die eigene Zeile.
  const adminSupabase = createAdminClient();
  await adminSupabase
    .from("event_roster")
    .delete()
    .eq("event_id", eventId)
    .eq("user_id", user.id);

  revalidateEvents();
}

// ---------- Admin: Aufstellung ----------

export async function setRosterSlot(
  eventId: string,
  person: { userId: string | null; discordId: string },
  slot: RosterSlot | null
) {
  await requireAdmin();

  const validSlot = slot && ROSTER_SLOTS.includes(slot) ? slot : null;

  // service_role Key nötig, weil event_roster und discord_event_signups
  // bewusst keine Schreib-Policies haben. Anmeldungen nur über Discord
  // (ohne Website-Konto) tragen ihre Einteilung direkt in der Zeile.
  const adminSupabase = createAdminClient();
  const { error } = !person.userId
    ? await adminSupabase
        .from("discord_event_signups")
        .update({ roster_slot: validSlot })
        .eq("event_id", eventId)
        .eq("discord_id", person.discordId)
    : validSlot
      ? await adminSupabase
          .from("event_roster")
          .upsert({ event_id: eventId, user_id: person.userId, slot: validSlot })
      : await adminSupabase
          .from("event_roster")
          .delete()
          .eq("event_id", eventId)
          .eq("user_id", person.userId);

  if (error) {
    throw new Error(`Speichern fehlgeschlagen: ${error.message}`);
  }

  revalidateEvents();
}

export async function postRosterToDiscord(eventId: string): Promise<boolean> {
  await requireAdmin();

  const adminSupabase = createAdminClient();
  const { data: event } = await adminSupabase
    .from("events")
    .select("*")
    .eq("id", eventId)
    .maybeSingle<GuildEvent>();
  if (!event) return false;

  const { data: signups } = await adminSupabase
    .from("event_signups_overview")
    .select("*")
    .eq("event_id", eventId)
    .returns<EventSignupRow[]>();

  return postRoster(event, signups ?? []);
}
