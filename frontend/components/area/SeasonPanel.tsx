"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "use-intl";

import { Badge, InlineNote } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import { IS_STATIC, shownMode } from "@/lib/staticDemo";

interface SeasonRow { year: number; index: number; spring_peak_m3s: number | null; winter_mm: number; frost_cdd: number; autumn_mm: number }
interface Season {
  mode: string; fetched_at?: string | null; message?: string | null;
  data: null | {
    status: string; seasons: SeasonRow[];
    current: { season: number; index: number | null; category: string; days_into_season?: number; z?: Record<string, number>;
      analogues?: { year: number; spring_peak_m3s: number | null }[]; starts?: string } | null;
    skill: { spearman_index_vs_spring_peak: number | null; n: number };
  };
}

const CAT_TONE: Record<string, "crit" | "warn" | "ok" | "info" | "muted"> = { MUCH_ABOVE: "crit", ABOVE: "warn", NEAR: "info", BELOW: "ok", OFF_SEASON: "muted" };

/** Pre-season severity indicator for one area: index by season since 1991, the season in progress, analogue years. */
export function SeasonPanel({ areaId }: { areaId: string }) {
  const t = useTranslations("season");
  const tm = useTranslations("mode");
  const { locale } = useLocale();
  const q = useQuery({ queryKey: ["season", areaId], queryFn: () => api<Season>(`/api/areas/${areaId}/season`), staleTime: 30 * 60_000, retry: false });
  if (!q.data) return null;
  const s = q.data;
  const mode = shownMode(s.mode);
  if (!s.data || s.data.status !== "OK") {
    return <InlineNote tone="muted" className="text-[11px]">{t("unavailable")} ({tm.has(mode) ? tm(mode) : mode})</InlineNote>;
  }
  const d = s.data;
  const cur = d.current;
  const rows = d.seasons.slice(-36);
  const max = Math.max(2, ...rows.map((r) => Math.abs(r.index)), Math.abs(cur?.index ?? 0));
  const fmt = (v: number) => `${v > 0 ? "+" : ""}${num(v, 1, locale)}`;
  return (
    <div className="space-y-2 rounded-[10px] border border-line bg-panel-2 p-3">
      <div className="flex flex-wrap items-center justify-between gap-1">
        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-muted">{t("title")}</span>
        <span className="flex items-center gap-1">
          <Badge tone={mode === "LIVE" ? "live" : mode === "CACHED" ? "info" : "stale"}>{tm.has(mode) ? tm(mode) : mode}</Badge>
          <Badge tone="muted">{t("indicator")}</Badge>
        </span>
      </div>
      {cur && cur.category !== "OFF_SEASON" && cur.index !== null ? (
        <div>
          <div className="flex flex-wrap items-baseline gap-2">
            <span className="text-sm font-semibold">{t("current", { season: cur.season })}</span>
            <Badge tone={CAT_TONE[cur.category]}>{t(`category.${cur.category}`)}</Badge>
            <span className="tabular text-lg font-bold">{fmt(cur.index)}</span>
          </div>
          <p className="text-[11px] text-ink-2">{t("toDate", { days: cur.days_into_season ?? 0 })}</p>
          {cur.analogues && cur.analogues.length > 0 && (
            <p className="text-[11.5px]">{t("analogues", { years: cur.analogues.map((a) => a.year).join(", ") })}</p>
          )}
        </div>
      ) : cur ? (
        <p className="text-[11.5px] text-ink-2">{t("offSeason", { season: cur.season })}</p>
      ) : null}
      <svg viewBox={`0 0 ${rows.length * 8} 44`} className="h-14 w-full" role="img" aria-label={t("chart")} preserveAspectRatio="none">
        <line x1={0} x2={rows.length * 8} y1={22} y2={22} stroke="var(--color-line-2)" strokeWidth={0.5} />
        {rows.map((r, i) => {
          const h = (Math.abs(r.index) / max) * 20;
          const mark = r.year === 2024 || r.year === cur?.season;
          return (
            <rect key={r.year} x={i * 8 + 1} width={6} y={r.index >= 0 ? 22 - h : 22} height={Math.max(0.6, h)}
              fill={mark ? "var(--color-crit)" : r.index >= 0 ? "var(--color-warn)" : "var(--color-water)"} opacity={mark ? 0.95 : 0.6}>
              <title>{`${r.year}: ${fmt(r.index)}${r.spring_peak_m3s !== null ? ` · ${t("peak", { q: num(r.spring_peak_m3s, 0, locale) })}` : ""}`}</title>
            </rect>
          );
        })}
      </svg>
      <div className="flex justify-between text-[9.5px] text-muted"><span>{rows[0]?.year}</span><span className="text-crit">2024</span><span>{rows[rows.length - 1]?.year}</span></div>
      <p className="text-[10.5px] leading-snug text-muted">
        {d.skill.spearman_index_vs_spring_peak !== null
          ? t("skill", { r: num(d.skill.spearman_index_vs_spring_peak, 2, locale), n: d.skill.n })
          : t("noSkill")}
        {" "}{t("note")}
        {s.fetched_at && <> · {IS_STATIC ? t("snapshot") : t("fetched")} {s.fetched_at.replace("T", " ").slice(0, 16)} UTC</>}
      </p>
    </div>
  );
}
