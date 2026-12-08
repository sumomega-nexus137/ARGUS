# ARGUS FloodOps — method

This document states the computational method in a form suitable for a paper, a copyright description or a
discussion with a patent attorney. Code references are given for every step.

## 1. Problem

A flood response plan is a set of tasks `T = {t₁…tₙ}`. Each task has an approved action (setup, execution and
safety buffer times, required crews / vehicles / pumps), a work site, assigned resources and a planned departure.
Flood forecasts tell *where* water will be. Headquarters need to know whether the plan *will still work* as the water
rises: whether the roads to each site stay passable long enough, and what breaks first if the situation worsens.

## 2. Inputs

* Flood scenario: an ensemble of members (e.g. LOW / BASE / HIGH), each a time series of water-above-ground rasters
  `h_m(x, t)` (precomputed; ARGUS does not run hydrodynamics). Atbasar: gradient-boosting susceptibility trained on the
  Sentinel-2 mask of April 2024 with river-relative terrain features (no x/y coordinates), constrained by stage and
  connectivity to the river (`docs/REAL_DATA_PIPELINE.md`).
* Road graph `G = (V, E)` from OpenStreetMap; every edge `e` sampled every 25 m, with an embankment height `z_e`
  (0.3 m assumed when unsurveyed).
* Sites, facilities, sectors (analysis grid cells), buildings, aggregated population (WorldPop), resources.

## 3. Time-dependent passability (`app/services/routing/access.py`)

For each edge sample `s` and time `t`, the carriageway depth is `d_s(t) = h(x_s, t) − z_e`. An edge is OPEN when
`max_s d_s(t) < d_restricted`, RESTRICTED (travelled at a reduced speed) when `d_restricted ≤ max_s d_s(t) < d_closed`,
CLOSED otherwise; defaults 0.10 m and 0.30 m (0.60 m for high-clearance vehicles), configurable; bridges close at
their deck clearance. Field reports override the model (verified > model). This gives, for every edge, the intervals in
which it is restricted or closed and therefore a time-dependent graph `G(t)`.

## 4. Latest safe action time (`app/services/deadlines/windows.py`)

For task `t` at site `p` served from base `b`:

```
T_loss(t)  = min( time the site floods beyond its work-depth limit,
                  time the last route from p back to a safe base is lost (egress),
                  time a road the task protects closes )
T_safe(t)  = T_loss(t) − T_travel(b → p, G(t)) − T_setup − T_execution − T_buffer
```

`T_travel` is the shortest travel time on `G(t)` at the departure time, so a road closing *during* the journey is
respected. The task is FEASIBLE if `departure ≤ T_safe`, AT_RISK if the slack `T_safe − departure` is below a
threshold, INFEASIBLE otherwise (no route, missed window, missing resources, dependency or constraint violation).

## 5. Plan stress test (`app/services/stress_test/engine.py`)

The fixed plan is re-evaluated by the same evaluator under a set `P` of perturbations: higher water (next higher
ensemble member(s)), flood evolution shifted earlier by 60 / 120 min, each road on the plan's routes closing 60 min
earlier, route unavailability, each assigned crew departing 30 min late, vehicle / pump unavailability, and
combinations (higher water + earlier peak; higher water + delay of the most loaded crew) — 23 cases for the Atbasar
plan. The reliability of the plan is

```
R = |{p ∈ P : no task is INFEASIBLE under p}| / |P|
```

shown as "the plan holds in k of N checks". `R` is a share of evaluated cases, not a probability of success. A
per-task criticality (number of perturbations in which each task fails) identifies the weakest task.

## 6. Alternatives and re-evaluation (`app/services/optimization/`)

Alternative plans are built with Google OR-Tools CP-SAT under policy weights set by a person (life safety,
critical infrastructure, economic loss, balanced) and hard constraints. Every alternative is then **re-evaluated by
the same evaluator and the same stress test** as the human plan, so improvements are measured, not asserted
(Atbasar: R = 9/23 = 0.391 for the human plan, 0.462 for the best alternative, deterministic solver).

## 7. Causal explanation (`app/services/planning/causality.py`)

For every failing or at-risk task the evaluator emits a chain of typed nodes from the first cause to the effect, e.g.
`HIGHER_WATER_LEVEL (BASE → HIGH) → ROAD_CLOSES_EARLIER (road, from, to) → RESOURCE_LOSES_ACCESS (crew) →
TASK_MISSES_WINDOW (task)`. Nodes carry codes; the interface and the printed report render them with human names
(`app/services/naming.py`).

## 8. Human approval

No plan changes without a person: DRAFT → REVIEWED → APPROVED → ACTIVE, every step audited. A recomputation after
new data creates a new DRAFT version for approval; the approved plan is never replaced silently.

## 9. Resident risk card (`app/services/resident.py`)

A 100 m grid over the area: for each cell the maximum water above ground over the horizon for the expected and the
highest member, and the first time it reaches 0.10 m. Level 0 no threat; 1 possible (highest member only); 2 expected
(expected member ≥ 0.10 m); 3 danger to life (expected ≥ 0.70 m). A street is judged by points every ~100 m along
it (highest level and the share affected); the sector's access-loss time gives "the road out may be cut off at …".

## 10. Pre-season severity indicator (`app/services/season.py`)

At the area centre, from ERA5-Land (Open-Meteo): winter precipitation 1 Nov–31 Mar, freezing index
`Σ max(0, −T_mean)` over the same months, and September–October precipitation. Each is a z-score against the
1991–2020 seasons; the index is their mean. In season, sums run to today and are compared with past seasons to the
same day; the nearest past seasons are reported as analogues. The index is checked against GloFAS v4 spring peak
discharge (15 Mar–31 May) with the Spearman rank correlation and `n`. It is an indicator, not a forecast.

## 11. Screening checks of structures (`app/services/hydraulics/checks.py`)

Freeboard = crest height − modelled water above ground at the structure (surfaces are modelled without the
structure: conservative screening). Overflow per metre `q = 1.7·H^1.5`. Basin storage `Σ max(0, z_spill − z)·A_cell`
and the time `V / Σ Q_pumps` to empty it. Culvert full-pipe capacity `Q = (1/n)·A·R^(2/3)·S^(1/2)`. Missing inputs
give NOT_ASSESSED with the input needed.

## 12. What is claimed as new

Not the individual components — time-dependent road accessibility, flood mapping and evacuation optimisation are all
published. The combination is: per-task latest safe action time on a time-dependent road graph, a fixed-plan stress
test over typed perturbations with a reliability share, re-evaluation of optimised alternatives by the same evaluator,
and a typed causal chain from the hazard change to the failing task. A technical-result formulation for a patent claim
must be prepared with a patent attorney; the repository is public (MIT), so prior disclosure must be checked first.

## 13. Limits (stated in the interface)

30 m terrain; embankment and bridge clearances assumed; GloFAS / ERA5 are global models; Atbasar validation is a
same-event spatial holdout (IoU 0.588, precision 0.816, recall 0.678, F1 0.741), not forecast skill; plans and
resources are exercise data; ice jams are not modelled.
