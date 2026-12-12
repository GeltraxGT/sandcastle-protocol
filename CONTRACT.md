# Sandcastle Protocol — binding contract

Crazy slate 5. GeltraxGT only. Python 3.10+ stdlib only, no dependencies.
Simulation, labelled as such everywhere. No fabricated numbers: every
published number is produced by `bench/run_bench.py` against the merged core.

## Idea

Services built to dissolve. A tide periodically erases everything; the
service is rebuilt from its recipe. State that must survive is carried out
before the tide, within a carry budget. Compare rebuild cost and downtime
against persistence cost, corruption accumulation, and recovery from failure.

## Package layout (fixed)

- `sandcastle/__init__.py` — re-export public names from `core`.
- `sandcastle/core.py` — Slice A. Simulation engine, no I/O, deterministic.
- `sandcastle/sim.py` — Slice B. Named scenarios + sweeps, uses core only.
- `bin/sandcastle` — Slice B. CLI, executable, exit 0 ok / 2 usage / 1 error.
- `SPEC.md` — Slice B. RFC-style, explicitly not IETF.
- `bench/run_bench.py`, `bench/results.json` — Slice B script; results file
  is generated at integration against merged core (Slice B must not invent it;
  if core is absent the script exits 1 with a clear message).
- `web/index.html`, `web/sandcastle.js`, `web/style.css` — Slice C demo.
  Zero external resources. Honest simulation label on the page.
- `index.html` (root) — redirect to `web/` (coordinator scaffold).
- `tests/test_core.py` (A), `tests/test_bench_cli.py` (B),
  `tests/test_demo.py` (C). `python3 -m unittest discover -s tests -v`
  must pass with any subset of slices present: B and C tests skip cleanly
  (unittest.SkipTest) when their dependency slice is absent.

## Core API (Slice A, binding for B and C)

```python
@dataclass(frozen=True)
class Recipe:
    name: str
    components: tuple[str, ...] = ("api", "worker", "cache")
    build_ticks: int = 8          # rebuild downtime in ticks, >= 1

@dataclass(frozen=True)
class SimConfig:
    ticks: int = 2000
    demand_per_tick: int = 10     # requests offered per tick
    tide_period: int = 200        # ticks between tides (sandcastle only)
    carry_window: int = 20        # ticks before tide when carry-out runs
    carry_capacity: int = 120     # max state items carried per tide
    state_items: int = 100        # state items that want to survive
    state_regen_ticks: int = 50   # ticks to regenerate lost state
    corruption_rate: float = 0.02 # prob/tick of a corruption unit landing
    failure_rate: float = 0.002   # prob/tick of a crash
    repair_interval: int = 500    # persistent: ticks between repairs (0=never)
    seed: int = 42
    # cost model (credits)
    rebuild_cost: float = 50.0
    carry_cost_per_item: float = 0.1
    persistence_cost_per_tick: float = 0.05
    repair_cost: float = 80.0

POLICIES = ("persistent", "sandcastle", "sandcastle_no_carry")

def simulate(policy: str, config: SimConfig = SimConfig(),
             recipe: Recipe = Recipe("castle")) -> dict
```

Invalid policy or invalid config values raise `ValueError`.

### Model rules (must implement, details may be refined if documented)

- One exogenous trace per (config, seed): corruption events, failure
  events, generated up front with `random.Random(seed)` so every policy
  faces the identical trace. Same inputs => identical result dict.
- Each tick: if up, serve `demand_per_tick` requests minus error fraction
  from corruption (`min(0.5, corruption * 0.01)`) minus missing-state
  fraction while lost state regenerates. If down, serve 0.
- Corruption units accumulate while up. Persistent keeps them until a
  repair (every `repair_interval` ticks: costs `repair_cost`, halves
  corruption, no downtime — generous to the baseline, say so).
  Sandcastle corruption resets to 0 at each rebuild, except poisoned
  carry: carried state reintroduces `round(corruption * carried_fraction * 0.25)`
  units. `sandcastle_no_carry` carries nothing, so no poison, all state lost.
- Crash (failure event while up): persistent recovery downtime =
  `4 + corruption // 2` ticks (older, more corrupt = slower to recover).
  Sandcastle just rebuilds early: downtime = `recipe.build_ticks`,
  corruption reset, state treated as at a tide (carry only if the crash
  lands inside a carry window — otherwise uncarried state is lost; this
  is the honest risk of dissolving).
- Tide (sandcastle policies): every `tide_period` ticks the castle
  dissolves; down for `recipe.build_ticks`; carry-out in the preceding
  `carry_window` ticks moves up to `carry_capacity` of `state_items`;
  the rest is lost and regenerates over `state_regen_ticks` (missing
  fraction decays linearly). Carry costs `carry_cost_per_item` per item;
  each rebuild costs `rebuild_cost`.
- Persistent pays `persistence_cost_per_tick` every tick (storage,
  backups, patching the thing that never dies). Sandcastle pays none.

### Result dict (exact keys, all JSON-serialisable)

`policy, ticks, served, offered, availability` (served/offered),
`downtime_ticks, tides, rebuilds, crashes, mean_recovery_ticks`
(0.0 if no crashes), `state_lost_items` (total across tides/crashes),
`final_corruption, peak_corruption, total_cost, cost_breakdown`
(dict with `rebuild, carry, persistence, repair`).

## Scenarios (Slice B, in sim.py)

`SCENARIOS`: dict name -> (description, SimConfig overrides). At least:
`clean` (low corruption/failure), `corrupting` (high corruption),
`failure_prone`, `state_heavy` (state_items >> carry_capacity),
`frequent_tide` (short tide_period). Plus a tide-period sweep
(e.g. 25/50/100/200/400/800) in the benchmark output.

`bench/run_bench.py` writes `bench/results.json`:
`{"generated_by": ..., "scenarios": {name: {policy: result}}, "tide_sweep": [...]}`,
averaging each scenario over at least 5 seeds (mean of numeric fields),
and prints a human table. Deterministic given the core.

CLI: `bin/sandcastle demo|bench|sim <scenario>|--help`.
`demo` prints a short readable comparison; `bench` runs the benchmark;
unknown usage exits 2.

## Demo (Slice C)

Canvas or DOM: castles on a beach, tide rises and washes them away,
rebuild from recipe, carried state shown being carried out before the
tide; a persistent castle beside them accumulating visible corruption.
Controls: tide period, corruption rate, carry capacity sliders; policy
counters (availability, state lost, cost) computed live by a JS mirror of
the model rules (labelled simulation, need not be byte-identical to core).
Loading state, keyboard operable, `prefers-reduced-motion` respected,
status in words not colour alone, zero external resources.

## Honest limits (must appear in README and SPEC)

Simulation only; tick model with chosen constants, results are
parameter-sensitive; repair is generous to the persistent baseline;
carry assumes state is enumerable and exportable in the window; poisoned
carry is modelled crudely; no real deployment, storage, or network.
Expected honest findings to check, not assume: persistent wins when
corruption/failure are rare (rebuild downtime is pure loss); sandcastle
wins under corruption/failure; state-heavy or too-frequent tides lose.

## Workflow

Branch per slice (`slice-a-core`, `slice-b-spec-bench`, `slice-c-demo`),
PR per slice, merge only after green CI (Python 3.10 + 3.12).
Push via `~/workspace/ci-healer-tools/api_push.py <clone> <branch> sandcastle-protocol`.
Identity: GeltraxGT <88043201+GeltraxGT@users.noreply.github.com>.
No backdating. Never read or commit credentials.
