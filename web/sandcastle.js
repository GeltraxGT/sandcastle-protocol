"use strict";
/*
 * Sandcastle Protocol demo — a labelled simulation.
 *
 * JS mirror of the model rules in CONTRACT.md (need not be byte-identical
 * to the Python core): one shared corruption/failure trace for all three
 * policies, error fraction min(0.5, corruption * 0.01), missing-state
 * fraction decaying linearly over the regen window, tide + carry-out +
 * poisoned carry for sandcastles, persistent repair halving corruption
 * with no downtime (generous to the baseline), crash recovery
 * 4 + corruption/2 ticks for persistent vs an early rebuild for
 * sandcastles (state lost unless the crash lands in the carry window).
 * Zero external resources; everything below is local and deterministic.
 */

var CONSTANTS = {
  demandPerTick: 10,
  buildTicks: 8,          // recipe build_ticks: rebuild downtime
  carryWindow: 20,        // ticks before the tide when carry-out runs
  stateItems: 100,        // state items that want to survive
  stateRegenTicks: 50,    // ticks to regenerate lost state
  failureRate: 0.002,     // probability per tick of a crash
  repairInterval: 500,    // persistent: ticks between repairs
  seed: 42,
  rebuildCost: 50.0,
  carryCostPerItem: 0.1,
  persistenceCostPerTick: 0.05,
  repairCost: 80.0,
  tickMs: 55              // wall-clock pacing only; model time is ticks
};

var POLICIES = ["persistent", "sandcastle", "sandcastle_no_carry"];
var POLICY_IDS = {
  persistent: "persistent",
  sandcastle: "sandcastle",
  sandcastle_no_carry: "sandcastle-no-carry"
};

/* Deterministic RNG (mulberry32) so every run with the same sliders and
   seed produces the same trace, and every policy faces that same trace. */
