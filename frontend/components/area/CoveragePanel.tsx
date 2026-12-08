"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { CheckCircle2, CircleDashed, CircleSlash, Gauge, MinusCircle } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "use-intl";

import { Loading, Panel } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { dateTime, num } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import { useDataVersion } from "@/lib/queries";

export interface CoverageItem { key: string; status: string; source: string; params: Record<string, string | number | boolean | null> }
export interface Coverage { area_id: string; items: CoverageItem[]; summary: Record<string, number> }

const ICON = { USED: CheckCircle2, PARTIAL: MinusCircle, INDICATOR: Gauge, NOT_USED_NO_DATA: CircleDashed, NOT_MODELLED: CircleSlash } as const;
const TONE: Record<string, string> = { USED: "text-ok", PARTIAL: "text-warn", INDICATOR: "text-accent", NOT_USED_NO_DATA: "text-muted", NOT_MODELLED: "text-muted" };
const STRUCTURE_KEYS = new Set(["DYKES", "BASINS", "CULVERTS", "RESERVOIRS"]);

export function useCoverage(areaId: string) {
  const v = useDataVersion(areaId);
  return useQuery({ queryKey: ["coverage", areaId, v], queryFn: () => api<Coverage>(`/api/areas/${areaId}/coverage`), enabled: v !== undefined });
}

/** “What the calculation accounts for” — computed by the backend from the loaded data, every gap stated. */
export function CoveragePanel({ areaId, compact = false, utcOffset = 300 }: { areaId: string; compact?: boolean; utcOffset?: number }) {
  const t = useTranslations("coverage");
  const { locale } = useLocale();
  const q = useCoverage(areaId);
  if (q.isLoading) return <Panel title={t("title")}><Loading /></Panel>;
  if (!q.data) return null;
  const params = (it: CoverageItem) => {
    const p: Record<string, string | number> = {};
    for (const [k, v] of Object.entries(it.params)) {
      if (k === "fetched_at") p.fetched = typeof v === "string" ? dateTime(v, utcOffset) : "—";
      else if (k === "simulation") p.simulation = v ? "yes" : "no";
      else if (typeof v === "number") p[k] = k === "count" || k.startsWith("with") ? v : num(v, 0, locale);
      else p[k] = v === null || v === undefined ? "—" : String(v);
    }
    for (const k of ["count", "with_height", "with_volume", "with_size", "total", "total_m3h"]) if (p[k] === undefined) p[k] = 0;
    if (p.fetched === undefined) p.fetched = "—";
    if (p.simulation === undefined) p.simulation = "no";
    return p;
  };
  const detail = (it: CoverageItem) => {
    const specific = `detail.${it.key}.${it.status}`;
    if (t.has(specific)) return t(specific, params(it));
    const generic = `detail.${it.key}.default`;
    return t.has(generic) ? t(generic, params(it)) : "";
  };
  const s = q.data.summary;
  return (
    <Panel title={t("title")} right={<span className="text-[10.5px] text-muted">{t("summary", { used: (s.USED || 0) + (s.PARTIAL || 0), indicator: s.INDICATOR || 0, missing: (s.NOT_USED_NO_DATA || 0) + (s.NOT_MODELLED || 0) })}</span>}>
      <ul className={clsx("grid gap-1.5", compact ? "grid-cols-1" : "grid-cols-1 md:grid-cols-2")}>
        {q.data.items.map((it) => {
          const Icon = ICON[it.status as keyof typeof ICON] || CircleDashed;
          return (
            <li key={it.key} className="flex gap-2 rounded-[8px] border border-line/70 bg-panel-2/60 px-2 py-1.5">
              <Icon aria-hidden className={clsx("mt-0.5 h-4 w-4 shrink-0", TONE[it.status])} />
              <div className="min-w-0 text-[11.5px] leading-snug">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="font-semibold text-ink">{t(`item.${it.key}`)}</span>
                  <span className={clsx("text-[10.5px] font-semibold uppercase tracking-wide", TONE[it.status])}>{t(`status.${it.status}`)}</span>
                </div>
                <p className="text-ink-2">{detail(it)}</p>
                {!compact && STRUCTURE_KEYS.has(it.key) && it.status !== "USED" && (
                  <Link href={`/area/${areaId}/data?tab=structures`} className="text-[10.5px] font-semibold text-accent underline">{t("howTo")}</Link>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 text-[10.5px] text-muted">{t("note")}</p>
    </Panel>
  );
}
