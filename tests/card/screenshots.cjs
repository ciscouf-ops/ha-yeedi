// Screenshots of the map card for the README (docs/card-*.png), with a fictional flat.
// Not a test. Run from the repository root, after `npm install @mdi/js` (icons):
//   node tests/card/screenshots.cjs [output folder, default docs]
// Needs the playwright package and Chromium, like run.cjs.
const fs = require('fs');
const os = require('os');
const path = require('path');
const { chromium } = require('playwright');
const mdi = require('@mdi/js');

const OUT = path.resolve(process.argv[2] || 'docs');
const CARD = path.resolve(__dirname, '../../custom_components/yeedi/www/yeedi-map-card.js');

// Every mdi:* icon the card names, as SVG paths (ha-icon is replaced below).
const ICONS = {};
for (const name of new Set(fs.readFileSync(CARD, 'utf8').match(/mdi:[a-z0-9-]+/g))) {
  const key = 'mdi' + name.slice(4).split('-').map((w) => w[0].toUpperCase() + w.slice(1)).join('');
  if (mdi[key]) ICONS[name] = mdi[key];
}

const rect = (x, y, w, h) => [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
// Ordered by id, as the integration sends them (the colours follow that order).
const ROOMS = [
  { id: 1, name: 'Living Room', outline: rect(0, 0, 5500, 3800) },
  { id: 2, name: 'Kitchen', outline: rect(5700, 0, 3100, 3800) },
  { id: 3, name: 'Corridor', outline: rect(0, 4000, 8800, 1300) },
  { id: 4, name: 'Bedroom', outline: rect(0, 5500, 3500, 3500) },
  { id: 5, name: 'Bathroom', outline: rect(3700, 5500, 2000, 2700) },
  { id: 6, name: 'Study', outline: rect(5900, 5500, 2900, 3500) },
];
const DOCK = { x: 8450, y: 4650, a: 180 };

// The robot's path: along the corridor, then strips across a room, one point every 200 mm
// (as the positions the robot reports would draw it).
function line(a, b) {
  const n = Math.max(1, Math.round(Math.hypot(b[0] - a[0], b[1] - a[1]) / 200));
  return Array.from({ length: n }, (_, i) => [a[0] + ((b[0] - a[0]) * (i + 1)) / n, a[1] + ((b[1] - a[1]) * (i + 1)) / n]);
}
function route(corners) {
  return corners.slice(1).reduce((pts, c, i) => pts.concat(line(corners[i], c)), [corners[0]]);
}
function strips(x0, x1, yTop, yEnd, step) {
  const corners = [];
  let right = true;
  for (let y = yTop; y >= yEnd; y -= step) {
    corners.push(right ? [x1, y] : [x0, y], right ? [x0, y] : [x1, y]);
    right = !right;
  }
  return corners;
}
const CLEANING_PATH = route([[8450, 4650], [5000, 4650], [5000, 3500], ...strips(350, 5000, 3500, 1550, 330)]);

const now = Date.now();
const ENTITIES = {
  'vacuum.robot_vacuum': { state: 'docked', attributes: { friendly_name: 'Robot vacuum' } },
  'sensor.robot_vacuum_battery': { state: '82', attributes: { device_class: 'battery', unit_of_measurement: '%' } },
  'select.robot_vacuum_suction': { key: 'suction', state: 'max', attributes: { options: ['normal', 'max', 'max_plus'] } },
  'select.robot_vacuum_water': { key: 'water_amount', state: 'low', attributes: { options: ['low', 'medium', 'high', 'ultrahigh'] } },
  'sensor.robot_vacuum_area': { key: 'stats_area', state: '18.4', attributes: { unit_of_measurement: 'm²', end: new Date(now - 2 * 3600e3).toISOString() } },
  'sensor.robot_vacuum_time': { key: 'stats_time', state: '32', attributes: { unit_of_measurement: 'min', end: new Date(now - 2 * 3600e3).toISOString() } },
};
const LABELS = { normal: 'Standard', max: 'Max', max_plus: 'Max+', low: 'Low', medium: 'Medium', high: 'High', ultrahigh: 'Ultra high' };

// Floor, walls and a carpet of the fictional flat, as the integration sends them
// (floor_plan of room_rebuild.py; made once with a script, like the rooms above).
const FLOOR = require('./floor.json');

const map = (extra) => ({
  map_id: '1', rooms: ROOMS, dock: DOCK, robot: { ...DOCK }, no_mop: [], walls: [], trace: [],
  state: 'docked', history: [], image: FLOOR, image_key: FLOOR.key, ...extra,
});

const SCENES = {
  // During a cleaning: trace, Pause and Dock, where the robot is and when it ends.
  'card-cleaning': {
    state: 'cleaning',
    data: map({
      state: 'cleaning',
      robot: { x: CLEANING_PATH.at(-1)[0], y: CLEANING_PATH.at(-1)[1], a: 0 },
      trace: CLEANING_PATH,
      progress: { room_id: 1, room: 'Living Room', remaining_minutes: 14, end: now / 1000 + 840, progress: 55, planned: [1, 2] },
      job: { kind: 'spotArea', rooms: [1, 2], zones: [], paused: false },
    }),
  },
  // Two rooms picked, in the order they will be cleaned.
  'card-rooms': { pick: [4, 3], data: map() },
  // Paused on its job (two rooms): Resume or Stop, the rooms of the job on the map.
  'card-paused': {
    state: 'paused',
    data: map({
      state: 'paused', robot: { x: 4500, y: 900, a: 90 },
      job: { kind: 'spotArea', rooms: [1, 2], zones: [], paused: true },
    }),
  },
  // Zone mode: a rectangle drawn, with a no-mop zone and a virtual wall set in the app.
  'card-zone': {
    zone: { x1: 1200, y1: 2500, x2: 3400, y2: 4500 },
    data: map({
      no_mop: [{ id: 1, points: rect(3900, 150, 1500, 1200) }],
      walls: [{ id: 2, points: [[5800, 3950], [5800, 5400]] }],
    }),
  },
  'card-dark': { dark: true, pick: [4, 3], data: map() },
  'card-compact': {
    pick: [4, 3], data: map(),
    show: { trace: false, zone: false, suction: false, water: false, station: false, footer: false },
  },
  'card-no-map': { pick: [4, 3], data: map(), show: { map: false, footer: false } },
};

function page(scene) {
  const dark = !!scene.dark;
  const vars = dark
    ? '--primary-color:#03a9f4;--primary-text-color:#e1e1e1;--secondary-text-color:#9b9b9b;--card-background-color:#111111;--divider-color:#2b2b2b;'
    : '--primary-color:#03a9f4;--primary-text-color:#212121;--secondary-text-color:#727272;--card-background-color:#f2f3f5;--divider-color:#e0e0e0;';
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  :root{${vars}color-scheme:${dark ? 'dark' : 'light'}}
  body{margin:0;width:420px;font-family:Roboto,sans-serif;background:var(--card-background-color)}
  ha-card{display:block;background:var(--card-background-color);color:var(--primary-text-color)}
</style><script>
  const ICONS = ${JSON.stringify(ICONS)};
  customElements.define('ha-card', class extends HTMLElement {});
  customElements.define('ha-form', class extends HTMLElement {});
  customElements.define('ha-icon', class extends HTMLElement {
    static get observedAttributes() { return ['icon']; }
    connectedCallback() { this.draw(); }
    attributeChangedCallback() { this.draw(); }
    draw() {
      if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
      const d = ICONS[this.getAttribute('icon')] || '';
      this.shadowRoot.innerHTML = '<style>:host{display:inline-flex;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px)}svg{width:100%;height:100%;fill:currentColor}</style>'
        + '<svg viewBox="0 0 24 24"><path d="' + d + '"/></svg>';
    }
  });
</script><script src="file://${CARD}"></script></head><body><div id="c"></div></body></html>`;
}

(async () => {
  const browser = await chromium.launch();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'yeedi-shots-'));
  fs.mkdirSync(OUT, { recursive: true });
  for (const [name, scene] of Object.entries(SCENES)) {
    const file = path.join(dir, `${name}.html`);
    fs.writeFileSync(file, page(scene));
    const tab = await browser.newPage({ viewport: { width: 420, height: 900 }, deviceScaleFactor: 2 });
    const errors = [];
    tab.on('pageerror', (e) => errors.push(e.message));
    await tab.goto('file://' + file);
    await tab.evaluate(([entities, labels, scene]) => {
      const states = {}, registry = {};
      for (const [id, e] of Object.entries(entities)) {
        registry[id] = { entity_id: id, device_id: 'd1', platform: 'yeedi', translation_key: e.key };
        states[id] = { entity_id: id, state: e.state, attributes: e.attributes || {}, last_changed: new Date().toISOString() };
      }
      if (scene.state) states['vacuum.robot_vacuum'].state = scene.state;
      const hass = {
        states, entities: registry, locale: { language: 'en' }, language: 'en',
        formatEntityState: (st, v) => labels[v ?? st.state] || (v ?? st.state),
        callService: () => {}, callWS: async () => ({}),
        connection: { subscribeMessage: async (cb) => { cb(scene.data); return () => {}; } },
      };
      const card = document.createElement('yeedi-map-card');
      card.setConfig({ entity: 'vacuum.robot_vacuum', ...(scene.show ? { show: scene.show } : {}) });
      document.getElementById('c').appendChild(card);
      card.hass = hass;
    }, [ENTITIES, LABELS, scene]);
    await tab.waitForTimeout(150);
    for (const id of scene.pick || []) {
      await tab.evaluate((i) => {
        const root = document.querySelector('yeedi-map-card').shadowRoot;
        const el = root.querySelector(`path.room[data-room="${i}"]`) || root.querySelector(`[data-room="${i}"]`);
        el.dispatchEvent(new MouseEvent('click', { bubbles: true, composed: true }));
      }, id);
      await tab.waitForTimeout(40);
    }
    if (scene.zone) {
      await tab.evaluate((z) => {
        const card = document.querySelector('yeedi-map-card');
        card._zoneMode = true; card._zone = z; card._render();
      }, scene.zone);
    }
    await tab.waitForTimeout(150);
    if (errors.length) throw new Error(`${name}: ${errors.join('; ')}`);
    await (await tab.$('yeedi-map-card')).screenshot({ path: path.join(OUT, `${name}.png`) });
    console.log('wrote', path.join(OUT, `${name}.png`));
    await tab.close();
  }
  await browser.close();
  fs.rmSync(dir, { recursive: true, force: true });
})();