function mulberry32(seed) {
  var a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function newPolicyState(name) {
  return {
    name: name,
    down: 0,               // ticks of downtime remaining
    downReason: "",        // "tide" | "crash" | ""
    corruption: 0,
    peakCorruption: 0,
    missingStart: 0,       // fraction of state missing when last lost
    missingAge: 0,         // ticks since that loss
    served: 0,
    offered: 0,
    downtimeTicks: 0,
    tides: 0,
    rebuilds: 0,
    crashes: 0,
    stateLostItems: 0,
    cost: { rebuild: 0, carry: 0, persistence: 0, repair: 0 }
  };
}

var sim = null;

function readControls() {
  return {
    tidePeriod: parseInt(document.getElementById("tide-period").value, 10),
    corruptionRate: parseFloat(document.getElementById("corruption-rate").value),
    carryCapacity: parseInt(document.getElementById("carry-capacity").value, 10)
  };
}

function resetSim() {
  var cfg = readControls();
  sim = {
    cfg: cfg,
    tick: 0,
    rng: mulberry32(CONSTANTS.seed),
    policies: {}
  };
  POLICIES.forEach(function (name) { sim.policies[name] = newPolicyState(name); });
  lastStatusCategory = "";
}

function ticksToTide() {
  var phase = sim.tick % sim.cfg.tidePeriod;
  /* Phase 0 is the moment just after a tide (or the start): the next
     tide is a full period away, not zero ticks away. */
  return phase === 0 ? sim.cfg.tidePeriod : sim.cfg.tidePeriod - phase;
}

function inCarryWindow() {
  var t = ticksToTide();
  return t > 0 && t <= CONSTANTS.carryWindow;
}

/* State loss + carry accounting shared by tide and sandcastle crash. */
function dissolve(state, canCarry) {
  var carried = 0;
  if (state.name === "sandcastle" && canCarry) {
    carried = Math.min(sim.cfg.carryCapacity, CONSTANTS.stateItems);
  }
  var lost = CONSTANTS.stateItems - carried;
  state.stateLostItems += lost;
  state.missingStart = lost / CONSTANTS.stateItems;
  state.missingAge = 0;
  /* Poisoned carry: carried state reintroduces a share of corruption. */
  var carriedFraction = carried / CONSTANTS.stateItems;
  state.corruption = Math.round(state.corruption * carriedFraction * 0.25);
  state.cost.rebuild += CONSTANTS.rebuildCost;
  state.cost.carry += carried * CONSTANTS.carryCostPerItem;
  state.rebuilds += 1;
  state.down = CONSTANTS.buildTicks;
  return carried;
}

function stepPolicy(state, corruptionEvent, failureEvent) {
  var C = CONSTANTS;
  state.offered += C.demandPerTick;
  if (state.name === "persistent") {
    state.cost.persistence += C.persistenceCostPerTick;
  }

  if (state.down > 0) {
    state.downtimeTicks += 1;
    state.down -= 1;
    if (state.down === 0) state.downReason = "";
  } else {
    var errorFraction = Math.min(0.5, state.corruption * 0.01);
    var missingFraction = state.missingStart *
      Math.max(0, 1 - state.missingAge / C.stateRegenTicks);
    var servedFraction = Math.max(0, 1 - errorFraction - missingFraction);
    state.served += C.demandPerTick * servedFraction;

    if (corruptionEvent) {
      state.corruption += 1;
      if (state.corruption > state.peakCorruption) {
        state.peakCorruption = state.corruption;
      }
    }

    if (failureEvent) {
      state.crashes += 1;
      if (state.name === "persistent") {
        /* Older, more corrupt = slower to recover. Corruption is kept. */
        state.down = 4 + Math.floor(state.corruption / 2);
        state.downReason = "crash";
      } else {
        /* Just rebuild early. Carry only if inside the carry window;
           otherwise uncarried state is lost — the honest risk. */
        dissolve(state, inCarryWindow());
        state.downReason = "crash";
      }
    }
  }

  state.missingAge += 1;

  /* Persistent repair: halves corruption, no downtime (generous). */
  if (state.name === "persistent" && sim.tick % C.repairInterval === 0) {
    state.corruption = Math.floor(state.corruption / 2);
    state.cost.repair += C.repairCost;
  }

  /* Tide: sandcastles dissolve. If one is already down rebuilding from a
     crash, the tide finds nothing standing and does not double-charge. */
  if (state.name !== "persistent" &&
      sim.tick % sim.cfg.tidePeriod === 0 &&
      state.down === 0) {
    state.tides += 1;
    dissolve(state, true);
    state.downReason = "tide";
  }
}

function stepTick() {
  sim.tick += 1;
  /* One exogenous trace: the same two draws face every policy. */
  var corruptionEvent = sim.rng() < sim.cfg.corruptionRate;
  var failureEvent = sim.rng() < CONSTANTS.failureRate;
  POLICIES.forEach(function (name) {
    stepPolicy(sim.policies[name], corruptionEvent, failureEvent);
  });
}

/* ---------------- counters / status in words ---------------- */

function totalCost(state) {
  return state.cost.rebuild + state.cost.carry +
         state.cost.persistence + state.cost.repair;
}

function policyStatusWords(state) {
  if (state.down > 0) {
    if (state.name === "persistent") {
      return "Status: recovering from crash, " + state.down + " ticks left";
    }
    if (state.downReason === "tide") {
      return "Status: washed away by tide, rebuilding from recipe, " +
             state.down + " ticks left";
    }
    return "Status: crashed, rebuilding from recipe, " +
           state.down + " ticks left";
  }
  if (state.name === "sandcastle" && inCarryWindow()) {
    return "Status: up, carrying state out before the tide";
  }
  if (state.name === "sandcastle_no_carry" && inCarryWindow()) {
    return "Status: up, carrying nothing out (by policy)";
  }
  return "Status: up";
}

function updateCounters() {
  document.getElementById("tick-count").textContent = String(sim.tick);
  POLICIES.forEach(function (name) {
    var s = sim.policies[name];
    var id = POLICY_IDS[name];
    var availability = s.offered > 0 ? (100 * s.served / s.offered) : 100;
    document.getElementById("status-" + id).textContent = policyStatusWords(s);
    document.getElementById("availability-" + id).textContent =
      availability.toFixed(1) + "%";
    document.getElementById("served-" + id).textContent =
      Math.round(s.served) + " / " + s.offered;
    document.getElementById("state-lost-" + id).textContent =
      String(s.stateLostItems);
    document.getElementById("cost-" + id).textContent =
      totalCost(s).toFixed(1);
    document.getElementById("corruption-" + id).textContent =
      String(s.corruption);
    document.getElementById("downtime-" + id).textContent =
      String(s.downtimeTicks);
  });
}

var lastStatusCategory = "";

function statusCategory() {
  var sand = sim.policies.sandcastle;
  if (sand.down > 0 && sand.downReason === "tide") return "tide";
  if (sand.down > 0) return "rebuild";
  if (inCarryWindow()) return "carry";
  return "up";
}

function fullStatusText() {
  var persistent = sim.policies.persistent;
  var carried = Math.min(sim.cfg.carryCapacity, CONSTANTS.stateItems);
  var cat = statusCategory();
  if (cat === "tide") {
    return "Status: the tide has washed the sandcastles away; they are " +
      "rebuilding from their recipe. The persistent castle still stands " +
      "with " + persistent.corruption + " corruption units — its cracks " +
      "never wash off.";
  }
  if (cat === "rebuild") {
    return "Status: a sandcastle is rebuilding from its recipe after a " +
      "crash. Persistent corruption: " + persistent.corruption + " units.";
  }
  if (cat === "carry") {
    return "Status: carrying state out — " + carried + " of " +
      CONSTANTS.stateItems + " items to high ground before the tide in " +
      ticksToTide() + " ticks. The no-carry castle carries nothing.";
  }
  return "Status: all castles up; next tide in " + ticksToTide() +
    " ticks. Persistent corruption: " + persistent.corruption +
    " units and accumulating.";
}

/* aria-live updates only on phase change, so it does not chatter. */
function maybeUpdateStatusLine(force) {
  var cat = statusCategory();
  if (force || cat !== lastStatusCategory) {
    lastStatusCategory = cat;
    document.getElementById("status-line").textContent = fullStatusText();
  }
}

/* ---------------- beach scene (canvas) ---------------- */

var canvas = document.getElementById("scene");
var ctx = canvas.getContext("2d");
var W = 960, H = 440, SAND_Y = 356;

(function scaleForDpr() {
  var dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
})();

/* Deterministic decoration + crack shapes, generated once. */
var decoRng = mulberry32(7);
var shells = [];
for (var i = 0; i < 46; i++) {
  shells.push({ x: decoRng() * W, y: SAND_Y + 12 + decoRng() * 62,
                r: 1.5 + decoRng() * 2.5 });
}
function makeCracks(count, w, h) {
  var rng = mulberry32(99);
  var cracks = [];
  for (var c = 0; c < count; c++) {
    var x = (rng() - 0.5) * w * 0.86;
    var y = -14 - rng() * (h - 40);
    var pts = [[x, y]];
    var segs = 3 + Math.floor(rng() * 3);
    for (var s = 0; s < segs; s++) {
      x += (rng() - 0.5) * 16;
      y += 8 + rng() * 14;
      pts.push([x, y]);
    }
    cracks.push(pts);
  }
  return cracks;
}
var crackShapes = makeCracks(40, 150, 190);

function drawCastle(cx, baseY, w, h, opts) {
  /* opts: fill, edge, roof, scaleY, cracks, flag, alpha */
  ctx.save();
  ctx.translate(cx, baseY);
  ctx.globalAlpha = opts.alpha == null ? 1 : opts.alpha;
  ctx.scale(1, Math.max(0.02, opts.scaleY));
  ctx.fillStyle = opts.fill;
  ctx.strokeStyle = opts.edge;
  ctx.lineWidth = 2;

  var keepW = w * 0.52, keepH = h * 0.78;
  var towerW = w * 0.24, towerH = h;
  /* side towers */
  [-1, 1].forEach(function (side) {
    var tx = side * (w / 2 - towerW / 2);
    ctx.beginPath();
    ctx.rect(tx - towerW / 2, -towerH, towerW, towerH);
    ctx.fill(); ctx.stroke();
    /* cone roof */
    ctx.fillStyle = opts.roof;
    ctx.beginPath();
    ctx.moveTo(tx - towerW / 2 - 5, -towerH);
    ctx.lineTo(tx, -towerH - h * 0.24);
    ctx.lineTo(tx + towerW / 2 + 5, -towerH);
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.fillStyle = opts.fill;
    /* tower window */
    ctx.fillStyle = "#33424e";
    ctx.fillRect(tx - 4, -towerH + 22, 8, 14);
    ctx.fillStyle = opts.fill;
  });
  /* central keep */
  ctx.beginPath();
  ctx.rect(-keepW / 2, -keepH, keepW, keepH);
  ctx.fill(); ctx.stroke();
  /* crenellations */
  var merlonW = keepW / 7;
  for (var m = 0; m < 7; m += 2) {
    ctx.fillRect(-keepW / 2 + m * merlonW, -keepH - 10, merlonW, 10);
    ctx.strokeRect(-keepW / 2 + m * merlonW, -keepH - 10, merlonW, 10);
  }
  /* door + windows */
  ctx.fillStyle = "#4a3520";
  ctx.beginPath();
  ctx.moveTo(-11, 0); ctx.lineTo(-11, -30);
  ctx.arc(0, -30, 11, Math.PI, 0);
  ctx.lineTo(11, 0); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#33424e";
  ctx.fillRect(-keepW / 2 + 10, -keepH + 24, 9, 15);
  ctx.fillRect(keepW / 2 - 19, -keepH + 24, 9, 15);
  ctx.fillRect(-4.5, -keepH + 18, 9, 15);

  /* corruption cracks — visible, counted, never washed off persistent */
  var n = Math.min(opts.cracks, crackShapes.length);
  ctx.strokeStyle = "rgba(38, 30, 24, 0.85)";
  ctx.lineWidth = 1.6;
  for (var c = 0; c < n; c++) {
    var pts = crackShapes[c];
    ctx.beginPath();
    ctx.moveTo(pts[0][0] * (w / 150), pts[0][1] * (h / 190));
    for (var p = 1; p < pts.length; p++) {
      ctx.lineTo(pts[p][0] * (w / 150), pts[p][1] * (h / 190));
    }
    ctx.stroke();
  }

  /* flag on the keep */
  if (opts.flag) {
    ctx.strokeStyle = "#5a4632";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, -keepH - 10); ctx.lineTo(0, -keepH - 44);
    ctx.stroke();
    ctx.fillStyle = opts.flag;
    ctx.beginPath();
    ctx.moveTo(0, -keepH - 44);
    ctx.lineTo(26, -keepH - 36);
    ctx.lineTo(0, -keepH - 28);
    ctx.closePath(); ctx.fill();
  }
  ctx.restore();
}

