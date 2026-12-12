# Sandcastle Protocol — Specification

```
Status:       Experimental simulation study. This document is written in
              the style of an RFC for readability; it is NOT an IETF RFC,
              has no RFC number, and describes no deployed protocol.
Audience:     Readers of this repository.
Companion:    CONTRACT.md (binding implementation contract),
              sandcastle/core.py (simulation engine, Slice A),
              sandcastle/sim.py (scenarios, Slice B),
              bench/run_bench.py (benchmark, Slice B).
```

## Abstract

The Sandcastle Protocol is a thought experiment about services that are
built to dissolve. Instead of running forever and accumulating damage, a
service is periodically erased by a "tide" and rebuilt from a known-good
"recipe". State that must survive is "carried out" before the tide, within
a fixed carry budget; whatever is not carried is lost and must regenerate.

This specification defines the model precisely enough to reimplement the
simulation and to interpret its benchmark. It makes no claim about real
systems: every quantity here is a tick, a probability, or an abstract
credit inside a simulation, and every published number is produced by
`bench/run_bench.py` against the merged core. Where the model is generous,
crude, or wrong, §11 says so.

## 1. Introduction

Long-lived services accumulate corruption: stale caches, leaked handles,
half-applied migrations, config drift, data written by buggy code that has
long since been fixed. The conventional answers are repair in place
(patching the thing that never dies) and persistence (paying continuously
for storage, backups, and the operational weight of permanence).

The sandcastle answer is scheduled, total dissolution. If rebuilding from
a recipe is cheap and reliable, then corruption has a bounded lifetime —
at most one tide period — and recovery from a crash is the same operation
as the routine rebuild, already practised every tide. The costs are
equally clear: rebuild downtime is paid on a schedule whether or not
anything was wrong, state that cannot be carried out is lost, and carried
state can carry the corruption with it.

This study compares three policies under an identical exogenous trace of
corruption and failure events:

- **persistent** — never dissolves; pays a per-tick persistence cost,
  keeps corruption until a periodic repair, recovers from crashes slowly
  in proportion to its corruption.
- **sandcastle** — dissolves at every tide, rebuilds from the recipe,
  carries state out beforehand within a budget.
- **sandcastle_no_carry** — dissolves at every tide and carries nothing:
  no poisoned carry, but all state is lost every tide.

The expected findings are hypotheses to check, not conclusions to assume:
persistent should win when corruption and failure are rare (rebuild
downtime is then pure loss); sandcastle should win under corruption or
frequent failure; state-heavy workloads and too-frequent tides should
lose. §10 defines how results are measured so these claims can be tested
rather than asserted.

## 2. Terminology

The key words MUST, MUST NOT, SHOULD, and MAY in this document describe
conformance of an implementation of this simulation model. They carry no
IETF meaning.

- **Tick** — the unit of simulated time. All durations (downtime, tide
  period, regeneration) are integer ticks. A tick is not a second.
- **Recipe** — the declarative description a service is rebuilt from: a
  name, a tuple of components, and `build_ticks`, the downtime a rebuild
  takes. The recipe is assumed known-good (see §9.3 for what happens when
  it is not).
- **Castle** — one incarnation of the service between rebuilds.
- **Tide** — the scheduled erasure event. Every `tide_period` ticks a
  sandcastle-policy castle dissolves and is rebuilt. Tides do not apply
  to the persistent policy.
- **Carry-out** — the export of surviving state before a tide, during the
  `carry_window` ticks preceding it, up to `carry_capacity` items.
- **Carry budget** — `carry_capacity`, the maximum number of state items
  that may survive a tide. It is a hard cap, not a target.
- **State item** — one unit of state that wants to survive
  (`state_items` in total). Items are indistinguishable in the model.
- **Corruption unit** — one unit of accumulated damage. Corruption
  reduces the fraction of demand served and slows persistent recovery.
- **Poisoned carry** — corruption reintroduced into a fresh castle by the
  state carried out of the old one.
- **Crash** — an unscheduled failure event while the castle is up.
- **Repair** — the persistent policy's periodic in-place maintenance:
  costs credits, halves corruption, causes no downtime.
- **Demand** — requests offered per tick (`demand_per_tick`). Offered
  demand accrues whether or not the castle is up.
- **Availability** — served ÷ offered over the whole run.
- **Credit** — the abstract cost unit. Credits are not money.

## 3. Model overview

A run is defined by a policy, a `SimConfig`, and a `Recipe` (defaults in
CONTRACT.md). One exogenous trace per (config, seed) — the sequence of
corruption and failure events — is generated up front with
`random.Random(seed)`, so every policy faces the identical trace and the
same inputs always produce an identical result dict. Implementations MUST
preserve this determinism; it is what makes policy comparisons fair and
benchmark results reproducible.

Each tick, an up castle serves `demand_per_tick` requests reduced by:

