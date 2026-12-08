"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { CloudDownload, Pencil, Plus } from "lucide-react";
import { useState } from "react";
import { useTranslations } from "use-intl";

import { Badge, Button, Empty, ErrorState, Field, InlineNote, inputCls, Loading, Panel } from "@/components/ui/primitives";
import { api, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { num, pickName } from "@/lib/format";
import { useLocale } from "@/lib/i18n";
import { useDataVersion, useInvalidateArea } from "@/lib/queries";
import type { Names } from "@/lib/types";

type Check = { status: string; missing?: string; freeboard_m?: number; water_m?: number; overflow_m3s_per_m?: number;
  volume_m3?: number; pumps_m3h?: number; hours?: number; capacity_m3s?: number; capacity_m3h?: number };
export interface StructureRow {
  id: string; kind: string; names: Names; height_m: number | null; crest_elev_m: number | null; capacity_m3: number | null;
  diameter_m: number | null; slope: number | null; capacity_m3h: number | null; length_m: number | null; source: string;
  verified: boolean; notes: string | null; checks: { expected: Check; worst: Check }; missing: string[];
}
interface Payload { structures: StructureRow[]; members: { expected: string; worst: string }; pumps_m3h: number }

const KINDS = ["DYKE", "DAM", "BASIN", "CULVERT", "RESERVOIR", "CHANNEL", "PUMP_STATION"] as const;
const TONE: Record<string, "ok" | "warn" | "crit" | "muted" | "info"> = {
  SAFE: "ok", DRY: "ok", OK: "info", LOW_FREEBOARD: "warn", OVERTOPPED: "crit", NOT_ASSESSED: "muted",
};

export function useStructures(areaId: string) {
  const v = useDataVersion(areaId);
  return useQuery({ queryKey: ["structures", areaId, v], queryFn: () => api<Payload>(`/api/areas/${areaId}/structures`), enabled: v !== undefined });
}

function CheckLine({ c }: { c: Check }) {
  const t = useTranslations("structures");
  const { locale } = useLocale();
  const n = (v: number | undefined, d = 2) => num(v ?? null, d, locale);
  const parts: string[] = [];
  if (c.water_m !== undefined && c.water_m > 0) parts.push(t("water", { m: n(c.water_m) }));
  if (c.freeboard_m !== undefined && c.freeboard_m !== null && c.status !== "DRY") parts.push(t("freeboard", { m: n(c.freeboard_m) }));
  if (c.overflow_m3s_per_m !== undefined) parts.push(t("overflow", { q: n(c.overflow_m3s_per_m) }));
  if (c.hours !== undefined) parts.push(t("drain", { volume: n(c.volume_m3, 0), pumps: n(c.pumps_m3h, 0), hours: n(c.hours, 1) }));
  if (c.capacity_m3s !== undefined) parts.push(t("culvertQ", { q: n(c.capacity_m3s), qh: n(c.capacity_m3h, 0) }));
  if (c.missing) parts.push(t(`missing.${c.missing}`));
  return (
    <span className="flex flex-wrap items-center gap-1">
      <Badge tone={TONE[c.status] || "muted"} icon={false}>{t(`check.${c.status}`)}</Badge>
      <span className="text-ink-2">{parts.join(" · ")}</span>
    </span>
  );
}

type Form = { id?: string; kind: string; name: string; lon1: string; lat1: string; lon2: string; lat2: string; height_m: string;
  crest_elev_m: string; capacity_m3: string; diameter_m: string; slope: string; capacity_m3h: string; verified: boolean; notes: string };
const EMPTY: Form = { kind: "DYKE", name: "", lon1: "", lat1: "", lon2: "", lat2: "", height_m: "", crest_elev_m: "", capacity_m3: "",
  diameter_m: "", slope: "", capacity_m3h: "", verified: false, notes: "" };
const NUMS = ["height_m", "crest_elev_m", "capacity_m3", "diameter_m", "slope", "capacity_m3h"] as const;
const toNum = (s: string) => (s.trim() === "" ? null : Number(s.replace(",", ".")));

/** Protection / drainage structures: list with screening checks, manual input, OSM import. */
export function StructuresPanel({ areaId }: { areaId: string }) {
  const t = useTranslations("structures");
  const { locale } = useLocale();
  const { can } = useAuth();
  const q = useStructures(areaId);
  const invalidate = useInvalidateArea();
  const [form, setForm] = useState<Form | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: async (f: Form) => {
      const nums = Object.fromEntries(NUMS.map((k) => [k, toNum(f[k])]));
      if (f.id) return api(`/api/structures/${f.id}`, { method: "PATCH", json: { ...nums, verified: f.verified, notes: f.notes || null, ...(f.name ? { [`name_${locale}`]: f.name } : {}) } });
      const a = [Number(f.lon1), Number(f.lat1)];
      const geometry = f.lon2 && f.lat2 ? { type: "LineString", coordinates: [a, [Number(f.lon2), Number(f.lat2)]] } : { type: "Point", coordinates: a };
      return post(`/api/areas/${areaId}/structures`, { kind: f.kind, geometry, ...nums, verified: f.verified, notes: f.notes || null, ...(f.name ? { [`name_${locale}`]: f.name } : {}) });
    },
    onSuccess: () => { setForm(null); setMsg(t("saved")); invalidate(areaId); },
  });
  const imp = useMutation({
    mutationFn: () => post<{ added: number; updated: number }>(`/api/areas/${areaId}/structures/import-osm`, {}),
    onSuccess: (r) => { setMsg(t("imported", { added: r.added, updated: r.updated })); invalidate(areaId); },
  });
  if (q.isLoading) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const rows = q.data?.structures || [];
  const edit = (s: StructureRow) => setForm({ ...EMPTY, id: s.id, kind: s.kind, name: "", verified: s.verified, notes: s.notes || "",
    ...Object.fromEntries(NUMS.map((k) => [k, s[k] === null ? "" : String(s[k])])) });
  const geomOk = form && (form.id || (form.lon1 && form.lat1 && !Number.isNaN(Number(form.lon1)) && !Number.isNaN(Number(form.lat1))));
  return (
    <div className="space-y-3">
      <InlineNote tone="info">{t("intro")}</InlineNote>
      <div className="flex flex-wrap gap-2">
        {can("plan_edit") && <Button size="sm" icon={Plus} onClick={() => setForm({ ...EMPTY })}>{t("add")}</Button>}
        {can("data_admin") && <Button size="sm" variant="ghost" icon={CloudDownload} busy={imp.isPending} onClick={() => imp.mutate()}>{t("importOsm")}</Button>}
      </div>
      {msg && <InlineNote tone="ok">{msg}</InlineNote>}
      {(save.error || imp.error) && <ErrorState error={save.error || imp.error} />}
      {form && (
        <Panel title={form.id ? t("edit") : t("add")}>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            {!form.id && (
              <Field label={t("fields.kind")}>
                <select className={inputCls} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
                  {KINDS.map((k) => <option key={k} value={k}>{t(`kind.${k}`)}</option>)}
                </select>
              </Field>
            )}
            <Field label={t("fields.name")}><input className={inputCls} value={form.name} maxLength={255} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
            {!form.id && (<>
              <Field label={t("fields.start")}><div className="flex gap-1"><input className={inputCls} placeholder="68.35" value={form.lon1} onChange={(e) => setForm({ ...form, lon1: e.target.value })} /><input className={inputCls} placeholder="51.80" value={form.lat1} onChange={(e) => setForm({ ...form, lat1: e.target.value })} /></div></Field>
              <Field label={t("fields.end")} hint={t("fields.endHint")}><div className="flex gap-1"><input className={inputCls} value={form.lon2} onChange={(e) => setForm({ ...form, lon2: e.target.value })} /><input className={inputCls} value={form.lat2} onChange={(e) => setForm({ ...form, lat2: e.target.value })} /></div></Field>
            </>)}
            {NUMS.map((k) => (
              <Field key={k} label={t(`fields.${k}`)}><input className={inputCls} inputMode="decimal" value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></Field>
            ))}
            <Field label={t("fields.notes")}><input className={inputCls} value={form.notes} maxLength={2000} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></Field>
            <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={form.verified} onChange={(e) => setForm({ ...form, verified: e.target.checked })} />{t("fields.verified")}</label>
          </div>
          <div className="mt-2 flex gap-2">
            <Button size="sm" variant="primary" disabled={!geomOk} busy={save.isPending} onClick={() => save.mutate(form)}>{t("save")}</Button>
            <Button size="sm" variant="ghost" onClick={() => setForm(null)}>{t("cancel")}</Button>
          </div>
        </Panel>
      )}
      {rows.length === 0 ? <Empty>{t("none")}</Empty> : (
        <div className="space-y-1.5">
          {rows.map((s) => (
            <div key={s.id} className="rounded-[10px] border border-line bg-panel px-3 py-2 text-[11.5px]">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold text-ink">{pickName(s.names, locale, t(`kind.${s.kind}`))}</div>
                  <div className="text-[10.5px] text-muted">{t(`kind.${s.kind}`)}{s.length_m ? ` · ${t("length", { m: num(s.length_m, 0, locale) })}` : ""} · {t("source")}: {s.source === "MANUAL" ? t("sourceManual") : s.source} · <span className={clsx(s.verified ? "text-ok" : "text-muted")}>{s.verified ? t("verified") : t("unverified")}</span></div>
                </div>
                {can("plan_edit") && <Button size="sm" variant="ghost" icon={Pencil} onClick={() => edit(s)}>{t("edit")}</Button>}
              </div>
              <div className="mt-1 grid grid-cols-1 gap-1 md:grid-cols-2">
                <div><span className="text-[10px] font-semibold uppercase tracking-wide text-muted">{t("expected")}</span><CheckLine c={s.checks.expected} /></div>
                <div><span className="text-[10px] font-semibold uppercase tracking-wide text-muted">{t("worst")}</span><CheckLine c={s.checks.worst} /></div>
              </div>
            </div>
          ))}
        </div>
      )}
      <p className="text-[10.5px] leading-snug text-muted">{t("assumption")}</p>
    </div>
  );
}
