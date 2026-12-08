"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { useTranslations } from "use-intl";

import { Badge, Button, InlineNote, Loading, Panel } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { IS_STATIC, shownMode } from "@/lib/staticDemo";
import { num, pickName } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import type { Tone } from "@/lib/status";
import type { Names } from "@/lib/types";

interface Row { [k: string]: string }
interface History {
  available: boolean;
  events: (Row & { description_i18n?: Names })[];
  hydrology: Row[];
  event_peak: (Row & { notes_i18n?: Names })[];
  glofas: { rows: Row[]; source: string; quality: string; caveat: string; returned_coordinate?: { lat: number; lon: number } };
  weather: { rows: Row[]; source: string; quality: string };
  satellite?: { flood_item: string; flood_datetime: string; reference_item: string; reference_datetime: string; flood_cloud_cover_percent: number; reason: string };
  scenario_note?: string;
  scenario_limitations?: string[];
  spatial_evidence?: {
    mode: string;
    status: string;
    note: Names;
    items: { id: string; when: string; kind: string; name: Names; description: Names; source_url: string }[];
  };
}

/** Tiny bar/line chart (SVG) for daily context series; values drawn as-is with their unit. */
function DailyChart({ rows, field, color, unit }: { rows: Row[]; field: string; color: string; unit: string }) {
  const tc = useTranslations("history");
  const vals = rows.map((r) => Number(r[field])).filter((v) => Number.isFinite(v));
  if (!vals.length) return null;
  // signed series (e.g. air temperature below 0 °C) are drawn from a zero baseline
  const W = 380, H = 70, max = Math.max(...vals, 0), min = Math.min(...vals, 0);
  const range = Math.max(max - min, 0.001);
  const y0 = (max / range) * H;
  const bw = W / rows.length;
  return (
    <svg viewBox={`0 0 ${W} ${H + 12}`} className="w-full" role="img" aria-label={field}>
      {rows.map((r, i) => {
        const v = Number(r[field]);
        if (!Number.isFinite(v)) return null;
        const h = (Math.abs(v) / range) * H;
        return <rect key={i} x={i * bw + 0.5} y={v >= 0 ? y0 - h : y0} width={Math.max(1, bw - 1)} height={h} fill={color} opacity={v >= 0 ? 0.75 : 0.45}><title>{`${r.date}: ${v} ${unit}`}</title></rect>;
      })}
      {min < 0 && <line x1={0} x2={W} y1={y0} y2={y0} stroke="var(--color-muted)" strokeWidth={0.5} />}
      <text x={0} y={H + 10} fontSize={8} fill="var(--color-muted)">{rows[0]?.date}</text>
      <text x={W} y={H + 10} fontSize={8} fill="var(--color-muted)" textAnchor="end">{rows[rows.length - 1]?.date}</text>
      <text x={W} y={9} fontSize={8} fill="var(--color-muted)" textAnchor="end">{tc("max")} {num(max, 2)} {unit}{min < 0 ? ` · ${tc("min")} ${num(min, 2)} ${unit}` : ""}</text>
    </svg>
  );
}

export function HistoryPanel({ areaId }: { areaId: string }) {
  const th = useTranslations("history");
  const { locale } = useLocale();
  const q = useQuery({ queryKey: ["history", areaId], queryFn: () => api<History>(`/api/areas/${areaId}/history`), staleTime: 3_600_000 });
  if (q.isLoading) return <Loading />;
  if (!q.data?.available) return null;
  const h = q.data;
  return (
    <Panel title={th("title")} right={<Badge tone="info">{th("historical")}</Badge>}>
      <div className="space-y-3 text-[11.5px]">
        <div>
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted">{th("chronology")}</div>
          <ul className="space-y-1">
            {h.events.map((e, i) => (
              <li key={i} className="border-l-2 border-accent/40 pl-2">
                <span className="tabular font-semibold">{(e.timestamp_local || e.event_time || "").replace("T", " ").slice(0, 16)}</span>
                <span className="ml-1 text-muted">· {th.has(`eventType.${(e.event_type || "").toLowerCase()}`) ? th(`eventType.${(e.event_type || "").toLowerCase()}`) : e.event_type}</span>
                <div className="text-ink-2">{e.description_i18n ? pickName(e.description_i18n, locale) : e.description}</div>
                {e.source_url && <a className="text-[10px] text-accent underline" href={e.source_url} target="_blank" rel="noreferrer">{th("source")}</a>}
              </li>
            ))}
          </ul>
        </div>
        {h.event_peak.length > 0 && (
          <InlineNote tone="info">{h.event_peak.map((p) => `${p.event_period}: ${p.value} ${p.unit} — ${p.notes_i18n ? pickName(p.notes_i18n, locale) : p.notes}`).join(" ")}</InlineNote>
        )}
        {h.spatial_evidence?.items?.length ? (
          <div className="rounded-[7px] border border-info/30 bg-info/5 p-2">
            <div className="mb-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-muted">
              <span>{th("officialEvidence")}</span><Badge tone="info">{th("reportedNotModelled")}</Badge>
            </div>
            <p className="mb-2 text-[10.5px] text-muted">{pickName(h.spatial_evidence.note, locale)}</p>
            <ul className="space-y-1.5">
              {h.spatial_evidence.items.map((e) => (
                <li key={e.id} className="border-l-2 border-info/50 pl-2">
                  <div className="font-semibold">{pickName(e.name, locale)} <span className="font-normal text-muted">· {e.when.replace("T", " ").slice(0, 16)}</span></div>
                  <div className="text-ink-2">{pickName(e.description, locale)}</div>
                  <a className="text-[10px] text-accent underline" href={e.source_url} target="_blank" rel="noreferrer">{th("source")}</a>
                </li>
              ))}
            </ul>
            <InlineNote tone="info" className="mt-2">{th("modelSeparation")}</InlineNote>
          </div>
        ) : null}
        {h.satellite && (
          <div>
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted">{th("satellite")}</div>
            <p>{th("satelliteText", { flood: h.satellite.flood_item, ref: h.satellite.reference_item, cloud: num(h.satellite.flood_cloud_cover_percent, 1) })}</p>
            <p className="text-[10.5px] text-muted">{th("noSentinel1")}</p>
          </div>
        )}
        {h.glofas.rows.length > 0 && (
          <div>
            <div className="mb-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-muted">
              <span>{th("glofas")}</span><Badge tone="muted">{th("globalModel")}</Badge>
            </div>
            <DailyChart rows={h.glofas.rows} field="river_discharge" color="var(--color-water)" unit="m³/s" />
            <p className="text-[10px] text-muted">{th("glofasCaveat")}</p>
          </div>
        )}
        {h.weather.rows.length > 0 && (
          <div>
            <div className="mb-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-muted">
              <span>{th("weather")}</span><Badge tone="muted">{th("reanalysis")}</Badge>
            </div>
            <DailyChart rows={h.weather.rows} field="temperature_2m_max" color="var(--color-warn)" unit="°C" />
            <DailyChart rows={h.weather.rows} field="precipitation_sum" color="var(--color-cached)" unit="mm" />
          </div>
        )}
      </div>
    </Panel>
  );
}

