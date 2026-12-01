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
  var fast = /[?&]fast=1\b/.test(location.search || ''); // tests only: skip the viewing-speed playback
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
  function neutralPct(I, p) { // the three phase currents add up in the neutral (resistive loads)
    var s = phaseSums(I, p), nx = s[0] - (s[1] + s[2]) / 2, ny = 0.8660254037844386 * (s[2] - s[1]), mean = (s[0] + s[1] + s[2]) / 3;
    return mean ? Math.sqrt(nx * nx + ny * ny) / mean * 100 : 0;
  }
  function signed(x, d) { return (x > 0 ? '+' : x < 0 ? '−' : '') + (d ? Math.abs(x).toFixed(d) : Math.abs(x)); }
  var DEMOS = [
    { key: 'telecom', tab: 'Telecom', file: 'Demo/Telecom.lean', slide: 18, unit: 'access point',
      title: 'Wi-Fi channels 1, 6, 11 with no collisions', cols: ['--ch1', '--ch6', '--ch11'],
      thm: function (I) { return 'theorem wifi_plan :\n    ∃ c : List Channel, c.length = ' + I.data.n + ' ∧ noClash overlaps c = true := by\n  qflux'; },
      head: function (I) { return I.data.n + ' fluxon loops · ' + I.data.edges.length + ' overlaps'; },
      sim: function (I) { return I.data.n + ' access points · one floor'; },
      ok: function (I) { return 'no clashes on all ' + I.data.edges.length; },
      bad: function (I, t) { var k = clashes(I, t); return 'checker counts ' + k + (k === 1 ? ' clash' : ' clashes'); },
      plan: function (I, t) { return 'channels: ' + t.map(function (x) { return CH[x]; }).join(' '); },
      metricLab: 'clashes', metric: function (I, t) { return String(clashes(I, t)); },
      legend: [['channel 1 · 2,412 MHz', '--ch1'], ['channel 6 · 2,437 MHz', '--ch6'], ['channel 11 · 2,462 MHz', '--ch11'], ['same channel in range', '--clash']],
      foot: function (I) { return 'Toy floor plan: ' + I.data.n + ' access points, overlap under ' + I.view.overlap_m + ' m. Each disc is ' + (I.view.overlap_m / 2) + ' m of coverage, so two discs meet exactly when two access points overlap. Walls are drawn for orientation only. The plan drawn is the one the engine proposed.'; },
      deck: ['QFlux · 30 fluxon loops · 62 overlaps · quantum phase slips', 'try 1 · 846 sweeps · 104,601 phase slips (99% tunnelled)', '   → ✓ no clashes on all 62 · kernel checked', '#print axioms wifi_plan: propext only.'],
      draw: drawTelecom },
    { key: 'energy', tab: 'Energy', file: 'Demo/Energy.lean', slide: 19, unit: 'apartment',
      title: 'A building on three phases, perfectly balanced', cols: ['--phA', '--phB', '--phC'],
      thm: function (I) { return 'theorem building_balanced :\n    ∃ p : List Phase, p.length = ' + I.data.loads.length + ' ∧ balanced loads p = true := by\n  qflux'; },
      head: function (I) { return I.data.loads.length + ' fluxon loops · ' + I.data.loads.length + ' loads'; },
      sim: function (I) { return I.data.loads.length + ' apartments · three-phase supply'; },
      ok: function (I, t) { var s = phaseSums(I, t); return 'A ' + fmt(s[0]) + ' W · B ' + fmt(s[1]) + ' W · C ' + fmt(s[2]) + ' W'; },
      bad: function (I, t) { var s = phaseSums(I, t); return 'A ' + fmt(s[0]) + ' W · B ' + fmt(s[1]) + ' W · C ' + fmt(s[2]) + ' W, not balanced'; },
      plan: function (I, t) { return 'phases: ' + t.map(function (x) { return PH[x]; }).join(' '); },
      metricLab: 'neutral', metric: function (I, t) { var p = neutralPct(I, t); return p < 0.05 ? '0' : p.toFixed(p < 10 ? 1 : 0) + '%'; },
      legend: [['phase A', '--phA'], ['phase B', '--phB'], ['phase C', '--phC'], ['neutral (their sum)', '--ink']],
      foot: function (I) { return 'Toy loads: ' + I.data.loads.length + ' apartments, ' + fmt(I.view.min_w) + ' to ' + fmt(I.view.max_w) + ' W; ' + fmt(I.view.per_phase_w) + ' W on every phase when balanced. The neutral current is drawn for resistive loads, as a share of one phase’s current: it is zero exactly when the phases are balanced. Balance is the energy’s zero.'; },
      deck: ['QFlux · 24 fluxon loops · 24 loads · quantum phase slips', 'try 1 · 159 sweeps · 36,449 phase slips (99% tunnelled)', '   → ✓ A 15,600 W · B 15,600 W · C 15,600 W · kernel checked', '#print axioms building_balanced: no axioms at all.'],
      draw: drawEnergy },
    { key: 'finance', tab: 'Finance', file: 'Demo/Finance.lean', slide: 20, unit: 'stock',
      title: 'A market-neutral book: long, flat or short', cols: ['--short', '--flat', '--long'],
      thm: function (I) { return 'theorem neutral_book : ∃ s : List Position,\n    s.length = ' + I.data.factors[0].coef.length + ' ∧ hedged [' + I.data.factors.map(function (f) { return f.name; }).join(', ') + '] ' + I.data.k + ' s = true := by\n  qflux'; },
      head: function (I) { return I.data.factors[0].coef.length + ' fluxon loops · ' + I.data.factors.length + ' factors'; },
      sim: function (I) { return I.data.factors[0].coef.length + ' stocks · long / short book'; },
      ok: function (I, t) { return 'exposures [' + exposures(I, t).join(', ') + '] · ' + t.filter(function (x) { return x; }).length + ' open'; },
      bad: function (I, t) { return 'exposures [' + exposures(I, t).join(', ') + '] · ' + t.filter(function (x) { return x; }).length + ' open'; },
      plan: function (I, t) {
        var n = [0, 0, 0]; t.forEach(function (x) { n[x + 1]++; });
        return '▲ long · ' + n[2] + '   ▼ short · ' + n[0] + '   ▬ flat · ' + n[1];
      },
      metricLab: 'net $ · beta', metric: function (I, t) { var e = exposures(I, t); return signed(e[0]) + ' · ' + signed(e[1] / I.view.beta_scale, 2); },
      legend: [['long (+1)', '--long'], ['short (−1)', '--short'], ['flat (0)', '--flat']],
      foot: function (I) { return 'Toy betas for ' + I.data.factors[0].coef.length + ' stocks; the tickers are placeholders. Short, flat, long = fluxon trit −1, 0, +1. Each position is one unit of dollars. ' + fmt(I.view.exact_books) + ' of ' + fmt(I.view.all_books) + ' books meet this exactly (exhaustive count).'; },
      deck: ['QFlux · 16 fluxon loops · 2 factors · quantum phase slips', 'try 1 · 111 sweeps · 19,132 phase slips (98% tunnelled)', '   → ✓ exposures [0, 0] · 12 open · kernel checked'],
      draw: drawFinance }
  ];

  /* ---- canvases ---- */
  var TAU = 6.283185307179586;
  function fit(cv) {
    var r = cv.getBoundingClientRect(), d = Math.min(window.devicePixelRatio || 1, 2);
    var w = Math.max(1, Math.round(r.width)), h = Math.max(1, Math.round(r.height));
    if (cv.width !== Math.round(w * d) || cv.height !== Math.round(h * d)) { cv.width = Math.round(w * d); cv.height = Math.round(h * d); }
    var c = cv.getContext('2d'); c.setTransform(d, 0, 0, d, 0, 0); c.clearRect(0, 0, w, h);
    return { c: c, w: w, h: h };
  }
  var curPal = ['#888', '#888', '#888']; // this demo's colours for trit −1, 0, +1
  function tritCol(x) { return curPal[x + 1]; }
  function txt(c, s, x, y, font, col, align, base) { c.font = font; c.fillStyle = col; c.textAlign = align || 'left'; c.textBaseline = base || 'alphabetic'; c.fillText(s, x, y); }

  /* Telecom: one office floor of Wi-Fi access points. Each disc has half the overlap distance as its
     radius, so two discs meet exactly when two access points overlap. Below: the 2.4 GHz band. */
  function drawTelecom(I, t) {
    var g = fit(cvFig), c = g.c, W = I.view.floor[0], H = I.view.floor[1], R = I.view.overlap_m / 2;
    var mono = css('--mono'), specH = g.h >= 340 ? 96 : 80, pad = 16;
    var availW = g.w - 2 * pad, availH = g.h - specH - pad - 10;
    var s = Math.min(availW / W, availH / H), ox = (g.w - W * s) / 2, oy = pad + (availH - H * s) / 2, fw = W * s, fh = H * s, k;
    c.fillStyle = css('--panel-2'); c.fillRect(ox, oy, fw, fh);
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); // a corridor and rooms, for orientation
    var y1 = oy + fh * 0.43, y2 = oy + fh * 0.57;
    c.moveTo(ox, y1); c.lineTo(ox + fw, y1); c.moveTo(ox, y2); c.lineTo(ox + fw, y2);
    for (k = 1; k < 8; k++) { var xr = ox + fw * k / 8; c.moveTo(xr, oy); c.lineTo(xr, y1); c.moveTo(xr, y2); c.lineTo(xr, oy + fh); }
    c.stroke();
    c.strokeStyle = css('--ink-2'); c.lineWidth = 2; c.strokeRect(ox, oy, fw, fh);
    var P = I.view.points.map(function (p) { return [ox + p[0] * s, oy + p[1] * s]; });
    c.save(); c.beginPath(); c.rect(ox, oy, fw, fh); c.clip(); // coverage
    P.forEach(function (p, i) { c.beginPath(); c.arc(p[0], p[1], R * s, 0, TAU); c.fillStyle = t ? tritCol(t[i]) : css('--muted'); c.globalAlpha = t ? 0.17 : 0.06; c.fill(); });
    c.globalAlpha = 1; c.restore();
    I.data.edges.forEach(function (e) { // two neighbours on the same channel interfere
      var clash = t && t[e[0]] === t[e[1]];
      c.beginPath(); c.moveTo(P[e[0]][0], P[e[0]][1]); c.lineTo(P[e[1]][0], P[e[1]][1]);
      c.strokeStyle = clash ? css('--clash') : css('--line-2'); c.lineWidth = clash ? 3 : 1; c.stroke();
    });
    var r = Math.max(6, Math.min(11, s * 1.7));
    P.forEach(function (p, i) {
      c.beginPath(); c.arc(p[0], p[1], r, 0, TAU); c.fillStyle = t ? tritCol(t[i]) : css('--panel'); c.fill();
      c.strokeStyle = t ? css('--bg') : css('--line-2'); c.lineWidth = 1.5; c.stroke();
      if (t && r >= 7.5) txt(c, String(CH[t[i]]), p[0], p[1] + 0.5, '600 ' + Math.round(r * 1.05) + 'px ' + mono, css('--on-chip'), 'center', 'middle');
    });
    var sb = 10 * s; c.strokeStyle = css('--ink-2'); c.lineWidth = 1.5; c.beginPath(); c.moveTo(ox + 8, oy + fh - 9); c.lineTo(ox + 8 + sb, oy + fh - 9); c.stroke();
    txt(c, '10 m', ox + 8 + sb + 6, oy + fh - 5, '500 10px ' + mono, css('--ink-2'));
    spectrum(c, pad, g.h - specH + 4, g.w - 2 * pad, specH - 8, t, mono);
  }
  // the 2.4 GHz band: 13 channels 5 MHz apart, each 22 MHz wide, so only 1, 6 and 11 fit side by side
  function spectrum(c, x0, y0, w, h, t, mono) {
    var f0 = 2400, f1 = 2484, base = y0 + h - 16, top = y0 + 24, maxH = base - top, n = [0, 0, 0], tot = 0, k;
    function X(f) { return x0 + (f - f0) / (f1 - f0) * w; }
    function hump(fc, hh) {
      c.beginPath(); c.moveTo(X(fc - 11), base);
      c.bezierCurveTo(X(fc - 9), base - hh, X(fc - 8), base - hh, X(fc - 5), base - hh); c.lineTo(X(fc + 5), base - hh);
      c.bezierCurveTo(X(fc + 8), base - hh, X(fc + 9), base - hh, X(fc + 11), base);
    }
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(x0, base + 0.5); c.lineTo(x0 + w, base + 0.5); c.stroke();
    if (t) t.forEach(function (v) { n[v + 1]++; tot++; });
    for (k = 1; k <= 13; k++) if (k !== 1 && k !== 6 && k !== 11) { hump(2407 + 5 * k, maxH * 0.3); c.strokeStyle = css('--line'); c.lineWidth = 1; c.stroke(); }
    [[1, 0], [6, 1], [11, 2]].forEach(function (q) {
      var fc = 2407 + 5 * q[0], frac = t ? n[q[1]] / Math.max(1, Math.ceil(tot / 2)) : 0.5, hh = maxH * Math.min(1, 0.22 + 0.78 * frac);
      hump(fc, hh); c.fillStyle = curPal[q[1]]; c.globalAlpha = t ? 0.34 : 0.1; c.fill(); c.globalAlpha = 1; c.strokeStyle = curPal[q[1]]; c.lineWidth = 1.6; c.stroke();
      txt(c, 'ch ' + q[0], X(fc), base + 13, '600 10.5px ' + mono, css('--ink-2'), 'center');
      if (t) txt(c, n[q[1]] + ' APs', X(fc), base - hh - 5, '600 10.5px ' + mono, curPal[q[1]], 'center');
    });
    txt(c, '2.4 GHz band', x0, y0 + 9, '500 10px ' + mono, css('--muted'));
    txt(c, '22 MHz per channel', x0 + w, y0 + 9, '500 10px ' + mono, css('--muted'), 'right');
  }

  /* Energy: an apartment building on a three-phase supply. Every flat is lit in its phase colour.
     Beside it: the three phase currents as phasors and as waveforms, and their sum in the neutral. */
  function drawEnergy(I, t, now) {
    var g = fit(cvFig), c = g.c, mono = css('--mono'), n = I.data.loads.length, target = I.view.per_phase_w;
    var wide = g.w >= 520, pad = 16, cols = Math.ceil(n / 3), rows = 3, names = ['A', 'B', 'C'];
    var sums = t ? phaseSums(I, t) : [0, 0, 0];
    var bx = pad + 4, bw = (wide ? g.w * 0.58 : g.w) - 2 * pad - 4, cw = bw / cols;
    var top = 40, low = (wide ? g.h : g.h * 0.54) - 42, ch = Math.min((low - top) / rows, cw * 1.75), bh = ch * rows, by = top + (low - top - bh) / 2, ground = by + bh;
    names.forEach(function (nm, k) { // phase totals over the roof
      txt(c, nm + '  ' + (t ? fmt(sums[k]) + ' W' : '–'), bx + bw * (k + 0.5) / 3, by - 16, '600 ' + (bw >= 300 ? 12.5 : 11) + 'px ' + mono, t && sums[k] === target ? css('--ok') : curPal[k], 'center');
    });
    c.fillStyle = css('--panel-2'); c.fillRect(bx, by, bw, bh);
    c.strokeStyle = css('--ink-2'); c.lineWidth = 2; c.strokeRect(bx, by, bw, bh);
    c.beginPath(); c.moveTo(bx - 7, by); c.lineTo(bx + bw + 7, by); c.stroke(); // the roof
    c.lineWidth = 1; c.strokeStyle = css('--line-2'); c.beginPath();
    for (var fl = 1; fl < rows; fl++) { c.moveTo(bx, by + fl * ch); c.lineTo(bx + bw, by + fl * ch); }
    c.stroke();
    I.data.loads.forEach(function (row, i) {
      var x = bx + (i % cols) * cw, y = by + Math.floor(i / cols) * ch, mxw = Math.max(3, cw * 0.12), myw = Math.max(4, ch * 0.14), w = cw - 2 * mxw, h = ch - 2 * myw, v = t ? t[i] : null;
      if (v !== null) { c.fillStyle = tritCol(v); c.fillRect(x + mxw, y + myw, w, h); }
      else { c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.strokeRect(x + mxw + 0.5, y + myw + 0.5, w - 1, h - 1); }
      var two = h >= 30 && w >= 24;
      if (w >= 24) txt(c, (row[0] / 1000).toFixed(1), x + cw / 2, y + ch / 2 + (two ? 6 : 1), '600 ' + (w >= 40 ? 12 : 10.5) + 'px ' + mono, v !== null ? css('--on-chip') : css('--muted'), 'center', 'middle');
      if (v !== null && two) txt(c, PH[v], x + cw / 2, y + ch / 2 - 7, '600 10px ' + mono, css('--on-chip'), 'center', 'middle');
    });
    // the three-phase supply runs under the building
    [0, 1, 2].forEach(function (k) {
      var yy = ground + 8 + k * 6;
      c.strokeStyle = curPal[k]; c.lineWidth = 2.5; c.beginPath(); c.moveTo(bx - 10, yy); c.lineTo(bx + bw + 10, yy); c.stroke();
    });
    c.strokeStyle = css('--ink-2'); c.lineWidth = 2; c.beginPath(); c.moveTo(bx - 12, ground); c.lineTo(bx + bw + 12, ground); c.stroke();
    txt(c, 'three-phase supply · kW per apartment', bx - 10, ground + 36, '500 10px ' + mono, css('--muted'));
    var ex = wide ? g.w * 0.62 : pad, ey = wide ? 10 : g.h * 0.56, ew = wide ? g.w * 0.38 - pad : g.w - 2 * pad, eh = wide ? g.h - 20 : g.h * 0.44 - 8;
    var ps = wide ? Math.min(ew, eh * 0.56) : Math.min(eh, ew * 0.38), pcx = wide ? ex + ew / 2 : ex + ps / 2, pcy = ey + ps / 2, Rr = ps / 2 - 15;
    var ang = [-TAU / 4, -TAU / 4 + TAU / 3, -TAU / 4 - TAU / 3], amp = sums.map(function (q) { return Math.min(1.25, q / target) / 1.25; });
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.arc(pcx, pcy, Rr, 0, TAU); c.stroke();
    c.setLineDash([3, 4]); c.beginPath(); c.arc(pcx, pcy, Rr / 1.25, 0, TAU); c.stroke(); c.setLineDash([]);
    var nx = 0, ny = 0;
    ang.forEach(function (a, k) {
      var vx = Math.cos(a) * Rr * amp[k], vy = Math.sin(a) * Rr * amp[k]; nx += vx; ny += vy;
      if (t) { c.strokeStyle = curPal[k]; c.lineWidth = 2.4; c.beginPath(); c.moveTo(pcx, pcy); c.lineTo(pcx + vx, pcy + vy); c.stroke(); c.beginPath(); c.arc(pcx + vx, pcy + vy, 3.2, 0, TAU); c.fillStyle = curPal[k]; c.fill(); }
      txt(c, names[k], pcx + Math.cos(a) * (Rr + 9), pcy + Math.sin(a) * (Rr + 9) + 4, '600 11px ' + mono, curPal[k], 'center');
    });
    var pct = t ? neutralPct(I, t) : 0, bal = !!t && pct < 0.05;
    if (t) { c.strokeStyle = css('--ink'); c.lineWidth = 3; c.beginPath(); c.moveTo(pcx, pcy); c.lineTo(pcx + nx, pcy + ny); c.stroke(); c.beginPath(); c.arc(pcx + nx, pcy + ny, bal ? 5 : 4, 0, TAU); c.fillStyle = bal ? css('--ok') : css('--ink'); c.fill(); }
    var wx = wide ? ex : ex + ps + 14, wy = wide ? ey + ps + 30 : ey + 18, ww = wide ? ew : ew - ps - 14, wh = Math.max(30, wide ? eh - ps - 40 : eh - 26), mid = wy + wh / 2, A0 = wh / 2 - 2;
    txt(c, 'neutral current', wx, wy - 8, '500 10px ' + mono, css('--muted'));
    txt(c, t ? (bal ? '0' : pct.toFixed(pct < 10 ? 1 : 0) + '% of a phase') : '–', wx + ww, wy - 8, '600 11.5px ' + mono, bal ? css('--ok') : css('--ink'), 'right');
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(wx, mid + 0.5); c.lineTo(wx + ww, mid + 0.5); c.stroke();
    if (!t) return;
    var th0 = now ? now / 1000 * 2.2 : 0, ph = [0, -TAU / 3, TAU / 3], steps = Math.max(40, Math.floor(ww / 3)), j, q2;
    for (q2 = 0; q2 < 4; q2++) {
      c.beginPath();
      for (j = 0; j <= steps; j++) {
        var th = th0 + j / steps * TAU * 2;
        var y = q2 < 3 ? amp[q2] * Math.sin(th + ph[q2]) : amp[0] * Math.sin(th) + amp[1] * Math.sin(th + ph[1]) + amp[2] * Math.sin(th + ph[2]);
        if (j === 0) c.moveTo(wx, mid - y * A0); else c.lineTo(wx + ww * j / steps, mid - y * A0);
      }
      c.strokeStyle = q2 < 3 ? curPal[q2] : css('--ink'); c.lineWidth = q2 < 3 ? 1.4 : 2.6; c.globalAlpha = q2 < 3 ? 0.85 : 1; c.stroke(); c.globalAlpha = 1;
    }
  }

  /* Finance: the book. One row per stock: long to the right, short to the left, bar length = beta.
     Beside it, the risk desk: net dollars, net beta and the number of open positions. */
  function drawFinance(I, t) {
    var g = fit(cvFig), c = g.c, mono = css('--mono'), disp = css('--display'), F = I.data.factors, n = F[0].coef.length, betas = F[1].coef, sc = I.view.beta_scale, K = I.data.k;
    var wide = g.w >= 520, pad = 16, cL = css('--long'), cS = css('--short'), cF = css('--flat');
    var lx = pad, ly = 12, lw = wide ? g.w * 0.6 - pad : g.w - 2 * pad, lh = wide ? g.h - 24 : g.h * 0.6 - 12;
    var rh = (lh - 20) / n, bxs = lx + (lw >= 300 ? 106 : 88), bw = lx + lw - bxs, cx = bxs + bw / 2, half = bw / 2 - 4, maxB = Math.max.apply(null, betas);
    txt(c, 'TICKER', lx, ly + 9, '500 9.5px ' + mono, css('--muted'));
    txt(c, 'BETA', bxs - 12, ly + 9, '500 9.5px ' + mono, css('--muted'), 'right');
    txt(c, '◀ SHORT', cx - 8, ly + 9, '600 9.5px ' + mono, cS, 'right');
    txt(c, 'LONG ▶', cx + 8, ly + 9, '600 9.5px ' + mono, cL);
    c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.beginPath(); c.moveTo(cx + 0.5, ly + 16); c.lineTo(cx + 0.5, ly + lh); c.stroke();
    var fs = Math.max(9, Math.min(11.5, rh * 0.72));
    betas.forEach(function (b, i) {
      var y = ly + 20 + i * rh, v = t ? t[i] : 0, len = b / maxB * half, bh = Math.max(3, rh - 4);
      txt(c, I.view.names[i], lx, y + rh / 2, '500 ' + fs + 'px ' + mono, v ? css('--ink') : css('--muted'), 'left', 'middle');
      txt(c, (b / sc).toFixed(2), bxs - 12, y + rh / 2, '500 ' + fs + 'px ' + mono, css('--muted'), 'right', 'middle');
      if (v > 0) { c.fillStyle = cL; c.fillRect(cx + 1, y + (rh - bh) / 2, len, bh); }
      else if (v < 0) { c.fillStyle = cS; c.fillRect(cx - 1 - len, y + (rh - bh) / 2, len, bh); }
      else { c.fillStyle = cF; c.fillRect(cx - 3, y + rh / 2 - 1.5, 6, 3); }
    });
    var e = t ? exposures(I, t) : [0, 0], open = t ? t.filter(function (x) { return x; }).length : 0;
    var mx = wide ? g.w * 0.64 : pad, my = wide ? 14 : g.h * 0.62, mw = wide ? g.w * 0.36 - pad : g.w - 2 * pad, mh = wide ? Math.min(104, (g.h - 44) / 3) : (g.h * 0.38 - 4) / 3;
    function meter(k, label, value, ok, drawTrack) {
      var y = my + k * mh, ty = y + (wide ? 34 : 22), th = wide ? 10 : 7;
      txt(c, label, mx, y + 11, '500 10px ' + mono, css('--muted'));
      txt(c, t ? value : '–', mx + mw, y + (wide ? 16 : 12), '500 ' + (wide ? 20 : 14) + 'px ' + disp, t && ok ? css('--ok') : css('--ink'), 'right');
      c.strokeStyle = css('--line-2'); c.lineWidth = 1; c.strokeRect(mx + 0.5, ty + 0.5, mw - 1, th);
      drawTrack(mx, ty, mw, th);
    }
    function centred(val, span) {
      return function (x, y, w, h) {
        var mid = x + w / 2, f = Math.max(-1, Math.min(1, val / span)), len = Math.abs(f) * (w / 2 - 2);
        if (t && len > 0.5) { c.fillStyle = f > 0 ? cL : cS; c.fillRect(f > 0 ? mid : mid - len, y + 1, len, h - 1); }
        c.fillStyle = css('--ink'); c.fillRect(mid - 1, y - 3, 2, h + 7);
      };
    }
    meter(0, 'NET DOLLARS', signed(e[0]), e[0] === 0, centred(e[0], n / 2));
    meter(1, 'NET BETA', signed(e[1] / sc, 2), e[1] === 0, centred(e[1] / sc, 3));
    meter(2, 'OPEN · MIN ' + K, open + ' / ' + n, open >= K, function (x, y, w, h) {
      var seg = (w - 2) / n, i;
      for (i = 0; i < n; i++) if (t && i < open) { c.fillStyle = open >= K ? css('--ok') : css('--ink-2'); c.fillRect(x + 1 + i * seg + 1, y + 1, seg - 2, h - 1); }
      c.fillStyle = css('--ink'); c.fillRect(x + 1 + K * seg - 1, y - 3, 2, h + 7);
    });
    if (wide && t) {
      var cnt = [0, 0, 0]; t.forEach(function (x) { cnt[x + 1]++; });
      var fy = Math.min(g.h - 10, my + 3 * mh + 14);
      txt(c, '▲ ' + cnt[2] + ' long', mx, fy, '600 10.5px ' + mono, cL);
      txt(c, '▼ ' + cnt[0] + ' short', mx + mw / 2, fy, '600 10.5px ' + mono, cS, 'center');
      txt(c, '▬ ' + cnt[1] + ' flat', mx + mw, fy, '600 10.5px ' + mono, cF, 'right');
    }
  }

  /* the chip strip: one loop per trit between a pair of rails; a ring flashes when a loop slips */
  var flash = [], trace = [], lastState = null, hops = [];
  function drawChip(I, t, e, now) {
    var g = fit(cvChip), c = g.c, n = t ? t.length : Q.core.nTrits(I), padX = 34, yP = 30, yN = 74, x0 = padX, x1 = g.w - padX;
    var dx = (x1 - x0) / n, r = Math.max(3, Math.min(9, dx * 0.34)), ym = (yP + yN) / 2;
    c.lineWidth = 1.2; c.strokeStyle = css('--ink-2');
    c.beginPath(); c.moveTo(x0, yP); c.lineTo(x1, yP); c.moveTo(x0, yN); c.lineTo(x1, yN); c.stroke();
    c.fillStyle = css('--muted'); c.font = '500 10.5px ' + css('--mono'); c.textAlign = 'right'; c.textBaseline = 'alphabetic'; c.fillText('P', x0 - 8, yP + 4); c.fillText('N', x0 - 8, yN + 4);
    c.fillText('one loop per ' + DEMOS[cur].unit, x1, 15);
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
    elSimHead.textContent = d.sim(I); curPal = d.cols.map(css);
    elLegend.textContent = '';
    d.legend.forEach(function (l) { var s = document.createElement('span'), dot = document.createElement('i'); dot.style.background = css(l[1]); s.appendChild(dot); s.appendChild(document.createTextNode(l[0])); elLegend.appendChild(s); });
    st.metricLab.textContent = d.metricLab; st.sweeps.textContent = '0'; st.slips.textContent = '0'; st.tun.textContent = '–'; st.metric.textContent = '–';
    flash = []; trace = []; hops = []; lastState = null;
    d.draw(I, null, 0); drawChip(I, null, null, 0);
    lines = [hl(d.thm(I))]; paint(false);
    if (andRun) run();
  }

  function run() {
    if (busy || !Q || !TOY) return;
    var d = DEMOS[cur], I = TOY[d.key], id = ++playId;
    curPal = d.cols.map(css);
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
        acc += fast ? frames + 1 : perSec * Math.min(0.25, prev ? (now - prev) / 1000 : 0.016); prev = now; // the run itself always plays: it is the content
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
            st.sweeps.textContent = fmt(e.sweeps); st.slips.textContent = fmt(e.slips);
            st.tun.textContent = elThermal.checked ? 'off' : Math.round(100 * e.tunnelled_fraction) + '%';
            if (t) {
              var chk = Q.core.check(I, t); ok = !!chk.valid; // the exact checker decides, here in the page
              lines.push(ok ? '   → <span class="ok">✓ ' + esc(d.ok(I, t)) + ' · checked exactly</span>' : '   → <span class="bad">✗ ' + esc(d.bad(I, t)) + '</span>');
              noteChanges(t, now); d.draw(I, t, now); drawChip(I, t, lastE, now);
              st.metric.textContent = d.metric(I, t);
            } else lines.push('   → <span class="bad">✗ no read-out</span>');
            liveIdx = -1; tryBase = lastSlips; shown = null; paint(false);
          }
        }
        if (shown) {
          var slipsTry = shown.slips - tryBase;
          var row2 = esc(tryLine(shown.try, shown.sweep, slipsTry, shown.slips ? shown.tunnelled / shown.slips : 0));
          if (liveIdx < 0) { lines.push(row2); liveIdx = lines.length - 1; } else lines[liveIdx] = row2;
          noteChanges(shown.state, now); d.draw(I, shown.state, now); drawChip(I, shown.state, shown, now);
          st.sweeps.textContent = fmt(shown.sweep); st.slips.textContent = fmt(slipsTry);
          st.tun.textContent = elThermal.checked ? 'off' : Math.round(100 * (shown.slips ? shown.tunnelled / shown.slips : 0)) + '%';
          st.metric.textContent = d.metric(I, shown.state);
          paint(true);
        } else if (lastState) { d.draw(I, lastState, now); drawChip(I, lastState, lastE, now); }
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
    stat.textContent = DEMOS.length + ' live demos · ' + loops + ' simulated fluxon loops · runs in your browser';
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