function drawBlueprint(cx, baseY, w, h, progress) {
  ctx.save();
  ctx.translate(cx, baseY);
  ctx.strokeStyle = "rgba(11, 92, 173, 0.8)";
  ctx.lineWidth = 1.6;
  ctx.setLineDash([6, 5]);
  ctx.strokeRect(-w / 2, -h, w, h);
  ctx.strokeRect(-w * 0.26, -h * 0.78, w * 0.52, h * 0.78);
  ctx.setLineDash([]);
  ctx.fillStyle = "#0b5cad";
  ctx.font = "600 12px system-ui, sans-serif";
  ctx.textAlign = "center";
  var parts = ["api", "worker", "cache"];
  var shown = parts.slice(0, Math.max(1, Math.ceil(progress * 3)));
  ctx.fillText("recipe: " + shown.join(" + "), 0, -h - 12);
  ctx.restore();
}

function drawCrate(x, y, size, carried) {
  ctx.save();
  ctx.translate(x, y);
  ctx.fillStyle = carried ? "#b07a3f" : "#9b958a";
  ctx.strokeStyle = "#5f4526";
  ctx.lineWidth = 1.6;
  ctx.fillRect(-size / 2, -size / 2, size, size);
  ctx.strokeRect(-size / 2, -size / 2, size, size);
  ctx.beginPath();
  ctx.moveTo(-size / 2, -size / 2); ctx.lineTo(size / 2, size / 2);
  ctx.moveTo(size / 2, -size / 2); ctx.lineTo(-size / 2, size / 2);
  ctx.stroke();
  if (carried) {
    /* little flag: this state is being carried out */
    ctx.strokeStyle = "#5a4632";
    ctx.beginPath();
    ctx.moveTo(0, -size / 2); ctx.lineTo(0, -size / 2 - 13);
    ctx.stroke();
    ctx.fillStyle = "#1d6f7a";
    ctx.beginPath();
    ctx.moveTo(0, -size / 2 - 13);
    ctx.lineTo(13, -size / 2 - 9);
    ctx.lineTo(0, -size / 2 - 5);
    ctx.closePath(); ctx.fill();
  } else {
    /* X in words-adjacent form: left behind, will be lost */
    ctx.strokeStyle = "#7a1f1f";
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(-size / 2 - 3, -size / 2 - 14);
    ctx.lineTo(-size / 2 + 5, -size / 2 - 6);
    ctx.moveTo(-size / 2 + 5, -size / 2 - 14);
    ctx.lineTo(-size / 2 - 3, -size / 2 - 6);
    ctx.stroke();
  }
  ctx.restore();
}

