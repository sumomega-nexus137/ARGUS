"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { FileSpreadsheet, Printer } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "use-intl";

import { useAreaCtx } from "@/components/area/AreaContext";
import { ScreenHeader } from "@/components/common/ScreenHeader";
import { Button, ErrorState, Loading, StatusBadge } from "@/components/ui/primitives";
import { api, apiFetch } from "@/lib/api";
import { countdown, dateTime, num, pickName } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import { IS_STATIC } from "@/lib/staticDemo";
import type { Names } from "@/lib/types";

interface Brief {
  area: { names: Names }; op_time: string; clock_mode: string; reference_time: string; generated_at: string; status: string;
  members: { expected: string; worst: string };
  people: { expected: number; worst: number }; buildings: { expected: number; worst: number };
  cut_off: { count: number; population: number; earliest: number | null; now: number;
    sectors: { code: string; names: Names; isolated_now: boolean; access_lost_at: number | null; population: number }[] };
  roads: { count: number; list: { road_id: string; state: string; closes_at: number | null }[] };
  plan: null | { name: string; version: number; health: string | null; next: { task: string; minutes: number; latest_departure: number } | null };
  stress: null | { n_feasible: number; n_scenarios: number };
  decisions: { id: string; version: number; status: string; origin: string }[];
  risks: ({ kind: "TASK"; task: string; nodes: string[] } | { kind: "ROAD"; road: string; state: string; closes_at: number | null } |
    { kind: "FACILITY"; names: Names; flood_in_min: number | null; flooded_now: boolean })[];
}