- an error fraction from corruption, `min(0.5, corruption * 0.01)`; and
- a missing-state fraction while lost state regenerates (§6).

A down castle (rebuilding, or recovering from a crash) serves 0. Offered
demand is counted regardless, so downtime shows up directly in
availability.

## 4. The recipe

A recipe is `Recipe(name, components=("api", "worker", "cache"),
build_ticks=8)`. `build_ticks >= 1` is the downtime of every rebuild,
whether scheduled (tide) or unscheduled (crash). Components are named for
readability; the model does not simulate them individually.

The recipe is the trust root of the design: a rebuild is only as clean as
the recipe. The simulation assumes the recipe is correct and uncorrupted.
§9.3 discusses the supply-chain risk this assumption hides.

## 5. The tide

Under the sandcastle policies, every `tide_period` ticks the castle
dissolves: it is down for `recipe.build_ticks`, pays `rebuild_cost`, and
comes back with corruption reset to 0 — except for poisoned carry (§6.2).
The tide is unconditional. It does not check whether the castle was
healthy; that indifference is both the point (corruption lifetime is
bounded) and the cost (healthy castles are demolished too).

Choosing `tide_period` is the central tuning decision. Too long, and
corruption accumulates almost as it would under persistence; too short,
and rebuild downtime plus state loss dominate. The benchmark therefore
sweeps `tide_period` over 25/50/100/200/400/800 ticks (§10).

## 6. The carry-out protocol

### 6.1 Carry-out

In the `carry_window` ticks before a tide, carry-out moves up to
`carry_capacity` of the `state_items` out of the castle. Carried items
survive; the remainder is lost and regenerates over `state_regen_ticks`,
during which the missing-state fraction decays linearly from
`lost / state_items` to 0, reducing served demand accordingly. Each
carried item costs `carry_cost_per_item` credits.

Carry-out assumes state is enumerable and exportable inside the window:
that the service knows what its state is, can serialise it, and can do so
before the tide arrives. Real services often cannot; see §11.

Under `sandcastle_no_carry`, carry capacity is effectively 0: nothing is
carried, nothing is paid, all state is lost at every tide.

### 6.2 Poisoned carry

Carried state is not guaranteed clean. A rebuild starts with
`round(corruption * carried_fraction * 0.25)` corruption units, where
`carried_fraction` is the fraction of state that was carried. Carrying
more state preserves more function and imports more damage; carrying
nothing imports nothing. This is a crude linear model of a real
phenomenon — restored backups restore their bugs too — and §11 flags it
as such.

### 6.3 Carry at a crash

Carry-out is scheduled around tides. A crash is not scheduled: state is
carried only if the crash happens to land inside a carry window;
otherwise uncarried state is lost exactly as at a tide, with the same
regeneration penalty. This is the honest risk of dissolving — between
carry windows, the castle holds state it has not yet exported, and a
crash takes it.

## 7. Rebuild and crash recovery

### 7.1 Rebuild

A rebuild (tide or crash, sandcastle policies) takes `recipe.build_ticks`
ticks of downtime, costs `rebuild_cost` credits, resets corruption to 0
(subject to poisoned carry), and restores carried state. The operation is
identical every time, which is the design's main operational claim: the
recovery path is the routine path, exercised every tide.

### 7.2 Crash recovery

- **Persistent:** downtime is `4 + corruption // 2` ticks. The older and
  more corrupt the service, the slower it recovers — recovery means
  diagnosing and repairing a unique, damaged artefact.
- **Sandcastle:** downtime is `recipe.build_ticks`, regardless of
  corruption. The castle rebuilds early; state is treated as at a tide
  (§6.3).

`mean_recovery_ticks` in the result is the mean crash downtime, or 0.0
when no crash occurred.

### 7.3 Repair (persistent only)

Every `repair_interval` ticks (0 = never) the persistent castle is
repaired: it pays `repair_cost`, its corruption is halved, and it suffers
no downtime. This is deliberately generous to the baseline — real
maintenance windows are rarely free — and any sandcastle win in the
benchmark is a win against a flattered opponent. §11 repeats this because
it matters when reading results.

## 8. Cost model

All costs are in credits, accumulated over the run:

| Cost | Who pays | When |
| --- | --- | --- |
| `rebuild_cost` (default 50) | sandcastle policies | per rebuild (tide or crash) |
| `carry_cost_per_item` (default 0.1) | sandcastle | per item carried out |
| `persistence_cost_per_tick` (default 0.05) | persistent | every tick |
| `repair_cost` (default 80) | persistent | per repair |

The result dict reports `total_cost` and a `cost_breakdown` with
`rebuild`, `carry`, `persistence`, and `repair` entries, so a policy
cannot hide where its credits went. Cost and availability are reported
separately and MUST NOT be collapsed into a single score by the
benchmark: whether downtime or credits matter more is a judgement the
reader makes, not the simulation.