function label(x, y, lines) {
  ctx.save();
  ctx.textAlign = "center";
  ctx.fillStyle = "#22303a";
  ctx.font = "700 14px system-ui, sans-serif";
  ctx.fillText(lines[0], x, y);
  ctx.font = "12px system-ui, sans-serif";
  ctx.fillStyle = "#44525c";
  for (var i = 1; i < lines.length; i++) {
    ctx.fillText(lines[i], x, y + i * 15);
  }
  ctx.restore();
}

function clamp01(v) { return Math.max(0, Math.min(1, v)); }
function ease(v) { return v * v * (3 - 2 * v); }

/* frac: 0..1 progress toward the next tick, for smooth motion that is
   still tied to simulation time (static when paused). */
function draw(frac) {
  var t = sim.tick + frac;
  var period = sim.cfg.tidePeriod;
  var phase = ((t % period) + period) % period;
  var toTide = period - phase;

  /* tide height: rises over the last 5 ticks, peaks at the tide,
     recedes across the rebuild */
  var rise;
  if (toTide < 5) rise = ease((5 - toTide) / 5);
  else if (phase < 10) rise = 1 - ease(phase / 10);
  else rise = 0;
  var waterY = 408 - rise * 118;   /* 408 (low) up to 290 (high tide) */

  /* sky, sun, clouds */
  var sky = ctx.createLinearGradient(0, 0, 0, SAND_Y);
  sky.addColorStop(0, "#a8d8e8");
  sky.addColorStop(1, "#e6f2e4");
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, W, SAND_Y);
  ctx.fillStyle = "#f7c948";
  ctx.beginPath(); ctx.arc(864, 58, 30, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "rgba(255,255,255,0.9)";
  [[150, 56], [430, 40], [660, 72]].forEach(function (c) {
    ctx.beginPath();
    ctx.ellipse(c[0], c[1], 52, 16, 0, 0, Math.PI * 2);
    ctx.ellipse(c[0] + 34, c[1] + 4, 38, 13, 0, 0, Math.PI * 2);
    ctx.fill();
  });

  /* sand + shells */
  ctx.fillStyle = "#ecd29b";
  ctx.fillRect(0, SAND_Y, W, H - SAND_Y);
  ctx.fillStyle = "rgba(160, 120, 60, 0.5)";
  shells.forEach(function (s) {
    ctx.beginPath(); ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2); ctx.fill();
  });

  /* high-ground dune + platform for carried state */
  ctx.fillStyle = "#dfc084";
  ctx.beginPath();
  ctx.ellipse(612, SAND_Y + 4, 86, 34, 0, Math.PI, 0);
  ctx.fill();
  ctx.fillStyle = "#8a6a42";
  ctx.fillRect(548, SAND_Y - 40, 128, 7);
  ctx.fillRect(556, SAND_Y - 33, 7, 33);
  ctx.fillRect(661, SAND_Y - 33, 7, 33);
  label(612, SAND_Y - 52, ["high ground"]);

  var persistent = sim.policies.persistent;
  var sand = sim.policies.sandcastle;
  var noCarry = sim.policies.sandcastle_no_carry;

  function castleScale(state) {
    if (state.down > 0) {
      /* washed flat, then rebuilt from recipe over buildTicks */
      return clamp01(1 - (state.down - frac) / CONSTANTS.buildTicks);
    }
    /* erosion as the tide comes in over the last moments */
    if (rise > 0.55 && toTide < 5) {
      return 1 - ((rise - 0.55) / 0.45) * 0.75;
    }
    return 1;
  }

  /* persistent castle on its rock plinth: stands through every tide,
     cracks accumulate and never wash off */
  ctx.fillStyle = "#7d838a";
  ctx.beginPath();
  ctx.moveTo(62, SAND_Y + 6); ctx.lineTo(88, SAND_Y - 26);
  ctx.lineTo(212, SAND_Y - 26); ctx.lineTo(238, SAND_Y + 6);
  ctx.closePath(); ctx.fill();
  drawCastle(150, SAND_Y - 24, 150, 176, {
    fill: "#b9bec4", edge: "#6e757c", roof: "#5d6a75",
    scaleY: 1, cracks: persistent.corruption, flag: "#5d6a75"
  });
  label(150, SAND_Y + 26, [
    "Persistent",
    persistent.down > 0 ? "recovering from crash" : "up — never dissolves",
    "corruption: " + persistent.corruption + " units (cracks stay)"
  ]);

  /* sandcastle with carry-out */
  var sandScale = castleScale(sand);
  if (sand.down > 0) drawBlueprint(408, SAND_Y, 140, 164, sandScale);
  drawCastle(408, SAND_Y, 140, 164, {
    fill: "#e3bd7d", edge: "#b98d4e", roof: "#c99e58",
    scaleY: sandScale, cracks: sand.corruption, flag: "#1d6f7a",
    alpha: sand.down > 0 && sandScale < 0.05 ? 0.35 : 1
  });
  label(408, SAND_Y + 26, [
    "Sandcastle + carry",
    sand.down > 0 ? "rebuilding from recipe" :
      (inCarryWindow() ? "carrying state out" : "up"),
    "corruption: " + sand.corruption + " units"
  ]);

  /* sandcastle, no carry */
  var ncScale = castleScale(noCarry);
  if (noCarry.down > 0) drawBlueprint(806, SAND_Y, 124, 146, ncScale);
  drawCastle(806, SAND_Y, 124, 146, {
    fill: "#e3bd7d", edge: "#b98d4e", roof: "#c99e58",
    scaleY: ncScale, cracks: noCarry.corruption, flag: "#9a5b13",
    alpha: noCarry.down > 0 && ncScale < 0.05 ? 0.35 : 1
  });
  label(806, SAND_Y + 26, [
    "Sandcastle, no carry",
    noCarry.down > 0 ? "rebuilding from recipe" : "up — carries nothing",
    "corruption: " + noCarry.corruption + " units"
  ]);

  /* carried state: 10 crates, each standing for 10 state items.
     They travel to high ground during the carry window, wait out the
     tide and rebuild, then return. Left-behind crates stay and wash. */
  var totalCrates = 10;
  var carriedCrates = Math.round(
    Math.min(sim.cfg.carryCapacity, CONSTANTS.stateItems) / 10);
  var carryProgress;
  if (toTide <= CONSTANTS.carryWindow && phase > CONSTANTS.buildTicks + 10) {
    carryProgress = ease(clamp01(1 - toTide / CONSTANTS.carryWindow));
  } else if (phase <= CONSTANTS.buildTicks + 10 && sim.tick >= period) {
    /* tide has passed: wait on high ground, return after rebuild */
    carryProgress = phase <= CONSTANTS.buildTicks
      ? 1 : 1 - ease((phase - CONSTANTS.buildTicks) / 10);
  } else if (sim.tick < period && toTide > CONSTANTS.carryWindow) {
    carryProgress = 0;
  } else {
    carryProgress = toTide <= CONSTANTS.carryWindow
      ? ease(clamp01(1 - toTide / CONSTANTS.carryWindow)) : 0;
  }
  for (var c = 0; c < totalCrates; c++) {
    var homeX = 348 + c * 13.5, homeY = SAND_Y - 9;
    if (c < carriedCrates) {
      var stagger = clamp01(carryProgress * 1.5 - c * 0.05);
      var destX = 562 + (c % 5) * 25;
      var destY = SAND_Y - 52 - Math.floor(c / 5) * 24;
      var x = homeX + (destX - homeX) * stagger;
      var y = homeY + (destY - homeY) * stagger -
              Math.sin(stagger * Math.PI) * 26;
      drawCrate(x, y, 19, true);
    } else if (rise < 0.85) {
      /* left behind at the castle foot until the water takes them */
      drawCrate(homeX, homeY, 19, false);
    }
  }
  if (carriedCrates < totalCrates && inCarryWindow()) {
    label(408, SAND_Y - 196, [
      (CONSTANTS.stateItems -
        Math.min(sim.cfg.carryCapacity, CONSTANTS.stateItems)) +
        " items left behind"
    ]);
  }

  /* sea / tide, drawn over castle feet so the wash reads clearly */
  ctx.fillStyle = "rgba(29, 111, 122, 0.82)";
  ctx.beginPath();
  ctx.moveTo(0, H);
  ctx.lineTo(0, waterY);
  for (var wx = 0; wx <= W; wx += 24) {
    ctx.lineTo(wx, waterY + Math.sin(wx / 46 + t / 3.2) * 3.5);
  }
  ctx.lineTo(W, H);
  ctx.closePath(); ctx.fill();
  /* foam line */
  ctx.strokeStyle = "rgba(255,255,255,0.95)";
  ctx.lineWidth = 3;
  ctx.beginPath();
  for (var fx = 0; fx <= W; fx += 24) {
    var fy = waterY + Math.sin(fx / 46 + t / 3.2) * 3.5;
    if (fx === 0) ctx.moveTo(fx, fy); else ctx.lineTo(fx, fy);
  }
  ctx.stroke();

  /* tide clock, in words */
  ctx.save();
  ctx.textAlign = "left";
  ctx.fillStyle = "rgba(255, 253, 246, 0.92)";
  ctx.fillRect(12, 12, 300, 34);
  ctx.strokeStyle = "#d9c9a3";
  ctx.strokeRect(12, 12, 300, 34);
  ctx.fillStyle = "#22303a";
  ctx.font = "700 14px system-ui, sans-serif";
  var clockText;
  if (sand.down > 0 && sand.downReason === "tide") {
    clockText = "TIDE — sandcastles washed away, rebuilding";
  } else if (inCarryWindow()) {
    clockText = "Carrying state out — tide in " + ticksToTide() + " ticks";
  } else {
    clockText = "Tick " + sim.tick + " — next tide in " +
                ticksToTide() + " ticks";
  }
  ctx.fillText(clockText, 22, 34);
  ctx.restore();
}