/** One A4 page for the akim: five numbers, three risks, decisions due today. Prints cleanly (browser → PDF). */
export default function BriefPage() {
  const { areaId, area, fmt, human } = useAreaCtx();
  const t = useTranslations("brief");
  const tr = useTranslations("road");
  const { locale } = useLocale();
  const q = useQuery({ queryKey: ["brief", areaId, area?.data_version], queryFn: () => api<Brief>(`/api/areas/${areaId}/brief`), enabled: !!area });
  const xlsx = async () => {
    const r = await apiFetch(`/api/areas/${areaId}/export/tasks.xlsx?lang=${locale}`);
    if (!r.ok) return;
    const url = URL.createObjectURL(await r.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: `argus_${areaId}_tasks.xlsx` });
    a.click();
    URL.revokeObjectURL(url);
  };
  if (q.isLoading || !area) return <div className="p-3"><ScreenHeader screen="brief" /><Loading /></div>;
  if (q.isError || !q.data) return <div className="p-3"><ScreenHeader screen="brief" /><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>;
  const b = q.data;
  const n = (v: number) => num(v, 0, locale);
  const big = (label: string, value: string, sub?: string, tone?: string) => (
    <div className="rounded-[12px] border border-line bg-panel p-3 print:border-black/30">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-muted">{label}</div>
      <div className={clsx("display mt-1 text-[26px] leading-none", tone)}>{value}</div>
      {sub && <div className="mt-1 text-[12px] text-ink-2">{sub}</div>}
    </div>
  );
  return (
    <div className="mx-auto max-w-4xl space-y-3 p-3 print:max-w-none print:p-0">
      <div className="no-print">
        <ScreenHeader screen="brief" right={
          <div className="flex gap-2">
            {!IS_STATIC && <Button size="sm" icon={FileSpreadsheet} onClick={xlsx}>{t("xlsx")}</Button>}
            <Button size="sm" variant="primary" icon={Printer} onClick={() => window.print()}>{t("print")}</Button>
          </div>
        } />
      </div>
      <section className="space-y-3 rounded-[14px] border border-line bg-panel-2 p-4 print:border-0 print:bg-white print:p-0">
        <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-2">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted">ARGUS FloodOps · {t("title")}</div>
            <h1 className="display text-[22px]">{pickName(b.area.names, locale)}</h1>
          </div>
          <div className="text-right text-[12px] text-ink-2">
            <div>{t("asOf", { time: dateTime(b.op_time, area.utc_offset_min) })}</div>
            <StatusBadge ns="status" code={b.status} />
          </div>
        </header>

        <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
          {big(t("people"), n(b.people.expected), t("worst", { v: n(b.people.worst) }), "text-crit")}
          {big(t("buildings"), n(b.buildings.expected), t("worst", { v: n(b.buildings.worst) }))}
          {big(t("cutOff"), n(b.cut_off.count), b.cut_off.earliest !== null ? t("cutOffFrom", { time: fmt(b.cut_off.earliest), people: n(b.cut_off.population) }) : b.cut_off.now ? t("cutOffNow", { n: b.cut_off.now }) : t("none"), b.cut_off.count ? "text-warn" : undefined)}
          {big(t("roads"), n(b.roads.count), b.roads.list[0] ? `${human.road(b.roads.list[0].road_id)} · ${tr(b.roads.list[0].state)}` : t("none"))}
          {big(t("plan"), b.plan?.health ? (b.plan.health === "PLAN_VALID" ? t("planOk") : t("planRisk")) : t("noPlan"),
            b.stress ? t("reliability", { f: b.stress.n_feasible, n: b.stress.n_scenarios }) : t("noStress"), b.plan?.health === "PLAN_VALID" ? "text-ok" : "text-crit")}
          {big(t("next"), b.plan?.next ? countdown(b.plan.next.minutes) : "—", b.plan?.next ? `${human.task(b.plan.next.task)} · ${t("startBy", { time: fmt(b.plan.next.latest_departure) })}` : undefined, "text-warn")}
        </div>
        <p className="text-[11.5px] text-muted">{t("variants", { expected: b.members.expected, worst: b.members.worst })}</p>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <h2 className="mb-1 text-[13px] font-bold uppercase tracking-wide text-ink-2">{t("risks")}</h2>
            <ol className="list-decimal space-y-1 pl-5 text-[13.5px]">
              {b.risks.length === 0 && <li>{t("none")}</li>}
              {b.risks.map((r, i) => (
                <li key={i}>
                  {r.kind === "TASK" && t("riskTask", { task: human.task(r.task) })}
                  {r.kind === "ROAD" && (r.closes_at !== null ? t("riskRoad", { road: human.road(r.road), state: tr(r.state), time: fmt(r.closes_at) }) : t("riskRoadNow", { road: human.road(r.road), state: tr(r.state) }))}
                  {r.kind === "FACILITY" && t(r.flooded_now ? "riskFacilityNow" : "riskFacility", { name: pickName(r.names, locale), time: r.flood_in_min !== null ? countdown(r.flood_in_min) : "—" })}
                </li>
              ))}
            </ol>
          </div>
          <div>
            <h2 className="mb-1 text-[13px] font-bold uppercase tracking-wide text-ink-2">{t("decisions")}</h2>
            <ul className="space-y-1 text-[13.5px]">
              {b.decisions.length === 0 && <li>{t("noDecisions")}</li>}
              {b.decisions.map((d) => (
                <li key={d.id} className="flex flex-wrap items-center gap-2">
                  <StatusBadge ns="planStatus" code={d.status} />
                  <span>{t("decision", { v: d.version })}</span>
                  <Link href={`/area/${areaId}/plan?v=${d.id}`} className="no-print text-accent underline">{t("open")}</Link>
                </li>
              ))}
            </ul>
            {b.cut_off.sectors.length > 0 && (
              <>
                <h2 className="mb-1 mt-3 text-[13px] font-bold uppercase tracking-wide text-ink-2">{t("areasCut")}</h2>
                <ul className="space-y-0.5 text-[13px]">
                  {b.cut_off.sectors.map((s) => (
                    <li key={s.code}>{pickName(s.names, locale)} — {s.isolated_now ? t("isolatedNow") : t("isolatedAt", { time: fmt(s.access_lost_at) })} · {t("peopleN", { n: n(s.population) })}</li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </div>
        <footer className="border-t border-line pt-2 text-[11px] leading-snug text-muted">
          {area.data_profile === "historical" ? t("footHistorical") : t("footLive")} {t("foot")}
        </footer>
      </section>
    </div>
  );
}