interface LiveFeed {
  kind: string; mode: string; status: string; source: string; fetched_at: string | null; age_min: number | null; message: string | null;
  caveats: string[]; returned_coordinate?: { lat: number; lon: number } | null;
  data: { rows: Row[]; unit?: string; snow_depth_m_latest?: number | null } | null;
}

export function LiveContextPanel({ areaId }: { areaId: string }) {
  const tl = useTranslations("live");
  const tf = useTranslations("mode");
  const qc = useQueryClient();
  const [refresh, setRefresh] = useState(false);
  const q = useQuery({
    queryKey: ["liveContext", areaId, refresh],
    queryFn: () => api<{ glofas: LiveFeed; weather: LiveFeed }>(`/api/areas/${areaId}/context/live${refresh ? "?refresh=true" : ""}`),
    staleTime: 300_000,
  });
  const tone = (m: string): Tone => (m === "LIVE" ? "live" : m === "CACHED" ? "info" : m === "STALE" ? "stale" : m === "OFFLINE" ? "offline" : "muted");
  return (
    <Panel title={tl("title")} right={<Button size="sm" icon={RefreshCw} busy={q.isFetching} onClick={() => { setRefresh(true); qc.invalidateQueries({ queryKey: ["liveContext", areaId] }); }}>{tl("refresh")}</Button>}>
      <InlineNote tone="info">{tl("note")}</InlineNote>
      {q.isLoading && <Loading />}
      {q.data && (["glofas", "weather"] as const).map((k) => {
        const f = q.data[k];
        return (
          <div key={k} className="mt-2 rounded-[7px] border border-line p-2 text-[11px]">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold">{f.source}</span>
              <span className="flex items-center gap-1">
                <Badge tone={tone(shownMode(f.mode))}>{tf.has(shownMode(f.mode)) ? tf(shownMode(f.mode)) : f.mode}</Badge>
                <Badge tone="muted">{tl("globalModel")}</Badge>
              </span>
            </div>
            <div className="mt-0.5 text-muted">
              {f.fetched_at ? `${IS_STATIC ? "" : `${tl("dataAge")}: ${tl("minutes", { n: f.age_min !== null ? num(f.age_min, 0) : "—" })} · `}${tl("fetched")} ${f.fetched_at.replace("T", " ").slice(0, 16)} UTC` : tl("noData")}
              {f.message && ` · ${f.message}`}
            </div>
            {f.data?.rows?.length ? <DailyChart rows={f.data.rows} field={k === "glofas" ? "river_discharge" : "precipitation_sum"} color={k === "glofas" ? "var(--color-water)" : "var(--color-cached)"} unit={k === "glofas" ? "m³/s" : "mm"} /> : null}
          </div>
        );
      })}
    </Panel>
  );
}

export function AssumptionsPanel({ assumptions, limitations, note }: { assumptions?: { key: string; note: string }[]; limitations?: string[]; note?: string | null }) {
  const ta = useTranslations("provenance");
  if (!assumptions?.length && !limitations?.length) return null;
  return (
    <Panel title={ta("title")}>
      {note && <p className="mb-2 text-[11px] text-ink-2">{note}</p>}
      {limitations && limitations.length > 0 && (
        <>
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted">{ta("limitations")}</div>
          <ul className="mb-2 list-disc space-y-0.5 pl-4 text-[11px] text-ink-2">{limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </>
      )}
      {assumptions && assumptions.length > 0 && (
        <>
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted">{ta("assumptions")}</div>
          <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-ink-2">{assumptions.map((a) => <li key={a.key}>{a.note}</li>)}</ul>
        </>
      )}
    </Panel>
  );
}
