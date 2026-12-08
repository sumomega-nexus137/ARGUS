"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "use-intl";

import { Badge, Loading, Panel } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { dateTime, num } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import { shownMode } from "@/lib/staticDemo";

interface Item { id: string; datetime: string | null; kind: string; platform: string | null; orbit: string | null; cloud_cover: number | null; flood_extent_href?: string | null }
interface Cat { status: string; items: Item[]; error?: string }
interface Scenes { mode: string; fetched_at?: string; window: { from: string; to: string }; catalogues: Record<string, Cat> }

/** Satellite passes over the area (Sentinel-1 radar, Sentinel-2 optical) and Copernicus GFM flood maps. */
export function SatellitePanel({ areaId, utcOffset }: { areaId: string; utcOffset: number }) {
  const t = useTranslations("eo");
  const tm = useTranslations("mode");
  const { locale } = useLocale();
  const q = useQuery({ queryKey: ["eo", areaId], queryFn: () => api<Scenes>(`/api/areas/${areaId}/eo/scenes`), staleTime: 30 * 60_000, retry: false });
  if (q.isLoading) return <Panel title={t("title")}><Loading /></Panel>;
  if (!q.data) return null;
  const mode = shownMode(q.data.mode);
  const cats = q.data.catalogues || {};
  return (
    <Panel title={t("title")} right={<Badge tone={mode === "LIVE" ? "live" : mode === "CACHED" ? "info" : "stale"}>{tm.has(mode) ? tm(mode) : mode}</Badge>}>
      <p className="mb-2 text-[11px] text-muted">{t("window", { from: dateTime(q.data.window.from, utcOffset), to: dateTime(q.data.window.to, utcOffset) })}</p>
      {Object.keys(cats).length === 0 && <p className="text-[11.5px] text-muted">{t("notConfigured")}</p>}
      {(["S1", "S2", "GFM"] as const).map((k) => {
        const c = cats[k];
        if (!c) return null;
        return (
          <div key={k} className="mb-2 text-[11.5px]">
            <div className="flex flex-wrap items-baseline justify-between gap-1">
              <span className="font-semibold">{t(`kind.${k}`)}</span>
              <span className="text-muted">{c.status === "OK" ? t("count", { n: c.items.length }) : t("unavailable")}</span>
            </div>
            <ul className="mt-0.5 space-y-0.5 text-ink-2">
              {c.items.slice(0, 4).map((it) => (
                <li key={it.id}>
                  {it.datetime ? dateTime(it.datetime, utcOffset) : "—"} · {it.platform || "—"}
                  {it.cloud_cover !== null && it.cloud_cover !== undefined ? ` · ${t("cloud", { p: num(it.cloud_cover, 0, locale) })}` : ""}
                  {it.flood_extent_href ? <> · <a href={it.flood_extent_href} target="_blank" rel="noreferrer" className="text-accent underline">{t("floodMap")}</a></> : null}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      <p className="text-[10.5px] leading-snug text-muted">{t("note")}</p>
    </Panel>
  );
}
