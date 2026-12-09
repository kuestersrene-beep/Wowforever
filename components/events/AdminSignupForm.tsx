"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { adminSaveSignup } from "@/app/termine/actions";
import { SIGNUP_STATUSES } from "@/lib/constants";
import { useI18n } from "@/lib/i18n/LocaleProvider";
import type { Character } from "@/lib/types";

// Admin-only: trägt eine beliebige Person mit einem ihrer Charaktere in
// den Termin ein - für die Kaderplanung, ohne dass sich die Person
// vorher selbst anmelden muss. Charaktere aller Mitglieder stehen zur
// Auswahl (characters hat eine offene select-Policy, siehe
// supabase/schema.sql).
export default function AdminSignupForm({
  eventId,
  characters,
}: {
  eventId: string;
  characters: Character[];
}) {
  const { dict } = useI18n();
  const t = dict.events.admin;
  const [isPending, startTransition] = useTransition();
  const [saved, setSaved] = useState(false);
  const router = useRouter();

  const handleSubmit = (formData: FormData) => {
    setSaved(false);
    startTransition(async () => {
      await adminSaveSignup(formData);
      setSaved(true);
      router.refresh();
    });
  };

  if (characters.length === 0) return null;

  return (
    <div className="panel flex flex-col gap-3 p-4">
      <h3 className="font-heading text-sm text-gold-light">{t.assignTitle}</h3>
      <p className="text-xs text-slate-400">{t.assignHint}</p>
      <form action={handleSubmit} className="flex flex-wrap items-end gap-3">
        <input type="hidden" name="event_id" value={eventId} />
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {t.assignCharacterLabel}
          <select
            name="character_id"
            required
            defaultValue={characters[0]?.id}
            className="min-w-[14rem] rounded-lg border border-gold/30 bg-panel px-3 py-2 text-parchment focus:border-gold focus:outline-none"
          >
            {characters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.display_name} – {c.name} ({dict.labels.class[c.class] ?? c.class}
                {c.spec ? ` ${c.spec}` : ""}/{dict.labels.role[c.role]})
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.statusLabel}
          <select
            name="status"
            required
            defaultValue="dabei"
            className="rounded-lg border border-gold/30 bg-panel px-3 py-2 text-parchment focus:border-gold focus:outline-none"
          >
            {SIGNUP_STATUSES.map((status) => (
              <option key={status} value={status}>
                {dict.labels.signupStatus[status]}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-1 flex-col gap-1 text-xs text-slate-400">
          {dict.events.commentLabel}
          <input
            type="text"
            name="comment"
            maxLength={200}
            placeholder={dict.events.commentPlaceholder}
            className="min-w-[10rem] rounded-lg border border-gold/30 bg-panel px-3 py-2 text-parchment focus:border-gold focus:outline-none"
          />
        </label>
        <button
          type="submit"
          disabled={isPending}
          className="rounded-lg bg-emerald-600 px-4 py-2 font-medium text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isPending ? t.assignSaving : t.assignSave}
        </button>
        {saved && !isPending && (
          <span className="text-sm text-emerald-400">{dict.survey.saved}</span>
        )}
      </form>
    </div>
  );
}
