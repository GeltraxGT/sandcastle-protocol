# Sandcastle Protocol

Services built to dissolve. A tide periodically erases everything, the
service is rebuilt from its recipe, and state that must survive is
carried out before the tide — within a carry budget. What does dissolving
buy, and what does it cost, against a service that never dies?

**Live demo:** https://geltraxgt.github.io/sandcastle-protocol/
**Spec:** [SPEC.md](SPEC.md) (RFC-style, explicitly not IETF)

![Demo: tide has washed the sandcastles away, rebuilding from recipe, carried crates on high ground, persistent castle cracked](docs/screenshots/demo.png)

![Tide cycle: carry-out, wash-away, rebuild](docs/screenshots/tide.gif)

This is a **simulation**. A tick model with chosen constants, Python
stdlib only. No real deployment, storage, or network is involved, and
the numbers below describe the model, not production systems.

## The idea

Three policies face the identical seeded trace of corruption events and
crashes (2,000 ticks, 10 requests offered per tick):

- **persistent** — never dissolves. Pays a persistence cost every tick
  (storage, backups, patching), accumulates corruption between repairs
  (repair every 500 ticks halves corruption with *no downtime* —
  deliberately generous to the baseline), and recovers from crashes
  more slowly the more corrupt it is (`4 + corruption // 2` ticks).
- **sandcastle** — dissolves every tide period (default 200 ticks),
  down 8 ticks to rebuild from its recipe, corruption reset to zero.
  In the 20 ticks before the tide it carries out up to 120 of its 100
  state items; uncarried state is lost and regenerates over 50 ticks.
  Carried state can be **poisoned**: it reintroduces a quarter of the
  corruption, scaled by the carried fraction.
- **sandcastle_no_carry** — dissolves and carries nothing. No poison,
  but all state is lost at every tide. The ablation.

A crash makes a sandcastle rebuild early — but carry only happens inside
the carry window, so a crash at the wrong moment loses uncarried state.
That is the honest risk of dissolving, and it shows up in the numbers.

## Benchmark (real run, `bench/results.json`, mean of 5 seeds)

| scenario | persistent avail. | sandcastle avail. | no-carry avail. | sandcastle state lost | cost P / S |
|---|---:|---:|---:|---:|---:|
| clean | **0.991** | 0.949 | 0.836 | 80 | 340 / 580 |
| corrupting | 0.499 | **0.729** | 0.668 | 420 | 324 / 750 |
| failure_prone | **0.794** | 0.561 | 0.485 | 2,940 | 308 / 2,070 |
| state_heavy | **0.889** | 0.798 | 0.775 | 6,840 | 340 / 768 |
| frequent_tide | **0.889** | 0.807 | 0.343 | 180 | 340 / 2,502 |

Tide-period sweep at default corruption: sandcastle availability peaks
at a 400-tick tide (0.882) and still does not beat persistent (0.889);
at a 25-tick period it collapses to 0.676 with cost 4,848. Longer tides
are cheaper and nearly as available — but the longer the tide, the less
"dissolving" is doing anything.

### Honest reading

- **Dissolving pays in exactly one regime: heavy corruption.** At a
  0.15/tick corruption rate, sandcastle availability is 0.729 vs
  persistent 0.499 — rebuilding clean beats repairing a rotting service.
  Even there it **costs more than twice as much** (750 vs 324 credits):
  rebuilds are dearer than persistence plus generous repairs at these
  constants. Availability is bought, not saved.
- **Clean systems should not dissolve.** Persistent wins availability
  (0.991 vs 0.949) and cost; rebuild downtime is pure loss.
- **Failure-prone is the worst case, not the best.** Intuition says
  "just rebuild" helps crashes; the model says the opposite (0.561 vs
  0.794, cost 2,070 vs 308). Crashes land outside the carry window, so
  state is lost again and again (2,940 items) and every early rebuild
  is billed. Dissolving is a *scheduled* discipline; unscheduled
  dissolution is just data loss with extra steps.
- **State-heavy and frequent tides lose**, as expected: carry capacity
  is the binding constraint, and downtime paid too often dominates.
- **Extreme corruption saturates.** At corruption rate 1.0 the error
  fraction caps at 0.5 for everyone and poisoned carry keeps the
  rebuilt castle above the cap, so sandcastle (0.488) loses to
  persistent (0.506) again. The advantage is a moderate-corruption
  band, not a law of nature.
- Carrying state is worth it: no-carry loses to carry in every scenario
  despite avoiding poison entirely.

## Run it

```sh
git clone https://github.com/GeltraxGT/sandcastle-protocol.git
cd sandcastle-protocol
./bin/sandcastle demo          # readable comparison
./bin/sandcastle bench         # all scenarios + tide sweep, writes bench/results.json
./bin/sandcastle sim corrupting
python3 -m unittest discover -s tests -v
```

Exit codes: 0 ok, 2 usage, 1 error.

## Layout

- `sandcastle/core.py` — simulation engine, deterministic, no I/O
- `sandcastle/sim.py` — named scenarios and the tide sweep
- `bench/run_bench.py` — benchmark; `bench/results.json` is generated
- `web/` — beach demo, JS mirror of the model rules, zero external resources
- `SPEC.md` — protocol spec: recipe, tide, carry-out, poisoned carry,
  cost model, abuse cases, measurement rules
- `CONTRACT.md` — the binding build contract the slices were built against

## Honest limits

Simulation only; tick model with chosen constants and results are
parameter-sensitive (rebuild cost and repair generosity move the
crossovers). Repair is generous to the persistent baseline. Carry
assumes state is enumerable and exportable inside the window, and that
you know which state matters. Poisoned carry is modelled crudely.
Corruption is a scalar; real rot is not. Nothing here measures a real
deployment, storage system, or network.

## Future work

Adaptive tide period driven by measured corruption; carry prioritisation
(carry the state whose regeneration hurts most, not just up to capacity);
verified-clean carry (scrub state before export, at a cost); partial
dissolution (one component per tide); second implementation against
SPEC.md.

MIT licence.