/* ---------------- controls / playback ---------------- */

var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
var playing = false;
var lastFrameTime = null;
var tickAccumulator = 0;

var pausePlayBtn = document.getElementById("pause-play");

function setPlaying(next) {
  playing = next;
  pausePlayBtn.textContent = playing ? "Pause" : "Play";
  pausePlayBtn.setAttribute("aria-label",
    playing ? "Pause the simulation" : "Play the simulation");
  lastFrameTime = null;
  tickAccumulator = 0;
}

pausePlayBtn.addEventListener("click", function () {
  setPlaying(!playing);
  maybeUpdateStatusLine(true);
});

document.getElementById("step").addEventListener("click", function () {
  for (var i = 0; i < 10; i++) stepTick();
  updateCounters();
  maybeUpdateStatusLine(true);
  draw(0);
});

document.getElementById("reset").addEventListener("click", function () {
  resetSim();
  updateCounters();
  maybeUpdateStatusLine(true);
  draw(0);
});

function refreshOutputs() {
  var cfg = readControls();
  document.getElementById("tide-period-value").textContent =
    cfg.tidePeriod + " ticks";
  document.getElementById("corruption-rate-value").textContent =
    cfg.corruptionRate.toFixed(3) + " / tick";
  document.getElementById("carry-capacity-value").textContent =
    cfg.carryCapacity + " items";
}

