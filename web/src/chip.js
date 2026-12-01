/* "Inside the chip": the QFX-1 design pulled apart layer by layer, with the Lean that lives in each
   layer beside it. Needs window.THREE (three.js 0.147.0) with THREE.GLTFLoader and
   THREE.RoomEnvironment; without them, or without WebGL, it shows a still picture and the same
   captions. Every caption is ours; sizes and layer counts are read from the model. */
(function () {
  'use strict';
  var root = document.getElementById('chip-section');
  if (!root) return;
  function $(s) { return root.querySelector(s); }
  var stage = $('.cs-stage'), track = $('.cs-track'), canvas = $('.cs-canvas'), still = $('.cs-still');
  var tag = $('.cs-tag'), tagK = $('.cs-tag-k'), tagV = $('.cs-tag-v'), leader = $('.cs-leader');
  var leadLine = leader.querySelector('line'), leadDot = leader.querySelector('circle');
  var minis = $('.cs-minis'), rail = $('.cs-rail'), loadEl = $('.cs-load');
  var elStep = $('.cs-step'), elName = $('.cs-name'), elText = $('.cs-text'), elLab = $('.cs-code-lab');
  var elCode = $('.cs-lean code'), elCta = $('.cs-cta'), elCount = $('.cs-count');
  var btnPrev = $('.cs-prev'), btnNext = $('.cs-next');
  var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var MODEL_URL = 'assets/qfx1_assembly.b64.txt'; // the binary glTF model as base64 text (a file type every host serves)

  /* ---- which nodes of the model belong to which part ---- */
  var PORTS = ['sma_connectors', 'connector_pins', 'connector_ptfe', 'smp_connectors', 'solder_joints', 'wirebonds_signal', 'wirebonds_ground'];
  var COPPER = ['F.Cu_GND', 'F.Cu_RF', 'In1.Cu_GND', 'In1.Cu_RF', 'In2.Cu_GND', 'In2.Cu_RF', 'In3.Cu_GND', 'In3.Cu_RF', 'In4.Cu_GND', 'In4.Cu_RF', 'B.Cu_GND', 'B.Cu_RF', 'F.ENIG', 'B.ENIG'];
  var BOARD = COPPER.concat(['diel1', 'diel2', 'diel3', 'diel4', 'diel5', 'F.Mask', 'F.Mask_over_Cu', 'B.Mask', 'B.Mask_over_Cu', 'F.Silk', 'B.Silk']);
  var NB = ['die_base_Nb'];
  var GRAL = ['die_grAl_rails'];
  var JJ = ['die_Al_bottom', 'die_junctions_AlOx', 'die_Al_top', 'die_airbridge_feet', 'die_airbridge_spans'];
  var BATH = ['package_base', 'screws', 'die_attach', 'die_substrate', 'die_Cu_res_traps'];

  /* stack order: how far each node lifts when its stack is pulled apart */
  var BOARD_LVL = {
    'B.Silk': 0, 'B.Mask': 1, 'B.Mask_over_Cu': 1, 'B.ENIG': 2, 'B.Cu_GND': 2, 'B.Cu_RF': 2, 'smp_connectors': 2, 'diel5': 3,
    'In4.Cu_GND': 4, 'In4.Cu_RF': 4, 'diel4': 5, 'In3.Cu_GND': 6, 'In3.Cu_RF': 6, 'diel3': 7, 'In2.Cu_GND': 8, 'In2.Cu_RF': 8,
    'diel2': 9, 'In1.Cu_GND': 10, 'In1.Cu_RF': 10, 'diel1': 11, 'F.Cu_GND': 12, 'F.Cu_RF': 12, 'F.ENIG': 12,
    'sma_connectors': 12, 'connector_pins': 12, 'connector_ptfe': 12, 'solder_joints': 12, 'F.Mask': 13, 'F.Mask_over_Cu': 13, 'F.Silk': 14
  };
  var DIE_LVL = {
    'die_attach': 0, 'die_substrate': 0, 'die_base_Nb': 1, 'die_Cu_res_traps': 1, 'die_grAl_rails': 2, 'die_Al_bottom': 3,
    'die_junctions_AlOx': 4, 'die_Al_top': 5, 'die_airbridge_feet': 6, 'die_airbridge_spans': 7
  };
  var FADE_WHEN_APART = ['vias_through', 'vias_blind_top', 'vias_blind_bottom', 'wirebonds_signal', 'wirebonds_ground'];

  /* how each material looks when its layer is the one shown in full colour: [colour, metalness, roughness] */
  var LOOK = {
    'copper': [0xb9692c, 0.62, 0.42], 'gold': [0xd6a429, 0.66, 0.36], 'rogers_ro4003c': [0xd9cba6, 0, 0.9], 'rogers_ro4450f': [0xcfbf96, 0, 0.9],
    'soldermask_red': [0xa50f17, 0, 0.36], 'soldermask_red_over_cu': [0xb5141d, 0.05, 0.34], 'silkscreen': [0xf1f0ea, 0, 0.7],
    'ge_varnish': [0xdedbd0, 0, 0.6], 'silicon': [0x323d50, 0.35, 0.25], 'niobium': [0x77839b, 0.7, 0.36], 'gral': [0xf2811b, 0.4, 0.42],
    'aluminium': [0xb9c7de, 0.7, 0.34], 'alox_jj': [0xf25c1f, 0.05, 0.45], 'copper_film': [0xb0522a, 0.6, 0.42], 'aluminium_wire': [0xc9cbd2, 0.75, 0.32],
    'stainless': [0xaeb4bb, 0.78, 0.33], 'ptfe': [0xeeeee8, 0, 0.6], 'solder': [0xbfc4c8, 0.7, 0.38], 'gold_plated_copper': [0xc2962f, 0.64, 0.4]
  };
  var NODE_LOOK = { 'die_Al_bottom': [0x2f5fd0, 0.25, 0.4], 'die_Al_top': [0x1c2740, 0.3, 0.35], 'die_airbridge_feet': [0x9fd0ae, 0.6, 0.34], 'die_airbridge_spans': [0xd7dfea, 0.7, 0.3] };
  var GHOST = 0x5f8fd3, GHOST_FILL = 0.005, GHOST_LINE = 0.62;

  /* ---- the beats ---- */
  var BEATS = [
    { id: 'chip', rail: 'Chip', k: 'QFX-1', v: function (F) { return 'fluxon chip design' + (F.die ? ' · ' + F.die + ' die' : ''); },
      name: 'One Lean goal in. One plan out.',
      text: 'The goal compiles to one energy. Each term of that energy sits in a different layer of the chip. Scroll, or press →, to pull it apart.',
      lab: 'Lean · the goal',
      code: 'theorem wifi_plan :\n    ∃ c : List Int,\n      noClashWithin n edges budget c = true := by\n  qflux',
      terms: [], active: '*', focus: '*', boardGap: 0, dieGap: 0, dir: [1, 0.82, 1.25], pad: 0.96 },
    { id: 'ports', rail: 'Ports', k: 'Ports · wirebonds', v: function () { return 'goal in · read-out out'; },
      name: 'The way in and the way out',
      text: 'RF ports and wirebonds carry the drive in and the read-out back. What comes back is a candidate plan c: one trit per loop, and nothing more.',
      lab: 'Lean · what crosses the ports',
      code: '-- in: the goal, as drive settings\n∃ c : List Int, …\n-- out: the read-out, one trit per loop\nc : List Int',
      terms: [], active: PORTS, focus: '*', anchor: ['sma_connectors'], boardGap: 0, dieGap: 0, dir: [1.3, 0.62, 0.85], pad: 0.98 },
    { id: 'carrier', rail: 'Carrier · h', k: function (F) { return 'Carrier' + (F.cu ? ' · ' + F.cu + ' copper layers' : ''); }, v: function () { return 'h · flux bias'; },
      name: 'Bias: the pull on each loop',
      text: 'Flux bias lines in the carrier set every h, the pull on a loop toward −1 or +1. Its ground planes keep flux noise low.',
      lab: 'Lean · the device model',
      code: '-- how noisy the bias is\nset_option qflux.device "flux_noise=σ" in\n  qflux',
      terms: ['h'], active: COPPER, focus: BOARD, boardGap: 2.3, dieGap: 0, dir: [1.15, 0.5, 1.2], pad: 1.1 },
    { id: 'nb', rail: 'Niobium · J', k: 'Niobium wiring', v: function () { return 'J · coupling'; },
      name: 'Coupling: loops that must differ',
      text: 'Mutual inductance between two loops is the coupling J. The rule "these two must differ" fits on fluxon couplers exactly.',
      lab: 'Lean · the identity behind it',
      code: 'theorem potts_on_fluxons :\n    ∀ a ∈ ([-1, 0, 1] : List Int),\n    ∀ b ∈ ([-1, 0, 1] : List Int),\n      (if a = b then 2 else 0)\n        = 2 - 2 * a ^ 2 - 2 * b ^ 2\n            + a * b + 3 * a ^ 2 * b ^ 2 := by\n  decide',
      terms: ['J'], active: NB, focus: NB, boardGap: 0, dieGap: 1.5, dir: [0.9, 0.95, 1.2], pad: 1.25 },
    { id: 'gral', rail: 'grAl · Δ', k: 'Granular-aluminium rails', v: function () { return 'Δ · the loop’s own inductance'; },
      name: 'Crystal field: the cost of holding flux',
      text: 'A loop’s own inductance L sets Δ = Φ₀²/2L, the cost of holding a flux quantum at all. Granular aluminium gives a large inductance in a small rail.',
      lab: 'Lean · the Δ terms of that identity',
      code: '-- in potts_on_fluxons, one term per loop:\n  - 2 * a ^ 2      -- Δ on loop a\n  - 2 * b ^ 2      -- Δ on loop b',
      terms: ['D'], active: GRAL, focus: GRAL, ring: 0.17, ringLvl: 2, boardGap: 0, dieGap: 0.012, dir: [0.8, 0.95, 1.25], pad: 1.15 },
    { id: 'jj', rail: 'Junctions · n', k: 'Al / AlOx / Al junctions', v: function () { return 'n · the trit, and where it slips'; },
      name: 'The trit, and the phase slip',
      text: 'Each loop holds n = −1, 0 or +1 flux quanta. A fluxon crosses a junction and n changes by one: over the barrier by heat, or through it by tunnelling. Junctions also make the nonlinear couplers K.',
      lab: 'Lean · what a trit is',
      code: 'def isTrit (x : Int) : Bool :=\n  x == -1 || x == 0 || x == 1',
      terms: ['n', 'K'], active: JJ, focus: ['die_Al_bottom', 'die_junctions_AlOx', 'die_Al_top'], ring: 0.15, ringLvl: 4, boardGap: 0, dieGap: 0.014, dir: [0.7, 0.8, 1.3], pad: 1.15 },
    { id: 'bath', rail: 'Bath · kT', k: 'Copper package', v: function () { return 'kT · the bath'; },
      name: 'The bath',
      text: 'The package holds the die at the bath temperature. Heat alone gives thermal slips. With tunnelling switched off, the search can freeze.',
      lab: 'Lean · the physics switch',
      code: '-- tunnelling off: heat only\nset_option qflux.physics "thermal" in\n  qflux',
      terms: [], active: BATH, focus: '*', anchor: ['package_base'], boardGap: 0, dieGap: 0, dir: [1.2, 0.34, 1.15], pad: 0.98 },
    { id: 'lean', rail: 'Lean', k: 'Lean', v: function () { return 'in none of these layers'; },
      name: 'Lean is not on the chip',
      text: 'On purpose. The chip only proposes. The exact checker decides the read-out, and the theorem is written for Lean to check. A wrong read-out is rejected; it can never become a theorem.',
      lab: 'Lean · the theorem you keep',
      code: 'theorem wifi_plan :\n    ∃ c : List Int,\n      noClashWithin n edges budget c = true :=\n  ⟨c, by decide⟩   -- c is the chip’s read-out',
      terms: [], active: [], focus: '*', boardGap: 0, dieGap: 0, dir: [0.55, 1.25, 0.95], pad: 1.12, cta: true }
  ];
  var MINI = [
    { beat: 1, label: 'Ports', nodes: ['sma_connectors'] }, { beat: 2, label: 'Carrier · h', nodes: ['F.Cu_GND', 'B.Cu_GND'] },
    { beat: 3, label: 'Niobium · J', nodes: NB }, { beat: 4, label: 'grAl · Δ', nodes: GRAL },
    { beat: 5, label: 'Junctions · n', nodes: ['die_Al_top'] }, { beat: 6, label: 'Package · kT', nodes: ['package_base'] }
  ];
  var N = BEATS.length, step = -1, F = {};

  /* ---- captions (work with or without the 3D model) ---- */
  function esc(s) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
  function lean(src) { // tiny highlighter for our own constant snippets
    var re = /(--.*$)|("[^"\n]*")|\b(theorem|def|by|decide|set_option|in|if|then|else|qflux)\b|([∀∃])/gm, out = '', last = 0, m;
    while ((m = re.exec(src))) {
      out += esc(src.slice(last, m.index));
      out += '<span class="' + (m[1] ? 'c' : m[2] ? 's' : 'k') + '">' + esc(m[0]) + '</span>';
      last = m.index + m[0].length;
    }
    return out + esc(src.slice(last));
  }
  function val(x) { return typeof x === 'function' ? x(F) : x; }
  function pad2(i) { return (i < 10 ? '0' : '') + i; }

  BEATS.forEach(function (b, i) {
    var bt = document.createElement('button');
    bt.type = 'button'; bt.textContent = b.rail; bt.setAttribute('aria-label', 'Go to: ' + b.rail);
    bt.addEventListener('click', function () { goTo(i); });
    rail.appendChild(bt);
  });
  MINI.forEach(function (m) {
    var d = document.createElement('span'); d.className = 'cs-mini'; d.textContent = m.label; minis.appendChild(d); m.el = d;
  });

  function renderCaption() {
    var b = BEATS[step];
    elStep.textContent = pad2(step + 1) + ' / ' + pad2(N);
    elCount.textContent = pad2(step + 1) + ' / ' + pad2(N);
    elName.textContent = b.name; elText.textContent = b.text; elLab.textContent = b.lab;
    elCode.innerHTML = lean(b.code);
    elCta.hidden = !b.cta;
    tagK.textContent = val(b.k); tagV.textContent = val(b.v);
    btnPrev.disabled = step === 0; btnNext.disabled = step === N - 1;
    Array.prototype.forEach.call(rail.children, function (bt, i) { bt.setAttribute('aria-current', i === step ? 'true' : 'false'); });
    Array.prototype.forEach.call(root.querySelectorAll('.cs-eq [data-term]'), function (t) {
      t.classList.toggle('on', b.terms.indexOf(t.getAttribute('data-term')) >= 0);
    });
    stage.classList.toggle('is-lean', b.id === 'lean');
    stage.classList.toggle('is-apart', b.boardGap > 0 || b.dieGap > 0);
  }

  function setStep(i) {
    i = Math.max(0, Math.min(N - 1, i));
    if (i === step) return;
    step = i; userYaw = 0; userPitch = 0;
    renderCaption();
    if (three) applyBeat();
  }

  /* ---- scroll, buttons, keys ---- */
  function span() { return Math.max(1, track.offsetHeight - stage.offsetHeight); }
  function visible() { return root.offsetParent !== null && track.offsetHeight > 0; }
  function onScroll() {
    if (!visible()) return;
    var p = Math.min(1, Math.max(0, -track.getBoundingClientRect().top / span()));
    setStep(Math.round(p * (N - 1)));
  }
  function goTo(i) {
    i = Math.max(0, Math.min(N - 1, i));
    if (visible()) {
      var y = window.pageYOffset + track.getBoundingClientRect().top + span() * i / (N - 1);
      try { window.scrollTo({ top: y, behavior: reduced ? 'auto' : 'smooth' }); } catch (e) { window.scrollTo(0, y); }
    }
    setStep(i);
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', function () { onScroll(); resize(); });
  btnPrev.addEventListener('click', function () { goTo(step - 1); });
  btnNext.addEventListener('click', function () { goTo(step + 1); });
  window.addEventListener('keydown', function (e) {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    var t = e.target, tn = t && t.tagName;
    if (tn === 'INPUT' || tn === 'TEXTAREA' || tn === 'SELECT' || (t && t.isContentEditable)) return;
    if (!visible()) return;
    var r = stage.getBoundingClientRect(), vh = window.innerHeight || 1;
    if (r.top > vh * 0.5 || r.bottom < vh * 0.5) return; // only while the stage holds the screen
    e.preventDefault();
    goTo(step + (e.key === 'ArrowRight' ? 1 : -1));
  });
  window.QLChip = { goTo: goTo, next: function () { goTo(step + 1); }, prev: function () { goTo(step - 1); }, count: N,
                    step: function () { return step; }, ready: false, mode: 'pending' };

  /* ---- 3D ---- */
  var three = null, userYaw = 0, userPitch = 0;
  var T = window.THREE;

  function fallback(why) {
    three = null; window.QLChip.mode = 'still'; window.QLChip.why = why;
    stage.classList.add('nogl'); canvas.hidden = true; still.hidden = false; leader.style.display = 'none';
    loadEl.textContent = ''; tag.classList.add('show'); placeTagStatic();
  }
  function placeTagStatic() {
    var hd = $('.cs-head').getBoundingClientRect(), st = stage.getBoundingClientRect();
    tag.style.transform = 'translate(' + Math.round(hd.left - st.left) + 'px,' + Math.round(hd.bottom - st.top + 12) + 'px)';
  }
  function narrow() { return stage.clientWidth <= 820; }
  function resize() { if (three) three.resize(); else if (stage.classList.contains('nogl')) placeTagStatic(); }

  function applyBeat() { if (three) three.apply(BEATS[step]); }

  function start3D() {
    var renderer;
    try {
      renderer = new T.WebGLRenderer({ canvas: canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
    } catch (e) { return fallback('webgl'); }
    renderer.setClearColor(0x000000, 0);
    renderer.outputEncoding = T.sRGBEncoding;
    renderer.toneMapping = T.NoToneMapping;
    var scene = new T.Scene();
    try {
      var pm = new T.PMREMGenerator(renderer);
      scene.environment = pm.fromScene(new T.RoomEnvironment(), 0.04).texture;
    } catch (e) { /* lights below are enough */ }
    var key = new T.DirectionalLight(0xfff0d8, 0.7); key.position.set(30, 60, 40); scene.add(key);
    var rim = new T.DirectionalLight(0xcfe0ff, 0.2); rim.position.set(-40, 25, -30); scene.add(rim);
    var cam = new T.PerspectiveCamera(30, 1, 0.05, 2000);
    var meshes = [], byName = {}, modelBox = null;
    var camPos = new T.Vector3(60, 50, 75), camTgt = new T.Vector3(0, 0, 0), wantPos = camPos.clone(), wantTgt = camTgt.clone();
    var anchorSet = [], anchorPt = null, ringC = null, running = false, raf = 0, lastT = 0, needEdges = [];
    var v3 = new T.Vector3(), box = new T.Box3(), cGhost = new T.Color(GHOST);

    function names(sel) { return sel === '*' ? Object.keys(byName) : sel; }
    function targetBox(sel, out) { // bounding box of nodes at their target (not current) lift
      out.makeEmpty();
      names(sel).forEach(function (nm) {
        var m = byName[nm]; if (!m) return;
        box.copy(m.userData.box); box.min.y += m.userData.tgtY; box.max.y += m.userData.tgtY; out.union(box);
      });
      return out;
    }
    function currentCenter(sel, out) {
      var b = new T.Box3();
      names(sel).forEach(function (nm) {
        var m = byName[nm]; if (!m) return;
        box.copy(m.userData.box); box.min.y += m.position.y; box.max.y += m.position.y; b.union(box);
      });
      return b.getCenter(out);
    }

    function apply(b) {
      var act = b.active === '*' ? null : b.active;
      meshes.forEach(function (m) {
        var u = m.userData, nm = m.name;
        u.tgtA = !act || act.indexOf(nm) >= 0 ? 1 : 0;
        u.tgtY = (nm in DIE_LVL ? DIE_LVL[nm] * b.dieGap : 0) + (nm in BOARD_LVL ? BOARD_LVL[nm] * b.boardGap : 0);
        var apart = b.boardGap > 0 || b.dieGap > 0;
        u.tgtV = apart && FADE_WHEN_APART.indexOf(nm) >= 0 ? 0 : 1;
      });
      var fb = targetBox(b.focus, new T.Box3()), c = fb.getCenter(new T.Vector3()), s = fb.getSize(new T.Vector3());
      var r = 0.5 * s.length();
      anchorPt = null;
      if (b.ring && ringC) { // a close-up on one fluxon ring of the die
        c.set(ringC.x, ringC.y + (b.ringLvl || 0) * b.dieGap, ringC.z); r = b.ring * 0.5; anchorPt = c.clone();
      }
      var asp = cam.aspect, fovV = cam.fov * Math.PI / 180, fovH = 2 * Math.atan(Math.tan(fovV / 2) * asp);
      var fit = r * b.pad / Math.sin(Math.min(fovV, fovH) / 2);
      if (narrow()) fit *= 1.12;
      var d = new T.Vector3(b.dir[0], b.dir[1], b.dir[2]).normalize();
      wantTgt.copy(c); wantPos.copy(c).addScaledVector(d, fit);
      cam.near = Math.max(0.02, fit / 200); cam.far = fit * 40 + 400; cam.updateProjectionMatrix();
      anchorSet = b.anchor || (act && act.length ? b.focus === '*' ? act : b.focus : null);
      if (reduced) { camPos.copy(wantPos); camTgt.copy(wantTgt); }
      kick();
    }

    function sizeView() {
      var w = stage.clientWidth, h = stage.clientHeight; if (!w || !h) return;
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(w, h, false);
      cam.aspect = w / h;
      if (narrow()) cam.setViewOffset(w, h, 0, Math.round(h * 0.07), w, h); // lift the model above the card
      else cam.setViewOffset(w, h, -Math.round(w * 0.1), Math.round(h * 0.03), w, h); // and right of it
      cam.updateProjectionMatrix();
    }

    function frame(t) {
      raf = 0;
      var dt = Math.min(0.25, (t - lastT) / 1000 || 0.016); lastT = t;
      var k = reduced ? 1 : 1 - Math.exp(-dt * 4.2), moving = false;
      meshes.forEach(function (m) {
        var u = m.userData, mat = m.material;
        var ny = m.position.y + (u.tgtY - m.position.y) * k; if (Math.abs(u.tgtY - ny) > 1e-4) moving = true; else ny = u.tgtY; m.position.y = ny;
        var na = u.a + (u.tgtA - u.a) * k; if (Math.abs(u.tgtA - na) > 2e-3) moving = true; else na = u.tgtA; u.a = na;
        var nv = u.v + (u.tgtV - u.v) * k; if (Math.abs(u.tgtV - nv) > 2e-3) moving = true; else nv = u.tgtV; u.v = nv;
        mat.color.copy(cGhost).lerp(u.col, na);
        mat.metalness = u.metal * na; mat.roughness = 0.9 + (u.rough - 0.9) * na;
        var op = (GHOST_FILL + (1 - GHOST_FILL) * na) * nv;
        mat.opacity = op; mat.transparent = op < 0.995; mat.depthWrite = na > 0.6 && nv > 0.6; m.visible = nv > 0.01;
        if (u.edges) { var eo = (1 - na) * GHOST_LINE * nv; u.edges.material.opacity = eo; u.edges.visible = eo > 0.01; }
      });
      camPos.lerp(wantPos, k); camTgt.lerp(wantTgt, k);
      if (camPos.distanceTo(wantPos) > 1e-3 * (1 + wantPos.length())) moving = true;
      // a slow sway keeps it alive; dragging turns it
      var sway = reduced ? 0 : Math.sin(t / 4200) * 0.045, yaw = sway + userYaw;
      v3.copy(camPos).sub(camTgt);
      var cy = Math.cos(yaw), sy = Math.sin(yaw), x = v3.x * cy - v3.z * sy, z = v3.x * sy + v3.z * cy;
      v3.set(x, v3.y * (1 + userPitch), z);
      cam.position.copy(camTgt).add(v3); cam.lookAt(camTgt);
      renderer.render(scene, cam);
      labels();
      if (running && (moving || !reduced)) raf = requestAnimationFrame(frame);
    }
    function kick() { if (running && !raf) raf = requestAnimationFrame(frame); }

    function project(p, out) {
      v3.copy(p).project(cam);
      var w = stage.clientWidth, h = stage.clientHeight;
      out.x = (v3.x * 0.5 + 0.5) * w; out.y = (-v3.y * 0.5 + 0.5) * h; out.ok = v3.z < 1;
      return out;
    }
    var pA = { x: 0, y: 0 }, cA = new T.Vector3(), pM = { x: 0, y: 0 };
    function labels() {
      var w = stage.clientWidth, h = stage.clientHeight, b = BEATS[step];
      if (narrow() || (!anchorSet && !anchorPt)) {
        placeTagStatic(); leader.style.display = 'none';
      } else {
        project(anchorPt || currentCenter(anchorSet, cA), pA);
        var tw = tag.offsetWidth, th = tag.offsetHeight;
        var tx = Math.min(w - tw - 120, Math.max(16, pA.x + 70)), ty = Math.min(h - th - 150, Math.max(h * 0.22, pA.y - 110));
        tag.style.transform = 'translate(' + Math.round(tx) + 'px,' + Math.round(ty) + 'px)';
        leader.style.display = '';
        leadLine.setAttribute('x1', pA.x); leadLine.setAttribute('y1', pA.y);
        leadLine.setAttribute('x2', tx); leadLine.setAttribute('y2', ty + th);
        leadDot.setAttribute('cx', pA.x); leadDot.setAttribute('cy', pA.y);
      }
      tag.classList.add('show');
      // small grey tags name the layers that are drawn as blueprint
      var showMinis = !narrow() && b.active !== '*', placed = [];
      MINI.forEach(function (m, i) {
        var on = showMinis && m.beat !== step;
        if (on) { project(currentCenter(m.nodes, cA), pM); on = pM.ok && pM.x > 0 && pM.x < w && pM.y > 0 && pM.y < h; }
        if (on) placed.push({ m: m, x: pM.x, y: pM.y }); else m.el.classList.remove('show');
      });
      placed.sort(function (a, c) { return a.y - c.y; });
      var lastY = -1e9;
      placed.forEach(function (p) {
        var y = Math.max(p.y - 11, lastY + 26); lastY = y;
        var x = Math.min(w - 190, p.x + 16);
        p.m.el.style.transform = 'translate(' + Math.round(x) + 'px,' + Math.round(y) + 'px)';
        p.m.el.classList.add('show');
      });
    }

    function buildEdges() {
      var m = needEdges.shift(); if (!m) return;
      try {
        var eg = new T.EdgesGeometry(m.geometry, 28);
        var ls = new T.LineSegments(eg, new T.LineBasicMaterial({ color: GHOST, transparent: true, opacity: 0, depthWrite: false }));
        ls.visible = false; ls.raycast = function () {}; m.add(ls); m.userData.edges = ls; kick();
      } catch (e) { /* a layer without outlines still shows as a tint */ }
      setTimeout(buildEdges, 24);
    }

    loadEl.textContent = 'Loading the chip model…';
    function onModel(gltf) {
      var cuLayers = {};
      gltf.scene.traverse(function (o) {
        if (!o.isMesh) return;
        if (o.userData && o.userData.name) o.name = o.userData.name; // the loader strips dots from names
        var src = o.material || {}, look = NODE_LOOK[o.name] || LOOK[src.name] || [src.color ? src.color.getHex() : 0x999999, 0.3, 0.5];
        o.geometry.computeBoundingBox();
        o.material = new T.MeshStandardMaterial({ color: look[0], metalness: look[1], roughness: look[2], transparent: false, envMapIntensity: 0.5,
                                                  flatShading: !o.geometry.attributes.normal });
        o.userData = { box: o.geometry.boundingBox.clone(), col: new T.Color(look[0]), metal: look[1], rough: look[2], a: 1, tgtA: 1, v: 1, tgtV: 1, tgtY: 0 };
        meshes.push(o); byName[o.name] = o;
        var mm = /^(F|B|In\d+)\.Cu_/.exec(o.name); if (mm) cuLayers[mm[1]] = 1;
      });
      scene.add(gltf.scene);
      modelBox = targetBox('*', new T.Box3());
      // facts read from the model (millimetres)
      F.cu = Object.keys(cuLayers).length || 0;
      var ds = byName['die_substrate'];
      if (ds) { var s = ds.userData.box.getSize(new T.Vector3()); F.die = Math.round(s.x) + ' × ' + Math.round(s.z) + ' mm'; }
      var gr = byName['die_grAl_rails'];
      if (gr) {
        var pa = gr.geometry.attributes.position, rb = new T.Box3(), pv = new T.Vector3();
        for (var qi = 0; qi < pa.count; qi++) { pv.fromBufferAttribute(pa, qi); if (pv.x < 0) rb.expandByPoint(pv); }
        if (!rb.isEmpty()) ringC = rb.getCenter(new T.Vector3());
      }
      var small = narrow();
      needEdges = meshes.filter(function (m) {
        var n = m.geometry.index ? m.geometry.index.count / 3 : m.geometry.attributes.position.count / 3;
        m.userData.tris = n; return n <= (small ? 16000 : 60000);
      }).sort(function (a, c) { return a.userData.tris - c.userData.tris; });
      loadEl.textContent = '';
      sizeView(); renderCaption(); apply(BEATS[step]);
      camPos.copy(wantPos); camTgt.copy(wantTgt);
      window.QLChip.ready = true; window.QLChip.mode = '3d';
      kick(); setTimeout(buildEdges, 200);
    }
    fetch(MODEL_URL).then(function (r) { if (!r.ok) throw new Error('http ' + r.status); return r.text(); }).then(function (b64) {
      var bin = atob(b64.replace(/\s+/g, '')), n = bin.length, u8 = new Uint8Array(n);
      for (var i = 0; i < n; i++) u8[i] = bin.charCodeAt(i);
      new T.GLTFLoader().parse(u8.buffer, '', onModel, function () { fallback('model'); });
    }).catch(function () { fallback('model'); });

    // drag to turn
    var drag = null;
    canvas.addEventListener('pointerdown', function (e) { drag = { x: e.clientX, y: e.clientY, yaw: userYaw, pitch: userPitch }; });
    window.addEventListener('pointermove', function (e) {
      if (!drag) return;
      userYaw = drag.yaw - (e.clientX - drag.x) * 0.006;
      userPitch = Math.max(-0.45, Math.min(0.6, drag.pitch + (e.clientY - drag.y) * 0.003));
      kick();
    });
    window.addEventListener('pointerup', function () { drag = null; });
    window.addEventListener('pointercancel', function () { drag = null; });

    if ('IntersectionObserver' in window) {
      new IntersectionObserver(function (en) {
        running = en[0].isIntersecting; if (running) { sizeView(); kick(); }
      }, { threshold: 0 }).observe(stage);
    } else { running = true; }
    canvas.addEventListener('webglcontextlost', function (e) { e.preventDefault(); fallback('context'); });
    return { apply: apply, resize: function () { sizeView(); if (modelBox) apply(BEATS[step]); } };
  }

  setStep(0);
  if (T && T.WebGLRenderer && T.GLTFLoader) { three = start3D() || null; } else { fallback('three'); }
  onScroll();
})();
