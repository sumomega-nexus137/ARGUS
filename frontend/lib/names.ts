"use client";

// Human display names for engine codes (roads R…, resources C…/V…/P…/EQ…, tasks T…, sectors, scenario variants).
// Codes stay the identifiers; people read names. Names come from /api/areas/{id}/names (see backend
// app/services/naming.py for the rules — nothing is invented: unnamed roads are described by where they are).
import { useQuery } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { useTranslations } from "use-intl";

import { api } from "./api";
import { useLocale } from "./i18n";
import { useDataVersion } from "./queries";
import type { Locale } from "./types";

type Row = { kk?: string | null; ru?: string | null; en?: string | null };
export interface AreaNames {
  area_id: string;
  roads: Record<string, Row & { named: boolean; how: string }>;
  resources: Record<string, Row & { type: string; subtype: string; capacity: number | null; unit: string | null }>;
  tasks: Record<string, Row & Record<string, string>>;
  sectors: Record<string, Row>;
  bridges: Record<string, Row>;
}

export function useAreaNames(areaId: string) {
  const v = useDataVersion(areaId);
  return useQuery({
    queryKey: ["names", areaId, v],
    queryFn: () => api<AreaNames>(`/api/areas/${areaId}/names`),
    enabled: v !== undefined && !!areaId,
    staleTime: 5 * 60_000,
  });
}

const pick = (row: Row | undefined, locale: Locale, fallback: string): string =>
  (row && (row[locale] || row.ru || row.en || row.kk)) || fallback;

/** Param keys of i18n messages that carry engine codes, and how to show them. */
const ROAD_KEYS = new Set(["road", "road_id"]);
const RESOURCE_KEYS = new Set(["resource", "resource_id"]);
const TASK_KEYS = new Set(["task"]);
const MEMBER_KEYS = new Set(["member", "from_member", "to_member"]);

export function useHuman(areaId: string) {
  const { locale } = useLocale();
  const tm = useTranslations("memberShort");
  const q = useAreaNames(areaId);
  const d = q.data;
  const member = useCallback((code: string) => (tm.has(code) ? tm(code) : code), [tm]);
  return useMemo(() => {
    const road = (id: string) => pick(d?.roads[id], locale, id);
    const resource = (id: string) => pick(d?.resources[id], locale, id);
    /** approved action name of the task (short) */
    const task = (code: string) => pick(d?.tasks[code], locale, code);
    /** action — site */
    const taskFull = (code: string) => d?.tasks[code]?.[`${locale}_full`] || code;
    const taskSite = (code: string) => d?.tasks[code]?.[`${locale}_site`] || "";
    const sector = (code: string) => pick(d?.sectors[code], locale, code);
    const bridge = (id: string) => pick(d?.bridges?.[id], locale, id);
    const list = (v: string, f: (x: string) => string) => v.split(/\s*,\s*/).filter(Boolean).map(f).join(", ");
    /** i18n params with codes replaced by names (unknown keys pass through unchanged) */
    const params = <T extends Record<string, unknown>>(p: T | null | undefined): Record<string, string | number> => {
      const out: Record<string, string | number> = {};
      for (const [k, v] of Object.entries(p || {})) {
        if (typeof v === "string" && ROAD_KEYS.has(k)) out[k] = road(v);
        else if (typeof v === "string" && k === "roads") out[k] = list(v, road);
        else if (typeof v === "string" && RESOURCE_KEYS.has(k)) out[k] = resource(v);
        else if (typeof v === "string" && k === "resources") out[k] = list(v, resource);
        else if (typeof v === "string" && TASK_KEYS.has(k)) out[k] = task(v);
        else if (typeof v === "string" && k === "tasks") out[k] = list(v, task);
        else if (typeof v === "string" && MEMBER_KEYS.has(k)) out[k] = member(v);
        else if (typeof v === "number" || typeof v === "string") out[k] = v;
        else if (v === null || v === undefined) out[k] = "—";
        else out[k] = JSON.stringify(v);
      }
      return out;
    };
    return { ready: !!d, road, resource, task, taskFull, taskSite, sector, bridge, member, params, raw: d };
  }, [d, locale, member]);
}

export type Human = ReturnType<typeof useHuman>;