["tide-period", "corruption-rate", "carry-capacity"].forEach(function (id) {
  var el = document.getElementById(id);
  el.addEventListener("input", refreshOutputs);
  /* Restart on release so counters stay comparable across policies. */
  el.addEventListener("change", function () {
    refreshOutputs();
    resetSim();
    updateCounters();
    maybeUpdateStatusLine(true);
    draw(0);
  });
});

/* If the user turns reduced motion on mid-run, stop auto animation. */
if (reducedMotion.addEventListener) {
  reducedMotion.addEventListener("change", function (event) {
    if (event.matches && playing) setPlaying(false);
  });
}

function frame(now) {
  if (playing) {
    if (lastFrameTime == null) lastFrameTime = now;
    tickAccumulator += now - lastFrameTime;
    lastFrameTime = now;
    var advanced = false;
    while (tickAccumulator >= CONSTANTS.tickMs) {
      tickAccumulator -= CONSTANTS.tickMs;
      stepTick();
      advanced = true;
    }
    if (advanced) {
      updateCounters();
      maybeUpdateStatusLine(false);
    }
    draw(clamp01(tickAccumulator / CONSTANTS.tickMs));
  }
  window.requestAnimationFrame(frame);
}

/* ---------------- init ---------------- */

resetSim();
refreshOutputs();
updateCounters();
draw(0);
document.getElementById("loading").hidden = true;

if (reducedMotion.matches) {
  /* prefers-reduced-motion: no auto animation. Start paused on a static
     scene; Play and Step remain available as explicit user actions. */
  setPlaying(false);
  document.getElementById("status-line").textContent =
    "Status: paused (reduced motion is on, so the simulation does not " +
    "auto-play). Press Play, or Step 10 ticks, to run it. " +
    fullStatusText();
  lastStatusCategory = statusCategory();
} else {
  setPlaying(true);
  maybeUpdateStatusLine(true);
}
window.requestAnimationFrame(frame);
