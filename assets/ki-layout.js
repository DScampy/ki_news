/* ============================================================
   ki-layout.js — Single Source of Truth für das Site-Chrome
   Rendert auf JEDER Seite identisch: Topbar, Sidebar, Theme-
   Toggle, Genesis-Theme-System, Mobile-Drawer.
   Einbindung (eine Zeile, direkt nach <body>):
     <script src="assets/ki-layout.js"></script>        (Root)
     <script src="../assets/ki-layout.js"></script>     (artikel/)
     Erzeugte Seiten (meldung/, recherche/): siehe meldungsseiten.py _KOPF
   Aktive Seite wird automatisch aus der URL erkannt.
   Seiten-spezifischer Sidebar-Inhalt: vorher window.KI_SIDEBAR_EXTRA setzen.
   Referenz-Design: index.html (Stand 10.06.2026)
   Nachrichten-Look (01.11.2026): Kopf, Seitenleiste und Artikel-Overlay
   nutzen die Farben/Schriften der Recherche- und Meldungsseiten
   (meldungsseiten.py _CSS) als --z-*-Tokens. Fraunces = Titel, Work Sans
   = Text und Bedienung. Kein Mono, kein Leuchten, keine Versalien.
   ============================================================ */
(function () {
  'use strict';

  /* ── Pfad-Präfix + aktive Seite automatisch erkennen ───────── */
  var path = location.pathname.replace(/\\/g, '/');
  var inSub = /\/artikel\//.test(path);
  // window.KI_ROOT (28.09.26): Seiten tiefer als eine Ebene (artikel/entwurf/)
  // setzen den Pfad zum Repo-Root selbst, z.B. '../../'.
  var ROOT = (typeof window.KI_ROOT === 'string') ? window.KI_ROOT : (inSub ? '../' : '');
  var file = (path.split('/').pop() || 'index.html').toLowerCase();
  var ACTIVE = 'aktuell';
  if (inSub || file === 'artikel.html') ACTIVE = 'artikel';
  else if (file === 'archiv.html' || file === 'suche.html') ACTIVE = 'archiv';
  else if (file === 'dossiers.html' || file === 'linie.html' || file === 'belege.html') ACTIVE = 'dossiers';
  else if (file === 'modelle.html') ACTIVE = 'modelle';
  else if (file === 'woche.html') ACTIVE = 'woche';
  else if (file === 'stats.html') ACTIVE = 'statistik';
  else if (file === 'profil.html' || file === 'cockpit-neu.html') ACTIVE = 'profil';
  else if (/\/recherche\//.test(path)) ACTIVE = 'recherche';
  else if (/\/personen\//.test(path)) ACTIVE = 'personen';
  else if (/\/meldung\//.test(path)) ACTIVE = 'aktuell';
  else if (file === '' || file === 'index.html') ACTIVE = 'aktuell';
  else ACTIVE = 'none';

  /* ── Navigation: EINE Definition für Topbar + Sidebar ──────── */
  /* Jeder Eintrag steht in beiden Leisten (Daniel 03.11.26). breit: in der oberen Leiste erst
     ab 1280 px, darunter reicht der Platz nicht und der Link bleibt in der Seitenleiste. */
  var NAV = [
    { key: 'aktuell',   label: 'Aktuell',         href: 'index.html',  icon: 'bolt' },
    { key: 'archiv',    label: 'Archiv',           href: 'Archiv.html', icon: 'archive' },
    { key: 'dossiers',  label: 'Dossiers',         href: 'dossiers.html', icon: 'view_list' },
    // Personen-Übersicht (15.11.26): Seiten schreibt personen_automat.py nach personen/.
    // sehrBreit: oben erst ab 1400 px, bei 1280 px überlappte der Link sonst die Farbknöpfe.
    { key: 'personen',  label: 'Personen',         href: 'personen/',    icon: 'person', breit: true, sehrBreit: true },
    { key: 'artikel',   label: 'Artikel',          href: 'artikel.html', icon: 'menu_book' },
    { key: 'recherche', label: 'Recherche',        href: 'recherche/',   icon: 'search', breit: true },
    { key: 'modelle',   label: 'Modelle',          href: 'modelle.html', icon: 'smart_toy' },
    // 20.11.26 (Daniel): KI-Landkarte vorerst aus der Navigation, landkarte.html leitet auf modelle.html weiter.
    { key: 'woche',     label: 'Wochen-Rückblick', href: 'woche.html',   icon: 'schedule', breit: true, topLabel: 'Woche' },
    { key: 'podcast',   label: 'Podcast',          href: 'https://soundcloud.com/dscampy/sets/podcast-wissen', ext: true, icon: 'mic' },
    { key: 'youtube',   label: 'YouTube',          href: 'https://youtube.com/@ScampyKI', ext: true, icon: 'play_circle', breit: true },
    { key: 'statistik', label: 'Statistik',        href: 'stats.html',  icon: 'bar_chart' },
    { key: 'profil',    label: 'Profil & Design',  href: 'profil.html', icon: 'person', topLabel: 'Profil' }
  ];

  var SOCIAL_X_SVG = '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" style="flex-shrink:0"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-4.714-6.231-5.401 6.231H2.744l7.737-8.835L1.254 2.25H8.08l4.253 5.622 5.911-5.622zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>';
  var SPY_SVG = '<svg class="spy-eye" viewBox="0 0 24 24" fill="none" style="width:16px;height:16px;"><g class="eye-shape"><path d="M1.5 12 C6 6.5 18 6.5 22.5 12 C18 17.5 6 17.5 1.5 12 Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><circle class="eye-pupil" cx="12" cy="12" r="3.2" fill="currentColor"/></g></svg>';

  /* ── Theme-System (kanonisch, aus index.html übernommen) ───── */
  var GEN = ['genesis', 'karst', 'aurora', 'meridian', 'blanc'];
  var memGen = null, memContrast = null;
  function prefersLight() { return !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches); }
  function getContrast() { var v = null; try { v = localStorage.getItem('ki_theme'); } catch (e) {} return v || memContrast || 'auto'; }
  function rawGenesis() { var v = null; try { v = localStorage.getItem('ki_genesis_theme'); } catch (e) {} return v || memGen || 'genesis'; }
  function getGenesis() { var g = rawGenesis(); return GEN.indexOf(g) === -1 ? 'genesis' : g; }
  function resolveLight() {
    if (getGenesis() === 'blanc') return true;
    var c = getContrast();
    return c === 'light' ? true : (c === 'dark' ? false : prefersLight());
  }
  function applyAll() {
    var root = document.documentElement, raw = rawGenesis();
    if (raw === 'custom') {
      root.setAttribute('data-theme', 'custom');
      root.classList.remove('light', 'dark');
    } else {
      var g = getGenesis(), light = resolveLight();
      root.setAttribute('data-theme', g);
      root.classList.toggle('light', light);
      root.classList.toggle('dark', !light);
    }
    var active = (raw === 'custom') ? 'custom' : getGenesis();
    var dots = document.querySelectorAll('.gdot');
    for (var i = 0; i < dots.length; i++) dots[i].classList.toggle('active', dots[i].getAttribute('data-t') === active);
    if (typeof window.__kiThemeHook === 'function') { try { window.__kiThemeHook(root.classList.contains('light'), active); } catch (e) {} }
  }
  window.setGenesisTheme = function (name) {
    if (GEN.indexOf(name) === -1) name = 'genesis';
    memGen = name;
    try { localStorage.setItem('ki_genesis_theme', name); } catch (e) {}
    applyAll();
  };
  window.cycleTheme = function () {
    var light = document.documentElement.classList.contains('light');
    var next = light ? 'dark' : 'light';
    if (next === 'dark' && getGenesis() === 'blanc' && rawGenesis() !== 'custom') { memGen = 'genesis'; try { localStorage.setItem('ki_genesis_theme', 'genesis'); } catch (e) {} }
    memContrast = next;
    try { localStorage.setItem('ki_theme', next); } catch (e) {}
    applyAll();
  };
  window.setTheme = function (t) { try { localStorage.setItem('ki_theme', t); } catch (e) {} applyAll(); };
  window.__kiApplyTheme = applyAll;
  applyAll(); /* sofort — verhindert Theme-Flackern */
  if (window.matchMedia) { try { window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () { if (getContrast() === 'auto') applyAll(); }); } catch (e) {} }

  /* Schmaler Leisten-Griff (27.11.26, Daniel: "Griff beheben"). Mit 20 px lag der Griff über den
     linken 4 px des Inhalts, der ab 1024 px bei 16 px beginnt (offen bei 256 px, Griff bei 240 px).
     Mit 12 px bleiben 4 px Luft, die Kanten der Seiten bleiben, wie sie sind. padding:0, weil
     Seiten ohne Tailwind sonst 6 px Innenabstand je Seite haben und der Griff 13 px breit wird. Nur mit Maus
     (pointer:fine), auf Tablets mit Touch bleibt der Griff 20 px breit zum Antippen.
     Kill-Switch: GRIFF_SCHMAL = false. */
  var GRIFF_SCHMAL = true;
  /* Touch (30.11.26): Auf Tablets ab 1024 px lag der 20 px breite Griff 4 px über dem Aufmacher.
     Jetzt sieht der Griff aus wie mit Maus (12 px), die Tippfläche bleibt wie bisher 20 px breit
     (unsichtbares ::after). Antippen wirkt also genau wie vorher, nur sieht man nichts mehr über dem Inhalt.
     Kill-Switch: GRIFF_TOUCH_SCHMAL = false, dann wieder 20 px sichtbar. */
  var GRIFF_TOUCH_SCHMAL = true;

  /* ── Chrome-CSS (Tailwind-unabhängig — funktioniert überall) ── */
  var CSS = [
    '/* Nachrichten-Look (01.11.26): dieselben Werte wie meldungsseiten.py _CSS */',
    ':root{--z-papier:#fff;--z-tinte:#16181b;--z-grau:#565c65;--z-linie:#dde2e8;--z-grund:#f0f4f8;--z-akzent:#0b6e88;--z-serif:\'Fraunces\',Georgia,\'Times New Roman\',serif;--z-sans:\'Work Sans\',system-ui,-apple-system,\'Segoe UI\',sans-serif;}',
    'html.dark{--z-papier:#15181b;--z-tinte:#ecebe7;--z-grau:#a7acb3;--z-linie:#2a2e33;--z-grund:#0d0f11;--z-akzent:#55c3de;}',
    '/* 5-Theme-System */',
    '[data-theme="genesis"]{--neon-rgb:0,212,255;--accent:#00d4ff;--accent-hover:#1a8cd8;--bg:#000000;--surface:rgba(0,212,255,0.06);--text:#e8f8ff;--muted:rgba(180,220,240,0.55);--sidebar-bg:#0c1220;--nav-bg:rgba(0,0,0,0.72);--card:#0d1117;--field:#1d1f23;--hairline:#2f3336;}',
    '[data-theme="karst"]{--neon-rgb:52,211,153;--accent:#34d399;--accent-hover:#2bb583;--bg:#060e08;--surface:rgba(52,211,153,0.06);--text:#e0f5ec;--muted:rgba(160,220,190,0.55);--sidebar-bg:#06100a;--nav-bg:rgba(4,12,6,0.80);--card:#08140d;--field:#0f2016;--hairline:#1d3328;}',
    '[data-theme="aurora"]{--neon-rgb:167,139,250;--accent:#a78bfa;--accent-hover:#9171e8;--bg:#04020f;--surface:rgba(167,139,250,0.06);--text:#ede9fe;--muted:rgba(180,160,240,0.55);--sidebar-bg:#0a0818;--nav-bg:rgba(4,2,15,0.80);--card:#0a0816;--field:#16122a;--hairline:#2a2442;}',
    '[data-theme="meridian"]{--neon-rgb:251,146,60;--accent:#fb923c;--accent-hover:#e07f2a;--bg:#090300;--surface:rgba(251,146,60,0.06);--text:#fff0e6;--muted:rgba(240,190,140,0.55);--sidebar-bg:#100600;--nav-bg:rgba(9,3,0,0.80);--card:#100600;--field:#1e1206;--hairline:#33220e;}',
    '[data-theme="blanc"]{--neon-rgb:14,165,233;--accent:#0ea5e9;--accent-hover:#0c8fcb;--bg:#f0f6ff;--surface:rgba(14,165,233,0.06);--text:#0f172a;--muted:rgba(30,80,140,0.55);--sidebar-bg:#e8edf4;--nav-bg:rgba(255,255,255,0.88);--card:#ffffff;--field:#eef3fa;--hairline:#e2e8f0;}',
    'html.light{--bg:#f0f4f8;--surface:rgba(var(--neon-rgb),0.06);--sidebar-bg:#e8edf4;--nav-bg:rgba(255,255,255,0.88);--card:#ffffff;--field:#eef3fa;--hairline:#e2e8f0;--text:#0f172a;--muted:rgba(30,80,140,0.55);}',
    '*,*::before,*::after{box-sizing:border-box;}',
    '#kl-nav{position:fixed;top:0;left:0;width:100%;z-index:50;display:flex;justify-content:space-between;align-items:center;padding:0 16px;height:56px;background:var(--z-papier);border-bottom:1px solid var(--z-linie);font-family:var(--z-sans);}',
    '#kl-nav,#sidebar{line-height:normal;}',
    '#kl-nav a,#sidebar a{text-decoration:none;}',
    '#sidebar p{margin:0;}',
    '#kl-nav .kl-left{display:flex;align-items:center;gap:32px;min-width:0;}',
    '#kl-brand{display:flex;align-items:center;gap:10px;text-decoration:none;}',
    '#kl-brand img{width:28px;height:28px;border-radius:4px;flex-shrink:0;}',
    '#kl-brand .kl-brand-col{display:flex;flex-direction:column;justify-content:center;line-height:1.02;}',
    '#kl-brand .kl-brand-title{font-family:var(--z-serif);font-size:21px;font-weight:600;letter-spacing:-0.01em;color:var(--z-tinte);}',
    '#brand-menu-hint{display:none;font-size:12px;font-family:var(--z-sans);color:var(--z-grau);margin-top:2px;}',
    '@media(max-width:1023px){#brand-menu-hint{display:inline-flex;align-items:center;gap:4px;}#kl-brand{cursor:pointer;}}',
    '.kl-de-badge{font-size:11px;font-family:var(--z-sans);font-weight:500;color:var(--z-grau);border:1px solid var(--z-linie);border-radius:3px;padding:1px 5px;display:none;}',
    '@media(min-width:640px){.kl-de-badge{display:inline;}}',
    '#kl-toplinks{display:none;align-items:center;gap:20px;}',
    '@media(min-width:1024px){#kl-toplinks{display:flex;}}',
    '#kl-toplinks a{font-family:var(--z-sans);font-size:15px;font-weight:500;color:var(--z-grau);text-decoration:none;transition:color .15s;}',
    '#kl-toplinks a:hover{color:var(--z-tinte);}',
    /* Der aktive Link bleibt auch im schmalen Fenster sichtbar. */
    '@media(max-width:1279px){#kl-toplinks a.kl-breit:not(.kl-active){display:none;}}',
    /* Personen (15.11.26): zwischen 1280 und 1399 px stehen alle breiten Links oben, dann fehlt
       der Platz. Dort steht Personen nur in der Seitenleiste, auch auf den Personen-Seiten. */
    '@media(min-width:1280px) and (max-width:1399px){#kl-toplinks a.kl-sehr-breit{display:none;}}',
    /* Strich unter dem aktiven Menüpunkt in der Farbe des gewählten Farbschemas
       (Daniel 01.11.26: „Ja, Strich dazu“), damit das Umschalten im Kopf sichtbar bleibt. */
    '#kl-toplinks a.kl-active{color:var(--z-tinte);border-bottom:3px solid var(--accent,var(--z-akzent));padding-bottom:3px;margin-bottom:-6px;font-weight:600;}',
    '#kl-nav .kl-right{display:flex;align-items:center;gap:16px;flex-shrink:0;}',
    '#kl-contrast{background:none;border:none;cursor:pointer;color:var(--z-grau);display:flex;align-items:center;padding:0;}',
    '#kl-contrast:hover{color:var(--z-akzent);}',
    /* Theme-Punkte (01.11.26, Daniel: „Punkte dezenter“): kleiner und blasser, der aktive
       bekommt einen feinen Ring. Farben und Umschaltung bleiben wie sie sind.
       "#genesis-dots" vorn, weil index.html eigene .gdot-Kopien trägt. */
    '#genesis-dots{display:flex;align-items:center;gap:7px;}',
    /* Platz fuer sechs Punkte: Startseite, Statistik und Profil zeigen zusaetzlich das eigene Schema, sonst springt der Hell/Dunkel-Schalter um 17 px. */
    '@media(min-width:768px){#genesis-dots{min-width:95px;}}',
    '#genesis-dots .gdot{width:10px;height:10px;border-radius:50%;cursor:pointer;border:1px solid rgba(0,0,0,0.12);transition:opacity .15s;flex-shrink:0;padding:0;opacity:.55;transform:none;}',
    '#genesis-dots .gdot:hover{opacity:1;transform:none;}',
    '#genesis-dots .gdot.active{opacity:1;transform:none;border-color:transparent;outline:1.5px solid var(--z-tinte);outline-offset:2px;}',
    '#genesis-dots .gdot:focus-visible{opacity:1;outline:2px solid var(--z-akzent);outline-offset:2px;}',
    '.gdot[data-t="genesis"]{background:#00d4ff;}',
    '.gdot[data-t="karst"]{background:#34d399;}',
    '.gdot[data-t="aurora"]{background:#a78bfa;}',
    '.gdot[data-t="meridian"]{background:#fb923c;}',
    '.gdot[data-t="blanc"]{background:#e2e8f0;border-color:rgba(0,0,0,0.2);}',
    '#sidebar{position:fixed;left:0;top:56px;height:calc(100vh - 56px);z-index:40;display:none;flex-direction:column;overflow:hidden;background:var(--z-grund);border-right:1px solid var(--z-linie);font-family:var(--z-sans);transition:width .25s ease,opacity .2s ease;width:240px;}',
    '/* index/stats/profil tragen noch alte #sidebar-Regeln mit !important */',
    ':root:not(#_k) #sidebar{background:var(--z-grund) !important;border-color:var(--z-linie) !important;}',
    '@media(min-width:1024px){#sidebar{display:flex;}}',
    '#sidebar.collapsed{width:0;opacity:0;overflow:hidden;pointer-events:none;}',
    '.kl-side-head{padding:16px 20px 12px;display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--z-linie);flex-shrink:0;}',
    '.kl-side-head img{width:32px;height:32px;object-fit:contain;border-radius:4px;}',
    '.kl-side-name{font-family:var(--z-serif);font-size:17px;font-weight:600;color:var(--z-tinte);}',
    '.kl-side-sub{font-size:12px;font-family:var(--z-sans);color:var(--z-grau);}',
    '.kl-side-nav{display:flex;flex-direction:column;gap:2px;padding:12px 8px 0;flex-shrink:0;}',
    ':root:not(#_k) .sidebar-nav-link{display:flex;align-items:center;gap:12px;padding:9px 16px;font-size:15px;font-family:var(--z-sans);font-weight:500;letter-spacing:0;text-transform:none;transition:background .15s,color .15s;border-left:2px solid transparent;color:var(--z-grau);text-decoration:none;}',
    ':root:not(#_k) #sidebar a.sidebar-nav-link:hover{background:var(--z-papier) !important;color:var(--z-tinte) !important;border-left-color:var(--z-akzent);}',
    ':root:not(#_k) .sidebar-nav-link.kl-active{color:var(--z-tinte);font-weight:600;border-left:3px solid var(--accent,var(--z-akzent));padding-left:15px;background:var(--z-papier);}',
    '.sidebar-nav-link .material-symbols-outlined{font-size:16px;}',
    '.kl-side-extra{padding:0 16px;display:flex;flex-direction:column;gap:8px;overflow-y:auto;flex:1;margin-top:8px;min-height:0;}',
    '.kl-side-spacer{flex:1 1 auto;}',
    '.kl-search{display:flex;align-items:center;gap:8px;margin:10px 16px 0;padding:8px 12px;background:var(--z-papier);border:1px solid var(--z-linie);border-radius:4px;flex-shrink:0;}',
    '.kl-search .material-symbols-outlined{font-size:16px;color:var(--z-grau);flex-shrink:0;}',
    '.kl-search input{background:transparent;border:none;outline:none;padding:0;font-family:var(--z-sans);font-size:14px;color:var(--z-tinte);width:100%;}',
    '.kl-search input::placeholder{color:var(--z-grau);}',
    '.kl-search button{background:none;border:none;padding:0;cursor:pointer;color:var(--z-grau);display:flex;flex-shrink:0;}',
    '.kl-search button:hover{color:var(--z-akzent);}',
    '.kl-stand{margin:10px 16px 0;padding:10px 12px;border:1px solid var(--z-linie);border-radius:4px;background:var(--z-papier);flex-shrink:0;}',
    '.kl-stand-label{font-size:12px;font-family:var(--z-sans);color:var(--z-grau);margin:0 0 2px;}',
    '.kl-stand-value{font-size:14px;font-family:var(--z-sans);font-variant-numeric:tabular-nums;color:var(--z-tinte);margin:0;}',
    '.kl-ov-analyse{margin:14px 0;padding:12px 14px;border-left:3px solid var(--z-akzent);background:var(--z-grund);}',
    '.kl-ov-analyse-label{font-size:13px;font-family:var(--z-sans);font-weight:600;color:var(--z-akzent);margin:0 0 6px;}',
    '.kl-ov-analyse p{font-size:15px;line-height:1.6;color:var(--z-tinte);margin:0 0 8px;}',
    '.kl-ov-analyse ol{margin:0;padding-left:18px;font-size:15px;line-height:1.6;color:var(--z-tinte);}',
    '.kl-ov-analyse ol li{margin-bottom:4px;}',
    '.kl-side-divider{margin:8px 16px 0;height:1px;background:var(--z-linie);flex-shrink:0;}',
    '.kl-side-label{padding:8px 16px 4px;font-size:12px;font-family:var(--z-sans);font-weight:600;color:var(--z-grau);flex-shrink:0;}',
    '.kl-side-foot{padding:12px 20px;border-top:1px solid var(--z-linie);flex-shrink:0;}',
    '.kl-side-foot p{font-size:12px;font-family:var(--z-sans);color:var(--z-grau);line-height:1.5;margin:0;}',
    '#sidebar-toggle{position:fixed;left:0;top:50%;transform:translateY(-50%);z-index:45;background:var(--z-papier);border:1px solid var(--z-linie);border-left:none;cursor:pointer;width:20px;height:60px;display:none;align-items:center;justify-content:center;color:var(--z-grau);transition:left .25s ease,color .15s;border-radius:0 4px 4px 0;box-shadow:none;}',
    '#sidebar-toggle:hover{color:var(--z-akzent);box-shadow:none;filter:none;background:var(--z-papier);}',
    '@media(min-width:1024px){#sidebar-toggle{display:flex;}}',
    '#sidebar-toggle .material-symbols-outlined{font-size:14px;font-weight:700;}',
    GRIFF_SCHMAL ? '@media(pointer:fine){#sidebar-toggle{width:12px;padding:0;}#sidebar-toggle .material-symbols-outlined{font-size:12px;}}' : '',
    GRIFF_SCHMAL && GRIFF_TOUCH_SCHMAL ? '@media(pointer:coarse){#sidebar-toggle{width:12px;padding:0;}#sidebar-toggle .material-symbols-outlined{font-size:12px;}#sidebar-toggle::after{content:"";position:absolute;top:0;bottom:0;left:0;width:20px;}}' : '',
    '#sidebar-backdrop{position:fixed;inset:0;z-index:48;background:rgba(0,0,0,0.6);backdrop-filter:blur(2px);opacity:0;visibility:hidden;transition:opacity .28s ease,visibility .28s ease;}',
    '#sidebar-backdrop.open{opacity:1;visibility:visible;}',
    '@media(min-width:1024px){#sidebar-backdrop{display:none !important;}}',
    '@media(max-width:1023px){',
    '  #sidebar{display:flex !important;width:284px !important;max-width:84vw;transform:translateX(-100%);transition:transform .28s ease;opacity:1 !important;z-index:60;pointer-events:none;}',
    '  #sidebar.collapsed{width:284px !important;max-width:84vw;opacity:1 !important;transform:translateX(-100%);pointer-events:none;}',
    '  #sidebar.drawer-open{transform:translateX(0);pointer-events:auto;box-shadow:8px 0 40px rgba(0,0,0,0.55);}',
    '  #sidebar:not(.drawer-open){box-shadow:none !important;}',
    '}',
    '@media(max-width:1023px){#main-content{margin-left:0 !important;}}',
    /* Platz für die offene Leiste (Daniel 03.11.26). Der alte Rand saß nur auf #main-content: Das
       haben die meisten Seiten nicht, beim Laden steht <main> oft noch nicht im DOM, und auf der
       Startseite und linie.html liegt Inhalt außerhalb davon. Jetzt rückt der ganze body ein. */
    '@media(min-width:1024px){',
    '  html.kl-leiste-offen body{padding-left:240px;box-sizing:border-box;}',
    '  html.kl-leiste-offen #main-content{margin-left:0 !important;}',
    '}',
    'html.kl-leiste-animiert body{transition:padding-left .25s ease;}',
    '@media(min-width:1024px){html:not(.kl-leiste-animiert) #sidebar,html:not(.kl-leiste-animiert) #sidebar-toggle{transition:none !important;}}',
    '.spy-eye{display:block;overflow:visible;}',
    '.spy-eye .eye-shape{transform-box:fill-box;transform-origin:center;animation:spyBlink 9s ease-in-out infinite;}',
    '.spy-eye .eye-pupil{transform-box:fill-box;transform-origin:center;animation:spyGlance 11s ease-in-out infinite;}',
    '@keyframes spyBlink{0%,89%,100%{transform:scaleY(1);}93%{transform:scaleY(0.08);}96%{transform:scaleY(1);}}',
    '@keyframes spyGlance{0%,16%{transform:translate(0,0);}24%,38%{transform:translate(2.4px,0.4px);}48%,62%{transform:translate(-2.4px,0.4px);}72%,100%{transform:translate(0,0);}}',
    '@keyframes spyWink{0%,100%{transform:scaleY(1);}45%{transform:scaleY(0.08);}}',
    '@media (prefers-reduced-motion: reduce){.spy-eye .eye-shape,.spy-eye .eye-pupil{animation:none;}}',
    '.spy-row .spy-eye{color:var(--z-akzent);flex-shrink:0;}',
    '.spy-row:hover .spy-eye .eye-shape{animation:spyWink .55s ease;}',
    /* ── Artikel-Overlay (30.08.) ─────────────────────────────── */
    '#kl-ov{position:fixed;inset:0;z-index:80;display:none;align-items:center;justify-content:center;padding:24px 16px;overflow-y:auto;background:rgba(0,0,0,0.65);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);}',
    '.kl-ov-card{position:relative;width:100%;max-width:660px;max-height:88vh;overflow-y:auto;background:var(--z-papier);color:var(--z-tinte);border:1px solid var(--z-linie);border-radius:6px;box-shadow:0 20px 60px rgba(0,0,0,0.35);font-family:var(--z-sans);}',
    '.kl-ov-close{position:absolute;top:12px;right:12px;z-index:2;background:rgba(0,0,0,0.45);border:none;border-radius:50%;width:32px;height:32px;display:flex;align-items:center;justify-content:center;color:#fff;cursor:pointer;padding:0;}',
    '.kl-ov-close:hover{background:var(--z-akzent);color:#fff;}',
    'html.light .kl-ov-close{background:rgba(255,255,255,0.8);color:#0f172a;}',
    '.kl-ov-img-wrap{position:relative;padding-top:42%;overflow:hidden;border-radius:6px 6px 0 0;background:var(--z-linie);}',
    '.kl-ov-img-wrap img,.kl-ov-img-wrap video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;}',
    /* Karte im Overlay (27.09.26): Hochformat-Video, deshalb NICHT beschnitten
       (object-fit:contain) -- dahinter ein unscharfes/abgedunkeltes Poster,
       damit keine schwarzen Balken auffallen. Bereich darf hoeher werden. */
    '.kl-ov-img-wrap.kl-ov-card-mode{padding-top:0;height:min(60vh,520px);}',
    '.kl-ov-img-wrap.kl-ov-card-mode video#kl-ov-video{object-fit:contain;background:transparent;z-index:1;cursor:pointer;}',
    '.kl-ov-img-bg{position:absolute;inset:-12px;background-size:cover;background-position:center;filter:blur(18px) brightness(0.45);transform:scale(1.06);}',
    '.kl-ov-video-mute{position:absolute;right:10px;bottom:10px;z-index:2;width:26px;height:26px;border-radius:50%;background:rgba(0,0,0,0.6);border:none;color:#fff;display:flex;align-items:center;justify-content:center;font-size:13px;pointer-events:none;}',
    '.kl-ov-video-mute.kl-ov-ton-an{width:auto;height:auto;padding:9px 15px;border-radius:20px;background:var(--z-akzent);color:#fff;font:600 13px/1 var(--z-sans);box-shadow:0 4px 16px rgba(0,0,0,0.35);}',
    /* 10.11.26 (Daniels Video): Video einer anderen Meldung zum selben Thema kennzeichnen */
    '.kl-ov-video-thema{position:absolute;left:10px;right:46px;top:10px;z-index:2;padding:6px 10px 0;border-bottom:6px solid transparent;border-radius:6px;background:rgba(0,0,0,0.66);color:#fff;font:600 12px/1.35 var(--z-sans);pointer-events:none;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;}',
    '.kl-ov-body{padding:22px 24px 24px;}',
    /* Overlay zweispaltig (26.10.26, Daniel: "seh fast gar nicht, dass da was zum Scrollen ist"):
       ab 1100 px steht Bild/Karte links fest, nur der Text rechts scrollt, unten blendet er aus. */
    '@media (min-width:1100px){' +
      '.kl-ov-card{display:grid;grid-template-columns:minmax(360px,0.95fr) minmax(0,1.05fr);max-width:1180px;height:min(88vh,760px);overflow:hidden;}' +
      '.kl-ov-img-wrap,.kl-ov-img-wrap.kl-ov-card-mode{padding-top:0;height:100%;border-radius:6px 0 0 6px;}' +
      '.kl-ov-body{overflow-y:auto;padding:36px 40px 72px;-webkit-mask-image:linear-gradient(to bottom,#000 calc(100% - 64px),transparent);mask-image:linear-gradient(to bottom,#000 calc(100% - 64px),transparent);}' +
      '.kl-ov-title{font-size:30px;}' +
      '.kl-ov-summary{font-size:17px;}' +
    '}',
    '.kl-ov-meta{font-size:13px;font-family:var(--z-sans);color:var(--z-grau);margin-bottom:8px;}',
    '.kl-ov-title{font-family:var(--z-serif);font-size:24px;font-weight:600;line-height:1.2;color:var(--z-tinte);margin:0 0 12px;hyphens:manual;text-wrap:balance;}',
    '.kl-ov-summary{font-family:var(--z-sans);font-size:17px;line-height:1.65;color:var(--z-tinte);margin:0 0 16px;white-space:pre-line;}',
    '.kl-ov-related{margin:0 0 18px;padding:12px 14px;background:var(--z-grund);border:1px solid var(--z-linie);border-radius:4px;}',
    '.kl-ov-related-label{font-size:13px;font-family:var(--z-sans);font-weight:600;color:var(--z-grau);margin-bottom:8px;}',
    '.kl-ov-related-chips{display:flex;flex-wrap:wrap;gap:6px;}',
    '.kl-chip{font-size:13px;font-family:var(--z-sans);padding:2px 9px;border-radius:20px;border:1px solid var(--z-linie);color:var(--z-grau);white-space:nowrap;}',
    '.kl-chip-hit{color:var(--z-akzent);border-color:var(--z-akzent);}',
    'a.kl-chip-person{color:var(--z-tinte);text-decoration:none;}',
    'a.kl-chip-person:hover{color:var(--z-akzent);border-color:var(--z-akzent);}',
    '.kl-ov-link{display:inline-flex;align-items:center;gap:6px;font-family:var(--z-sans);font-size:15px;font-weight:600;color:#fff;background:var(--z-akzent);padding:10px 18px;border-radius:4px;text-decoration:none;}',
    '.kl-ov-link:hover{filter:brightness(1.1);}',
    '.kl-ov-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}',
    '.kl-ov-share{display:inline-flex;align-items:center;gap:6px;font-family:var(--z-sans);font-size:15px;font-weight:600;color:var(--z-tinte);background:transparent;border:1px solid var(--z-linie);padding:9px 16px;border-radius:4px;cursor:pointer;transition:border-color .15s,color .15s;}',
    '.kl-ov-share:hover{border-color:var(--z-akzent);color:var(--z-akzent);}',
    '.kl-ov-share.done{border-color:var(--z-akzent);color:var(--z-akzent);}',
    /* ── Entwicklungslinie im Overlay (19.09.26): eingeklappt, erst Antippen zeigt sie ── */
    '.kl-ov-linie{margin:0 0 16px;}',
    '.kl-ov-linie-knopf{display:flex;flex-direction:column;gap:7px;width:100%;background:none;border:none;border-top:1px solid var(--z-linie);border-bottom:1px solid var(--z-linie);padding:10px 0;cursor:pointer;text-align:left;color:var(--z-grau);font-family:var(--z-sans);font-size:12.5px;}',
    '.kl-ov-linie-strich{position:relative;display:block;height:3px;background:var(--z-linie);border-radius:2px;}',
    '.kl-ov-linie-strich i{position:absolute;top:50%;width:8px;height:8px;border-radius:50%;background:var(--z-akzent);transform:translate(-50%,-50%);}',
    '.kl-ov-linie-zeile{display:flex;align-items:center;gap:6px;}',
    '.kl-ov-linie-zeile b{flex:1;font-weight:400;}',
    '.kl-ov-linie-pfeil{color:var(--z-akzent);transition:transform .15s;}',
    '.kl-ov-linie-knopf[aria-expanded="true"] .kl-ov-linie-pfeil{transform:rotate(180deg);}',
    '.kl-ov-linie-knopf:hover .kl-ov-linie-zeile b{color:var(--z-tinte);}',
    '.kl-ov-linie-liste{list-style:none;margin:10px 0 0;padding:0;display:flex;flex-direction:column;gap:9px;}',
    '.kl-ov-linie-liste li{border-left:2px solid var(--z-linie);padding-left:10px;}',
    '.kl-ov-linie-liste li.aktuell{border-left-color:var(--z-akzent);}',
    '.kl-ov-linie-meta{font-family:var(--z-sans);font-size:12px;color:var(--z-grau);}',
    '.kl-ov-linie-start{color:var(--z-akzent);}',
    '.kl-ov-linie-titel{display:block;background:none;border:none;padding:0;margin:2px 0 0;text-align:left;cursor:pointer;font-family:var(--z-sans);font-size:13px;line-height:1.35;color:var(--z-tinte);}',
    '.kl-ov-linie-titel:hover{color:var(--z-akzent);}',
    '.kl-ov-linie-liste li.aktuell .kl-ov-linie-titel{font-weight:600;cursor:default;color:var(--z-tinte);}',
    '.kl-ov-linie-dossier{display:block;margin-top:12px;font-family:var(--z-sans);font-size:12.5px;font-weight:600;color:var(--z-akzent);text-decoration:none;}',
    '.kl-ov-linie-dossier:hover{text-decoration:underline;}'
  ].join('\n');

  /* ── Chrome-HTML ────────────────────────────────────────────── */
  function navLinksHtml() {
    return NAV.map(function (n) {
      var href = n.ext ? n.href : ROOT + n.href;
      var klassen = (n.key === ACTIVE ? ['kl-active'] : []).concat(n.breit ? ['kl-breit'] : [])
        .concat(n.sehrBreit ? ['kl-sehr-breit'] : []);
      var cls = klassen.length ? ' class="' + klassen.join(' ') + '"' : '';
      var tgt = n.ext ? ' target="_blank" rel="noopener"' : '';
      return '<a' + cls + ' href="' + href + '"' + tgt + '>' + (n.topLabel || n.label) + '</a>';
    }).join('');
  }
  function sideLinksHtml() {
    return NAV.map(function (n) {
      var href = n.ext ? n.href : ROOT + n.href;
      var cls = 'sidebar-nav-link' + (n.key === ACTIVE ? ' kl-active' : '');
      var tgt = n.ext ? ' target="_blank" rel="noopener"' : '';
      return '<a class="' + cls + '" href="' + href + '"' + tgt + '><span class="material-symbols-outlined">' + n.icon + '</span>' + n.label + '</a>';
    }).join('');
  }

  function chromeHtml() {
    return '<nav id="kl-nav" class="ki-nav">' +
      '<div class="kl-left">' +
        '<a href="' + (ROOT || './') + '" id="brand-link" onclick="return brandClick(event);">' +
          '<span id="kl-brand"><img src="' + ROOT + 's-logo.png" alt=""/>' +
          '<span class="kl-brand-col"><span class="kl-brand-title">KI News</span>' +
          '<span id="brand-menu-hint">&#9776; Men&uuml;</span></span>' +
          '<span class="kl-de-badge">DE</span></span>' +
        '</a>' +
        '<div id="kl-toplinks">' + navLinksHtml() + '</div>' +
      '</div>' +
      '<div class="kl-right">' +
        '<button id="kl-contrast" onclick="cycleTheme()" title="Dark/Light Toggle"><span class="material-symbols-outlined" style="font-size:18px;">contrast</span></button>' +
        '<div id="genesis-dots" title="Design-Theme">' +
          GEN.map(function (t) { return '<button class="gdot" data-t="' + t + '" onclick="setGenesisTheme(\'' + t + '\')" title="' + t.charAt(0).toUpperCase() + t.slice(1) + '"></button>'; }).join('') +
        '</div>' +
      '</div>' +
    '</nav>' +
    '<button id="sidebar-toggle" onclick="toggleSidebar()" title="Sidebar ein-/ausklappen"><span class="material-symbols-outlined" id="toggle-icon">chevron_right</span></button>' +
    '<div id="sidebar-backdrop" onclick="closeDrawer()"></div>' +
    '<aside id="sidebar" class="collapsed">' +
      '<div class="kl-side-head"><img src="' + ROOT + 's-logo.png" alt="ScampyKI"/>' +
        '<div><div class="kl-side-name">ScampyKI</div><div class="kl-side-sub">ki-news.live</div></div></div>' +
      '<div class="kl-side-nav">' + sideLinksHtml() + '</div>' +
      '<div class="kl-search" id="kl-search-wrap">' +
        '<span class="material-symbols-outlined">search</span>' +
        '<input id="searchInput" type="text" placeholder="Suchen&hellip;" aria-label="Artikel durchsuchen" ' +
          'oninput="klSearchInput(this.value)" onkeydown="if(event.key===\'Enter\'){klSearchSubmit();}"/>' +
        '<button type="button" title="Suche leeren" onclick="klSearchClear()"><span class="material-symbols-outlined" style="font-size:15px;">close</span></button>' +
      '</div>' +
      '<div class="kl-stand" id="stand-box">' +
        '<p class="kl-stand-label">Letztes Update</p>' +
        '<p class="kl-stand-value" id="standLabel">&mdash;</p>' +
      '</div>' +
      (window.KI_SIDEBAR_EXTRA ? '<div class="kl-side-extra">' + window.KI_SIDEBAR_EXTRA + '</div>' : '<div class="kl-side-spacer"></div>') +
      '<div class="kl-side-divider"></div>' +
      '<div class="kl-side-label">Kontakt &amp; Social</div>' +
      '<a class="sidebar-nav-link" href="https://x.com/ScampyKI" target="_blank" rel="noopener" style="flex-shrink:0">' + SOCIAL_X_SVG + '@ScampyKI</a>' +
      '<a class="sidebar-nav-link" href="https://instagram.com/KIScampy" target="_blank" rel="noopener" style="flex-shrink:0"><span class="material-symbols-outlined">photo_camera</span>KIScampy</a>' +
      '<a class="sidebar-nav-link" href="https://linkedin.com/in/dscampy" target="_blank" rel="noopener" style="flex-shrink:0"><span class="material-symbols-outlined">work</span>dscampy</a>' +
      '<a class="sidebar-nav-link spy-row" href="' + ROOT + 'was-dein-browser-verraet.html" style="flex-shrink:0" title="Was wei&szlig; das Netz &uuml;ber dich?">' + SPY_SVG + 'Wer sieht mich?</a>' +
      '<div class="kl-side-foot"><p>KI-News t&auml;glich auf Deutsch.<br>Kuratiert &middot; Eingeordnet &middot; Erkl&auml;rt.</p></div>' +
    '</aside>';
  }

  /* ── Artikel-Overlay-HTML (einmalig injiziert) ─────────────── */
  function overlayHtml() {
    return '<div id="kl-ov" role="dialog" aria-modal="true" aria-labelledby="kl-ov-title" ' +
        'onclick="if(event.target===this)window.klCloseArticle();">' +
      '<div class="kl-ov-card">' +
        '<button type="button" class="kl-ov-close" onclick="window.klCloseArticle()" aria-label="Schlie&szlig;en">' +
          '<span class="material-symbols-outlined">close</span></button>' +
        '<div id="kl-ov-img-wrap" class="kl-ov-img-wrap" hidden>' +
          /* Unscharfer Hintergrund fuer die Karte (27.09.26) -- nur im Karten-Modus
             sichtbar, siehe klShowCard(). Bewusst als eigene Ebene statt Filter auf
             dem ganzen Wrap, sonst waere auch das scharfe Video verwaschen. */
          '<div id="kl-ov-img-bg" class="kl-ov-img-bg" hidden></div>' +
          '<img id="kl-ov-img" alt="">' +
          /* Fallback-Video (01.09.), Daniels Wunsch: Artikel ohne eigenes og:image
             zeigen im Overlay statt eines leeren Slots einen Marken-Clip. Nur hier
             (Overlay), nicht im Karten-Grid -- sonst wuerden bei vielen bildlosen
             Karten gleichzeitig etliche Videos autoplayen. Quelle (src) wird NICHT
             hier fest verdrahtet, sondern erst in klPlayFallbackVideo() gesetzt --
             Daniel hat mehrere Clips zur Auswahl (siehe FALLBACK_VIDEOS unten),
             es soll bei jedem Oeffnen zufaellig genau einer laufen. Hat der Artikel
             eine echte Karte (cards.json), ersetzt klShowCard() diesen Slot. */
          '<video id="kl-ov-video" muted loop playsinline preload="none" hidden></video>' +
          '<button type="button" id="kl-ov-video-mute" class="kl-ov-video-mute" aria-hidden="true" tabindex="-1" hidden>🔇</button>' +
          '<div id="kl-ov-video-thema" class="kl-ov-video-thema" hidden></div>' +
        '</div>' +
        '<div class="kl-ov-body">' +
          '<div id="kl-ov-meta" class="kl-ov-meta"></div>' +
          '<h2 id="kl-ov-title" class="kl-ov-title"></h2>' +
          '<p id="kl-ov-summary" class="kl-ov-summary"></p>' +
          '<div id="kl-ov-personen" class="kl-ov-related" hidden></div>' +
          '<div id="kl-ov-related" class="kl-ov-related" hidden></div>' +
          '<div id="kl-ov-analyse" class="kl-ov-analyse" hidden></div>' +
          '<div id="kl-ov-linie" class="kl-ov-linie" hidden></div>' +
          '<div class="kl-ov-actions">' +
            '<a id="kl-ov-link" class="kl-ov-link" href="#" target="_blank" rel="noopener noreferrer">Zum Original &#8599;</a>' +
            '<button type="button" id="kl-ov-share" class="kl-ov-share" onclick="window.klShareArticle()">' +
              '<span class="material-symbols-outlined" style="font-size:17px">share</span>' +
              '<span id="kl-ov-share-label">Teilen</span>' +
            '</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
    '</div>';
  }

  /* ── Sidebar-Suche (auf jeder Seite sichtbar) ──────────────────
     Auf Archiv.html selbst spiegelt Archiv.html's eigenes handleSearch()
     die Eingabe live in die Modell-Registry -> Artikel-Suche (siehe dort).
     Auf jeder anderen Seite existiert kein handleSearch() -- dort passiert
     beim Tippen nichts, erst Enter/Such-Klick navigiert zu Archiv.html
     mit ?such=<Begriff>, wo derselbe Mechanismus die Suche uebernimmt. */
  window.klSearchInput = function (v) {
    if (typeof window.handleSearch === 'function') window.handleSearch(v);
  };
  window.klSearchSubmit = function () {
    var input = document.getElementById('searchInput');
    var q = (input && input.value || '').trim();
    if (!q || typeof window.handleSearch === 'function') return; // auf Archiv.html schon live
    location.href = ROOT + 'suche.html?q=' + encodeURIComponent(q);
  };
  window.klSearchClear = function () {
    var input = document.getElementById('searchInput');
    if (input) input.value = '';
    if (typeof window.clearSearch === 'function') window.clearSearch();
  };

  /* ── Sidebar-Verhalten (Desktop-Collapse + Mobile-Drawer) ──── */
  var sidebarOpen = (function () { try { return localStorage.getItem('ki_sidebar_open') === '1'; } catch (e) { return false; } })();
  window.toggleSidebar = function () {
    sidebarOpen = !sidebarOpen;
    var sidebar = document.getElementById('sidebar');
    var toggle = document.getElementById('sidebar-toggle');
    var icon = document.getElementById('toggle-icon');
    if (sidebarOpen) {
      if (sidebar) sidebar.classList.remove('collapsed');
      if (toggle) toggle.style.left = '240px';
      if (icon) icon.textContent = 'chevron_left';
    } else {
      if (sidebar) sidebar.classList.add('collapsed');
      if (toggle) toggle.style.left = '0';
      if (icon) icon.textContent = 'chevron_right';
    }
    try { localStorage.setItem('ki_sidebar_open', sidebarOpen ? '1' : '0'); } catch (e) {}
  };
  /* Der Platz folgt dem Zustand der Leiste selbst, denn index.html und profil.html haben ein
     eigenes toggleSidebar(). Danach ein resize, damit sich Karten und Diagramme neu vermessen. */
  function leisteBeobachten() {
    var sb = document.getElementById('sidebar'), wurzel = document.documentElement;
    if (!sb) return;
    var offen = !sb.classList.contains('collapsed');
    wurzel.classList.toggle('kl-leiste-offen', offen);
    new MutationObserver(function () {
      var jetzt = !sb.classList.contains('collapsed');
      if (jetzt === offen) return;
      offen = jetzt;
      wurzel.classList.add('kl-leiste-animiert');
      wurzel.classList.toggle('kl-leiste-offen', offen);
      setTimeout(function () { window.dispatchEvent(new Event('resize')); }, 280);
    }).observe(sb, { attributes: true, attributeFilter: ['class'] });
  }
  window.openDrawer = function () {
    var s = document.getElementById('sidebar'), b = document.getElementById('sidebar-backdrop');
    if (s) s.classList.add('drawer-open');
    if (b) b.classList.add('open');
    document.body.style.overflow = 'hidden';
  };
  window.closeDrawer = function () {
    var s = document.getElementById('sidebar'), b = document.getElementById('sidebar-backdrop');
    if (s) s.classList.remove('drawer-open');
    if (b) b.classList.remove('open');
    document.body.style.overflow = '';
  };
  window.toggleDrawer = function () {
    var s = document.getElementById('sidebar');
    if (s && s.classList.contains('drawer-open')) { window.closeDrawer(); } else { window.openDrawer(); }
  };
  window.brandClick = function (e) {
    if (window.innerWidth < 1024) { e.preventDefault(); window.toggleDrawer(); return false; }
    return true;
  };

  /* ── Artikel-Overlay (30.08.) ───────────────────────────────────
     window.klOpenArticle(data) oeffnet ein Overlay ueber der aktuellen
     Seite statt wegzunavigieren. data-Felder (alle optional, defensiv
     behandelt): title, summary, image, source, link, region, label,
     score, first_seen/date. "Verwandte Themen" laedt entities.json +
     graph.json EINMAL (modul-intern gecacht) und matcht Alias-Regexe
     gegen title+summary; bei Fehlern bleibt der Bereich einfach leer. */
  function klEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  window.klPlainClick = function (e) {
    return !!e && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;
  };
  function klFmtDate(v) {
    if (!v) return '';
    var d = new Date(v);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' });
  }
  var klEntitiesP = null, klGraphP = null;
  function klLoadEntities() {
    if (!klEntitiesP) {
      klEntitiesP = fetch(ROOT + 'entities.json').then(function (r) {
        if (!r.ok) throw new Error('http ' + r.status);
        return r.json();
      }).catch(function () { return null; });
    }
    return klEntitiesP;
  }
  function klLoadGraph() {
    if (!klGraphP) {
      klGraphP = fetch(ROOT + 'graph.json').then(function (r) {
        if (!r.ok) throw new Error('http ' + r.status);
        return r.json();
      }).catch(function () { return null; });
    }
    return klGraphP;
  }
  /* Baut die "Verwandte Themen"-Zeile: erkannte Entitaeten + je Top-2-
     Graph-Partner (nach Kantengewicht), max. ~6 Chips insgesamt. Liefert
     '' wenn nichts erkannt wird oder entities.json/graph.json fehlen. */
  function klRelatedHtml(text) {
    return Promise.all([klLoadEntities(), klLoadGraph()]).then(function (res) {
      var ent = res[0], graph = res[1];
      if (!ent || !ent.entities || !graph || !graph.edges) return '';
      var hay = text || '', found = [];
      for (var i = 0; i < ent.entities.length; i++) {
        var e = ent.entities[i], aliasse = e.aliasse || [], hit = false;
        for (var j = 0; j < aliasse.length; j++) {
          try { if (new RegExp(aliasse[j], 'i').test(hay)) { hit = true; break; } } catch (err) {}
        }
        if (hit && found.indexOf(e.id) === -1) found.push(e.id);
      }
      if (!found.length) return '';
      var chips = [], seen = {};
      found.forEach(function (id) {
        chips.push('<span class="kl-chip kl-chip-hit">' + klEsc(id) + '</span>');
        seen['hit:' + id] = true;
      });
      found.forEach(function (id) {
        var edges = graph.edges.filter(function (ed) { return ed.source === id || ed.target === id; })
          .sort(function (a, b) { return (b.count || 0) - (a.count || 0); });
        edges.slice(0, 2).forEach(function (ed) {
          var partner = ed.source === id ? ed.target : ed.source;
          var key = [id, partner].sort().join('|');
          if (seen[key] || seen['hit:' + partner]) return;
          seen[key] = true;
          chips.push('<span class="kl-chip">' + klEsc(id) + ' &harr; ' + klEsc(partner) + ' &middot; ' + (ed.count || 0) + '&times;</span>');
        });
      });
      chips = chips.slice(0, 6);
      if (!chips.length) return '';
      return '<div class="kl-ov-related-label">Verwandte Themen</div>' +
        '<div class="kl-ov-related-chips">' + chips.join('') + '</div>';
    }).catch(function () { return ''; });
  }
  /* Personen-Chips (15.11.26): personen/index.json von personen_automat.py, EINMAL geladen.
     Gleiche Regeln wie Abgleich.trifft() in personen_automat.py: Ausschluesse entfernen,
     dann voller Name, oder Nachname nur mit Kontext im selben Text. Fehlt die Datei oder
     steht dort "aktiv": false (Kill-Switch), bleibt der Bereich leer. */
  var klPersonenP = null;
  function klLoadPersonen() {
    if (!klPersonenP) {
      klPersonenP = fetch(ROOT + 'personen/index.json').then(function (r) {
        if (!r.ok) throw new Error('http ' + r.status);
        return r.json();
      }).then(function (d) {
        if (!d || !d.aktiv || !d.personen) return [];
        function rx(s, g) { try { return new RegExp(s, g || ''); } catch (e) { return null; } }
        function liste(a, g) { return (a || []).map(function (s) { return rx(s, g); }).filter(Boolean); }
        return d.personen.map(function (p) {
          var kontext = p.kontext ? rx(p.kontext) : null;
          // Kaputter Kontext: Nachname allein zaehlt dann nie, nur der volle Name.
          var kurz = (p.kontext && !kontext) ? [] : liste(p.kurz);
          return { p: p, muster: liste(p.muster), kurz: kurz, kontext: kontext, aus: liste(p.ausschluss, 'g') };
        });
      }).catch(function () { return []; });
    }
    return klPersonenP;
  }
  function klPersonTrifft(a, text) {
    a.aus.forEach(function (r) { text = text.replace(r, ' '); });
    if (a.muster.some(function (r) { return r.test(text); })) return true;
    if (a.kurz.some(function (r) { return r.test(text); })) return !a.kontext || a.kontext.test(text);
    return false;
  }
  /* Ziel des Chips: eigene Seite (pfad) oder bei "fall" (keine eigene Seite, Privatperson)
     der Fall selbst: Entwicklungslinie ab 3 Ereignissen, sonst der Belegstrang der Meldung. */
  function klPersonenHtml(data, text) {
    return klLoadPersonen().then(function (alle) {
      var chips = [];
      alle.forEach(function (a) {
        if (chips.length >= 6 || !klPersonTrifft(a, text)) return;
        var p = a.p, href = '', titel = '';
        if (p.pfad) {
          href = ROOT + String(p.pfad).replace(/^\//, '');
          titel = 'Kurzprofil mit Belegen';
        } else if (p.fall) {
          var linie = data.linie && window.KI_LINIEN ? window.KI_LINIEN[data.linie] : null;
          var sid = data.story_id || (window.__pxkStory && window.__pxkStory[data.link]) || '';
          if (linie && linie.e && linie.e.length >= 3) href = ROOT + 'linie.html#l=' + encodeURIComponent(data.linie);
          else if (sid && data.link) href = ROOT + 'belege.html#link=' + encodeURIComponent(data.link);
          titel = 'Zum Fall, keine eigene Seite';
        }
        if (!href) return;
        chips.push('<a class="kl-chip kl-chip-person" href="' + klEsc(href) + '" title="' + klEsc(titel) + '">' + klEsc(p.name) + '</a>');
      });
      if (!chips.length) return '';
      return '<div class="kl-ov-related-label">Personen in dieser Meldung</div>' +
        '<div class="kl-ov-related-chips">' + chips.join('') + '</div>';
    }).catch(function () { return ''; });
  }
  var klOvOpen = false, klOvReqId = 0;
  // Fallback-Clips fuer Artikel ohne eigenes og:image (01.09., erweitert um
  // 3 weitere Daniel-Clips). Bei jedem Oeffnen wird EINER zufaellig gewaehlt --
  // nie mehrere gleichzeitig, absichtlich nur Varianz statt Dauerschleife
  // desselben Videos.
  var FALLBACK_VIDEOS = [
    'fallback-artikel.mp4', 'fallback-schrifthell.mp4', 'fallback-space.mp4', 'fallback-drache.mp4',
    'fallback-eule.mp4', 'fallback-weltraum.mp4', 'fallback-wasserwellen.mp4', 'fallback-buchaufschlagen.mp4',
    'fallback-schriftzug.mp4', 'fallback-leinwand.mp4'  // 04.09.26 dazu
  ];
  function klPlayFallbackVideo(videoEl) {
    if (!videoEl) return;
    videoEl.loop = true; // 27.09.26: Kartenvideo (klShowCard) setzt loop=false, hier zuruecksetzen
    var pick = FALLBACK_VIDEOS[Math.floor(Math.random() * FALLBACK_VIDEOS.length)];
    videoEl.src = ROOT + 'assets/' + pick;
    videoEl.hidden = false;
    videoEl.currentTime = 0;
    videoEl.play().catch(function () {}); // Autoplay-Block ignorieren, ist eh muted
  }
  /* -- Teilen (03.09.26) -------------------------------------------------
     Bis hierhin gab es keinen Weg, EINE gelesene Meldung weiterzuschicken --
     nur die ganze Seite als Link. klHashId() macht aus dem Artikel-Link eine
     kurze, stabile ID (djb2, base36); index.html oeffnet beim Laden das
     Overlay, wenn die Adresse auf #a=<id> endet. Der Teilen-Knopf nutzt die
     native Share-Sheet (Handy) und faellt sonst auf "Link kopiert" zurueck. */
  window.klHashId = function (str) {
    var key = String(str == null ? '' : str), h = 5381;
    for (var i = 0; i < key.length; i++) h = ((h * 33) ^ key.charCodeAt(i)) >>> 0;
    return h.toString(36);
  };
  var klCurrent = null;
  function klShareUrl() {
    var base = location.origin + location.pathname;
    if (!klCurrent || !klCurrent.link) return base;
    return base + '#a=' + window.klHashId(klCurrent.link);
  }
  function klShareFeedback(text) {
    var lab = document.getElementById('kl-ov-share-label'),
        btn = document.getElementById('kl-ov-share');
    if (!lab) return;
    lab.textContent = text;
    if (btn) btn.classList.add('done');
    setTimeout(function () {
      lab.textContent = 'Teilen';
      if (btn) btn.classList.remove('done');
    }, 1900);
  }
  window.klShareArticle = function () {
    var url = klShareUrl(), title = (klCurrent && klCurrent.title) || 'KI News';
    if (navigator.share) {
      navigator.share({ title: title, text: title, url: url }).catch(function () {});
      return;
    }
    var done = function () { klShareFeedback('Link kopiert'); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, function () { klCopyFallback(url, done); });
    } else {
      klCopyFallback(url, done);
    }
  };
  function klCopyFallback(url, done) {
    // execCommand ist veraltet, aber der einzige Weg ohne Clipboard-API
    // (aeltere Browser, http-Kontext). Schlaegt auch das fehl: URL anzeigen.
    try {
      var ta = document.createElement('textarea');
      ta.value = url; ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:absolute;left:-9999px;top:0';
      document.body.appendChild(ta); ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) { done(); return; }
    } catch (e) {}
    window.prompt('Link zum Kopieren:', url);
  }
  /* Entwicklungslinie (19.09.26, Themenkette Phase 2): Die Startseite legt die
     Linien aus news.json in window.KI_LINIEN ab (Artikel tragen data.linie /
     data.linie_k). Andere Seiten setzen nichts -> der Bereich bleibt leer.
     Eingeklappt (Daniels Wunsch 18.09.): erst Antippen zeigt die Zeitleiste. */
  function klLinieDatum(d) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || '');
    return m ? m[3] + '.' + m[2] + '.' : '';
  }
  function klLinieArtikel(e, linieId) {
    var alle = window.KI_NEWS || [];
    for (var i = 0; i < alle.length; i++) if (alle[i].link === e.l && alle[i].linie) return alle[i];
    // Aelter als news.json (nur noch im Archiv): Titel/Quelle/Datum reichen fuers Overlay
    return { title: e.t, summary: e.z || '', link: e.l, source: e.q, first_seen: e.d, linie: linieId, linie_k: e.k };
  }
  function klLinieRender(data) {
    var el = document.getElementById('kl-ov-linie');
    if (!el) return;
    var linie = data.linie && window.KI_LINIEN ? window.KI_LINIEN[data.linie] : null;
    var eintraege = (linie && linie.e) || [];
    if (eintraege.length < 2) { el.hidden = true; el.innerHTML = ''; return; }
    var chrono = eintraege.slice().reverse();
    var pos = 0;
    chrono.forEach(function (e, i) { if (e.k === data.linie_k) pos = i; });
    var prozent = chrono.length > 1 ? Math.round(4 + 92 * pos / (chrono.length - 1)) : 50;
    var li = eintraege.map(function (e, i) {
      var aktuell = e.k === data.linie_k;
      var start = i === eintraege.length - 1;
      // 10.11.26 (Daniels Video): Ein Eintrag steht fuer mehrere Meldungen, e.t ist
      // der Titel nur einer davon. Der eigene Eintrag zeigt darum Titel und Quelle
      // der offenen Meldung, sonst stand dort eine fremde Ueberschrift.
      var titel = (aktuell && data.title) || e.t;
      var quelle = (aktuell && data.source) || e.q;
      return '<li' + (aktuell ? ' class="aktuell"' : '') + '>' +
        '<div class="kl-ov-linie-meta">' + klLinieDatum(e.d) + (quelle ? ' &middot; ' + klEsc(quelle) : '') +
          (start ? ' &middot; <span class="kl-ov-linie-start">Hier fing es an</span>' : '') + '</div>' +
        '<button type="button" class="kl-ov-linie-titel" data-i="' + i + '"' + (aktuell ? ' disabled' : '') + '>' +
          klEsc(titel) + '</button></li>';
    }).join('');
    // Ganzes Dossier ansehen (27.09.26): nur ab 3 Ereignissen, verlinkt auf linie.html.
    var dossierLink = eintraege.length >= 3
      ? '<a class="kl-ov-linie-dossier" href="linie.html#l=' + encodeURIComponent(data.linie) + '">Ganzes Dossier ansehen &rsaquo;</a>'
      : '';
    el.innerHTML =
      '<button type="button" class="kl-ov-linie-knopf" aria-expanded="false">' +
        '<span class="kl-ov-linie-strich"><i style="left:' + prozent + '%"></i></span>' +
        '<span class="kl-ov-linie-zeile"><b>Teil einer Entwicklungslinie &middot; ' + linie.n +
          ' Entwicklungen seit ' + klLinieDatum(linie.seit) + '</b>' +
          '<span class="kl-ov-linie-pfeil">&#9662;</span></span>' +
      '</button>' +
      '<ol class="kl-ov-linie-liste" hidden>' + li + '</ol>' + dossierLink;
    var knopf = el.querySelector('.kl-ov-linie-knopf');
    var liste = el.querySelector('.kl-ov-linie-liste');
    knopf.onclick = function () {
      var auf = knopf.getAttribute('aria-expanded') !== 'true';
      knopf.setAttribute('aria-expanded', auf ? 'true' : 'false');
      liste.hidden = !auf;
    };
    liste.onclick = function (ev) {
      var b = ev.target.closest('.kl-ov-linie-titel');
      if (!b || b.disabled) return;
      var ziel = klLinieArtikel(eintraege[+b.getAttribute('data-i')], data.linie);
      window.klOpenArticle(ziel);
      var karte = document.querySelector('#kl-ov .kl-ov-card');
      if (karte) karte.scrollTop = 0;
    };
    el.hidden = false;
  }
  window.klLinieDatum = klLinieDatum;
  window.klLinieArtikel = klLinieArtikel;

  /* ── Karten-Helfer (27.09.26) ─────────────────────────────────
     Gemeinsame cards.json-Zuordnung fuer Karussell (index.html) und
     Artikel-Overlay. Gleiche Normalisierung/Praefix-Regel wie die
     Vorlese-Engine (foldKey()/cardFor() in index.html) -- 1:1 uebernommen,
     nicht neu erfunden. Die Vorlese-Engine bleibt unangetastet und laedt
     cards.json weiter selbst. */
  var klCardsP = null, klCardIdx = null;
  function klFoldKey(v) {
    return String(v == null ? '' : v).toLowerCase()
      .replace(/ä/g, 'a').replace(/ö/g, 'o').replace(/ü/g, 'u').replace(/ß/g, 's')
      .replace(/ae/g, 'a').replace(/oe/g, 'o').replace(/ue/g, 'u').replace(/ss/g, 's')
      .replace(/[^a-z0-9]/g, '');
  }
  window.klLoadCards = function () {
    if (!klCardsP) {
      klCardsP = fetch(ROOT + 'cards.json?t=' + Date.now()).then(function (r) {
        if (!r.ok) throw new Error('http ' + r.status);
        return r.json();
      }).then(function (list) {
        klCardIdx = [];
        (list || []).forEach(function (c) {
          if (c && c.mp4_url && c.headline) {
            klCardIdx.push({ key: klFoldKey(c.headline), headline: c.headline, links: c.links || [], mp4: c.mp4_url, poster: c.poster_url || null, duration: c.duration || null, einordnung: c.einordnung || null });
          }
        });
        return klCardIdx;
      }).catch(function () { klCardIdx = []; return klCardIdx; });
    }
    return klCardsP;
  };
  // Praefix-Vergleich statt Gleichheit (wie cardFor() in index.html): die Karte
  // kann kuerzer sein als der Story-Titel (cap_headline() behaelt nur den ersten Satz).
  // Nimmt die Meldung (Objekt) oder nur den Titel. 27.09.26: zuerst per Link -- die
  // Pipeline schreibt `links` in cards.json, auch fuer Meldungen, deren Thema schon
  // eine aeltere Karte hat. Aeltere Karten ohne `links` laufen weiter ueber den Titel.
  window.klCardFor = function (item) {
    if (!klCardIdx) return null;
    var link = item && typeof item === 'object' ? item.link : null;
    var title = item && typeof item === 'object' ? item.title : item;
    if (link) {
      for (var j = 0; j < klCardIdx.length; j++) {
        var pos = klCardIdx[j].links.indexOf(link);
        if (pos !== -1) {
          // 10.11.26: links[0] ist die eigene Meldung der Karte, alles danach sind
          // andere Meldungen zum selben Thema. Dann ist es nicht "ihr" Video, die
          // Seite sagt das dazu (alias + headline der Karte).
          return { mp4: klCardIdx[j].mp4, poster: klCardIdx[j].poster, duration: klCardIdx[j].duration, einordnung: klCardIdx[j].einordnung,
                   alias: pos > 0, headline: klCardIdx[j].headline || '' };
        }
      }
    }
    var k = klFoldKey(title);
    if (!k) return null;
    for (var i = 0; i < klCardIdx.length; i++) {
      var ck = klCardIdx[i].key;
      if (ck.length < 25) continue;
      if (k.indexOf(ck.slice(0, Math.min(ck.length, 45))) === 0) {
        return { mp4: klCardIdx[i].mp4, poster: klCardIdx[i].poster, duration: klCardIdx[i].duration, einordnung: klCardIdx[i].einordnung };
      }
    }
    return null;
  };

  var klOvVidMuted = true;
  // Ton auf Tipp am Karten-Video im Overlay (27.09.26) -- an: von vorn, aus: stumm
  // weiter. Klick auf den (unsichtbaren, wenn kein Kartenvideo laeuft) Wrap ist
  // ansonsten ein No-Op, deshalb kann der Handler immer gesetzt bleiben.
  function klOvVideoTap(e) {
    if (e && e.stopPropagation) e.stopPropagation();
    var v = document.getElementById('kl-ov-video');
    var btn = document.getElementById('kl-ov-video-mute');
    if (!v || v.hidden || v.loop) return; // v.loop=true -> Fallback-Clip, kein Karten-Video
    klOvVidMuted = !klOvVidMuted;
    v.muted = klOvVidMuted;
    if (!klOvVidMuted) v.currentTime = 0;
    v.play().catch(function () {});
    klOvTonKnopf(btn);
  }
  // Auftrag 9 (28.09.26): stumm = deutlicher "Ton an"-Knopf, mit Ton = kleines Symbol
  function klOvTonKnopf(btn) {
    if (!btn) return;
    btn.textContent = klOvVidMuted ? '🔇 Ton an' : '🔊';
    btn.classList.toggle('kl-ov-ton-an', klOvVidMuted);
  }
  // Zeigt die Karte (cards.json) statt og:image/Fallback-Clip im Bildbereich.
  // Hochformat-Video NICHT beschnitten (object-fit:contain), dahinter das Poster
  // (oder og:image, sonst nichts) unscharf/abgedunkelt als Hintergrund.
  function klShowCard(data, card, imgWrap, imgEl, videoEl) {
    if (!videoEl) return;
    imgEl.hidden = true; imgEl.onerror = null;
    imgWrap.classList.add('kl-ov-card-mode');
    var bg = document.getElementById('kl-ov-img-bg');
    var bgSrc = card.poster || data.image || '';
    if (bg) {
      if (bgSrc) { bg.style.backgroundImage = 'url("' + String(bgSrc).replace(/["\\]/g, '') + '")'; bg.hidden = false; }
      else { bg.style.backgroundImage = ''; bg.hidden = true; }
    }
    // Auftrag 9: der Klick auf die Meldung ist die Nutzergeste -> mit Ton starten;
    // lehnt der Browser ab, stumm weiter und deutlicher "Ton an"-Knopf
    klOvVidMuted = false;
    videoEl.loop = false; // Karten-Video laeuft einmal durch, kein Dauer-Loop wie der Fallback-Clip
    videoEl.muted = false;
    if (card.poster) videoEl.poster = card.poster; else videoEl.removeAttribute('poster');
    videoEl.src = card.mp4;
    videoEl.hidden = false;
    videoEl.currentTime = 0;
    var muteBtn = document.getElementById('kl-ov-video-mute');
    videoEl.play().catch(function () {
      klOvVidMuted = true; videoEl.muted = true;
      videoEl.play().catch(function () {});
      klOvTonKnopf(muteBtn);
    });
    imgWrap.onclick = klOvVideoTap;
    if (muteBtn) { muteBtn.hidden = false; klOvTonKnopf(muteBtn); }
    var themaEl = document.getElementById('kl-ov-video-thema');
    if (themaEl) {
      themaEl.textContent = card.alias ? 'Video zum Thema: ' + card.headline : '';
      themaEl.hidden = !card.alias;
    }
    imgWrap.hidden = false;
  }
  window.klOpenArticle = function (data) {
    var warOffen = klOvOpen;
    data = data || {};
    klCurrent = data;
    var ov = document.getElementById('kl-ov');
    if (!ov) return; // Overlay-HTML fehlt (Injektion nicht gelaufen) -- niemals crashen
    var titleEl = document.getElementById('kl-ov-title');
    var summEl = document.getElementById('kl-ov-summary');
    var metaEl = document.getElementById('kl-ov-meta');
    var linkEl = document.getElementById('kl-ov-link');
    var imgWrap = document.getElementById('kl-ov-img-wrap');
    var imgEl = document.getElementById('kl-ov-img');
    var videoEl = document.getElementById('kl-ov-video');
    var relatedEl = document.getElementById('kl-ov-related');
    // Request-Zaehler VOR allem anderen erhoehen (27.09.26): schuetzt sowohl den
    // spaeter ankommenden Karten-Check als auch (wie bisher) klRelatedHtml davor,
    // ein inzwischen geschlossenes/gewechseltes Overlay noch nachtraeglich zu befuellen.
    var reqId = ++klOvReqId;
    // Karten-Modus zuruecksetzen -- sonst bliebe kl-ov-card-mode vom vorherigen
    // Artikel haengen, falls dieser hier keine Karte hat.
    imgWrap.classList.remove('kl-ov-card-mode');
    var muteBtn0 = document.getElementById('kl-ov-video-mute');
    if (muteBtn0) muteBtn0.hidden = true;
    var thema0 = document.getElementById('kl-ov-video-thema');
    if (thema0) { thema0.hidden = true; thema0.textContent = ''; }
    var bg0 = document.getElementById('kl-ov-img-bg');
    if (bg0) { bg0.hidden = true; bg0.style.backgroundImage = ''; }
    var title = data.title || '', summary = data.summary || '';
    titleEl.textContent = title;
    summEl.textContent = summary;
    var dateStr = klFmtDate(data.first_seen || data.date || '');
    var metaParts = [];
    if (data.source) metaParts.push(klEsc(data.source));
    if (dateStr) metaParts.push(dateStr);
    if (data.region) metaParts.push(klEsc(data.region));
    metaEl.innerHTML = metaParts.join(' &middot; ');
    // Karussell-Video mit Ton nicht hinter dem Overlay weiterreden lassen (27.09.26)
    if (typeof window.heroMuteCardVideo === 'function') window.heroMuteCardVideo();
    // cards.json schon geladen (Normalfall nach dem Karussell): Karte sofort zeigen,
    // sonst startete erst ein Fallback-Clip und wurde dann ersetzt (Flackern + Download).
    var cardNow = typeof window.klCardFor === 'function' ? window.klCardFor(data) : null;
    if (cardNow && cardNow.mp4 && videoEl) {
      klShowCard(data, cardNow, imgWrap, imgEl, videoEl);
    } else if (data.image) {
      if (videoEl) { videoEl.pause(); videoEl.hidden = true; }
      imgEl.hidden = false;
      imgEl.onerror = function () {
        // Eigenes Bild kaputt (404 o.ä.) -> auf einen Fallback-Clip ausweichen
        // statt den ganzen Slot zu verstecken.
        imgEl.hidden = true;
        if (videoEl) klPlayFallbackVideo(videoEl);
        else imgWrap.hidden = true;
      };
      imgEl.src = data.image;
      imgWrap.hidden = false;
    } else if (videoEl) {
      imgEl.hidden = true;
      klPlayFallbackVideo(videoEl);
      imgWrap.hidden = false;
    } else {
      imgWrap.hidden = true;
    }
    // Karte (cards.json) nachladen und, falls vorhanden, og:image/Fallback-Clip
    // ersetzen (27.09.26). Async, weil cards.json ggf. noch nicht gecacht ist --
    // reqId-Check verhindert, dass eine spaete Antwort ein inzwischen geschlossenes
    // oder gewechseltes Overlay noch umschaltet (gleiches Muster wie klRelatedHtml unten).
    if (!cardNow && typeof window.klLoadCards === 'function' && typeof window.klCardFor === 'function') {
      window.klLoadCards().then(function () {
        if (!klOvOpen || reqId !== klOvReqId) return;
        var card = window.klCardFor(data);
        if (card && card.mp4) klShowCard(data, card, imgWrap, imgEl, videoEl);
      });
    }
    if (data.link) {
      // 25.09.26 (F2): direkt zum Verlag, wenn ki_news.py die Google-News-
      // Weiterleitung aufgeloest hat (link_verlag). data.link bleibt Schluessel
      // fuer Hash/Linien, nur das Sprungziel aendert sich.
      linkEl.href = data.link_verlag || data.link;
      // 29.09.26: Belegstrang der Story (belege.html), wenn eine story_id bekannt ist
      var belegEl = document.getElementById('kl-ov-belege');
      if (!belegEl) {
        belegEl = document.createElement('a');
        belegEl.id = 'kl-ov-belege';
        belegEl.className = linkEl.className;
        belegEl.style.marginLeft = '8px';
        belegEl.textContent = 'Belege und Quellen';
        linkEl.parentNode.insertBefore(belegEl, linkEl.nextSibling);
      }
      var sid = data.story_id || (window.__pxkStory && window.__pxkStory[data.link]) || '';
      // 29.10.26: Link der Meldung statt story_id. Die story_id ist nur die Platznummer
      // des Laufs: Ging zwischen Seitenaufruf und Klick ein neuer Lauf live, oeffnete
      // #story=s002 eine fremde Story (DeepSeek-Meldung -> Banken/Blackstone).
      belegEl.href = ROOT + 'belege.html#' + (data.link ? 'link=' + encodeURIComponent(data.link)
                                                       : 'story=' + encodeURIComponent(sid));
      belegEl.style.display = sid ? '' : 'none';
      linkEl.style.display = '';
    } else {
      linkEl.style.display = 'none';
    }
    // Scampy-6-Analyse (30.08., Daniels Wunsch) -- nur Top-5-Storys haben
    // `post.erklaerung`/`post.thread`, alle anderen Artikel zeigen nichts.
    var analyseEl = document.getElementById('kl-ov-analyse');
    var post = data.post;
    var thread = (post && post.thread) || [];
    if (post && (post.erklaerung || thread.length)) {
      var lead = post.erklaerung ? '<p>' + klEsc(post.erklaerung) + '</p>' : '';
      var list = thread.length
        ? '<ol>' + thread.map(function (t) { return '<li>' + klEsc(t) + '</li>'; }).join('') + '</ol>'
        : '';
      analyseEl.innerHTML = '<div class="kl-ov-analyse-label">Analyse</div>' + lead + list;
      analyseEl.hidden = false;
    } else {
      analyseEl.innerHTML = '';
      analyseEl.hidden = true;
    }
    klLinieRender(data);
    relatedEl.hidden = true;
    relatedEl.innerHTML = '';
    var personenEl = document.getElementById('kl-ov-personen');
    if (personenEl) { personenEl.hidden = true; personenEl.innerHTML = ''; }
    ov.style.display = 'flex';
    document.documentElement.style.overflow = 'hidden';
    klOvOpen = true;
    // 28.10.26 (Daniel): Beim ersten Oeffnen EIN History-Eintrag, damit die
    // Zurueck-Taste am Handy das Overlay schliesst statt die Seite zu verlassen.
    // Wechsel innerhalb des offenen Overlays und Direktlinks (#a= schon in der
    // Adresse) ersetzen nur, kein Sprung, die Adresszeile bleibt sofort teilbar.
    if (data.link && window.history && history.replaceState) {
      var ziel = '#a=' + window.klHashId(data.link);
      try {
        if (!warOffen && location.hash !== ziel && history.pushState) {
          history.pushState({ klOv: 1 }, '', ziel);
        } else {
          history.replaceState(history.state, '', ziel);
        }
      } catch (e) {}
    }
    try {
      klRelatedHtml(title + ' ' + summary).then(function (html) {
        if (!klOvOpen || reqId !== klOvReqId) return; // Overlay inzwischen zu/gewechselt
        if (html) { relatedEl.innerHTML = html; relatedEl.hidden = false; }
      });
      if (personenEl) klPersonenHtml(data, title + ' \n ' + summary).then(function (html) {
        if (!klOvOpen || reqId !== klOvReqId) return;
        if (html) { personenEl.innerHTML = html; personenEl.hidden = false; }
      });
    } catch (e) {}
  };
  window.klCloseArticle = function () {
    // Eigener History-Eintrag vorhanden: zurueckgehen, popstate schliesst dann.
    if (klOvOpen && window.history && history.state && history.state.klOv) {
      history.back();
      return;
    }
    klOvSchliessen();
  };
  window.addEventListener('popstate', function () {
    if (klOvOpen && !(history.state && history.state.klOv)) klOvSchliessen();
  });
  function klOvSchliessen() {
    var ov = document.getElementById('kl-ov');
    if (ov) ov.style.display = 'none';
    klCurrent = null;
    if (location.hash.indexOf('#a=') === 0 && window.history && history.replaceState) {
      try { history.replaceState(null, '', location.pathname + location.search); } catch (e) {}
    }
    var v = document.getElementById('kl-ov-video');
    if (v) v.pause(); // laeuft sonst im Hintergrund weiter (muted, aber unnoetig)
    document.documentElement.style.overflow = '';
    klOvOpen = false;
  }
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && klOvOpen) window.klCloseArticle(); });

  /* ── "Letztes Update" (30.08.) ─────────────────────────────────
     Auf jeder Seite an derselben Stelle in der Sidebar, statt nur auf
     Archiv.html -- Daniel wollte dieselbe Reihenfolge/Position ueberall,
     damit man schneller durchscrollen kann. Eigener Fetch (einmal pro
     Seitenaufruf, gecacht), damit auch Seiten ohne eigenen news.json-Abruf
     (stats.html, profil.html, artikel/*.html) den Stand zeigen koennen. */
  var klStandP = null;
  function klLoadStand() {
    if (!klStandP) {
      klStandP = fetch(ROOT + 'news.json?t=' + Date.now()).then(function (r) {
        if (!r.ok) throw new Error('http ' + r.status);
        return r.json();
      }).then(function (d) { return (d && d.stand) || null; }).catch(function () { return null; });
    }
    return klStandP;
  }

  /* ── Injection ──────────────────────────────────────────────── */
  function inject() {
    var old = document.getElementById('kl-nav');
    if (old) old.remove();
    var style = document.createElement('style');
    style.id = 'kl-css';
    style.textContent = CSS;
    document.head.appendChild(style);
    document.body.insertAdjacentHTML('afterbegin', chromeHtml());
    if (!document.getElementById('kl-ov')) document.body.insertAdjacentHTML('beforeend', overlayHtml());
    if (sidebarOpen && window.innerWidth >= 1024) {
      var s = document.getElementById('sidebar'),
          t = document.getElementById('sidebar-toggle'), i = document.getElementById('toggle-icon');
      if (s) s.classList.remove('collapsed');
      if (t) t.style.left = '240px';
      if (i) i.textContent = 'chevron_left';
    }
    leisteBeobachten();
    applyAll();
    klLoadStand().then(function (stand) {
      var el = document.getElementById('standLabel');
      if (el && stand) el.textContent = stand;
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') window.closeDrawer(); });
    var sb = document.getElementById('sidebar');
    if (sb) sb.addEventListener('click', function (e) { if (e.target.closest('a')) window.closeDrawer(); });
    window.addEventListener('resize', function () { if (window.innerWidth >= 1024) window.closeDrawer(); });
  }

  /* Sofort injizieren wenn <body> bereits existiert (Script steht direkt
     nach <body>) - kein Chrome-Flackern, keine Races mit Seiten-Scripts. */
  if (document.body) { inject(); }
  else if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', inject); }
  else { inject(); }
})();
