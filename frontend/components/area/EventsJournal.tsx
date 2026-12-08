"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "use-intl";

import { Badge, InlineNote, Loading, Panel } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { pickName } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import type { Names } from "@/lib/types";

interface Ev {
  date: string; place: string; kind: string; text: Names; source: string; source_date: string; url: string | null;
  links?: { label: string; url: string }[]; note: Names | null; verification: string;
}

const STATUS_TONE: Record<string, "ok" | "info" | "warn" | "muted" | "crit"> = {
  LINKED: "ok", PARTIAL: "info", CORRECTED: "warn", NO_LINK: "muted", DISPUTED: "crit",
};

/** Flood events 2024–2026 from public reports — every figure with its source, date, links and how far it was confirmed. */
export function EventsJournal({ areaId }: { areaId: string }) {
  const t = useTranslations("journal");
  const { locale } = useLocale();
  const q = useQuery({ queryKey: ["journal", areaId], queryFn: () => api<{ events: Ev[] }>(`/api/events/journal?area_id=${areaId}`) });
  if (q.isLoading) return <Panel title={t("title")}><Loading /></Panel>;
  const events = q.data?.events || [];
  if (!events.length) return null;
  const years = Array.from(new Set(events.map((e) => e.date.slice(0, 4)))).sort();
  return (
    <Panel title={t("title")} right={<Badge tone="info">{t("checked")}</Badge>}>
      <InlineNote tone="info" className="mb-2">{t("note")}</InlineNote>
      {years.map((y) => (
        <div key={y} className="mb-2">
          <div className="mb-1 text-[12px] font-bold text-ink">{y}</div>
          <ul className="space-y-1 text-[11.5px] leading-snug">
            {events.filter((e) => e.date.startsWith(y)).map((e, i) => (
              <li key={i} className={e.kind === "access" ? "rounded-[7px] border border-warn/40 bg-warn/5 px-2 py-1" : "px-2"}>
                <span>{pickName(e.text, locale)}</span>
                <span className="text-muted"> — {e.source}, {e.source_date}</span>
                {(e.links?.length ? e.links : e.url ? [{ label: t("link"), url: e.url }] : []).map((l) => (
                  <span key={l.url}> · <a href={l.url} target="_blank" rel="noreferrer" className="text-accent underline">{l.label}</a></span>
                ))}
                <span className="ml-1 inline-block align-middle">
                  <Badge tone={STATUS_TONE[e.verification] ?? "muted"}>{t.has(`status.${e.verification}`) ? t(`status.${e.verification}`) : t("unverified")}</Badge>
                </span>
                {e.note && <div className="text-[10.5px] text-muted">{pickName(e.note, locale)}</div>}
                {e.kind === "access" && <div className="text-[10.5px] font-semibold text-warn">{t("accessNote")}</div>}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </Panel>
  );
}
