"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertOctagon, AlertTriangle, CheckCircle2, Clock, Construction, Droplets, Gauge, LocateFixed, MapPin, Phone, Search, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { useTranslations } from "use-intl";

import { LanguageSwitcher } from "@/components/shell/LanguageSwitcher";
import { Loading } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { dateTime, num, pickName } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import type { Names } from "@/lib/types";

interface PublicArea { id: string; names: Names; mode: string; data_profile: string; center: [number, number]; bbox: [number, number, number, number] }
type Cell = [number, number, number, number | null, number | null, number, number];
interface Street { id: string; kk: string | null; ru: string | null; en: string | null; lon: number; lat: number; points: [number, number][] }
interface Sector { code: string; names: Names; access_lost_at: number | null; isolated_now: boolean; polygon: [number, number][] }
interface Grid {
  area_id: string; names: Names; mode: string; scenario_mode: string; data_profile: string; is_demo: boolean;
  reference_time: string; now_min: number; utc_offset_min: number; cells: Cell[]; sectors: Sector[]; streets: Street[];
  shelters: { names: Names; lon: number; lat: number }[]; grid: { cell_m: number; match_m: number };
}
interface Result { level: number; share: number; onset: number | null; depth: number; sector: Sector | null; inside: boolean; label: string }

const LEVEL_STYLE = [
  { icon: CheckCircle2, box: "border-ok/50 bg-ok/10", text: "text-ok" },
  { icon: AlertTriangle, box: "border-watch/60 bg-watch/10", text: "text-watch" },
  { icon: ShieldAlert, box: "border-warn/60 bg-warn/10", text: "text-warn" },
  { icon: AlertOctagon, box: "border-crit/70 bg-crit/10", text: "text-crit" },
];

function metres(a: [number, number], b: [number, number]): number {
  const k = Math.PI / 180;
  const x = (b[0] - a[0]) * k * Math.cos(((a[1] + b[1]) / 2) * k);
  const y = (b[1] - a[1]) * k;
  return Math.sqrt(x * x + y * y) * 6371000;
}

