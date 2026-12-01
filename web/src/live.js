/* Live: the fluxon chip model on the left, the Lean lines on the right, side by side.
   The run is computed in this browser by the QFlux engine (window.QFLUX, the same engine.js and
   core.js as the app) on the toy problems of demo/make_toy.py, then shown at viewing speed.
   Every answer is judged by the exact checker. Nothing here runs the Lean kernel. */
(function () {
  'use strict';
  var sec = document.getElementById('demo');
  if (!sec) return;
  var TOY = window.QL_TOY, Q = window.QFLUX;
  function $(s) { return sec.querySelector(s); }
  var elTabs = $('.lv-tabs'), elRun = $('.lv-run'), elTitle = $('.lv-title'), elCode = $('.lv-code'), elFile = $('.lv-file');
  var elFoot = $('.lv-foot'), elLegend = $('.lv-legend'), elSplit = $('.lv-split'), elSimHead = $('.lv-simhead');
  var cvFig = $('.lv-fig canvas'), cvChip = $('.lv-chip canvas');
  var elThermal = $('.lv-sw input') || { checked: false, addEventListener: function () {} }; // no switch on the stage page
  var st = { sweeps: $('.st-sweeps'), slips: $('.st-slips'), tun: $('.st-tun'), metric: $('.st-metric'), metricLab: $('.st-metric-lab') };
  var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  // Seeds: each demo starts at seed 1 and "Run again" takes the next one. (Seed 0 happens to need a
  // second try on two of the three problems; 44 of the first 48 runs succeed on try 1.)
  var cur = 0, busy = false, seeds = [1, 1, 1], playId = 0, ranOnce = false;

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888'; }
  function fmt(n) { return Math.round(n).toLocaleString('en-US'); }
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
  function hl(src) { // Lean keywords, comments, strings in our own constant text
    var re = /(--.*$)|("[^"\n]*")|\b(theorem|def|by|decide|set_option|in|example|qflux)\b|([∀∃])/gm, out = '', last = 0, m;
    while ((m = re.exec(src))) {
      out += esc(src.slice(last, m.index)) + '<span class="' + (m[1] ? 'c' : m[2] ? 's' : 'k') + '">' + esc(m[0]) + '</span>';
      last = m.index + m[0].length;
    }
    return out + esc(src.slice(last));
  }

  /* ---- the three demos, in the deck's words (slides 18 to 20) ---- */
  function phaseSums(inst, p) {
    var s = [0, 0, 0];
    inst.data.loads.forEach(function (row, i) { s[p[i] + 1] += row[0]; });
    return s;
  }
  function exposures(inst, s) {
    return inst.data.factors.map(function (f) { var e = 0; f.coef.forEach(function (a, i) { e += a * s[i]; }); return e; });
  }
  function clashes(inst, c) {
    var k = 0; inst.data.edges.forEach(function (e) { if (c[e[0]] === c[e[1]]) k++; }); return k;
  }
  var CH = { '-1': 1, '0': 6, '1': 11 }, PH = { '-1': 'A', '0': 'B', '1': 'C' };
  var DEMOS = [
    { key: 'telecom', tab: 'Telecom', file: 'Demo/Telecom.lean', slide: 18,
      title: 'Wi-Fi channels 1, 6, 11 with no collisions',
      thm: function (I) { return 'theorem wifi_plan :\n    ∃ c : List Channel, c.length = ' + I.data.n + ' ∧ noClash overlaps c = true := by\n  qflux'; },
      head: function (I) { return I.data.n + ' fluxon loops · ' + I.data.edges.length + ' overlaps'; },
      ok: function (I) { return 'no clashes on all ' + I.data.edges.length; },
      bad: function (I, t) { var k = clashes(I, t); return 'checker counts ' + k + (k === 1 ? ' clash' : ' clashes'); },
      plan: function (I, t) { return 'channels: ' + t.map(function (x) { return CH[x]; }).join(' '); },
      metricLab: 'clashes', metric: function (I, t) { return String(clashes(I, t)); },
      legend: [['channel 1', '--t-neg'], ['channel 6', '--t-zero'], ['channel 11', '--t-pos']],
      foot: function (I) { return 'Toy floor plan: ' + I.data.n + ' access points, overlap under ' + I.view.overlap_m + ' m. The plan drawn is the one the engine proposed.'; },
      deck: ['QFlux · 30 fluxon loops · 62 overlaps · quantum phase slips', 'try 1 · 846 sweeps · 104,601 phase slips (99% tunnelled)', '   → ✓ no clashes on all 62 · kernel checked', '#print axioms wifi_plan: propext only.'],
      draw: drawTelecom },
    { key: 'energy', tab: 'Energy', file: 'Demo/Energy.lean', slide: 19,
      title: 'A building on three phases, perfectly balanced',
      thm: function (I) { return 'theorem building_balanced :\n    ∃ p : List Phase, p.length = ' + I.data.loads.length + ' ∧ balanced loads p = true := by\n  qflux'; },
      head: function (I) { return I.data.loads.length + ' fluxon loops · ' + I.data.loads.length + ' loads'; },
      ok: function (I, t) { var s = phaseSums(I, t); return 'A ' + fmt(s[0]) + ' W · B ' + fmt(s[1]) + ' W · C ' + fmt(s[2]) + ' W'; },
      bad: function (I, t) { var s = phaseSums(I, t); return 'A ' + fmt(s[0]) + ' W · B ' + fmt(s[1]) + ' W · C ' + fmt(s[2]) + ' W, not balanced'; },
      plan: function (I, t) { return 'phases: ' + t.map(function (x) { return PH[x]; }).join(' '); },
      metricLab: 'widest gap', metric: function (I, t) { var s = phaseSums(I, t); return fmt(Math.max.apply(null, s) - Math.min.apply(null, s)) + ' W'; },
      legend: [['phase A', '--t-neg'], ['phase B', '--t-zero'], ['phase C', '--t-pos']],
      foot: function (I) { return 'Toy loads: ' + I.data.loads.length + ' apartments, ' + fmt(I.view.min_w) + ' to ' + fmt(I.view.max_w) + ' W. ' + fmt(I.view.per_phase_w) + ' W on every phase when balanced. Balance is the energy’s zero.'; },
      deck: ['QFlux · 24 fluxon loops · 24 loads · quantum phase slips', 'try 1 · 159 sweeps · 36,449 phase slips (99% tunnelled)', '   → ✓ A 15,600 W · B 15,600 W · C 15,600 W · kernel checked', '#print axioms building_balanced: no axioms at all.'],
      draw: drawEnergy },
    { key: 'finance', tab: 'Finance', file: 'Demo/Finance.lean', slide: 20,
      title: 'A market-neutral book: long, flat or short',
      thm: function (I) { return 'theorem neutral_book : ∃ s : List Position,\n    s.length = ' + I.data.factors[0].coef.length + ' ∧ hedged [' + I.data.factors.map(function (f) { return f.name; }).join(', ') + '] ' + I.data.k + ' s = true := by\n  qflux'; },
      head: function (I) { return I.data.factors[0].coef.length + ' fluxon loops · ' + I.data.factors.length + ' factors'; },
      ok: function (I, t) { return 'exposures [' + exposures(I, t).join(', ') + '] · ' + t.filter(function (x) { return x; }).length + ' open'; },
      bad: function (I, t) { return 'exposures [' + exposures(I, t).join(', ') + '] · ' + t.filter(function (x) { return x; }).length + ' open'; },
      plan: function (I, t) {
        var n = [0, 0, 0]; t.forEach(function (x) { n[x + 1]++; });
        return '▲ long · ' + n[2] + '   ▼ short · ' + n[0] + '   ▬ flat · ' + n[1];
      },
      metricLab: 'exposures', metric: function (I, t) { return '[' + exposures(I, t).join(', ') + ']'; },
      legend: [['short (−1)', '--t-neg'], ['flat (0)', '--t-zero'], ['long (+1)', '--t-pos']],
      foot: function (I) { return 'Toy betas for ' + I.data.factors[0].coef.length + ' stocks. Short, flat, long = fluxon trit −1, 0, +1. ' + fmt(I.view.exact_books) + ' of ' + fmt(I.view.all_books) + ' books meet this exactly (exhaustive count).'; },
      deck: ['QFlux · 16 fluxon loops · 2 factors · quantum phase slips', 'try 1 · 111 sweeps · 19,132 phase slips (98% tunnelled)', '   → ✓ exposures [0, 0] · 12 open · kernel checked'],
      draw: drawFinance }
  ];

  /* ---- canvases ---- */
  function fit(cv) {
    var r = cv.getBoundingClientRect(), d = Math.min(window.devicePixelRatio || 1, 2);
    var w = Math.max(1, Math.round(r.width)), h = Math.max(1, Math.round(r.height));
    if (cv.width !== Math.round(w * d) || cv.height !== Math.round(h * d)) { cv.width = Math.round(w * d); cv.height = Math.round(h * d); }
    var c = cv.getContext('2d'); c.setTransform(d, 0, 0, d, 0, 0); c.clearRect(0, 0, w, h);
    return { c: c, w: w, h: h };
  }
  function tritCol(x) { return css(x < 0 ? '--t-neg' : x > 0 ? '--t-pos' : '--t-zero'); }

  function drawTelecom(I, t) {
    var g = fit(cvFig), c = g.c, pad = 26, W = I.view.floor[0], H = I.view.floor[1];
    var s = Math.min((g.w - 2 * pad) / W, (g.h - 2 * pad) / H), ox = (g.w - W * s) / 2, oy = (g.h - H * s) / 2;
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.strokeRect(ox - 10, oy - 10, W * s + 20, H * s + 20);
    var P = I.view.points.map(function (p) { return [ox + p[0] * s, oy + p[1] * s]; });
    I.data.edges.forEach(function (e) {
      var clash = t && t[e[0]] === t[e[1]];
      c.beginPath(); c.moveTo(P[e[0]][0], P[e[0]][1]); c.lineTo(P[e[1]][0], P[e[1]][1]);
      c.strokeStyle = clash ? css('--clash') : css('--line-2'); c.lineWidth = clash ? 2.4 : 1; c.stroke();
    });
    var r = Math.max(5, Math.min(10, s * 1.5));
    P.forEach(function (p, i) {
      c.beginPath(); c.arc(p[0], p[1], r, 0, 6.2832);
      if (t) { c.fillStyle = tritCol(t[i]); c.fill(); } else { c.fillStyle = css('--panel'); c.fill(); }
      c.strokeStyle = css('--ink'); c.lineWidth = 1; c.stroke();
    });
  }
  function drawEnergy(I, t) {
    var g = fit(cvFig), c = g.c, padX = 34, top = 44, bot = 34, colW = (g.w - 2 * padX) / 3;
    var target = I.view.per_phase_w, maxW = target * 1.5, H = g.h - top - bot, y0 = g.h - bot;
    var sums = t ? phaseSums(I, t) : [0, 0, 0], names = ['A', 'B', 'C'], cols = ['--t-neg', '--t-zero', '--t-pos'];
    var fill = [0, 0, 0];
    c.font = '500 12px ' + css('--mono'); c.textAlign = 'center';
    if (t) I.data.loads.forEach(function (row, i) {
      var k = t[i] + 1, hpx = row[0] / maxW * H, x = padX + k * colW + colW * 0.2, w = colW * 0.6, y = y0 - fill[k] - hpx;
      c.fillStyle = css(cols[k]); c.globalAlpha = 0.88; c.fillRect(x, y + 1, w, Math.max(1, hpx - 1)); c.globalAlpha = 1;
      fill[k] += hpx;
    });
    var ty = y0 - target / maxW * H;
    c.setLineDash([5, 5]); c.strokeStyle = css('--ink-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(padX, ty); c.lineTo(g.w - padX, ty); c.stroke(); c.setLineDash([]);
    c.fillStyle = css('--muted'); c.textAlign = 'left'; c.fillText(fmt(target) + ' W', padX, ty - 7);
    c.textAlign = 'center';
    names.forEach(function (nm, k) {
      var x = padX + k * colW + colW / 2;
      c.fillStyle = css('--ink'); c.font = '500 15px ' + css('--display'); c.fillText(nm, x, g.h - 12);
      c.font = '500 13px ' + css('--mono'); c.fillStyle = sums[k] === target ? css('--ok') : css('--ink-2');
      c.fillText(t ? fmt(sums[k]) + ' W' : '', x, 24);
    });
    c.strokeStyle = css('--line-2'); c.beginPath(); c.moveTo(padX, y0 + 0.5); c.lineTo(g.w - padX, y0 + 0.5); c.stroke();
  }
  function drawFinance(I, t) {
    var g = fit(cvFig), c = g.c, padX = 26, n = I.data.factors[0].coef.length, betas = I.data.factors[1].coef, scale = I.view.beta_scale;
    var bw = (g.w - 2 * padX) / n, mid = g.h / 2, maxB = Math.max.apply(null, betas), H = g.h / 2 - 40;
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(padX, mid + 0.5); c.lineTo(g.w - padX, mid + 0.5); c.stroke();
    c.textAlign = 'center'; c.font = '500 10.5px ' + css('--mono');
    betas.forEach(function (b, i) {
      var x = padX + i * bw + bw * 0.18, w = bw * 0.64, hpx = b / maxB * H, v = t ? t[i] : 0;
      if (v > 0) { c.fillStyle = css('--t-pos'); c.fillRect(x, mid - hpx, w, hpx); }
      else if (v < 0) { c.fillStyle = css('--t-neg'); c.fillRect(x, mid, w, hpx); }
      else { c.strokeStyle = css('--line-2'); c.strokeRect(x + 0.5, mid - hpx + 0.5, w - 1, hpx - 1); c.fillStyle = css('--t-zero'); c.fillRect(x, mid - 2, w, 4); }
      c.fillStyle = css('--muted'); c.fillText((b / scale).toFixed(2), x + w / 2, v < 0 ? mid - 8 : mid + 16);
    });
    c.textAlign = 'left'; c.fillStyle = css('--muted'); c.font = '500 11px ' + css('--mono');
    c.fillText('bar height = beta · up = long · down = short', padX, 18);
  }

  /* the chip strip: one loop per trit between a pair of rails; a ring flashes when a loop slips */
  var flash = [], trace = [], lastState = null, hops = [];
  function drawChip(I, t, e, now) {
    var g = fit(cvChip), c = g.c, n = t ? t.length : Q.core.nTrits(I), padX = 34, yP = 30, yN = 74, x0 = padX, x1 = g.w - padX;
    var dx = (x1 - x0) / n, r = Math.max(3, Math.min(9, dx * 0.34)), ym = (yP + yN) / 2;
    c.lineWidth = 1.2; c.strokeStyle = css('--ink-2');
    c.beginPath(); c.moveTo(x0, yP); c.lineTo(x1, yP); c.moveTo(x0, yN); c.lineTo(x1, yN); c.stroke();
    c.fillStyle = css('--muted'); c.font = '500 10.5px ' + css('--mono'); c.textAlign = 'right'; c.fillText('P', x0 - 8, yP + 4); c.fillText('N', x0 - 8, yN + 4);
    if (e) { // the schedule position rides the pair
      var px = x0 + (x1 - x0) * Math.min(1, e.s || 0), gr = c.createRadialGradient(px, ym, 0, px, ym, 34);
      gr.addColorStop(0, 'rgba(137,82,253,0.55)'); gr.addColorStop(1, 'rgba(137,82,253,0)');
      c.fillStyle = gr; c.fillRect(px - 34, yP - 14, 68, yN - yP + 28);
      c.fillStyle = css('--accent'); c.fillRect(px - 1, yP - 5, 2, yN - yP + 10);
    }
    hops = hops.filter(function (h) { return now - h.t < 420; });
    hops.forEach(function (h) {
      var xa = x0 + dx * (h.a + 0.5), xb = x0 + dx * (h.b + 0.5), k = 1 - (now - h.t) / 420;
      c.strokeStyle = 'rgba(242,92,31,' + (0.85 * k).toFixed(3) + ')'; c.lineWidth = 1.6;
      c.beginPath(); c.moveTo(xa, ym); c.quadraticCurveTo((xa + xb) / 2, ym - 34 - Math.abs(xb - xa) * 0.06, xb, ym); c.stroke();
    });
    for (var i = 0; i < n; i++) {
      var x = x0 + dx * (i + 0.5), v = t ? t[i] : 0;
      c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(x, yP); c.lineTo(x, ym - r); c.moveTo(x, ym + r); c.lineTo(x, yN); c.stroke();
      c.beginPath(); c.arc(x, ym, r, 0, 6.2832);
      if (t && v !== 0) { c.fillStyle = tritCol(v); c.fill(); } else { c.fillStyle = css('--panel'); c.fill(); }
      c.strokeStyle = t ? tritCol(v) : css('--line-2'); c.lineWidth = 1.4; c.stroke();
      var f = flash[i];
      if (f && now - f < 360) {
        var k2 = (now - f) / 360; c.strokeStyle = 'rgba(242,92,31,' + (1 - k2).toFixed(3) + ')'; c.lineWidth = 1.5;
        c.beginPath(); c.arc(x, ym, r + 2 + 9 * k2, 0, 6.2832); c.stroke();
      }
    }
    // the lowest energy among the replicas, sweep by sweep
    var ty0 = 92, th = g.h - ty0 - 12;
    c.fillStyle = css('--muted'); c.textAlign = 'left'; c.fillText('energy', x0, ty0 + 8);
    if (trace.length > 1) {
      var lo = Infinity, hi = -Infinity, j;
      for (j = 0; j < trace.length; j++) { if (trace[j] < lo) lo = trace[j]; if (trace[j] > hi) hi = trace[j]; }
      var sp = hi - lo || 1, tx0 = x0 + 56, tw = x1 - tx0, m = trace.length, stepN = Math.max(1, Math.floor(m / tw));
      c.strokeStyle = css('--accent'); c.lineWidth = 1.5; c.beginPath();
      for (j = 0; j < m; j += stepN) {
        var X = tx0 + tw * (j / Math.max(1, m - 1)), Y = ty0 + th - (trace[j] - lo) / sp * th;
        if (j === 0) c.moveTo(X, Y); else c.lineTo(X, Y);
      }
      c.stroke();
    }
  }
  function noteChanges(t, now) {
    if (lastState && t) {
      var up = [], dn = [];
      for (var i = 0; i < t.length; i++) if (t[i] !== lastState[i]) { flash[i] = now; (t[i] > lastState[i] ? up : dn).push(i); }
      if (up.length === 1 && dn.length === 1) hops.push({ a: dn[0], b: up[0], t: now }); // a fluxon hopped between two loops
    }
    lastState = t ? t.slice() : null;
  }

  /* ---- the Lean side ---- */
  var lines = [];
  function paint(cursor) {
    elCode.innerHTML = lines.join('\n') + (cursor ? '<span class="cur"></span>' : '');
    elCode.scrollTop = elCode.scrollHeight;
  }
  function physWord() { return elThermal.checked ? 'thermal phase slips only' : 'quantum phase slips'; }

  function select(i, andRun) {
    cur = i; playId++; busy = false; elRun.disabled = false; elSplit.classList.remove('on'); sec.querySelectorAll('.lv-pane').forEach(function (p) { p.classList.remove('on'); });
    var d = DEMOS[cur], I = TOY[d.key];
    Array.prototype.forEach.call(elTabs.children, function (b, k) { b.setAttribute('aria-selected', k === cur ? 'true' : 'false'); });
    elTitle.textContent = d.title; elFile.textContent = d.file; elFoot.textContent = d.foot(I);
    elSimHead.textContent = d.head(I);
    elLegend.textContent = '';
    d.legend.forEach(function (l) { var s = document.createElement('span'), dot = document.createElement('i'); dot.style.background = css(l[1]); s.appendChild(dot); s.appendChild(document.createTextNode(l[0])); elLegend.appendChild(s); });
    st.metricLab.textContent = d.metricLab; st.sweeps.textContent = '0'; st.slips.textContent = '0'; st.tun.textContent = '–'; st.metric.textContent = '–';
    flash = []; trace = []; hops = []; lastState = null;
    d.draw(I, null); drawChip(I, null, null, 0);
    lines = [hl(d.thm(I))]; paint(false);
    if (andRun) run();
  }

  function run() {
    if (busy || !Q || !TOY) return;
    var d = DEMOS[cur], I = TOY[d.key], id = ++playId;
    busy = true; elRun.disabled = true; elSplit.classList.add('on'); sec.querySelectorAll('.lv-pane').forEach(function (p) { p.classList.add('on'); });
    flash = []; trace = []; hops = []; lastState = null;
    var thm = d.thm(I), typed = 0, perTick = reduced ? thm.length : Math.max(2, Math.ceil(thm.length / 55));
    (function type() {
      if (id !== playId) return;
      typed = Math.min(thm.length, typed + perTick);
      lines = [hl(thm.slice(0, typed))]; paint(true);
      if (typed < thm.length) requestAnimationFrame(type); else setTimeout(compute, reduced ? 0 : 260);
    })();

    function compute() {
      if (id !== playId) return;
      var ev = [], res;
      try {
        res = Q.solve(I, { seed: seeds[cur]++, physics: elThermal.checked ? 'thermal' : 'tunnelling', tick: 1 }, function (e) { ev.push(e); });
      } catch (err) {
        lines.push('<span class="bad">' + esc('engine error: ' + (err && err.message || err)) + '</span>'); paint(false); done(); return;
      }
      lines.push('', esc('QFlux · ' + d.head(I) + ' · ' + physWord()));
      play(ev, res);
    }

    function play(ev, res) {
      var frames = ev.filter(function (e) { return e.type === 'progress'; }).length;
      var dur = Math.max(3.2, Math.min(9, frames / 60)), perSec = frames / dur, acc = 0, k = 0, prev = 0; // viewing speed, by the clock
      var liveIdx = -1, tryBase = 0, lastSlips = 0, lastE = null;
      function tryLine(tr, sweeps, slips, tunFrac) {
        return 'try ' + tr + ' · ' + fmt(sweeps) + ' sweeps · ' + fmt(slips) + ' phase slips' + (elThermal.checked ? '' : ' (' + Math.round(100 * tunFrac) + '% tunnelled)');
      }
      (function step(now) {
        if (id !== playId) return;
        acc += reduced ? frames + 1 : perSec * Math.min(0.25, prev ? (now - prev) / 1000 : 0.016); prev = now;
        var shown = null;
        while (k < ev.length && (acc >= 1 || ev[k].type !== 'progress')) {
          var e = ev[k++];
          if (e.type === 'progress') {
            acc -= 1; shown = e; lastE = e;
            for (var q = 0; q < e.points.length; q++) trace.push(e.points[q]);
            lastSlips = e.slips;
          } else if (e.type === 'try') {
            var t = e.trits, ok = !!e.valid;
            var row = esc(tryLine(e.try, e.sweeps, e.slips, e.tunnelled_fraction));
            if (liveIdx < 0) { lines.push(row); } else lines[liveIdx] = row;
            if (t) {
              var chk = Q.core.check(I, t); ok = !!chk.valid; // the exact checker decides, here in the page
              lines.push(ok ? '   → <span class="ok">✓ ' + esc(d.ok(I, t)) + ' · checked exactly</span>' : '   → <span class="bad">✗ ' + esc(d.bad(I, t)) + '</span>');
              noteChanges(t, now); d.draw(I, t); drawChip(I, t, lastE, now);
              st.metric.textContent = d.metric(I, t);
            } else lines.push('   → <span class="bad">✗ no read-out</span>');
            liveIdx = -1; tryBase = lastSlips; shown = null; paint(false);
          }
        }
        if (shown) {
          var slipsTry = shown.slips - tryBase;
          var row2 = esc(tryLine(shown.try, shown.sweep, slipsTry, shown.slips ? shown.tunnelled / shown.slips : 0));
          if (liveIdx < 0) { lines.push(row2); liveIdx = lines.length - 1; } else lines[liveIdx] = row2;
          noteChanges(shown.state, now); d.draw(I, shown.state); drawChip(I, shown.state, shown, now);
          st.sweeps.textContent = fmt(shown.sweep); st.slips.textContent = fmt(slipsTry);
          st.tun.textContent = elThermal.checked ? 'off' : Math.round(100 * (shown.slips ? shown.tunnelled / shown.slips : 0)) + '%';
          st.metric.textContent = d.metric(I, shown.state);
          paint(true);
        } else if (lastState) drawChip(I, lastState, lastE, now);
        if (k < ev.length) requestAnimationFrame(step); else finish(res);
      })(performance.now());
    }

    function finish(res) {
      if (id !== playId) return;
      var t = res.trits;
      if (res.valid && t) {
        lines.push('', '<span class="c">' + esc('-- the plan the chip proposed, for Lean to check with decide') + '</span>', '<span class="c">' + esc('-- ' + d.plan(I, t)) + '</span>');
      } else {
        lines.push('', '<span class="c">' + esc('-- no accepted plan in ' + res.tries.length + ' tries. Nothing wrong can become a theorem.') + '</span>');
      }
      lines.push('<span class="rule">' + esc('On stage in Lean · slide ' + d.slide + ' · the deck’s own toy data') + '</span>' +
        d.deck.map(function (l) { return '<span class="dim">' + esc(l) + '</span>'; }).join('\n'));
      paint(false);
      // let the last flashes fade
      var until = performance.now() + 450;
      (function tail(now) { if (id !== playId) return; drawChip(I, lastState, null, now); if (now < until) requestAnimationFrame(tail); })(performance.now());
      done();
    }
    function done() { busy = false; elRun.disabled = false; elSplit.classList.remove('on'); sec.querySelectorAll('.lv-pane').forEach(function (p) { p.classList.remove('on'); }); ranOnce = true; elRun.firstChild.textContent = 'Run again'; }
  }

  /* ---- wiring ---- */
  DEMOS.forEach(function (d, i) {
    var b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'tab');
    var n = document.createElement('b'); n.textContent = '0' + (i + 1); b.appendChild(n); b.appendChild(document.createTextNode(d.tab));
    b.addEventListener('click', function () { select(i, true); });
    elTabs.appendChild(b);
  });
  elRun.addEventListener('click', function () { run(); });
  elThermal.addEventListener('change', function () { select(cur, true); });
  window.addEventListener('resize', function () { if (!busy) { var d = DEMOS[cur], I = TOY[d.key]; d.draw(I, lastState); drawChip(I, lastState, null, performance.now()); } });
  function go(i) { sec.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' }); select(typeof i === 'number' ? i : cur, true); }
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('[data-go]') : null;
    if (a) {
      e.preventDefault();
      var where = a.getAttribute('data-go');
      if (where === 'demo') go(a.hasAttribute('data-demo') ? +a.getAttribute('data-demo') : undefined);
      else { var el = document.getElementById(where); if (el) el.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' }); }
      return;
    }
    var l = e.target && e.target.closest ? e.target.closest('a[href="#demo"]') : null;
    if (l) { e.preventDefault(); go(0); }
  });
  if (!Q || !TOY) { elCode.textContent = 'The engine did not load.'; return; }
  var stat = document.querySelector('.hero .stat');
  if (stat) {
    var loops = 0; DEMOS.forEach(function (d) { loops += Q.core.nTrits(TOY[d.key]); });
    stat.textContent = DEMOS.length + ' live demos · ' + loops + ' fluxon loops · runs in your browser';
  }
  select(0, false);
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (en) {
      if (en[0].isIntersecting && !ranOnce && !busy) { io.disconnect(); run(); }
    }, { threshold: 0.35 });
    io.observe(elSplit);
  }
  window.QLLive = { run: run, select: select, busy: function () { return busy; } };
})();
