"use client";

import { useRef, useTransition } from "react";
import { useRouter } from "next/navigation";
import { createEvent, updateEvent } from "@/app/termine/actions";
import { INSTANCES, MAX_REPEAT_WEEKS } from "@/lib/constants";
import { useI18n } from "@/lib/i18n/LocaleProvider";
import type { DiscordChannel, GuildEvent } from "@/lib/types";

const inputClass =
  "rounded-lg border border-gold/30 bg-panel px-3 py-2 text-parchment focus:border-gold focus:outline-none";

// ISO-Zeitpunkt -> Wert für <input type="datetime-local"> in der lokalen
// Zeitzone des Browsers.
function toLocalInputValue(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(
    d.getHours()
  )}:${pad(d.getMinutes())}`;
}

// Ohne "event": neuen Termin anlegen (optional wöchentlich wiederholt).
// Mit "event": diesen einen Termin bearbeiten. Das Bearbeiten-Formular
// wird erst nach Klick auf "Bearbeiten" gerendert (nur im Browser), so
// passt die vorausgefüllte Uhrzeit zur Zeitzone des Browsers.
export default function EventForm({
  event,
  channels = [],
  onDone,
}: {
  event?: GuildEvent;
  // Discord-Textkanäle zur Auswahl (vom Bot gepflegt); leer = keine Auswahl.
  channels?: DiscordChannel[];
  onDone?: () => void;
}) {
  const { dict } = useI18n();
  const [isPending, startTransition] = useTransition();
  const router = useRouter();
  const formRef = useRef<HTMLFormElement>(null);

  const handleSubmit = (formData: FormData) => {
    // datetime-local liefert die Uhrzeit ohne Zeitzone. Im Browser in
    // ISO-Strings umrechnen, damit die lokale Zeit der Admin-Person gilt
    // und nicht die Zeitzone des Servers. Wiederholungen werden hier per
    // setDate(+7) berechnet statt serverseitig mit +7x24h, damit sie über
    // die Zeitumstellung hinweg dieselbe Uhrzeit behalten.
    const local = String(formData.get("starts_at_local") ?? "");
    const weeks = Math.min(
      MAX_REPEAT_WEEKS,
      Math.max(1, Number(formData.get("repeat_weeks")) || 1)
    );
    formData.delete("starts_at");
    for (let i = 0; i < weeks; i++) {
      const date = new Date(local);
      date.setDate(date.getDate() + i * 7);
      formData.append("starts_at", date.toISOString());
    }
    startTransition(async () => {
      if (event) {
        await updateEvent(formData);
      } else {
        await createEvent(formData);
        formRef.current?.reset();
      }
      router.refresh();
      onDone?.();
    });
  };

  return (
    <form
      ref={formRef}
      action={handleSubmit}
      className="panel flex flex-col gap-3 border-gold-dark p-4"
    >
      <h2 className="font-heading text-sm text-gold-light">
        {event ? dict.events.admin.editTitle : dict.events.admin.createTitle}
      </h2>
      {event && <input type="hidden" name="event_id" value={event.id} />}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.admin.titleLabel}
          <input
            type="text"
            name="title"
            required
            maxLength={120}
            placeholder={dict.events.admin.titlePlaceholder}
            defaultValue={event?.title}
            className={inputClass}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.admin.instanceLabel}
          <input
            type="text"
            name="instance"
            list="instance-suggestions"
            maxLength={120}
            defaultValue={event?.instance ?? ""}
            className={inputClass}
          />
          <datalist id="instance-suggestions">
            {INSTANCES.map((i) => (
              <option key={i} value={i} />
            ))}
          </datalist>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.admin.startsAtLabel}
          <input
            type="datetime-local"
            name="starts_at_local"
            required
            defaultValue={event ? toLocalInputValue(event.starts_at) : undefined}
            className={inputClass}
          />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            {dict.events.admin.maxSizeLabel}
            <input
              type="number"
              name="max_size"
              min={1}
              max={40}
              defaultValue={event?.max_size ?? 40}
              className={inputClass}
            />
          </label>
          {/* Beim Bearbeiten nicht: das betrifft immer nur diesen Termin. */}
          {!event && (
            <label className="flex flex-col gap-1 text-xs text-slate-400">
              {dict.events.admin.repeatLabel}
              <select name="repeat_weeks" defaultValue="1" className={inputClass}>
                <option value="1">{dict.events.admin.repeatOnce}</option>
                {Array.from({ length: MAX_REPEAT_WEEKS - 1 }, (_, i) => i + 2).map((n) => (
                  <option key={n} value={n}>
                    {dict.events.admin.repeatWeekly.replace("{n}", String(n))}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>
      <p className="text-xs text-slate-500">
        {event ? dict.events.admin.editHint : dict.events.admin.repeatHint}
      </p>
      {channels.length > 0 && (
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.admin.channelLabel}
          <select
            name="target_channel_id"
            defaultValue={event?.target_channel_id ?? ""}
            className={inputClass}
          >
            <option value="">{dict.events.admin.channelDefault}</option>
            {channels.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <span className="text-slate-500">{dict.events.admin.channelHint}</span>
        </label>
      )}
      {event?.target_channel_id && <input type="hidden" name="had_channel" value="1" />}
      {/* Nur beim Anlegen: der Ping geht einmal mit dem ersten Post raus. */}
      {!event && (
        <label className="flex flex-col gap-1 text-xs text-slate-400">
          {dict.events.admin.pingLabel}
          <select name="ping" defaultValue="" className={inputClass}>
            <option value="">{dict.events.admin.pingNone}</option>
            <option value="here">@here</option>
            <option value="everyone">@everyone</option>
          </select>
          <span className="text-slate-500">{dict.events.admin.pingHint}</span>
        </label>
      )}
      <label className="flex flex-col gap-1 text-xs text-slate-400">
        {dict.events.admin.descriptionLabel}
        <textarea
          name="description"
          rows={4}
          maxLength={1000}
          defaultValue={event?.description ?? ""}
          className={inputClass}
        />
        <span className="text-slate-500">{dict.events.admin.descriptionHint}</span>
      </label>
      <div className="flex items-center gap-3">
        <button
          type="submit"
          disabled={isPending}
          className="rounded-lg bg-emerald-600 px-4 py-2 font-medium text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {event
            ? isPending
              ? dict.events.admin.saving
              : dict.events.admin.saveChanges
            : isPending
              ? dict.events.admin.creating
              : dict.events.admin.create}
        </button>
        {event && onDone && (
          <button
            type="button"
            onClick={onDone}
            disabled={isPending}
            className="text-sm text-slate-400 underline-offset-2 hover:underline"
          >
            {dict.characters.cancel}
          </button>
        )}
      </div>
    </form>
  );
}