function inPolygon(p: [number, number], ring: [number, number][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > p[1] !== yj > p[1] && p[0] < ((xj - xi) * (p[1] - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Risk at a set of points (one place or a whole street): highest level, share of points affected, earliest onset. */
function assess(g: Grid, pts: [number, number][], label: string): Result {
  let level = 0;
  let onset: number | null = null;
  let depth = 0;
  let affected = 0;
  for (const p of pts) {
    let best: Cell | null = null;
    let bd = Infinity;
    for (const c of g.cells) {
      if (Math.abs(c[1] - p[1]) > 0.002 || Math.abs(c[0] - p[0]) > 0.003) continue;
      const d = metres(p, [c[0], c[1]]);
      if (d < bd) { bd = d; best = c; }
    }
    if (!best || bd > g.grid.match_m) continue;
    affected++;
    if (best[2] > level) level = best[2];
    const on = best[2] >= 2 ? best[3] : best[4];
    if (on !== null && (onset === null || on < onset)) onset = on;
    depth = Math.max(depth, best[2] >= 2 ? best[5] : best[6]);
  }
  const mid = pts[Math.floor(pts.length / 2)];
  const sector = g.sectors.find((s) => inPolygon(mid, s.polygon)) || null;
  const inside = !!sector || affected > 0;
  return { level, share: pts.length ? affected / pts.length : 0, onset, depth, sector, inside, label };
}

export default function ResidentPage() {
  const t = useTranslations("resident");
  const { locale } = useLocale();
  const areas = useQuery({ queryKey: ["publicAreas"], queryFn: () => api<PublicArea[]>("/api/public/areas") });
  const [areaId, setAreaId] = useState<string | null>(null);
  const aid = areaId ?? areas.data?.[0]?.id ?? null;
  const grid = useQuery({ queryKey: ["resident", aid], queryFn: () => api<Grid>(`/api/public/areas/${aid}/resident`), enabled: !!aid, staleTime: 5 * 60_000 });
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [geoErr, setGeoErr] = useState<string | null>(null);
  const g = grid.data;

  const matches = useMemo(() => {
    if (!g || query.trim().length < 2) return [];
    const q = query.trim().toLowerCase();
    return g.streets.filter((s) => [s.kk, s.ru, s.en].some((n) => n && n.toLowerCase().includes(q))).slice(0, 8);
  }, [g, query]);

  const time = (m: number | null) => {
    if (m === null || !g) return "—";
    return dateTime(new Date(new Date(g.reference_time).getTime() + m * 60000).toISOString(), g.utc_offset_min);
  };
  const streetName = (s: Street) => (locale === "kk" ? s.kk : locale === "en" ? s.en : s.ru) || s.ru || s.id;

  const locate = () => {
    setGeoErr(null);
    if (!g || !navigator.geolocation) { setGeoErr(t("geoUnavailable")); return; }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const p: [number, number] = [pos.coords.longitude, pos.coords.latitude];
        const r = assess(g, [p], t("myLocation"));
        if (!r.inside) setGeoErr(t("outside"));
        else setResult(r);
      },
      () => setGeoErr(t("geoDenied")),
      { enableHighAccuracy: true, timeout: 10000 },
    );
  };

  const st = result ? LEVEL_STYLE[result.level] : null;
  const actions = result ? [1, 2, 3].map((i) => t(`actions.${result.level}.${i}`)).filter(Boolean) : [];
  const lost = result?.sector?.access_lost_at ?? null;
  return (
    <div className="min-h-screen bg-bg">
      <header className="chrome chrome-bar sticky top-0 z-10 flex items-center justify-between gap-2 px-4 py-2.5">
        <Link href="/resident" className="flex items-center gap-2">
          <span aria-hidden className="grid h-8 w-8 place-items-center rounded-[9px] bg-white/18 text-white ring-1 ring-white/25"><Gauge className="h-4 w-4" /></span>
          <span className="leading-tight"><span className="display block text-[14px]">ARGUS</span><span className="block text-[11px] text-muted">{t("subtitle")}</span></span>
        </Link>
        <LanguageSwitcher />
      </header>

      <main className="mx-auto max-w-xl space-y-4 px-4 py-5">
        <div>
          <h1 className="display text-[24px] leading-tight text-ink">{t("title")}</h1>
          <p className="mt-1 text-[15px] text-ink-2">{t("lead")}</p>
        </div>

        {areas.data && areas.data.length > 1 && (
          <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={t("area")}>
            {areas.data.map((a) => (
              <button key={a.id} role="radio" aria-checked={a.id === aid} onClick={() => { setAreaId(a.id); setResult(null); setQuery(""); }}
                className={clsx("rounded-full border px-4 py-2 text-[14px] font-semibold", a.id === aid ? "border-accent-2 bg-accent-2 text-white" : "border-line-2 bg-panel text-ink-2")}>
                {pickName(a.names, locale)}
              </button>
            ))}
          </div>
        )}

        {(areas.isLoading || grid.isLoading) && <Loading />}
        {g && (
          <section className="space-y-3 rounded-[16px] border border-line bg-panel p-4 shadow-[var(--shadow-card)]">
            <button onClick={locate} className="flex w-full items-center justify-center gap-2 rounded-[12px] bg-accent-2 px-4 py-3.5 text-[16px] font-semibold text-white active:translate-y-px">
              <LocateFixed className="h-5 w-5" aria-hidden />{t("useLocation")}
            </button>
            <div className="text-center text-[12px] text-muted">{t("or")}</div>
            <label className="block">
              <span className="mb-1 block text-[13px] font-semibold text-ink-2">{t("street")}</span>
              <span className="flex items-center gap-2 rounded-[12px] border border-line-2 bg-panel px-3 py-2.5">
                <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden />
                <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("streetPlaceholder")}
                  className="w-full bg-transparent text-[16px] text-ink outline-none placeholder:text-muted" />
              </span>
            </label>
            {matches.length > 0 && (
              <ul className="divide-y divide-line overflow-hidden rounded-[12px] border border-line">
                {matches.map((s) => (
                  <li key={s.id}>
                    <button onClick={() => { setResult(assess(g, s.points.length ? s.points : [[s.lon, s.lat]], streetName(s))); setQuery(""); }}
                      className="flex w-full items-center gap-2 px-3 py-3 text-left text-[15px] hover:bg-panel-2">
                      <MapPin className="h-4 w-4 shrink-0 text-accent" aria-hidden />{streetName(s)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {geoErr && <p role="alert" className="text-[14px] text-warn">{geoErr}</p>}
          </section>
        )}

        {result && st && (
          <section aria-live="polite" className={clsx("rise space-y-3 rounded-[16px] border-2 p-4", st.box)}>
            <div className="text-[13px] font-semibold text-ink-2">{result.label}</div>
            <div className={clsx("flex items-start gap-2", st.text)}>
              <st.icon className="mt-0.5 h-7 w-7 shrink-0" aria-hidden />
              <div>
                <h2 className="display text-[20px] leading-tight">{t(`level.${result.level}.title`)}</h2>
                <p className="mt-1 text-[15px] text-ink">{t(`level.${result.level}.text`)}</p>
              </div>
            </div>
            {result.level > 0 && (
              <ul className="space-y-1 text-[15px] text-ink">
                {result.onset !== null && <li className="flex gap-2"><Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />{t("when", { time: time(result.onset) })}</li>}
                {result.depth > 0 && <li className="flex gap-2"><Droplets className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />{t("depth", { m: num(result.depth, 1, locale) })}</li>}
                {result.share > 0 && result.share < 0.99 && result.label !== t("myLocation") && <li className="flex gap-2"><MapPin className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />{t("partOfStreet", { pct: Math.round(result.share * 100) })}</li>}
              </ul>
            )}
            {result.sector && (result.sector.isolated_now || lost !== null) && (
              <p className="flex gap-2 text-[15px] font-semibold text-crit"><Construction className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />{result.sector.isolated_now ? t("cutOffNow") : t("cutOff", { time: time(lost) })}</p>
            )}
            <div>
              <div className="mb-1 text-[13px] font-bold uppercase tracking-wide text-ink-2">{t("whatToDo")}</div>
              <ol className="list-decimal space-y-1 pl-5 text-[15px] text-ink">{actions.map((a) => <li key={a}>{a}</li>)}</ol>
            </div>
            <p className="text-[14px] text-ink-2">{g && g.shelters.length ? t("shelter", { name: pickName(g.shelters[0].names, locale) }) : t("shelterUnknown")}</p>
            <a href="tel:112" className="flex items-center justify-center gap-2 rounded-[12px] border-2 border-crit bg-panel px-4 py-3 text-[17px] font-bold text-crit">
              <Phone className="h-5 w-5" aria-hidden />{t("call112")}
            </a>
          </section>
        )}

        {g && (
          <footer className="space-y-1 text-[12px] leading-snug text-muted">
            <p className="font-semibold text-ink-2">{g.data_profile === "historical" ? (g.scenario_mode === "HISTORICAL" ? t("modeHistorical") : t("modeExercise")) : g.is_demo ? t("modeDemo") : t("modeLive")}</p>
            <p>{t("basis", { time: time(g.now_min) })}</p>
            <p>{t("disclaimer")}</p>
            <p><Link href="/login" className="text-accent underline">{t("staff")}</Link></p>
          </footer>
        )}
      </main>
    </div>
  );
}
