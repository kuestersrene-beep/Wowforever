import { createAdminClient } from "@/lib/supabase/server";
import type { DiscordChannel } from "@/lib/types";

// Discord-Textkanäle zur Auswahl in Admin-Formularen (Termine,
// Kurzabstimmungen). Die Liste hält der Bot aktuell
// (discord-setup/kurzabstimmung.py); lesen nur über den service_role Key.
export async function loadDiscordChannels(): Promise<DiscordChannel[]> {
  const { data } = await createAdminClient()
    .from("discord_channels")
    .select("id, name, position")
    .order("position", { ascending: true })
    .returns<DiscordChannel[]>();
  return data ?? [];
}