## 9. Security and abuse considerations

This is a simulation, but the design pattern it models has real failure
modes, and a specification that omits them would be advocacy, not
engineering.

### 9.1 Poisoned carry

Carry-out is a restore path, and restore paths re-import whatever was
wrong with the source: corrupt records, attacker-planted state, credentials
that should have rotated. An attacker who can write state that survives
carry-out gains persistence across rebuilds — the exact property the tide
was meant to destroy. Mitigations a real design would need, none of which
the model implements: validate and schema-check carried state on import,
sign it, expire it, and treat the carry store as untrusted input. The
model's linear poison term (§6.2) understates the adversarial case, where
poison is chosen, not proportional.

### 9.2 Carry-window denial of service

Carry-out concentrates work into the `carry_window` before each tide.
An attacker (or merely a traffic spike) that saturates the service during
the window can starve carry-out, forcing state loss at the tide; one who
can trigger crashes just before a carry window maximises unexported-state
loss (§6.3). The tide schedule itself is predictable, which helps the
attacker time this. Real mitigations — continuous incremental export
instead of a window, jittered tides, carry prioritisation — change the
model's parameters or structure and are out of scope here, but any
deployment of this pattern MUST assume the window is attacked.

### 9.3 Recipe supply chain

Every rebuild trusts the recipe completely. A compromised recipe —
poisoned base image, malicious dependency, tampered component — is
faithfully rebuilt into every castle, forever, and the tide that was
supposed to bound corruption instead guarantees its return. The recipe
therefore needs the strongest protections in the system: signed,
reproducible builds, pinned dependencies, and review proportional to the
fact that it is executed on a schedule with no human watching. The
simulation assumes a clean recipe; results say nothing about a dirty one.

### 9.4 The carry store

Carried state lives somewhere while the castle is down. That store is a
persistence layer by another name — with its own cost, corruption, and
attack surface — and the model charges only `carry_cost_per_item` for it.
A design that dissolves the service but keeps an unexamined permanent
store has moved the problem, not solved it.

## 10. Measurement rules

- **Identical traces.** Policies in a comparison MUST face the same
  exogenous trace (same config, same seed). Comparing policies across
  different seeds is not a comparison.
- **Averaging.** Published scenario results average each policy over at
  least five seeds (mean of numeric fields). Single-seed results MAY be
  shown for illustration and MUST be labelled as such.
- **Determinism.** The same inputs MUST produce identical results. If a
  number cannot be reproduced by re-running `bench/run_bench.py`, it does
  not belong in the README, this spec, or anywhere else.
- **No invented numbers.** `bench/results.json` is generated by running
  the benchmark against the merged core. If the core is absent, the
  benchmark exits 1 and writes nothing.
- **Scenarios.** `sandcastle/sim.py` defines `clean`, `corrupting`,
  `failure_prone`, `state_heavy`, and `frequent_tide`, plus a tide-period
  sweep (25/50/100/200/400/800). Scenario definitions are part of the
  measurement and MUST be reported alongside results.
- **Result fields.** Each result reports `policy`, `ticks`, `served`,
  `offered`, `availability`, `downtime_ticks`, `tides`, `rebuilds`,
  `crashes`, `mean_recovery_ticks`, `state_lost_items`,
  `final_corruption`, `peak_corruption`, `total_cost`, and
  `cost_breakdown`. Availability and cost are reported separately (§8).

## 11. Honest limits

- **Simulation only.** No real deployment, storage, or network is
  modelled. Nothing here measures a real system.
- **Chosen constants.** The tick model and its constants (build ticks,
  error fraction per corruption unit, poison factor, credit prices) are
  chosen, not measured. Results are parameter-sensitive; different
  constants can reverse the ranking, and the tide sweep exists to show
  exactly that sensitivity.
- **Generous baseline.** Repair halves corruption at no downtime cost
  (§7.3). The persistent policy is flattered; a sandcastle loss against
  it is damning, a win is merely suggestive.
- **Enumerable state.** Carry-out assumes state can be enumerated and
  exported within the window (§6.1). State that is implicit, distributed,
  or too large to move breaks the design before the model notices.
- **Crude poison.** Poisoned carry is a linear fraction of corruption
  (§6.2). Adversarial or structured corruption behaves worse (§9.1).
- **No demand dynamics.** Demand is constant; there are no retries,
  queues, users who leave, or load spikes correlated with downtime.
- **One castle.** There is no fleet, no rolling tide, no quorum. A real
  deployment would dissolve replicas in turn and might never be fully
  down; this model pays full downtime every tide and is pessimistic in
  that respect, just as it is optimistic about carry.

## 12. References

- CONTRACT.md in this repository — the binding implementation contract,
  including the core API and default configuration.
- `sandcastle/sim.py` — scenario definitions and sweep helpers.
- `bench/run_bench.py` — the only sanctioned source of published numbers.
