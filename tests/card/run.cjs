// Map card tests: node tests/card/run.cjs (needs the playwright package and Chromium).
const path = require('path');
const { chromium } = require('playwright');
const FIXTURES = require('./fixtures.cjs');

const PAGE = 'file://' + path.join(__dirname, 'harness.html');
let failed = 0;

async function open(browser, fixture, config) {
  const page = await browser.newPage({ viewport: { width: 460, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.addInitScript(([f, c]) => { window.FIXTURE = f; window.CONFIG = c; }, [FIXTURES[fixture], config || {}]);
  await page.goto(PAGE);
  await page.waitForTimeout(150);
  return { page, errors };
}

const root = (page, sel) => page.evaluate((s) => {
  const c = document.querySelector('yeedi-map-card');
  return [...c.shadowRoot.querySelectorAll(s)].length;
}, sel);

async function test(name, fn) {
  try { await fn(); console.log('ok  ', name); } catch (e) { failed++; console.log('FAIL', name, '-', e.message); }
}
const norm = (v) => JSON.stringify(v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v);
function eq(a, b, what) { if (norm(a) !== norm(b)) throw new Error(`${what}: ${norm(a)} != ${norm(b)}`); }

(async () => {
  const browser = await chromium.launch();

  await test('every robot renders without error', async () => {
    for (const f of Object.keys(FIXTURES)) {
      const { page, errors } = await open(browser, f);
      eq(errors, [], `${f} errors`);
      eq(await root(page, 'ha-card'), 1, `${f} card`);
      await page.close();
    }
  });

  await test('vac max: map with 3 rooms, water levels', async () => {
    const { page } = await open(browser, 'vac_max');
    eq(await root(page, 'path.room'), 3, 'rooms');
    eq(await root(page, '.wrange'), 0, 'no slider');
    await page.close();
  });

  await test('vac max: tapping rooms numbers them, Clean sends them in order', async () => {
    const { page } = await open(browser, 'vac_max');
    for (const id of [2, 1]) {
      await page.evaluate((i) => document.querySelector('yeedi-map-card').shadowRoot.querySelector(`path.room[data-room="${i}"]`).dispatchEvent(new MouseEvent('click', { bubbles: true, composed: true })), id);
      await page.waitForTimeout(30);
    }
    eq(await root(page, 'circle.badge'), 2, 'badges');
    await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('[data-act="clean"]').click());
    const calls = await page.evaluate(() => window.calls);
    const rooms = calls.find((c) => c[2] && c[2].params && c[2].params.rooms);
    eq(rooms && rooms[2].params.rooms, '2,1', 'rooms sent');
    await page.close();
  });

  await test('x2: picked rooms cleaned twice, back to once after', async () => {
    const { page } = await open(browser, 'vac_max');
    const click = (sel) => page.evaluate((q) => document.querySelector('yeedi-map-card').shadowRoot.querySelector(q).dispatchEvent(new MouseEvent('click', { bubbles: true, composed: true })), sel);
    eq(await root(page, '[data-act="passes"]'), 0, 'no x2 without a pick');
    await click('path.room[data-room="2"]');
    await page.waitForTimeout(30);
    eq(await root(page, '[data-act="passes"]'), 1, 'x2 with a pick');
    await click('[data-act="passes"]');
    await page.waitForTimeout(30);
    eq(await root(page, '[data-act="passes"].on'), 1, 'x2 on');
    await click('[data-act="clean"]');
    const calls = await page.evaluate(() => window.calls);
    const sent = calls.find((c) => c[2] && c[2].params && c[2].params.rooms);
    eq(sent && sent[2].params.cleanings, 2, 'two passes sent');
    await page.close();
  });

  await test('mop not attached: water dimmed, with a note; attached: as usual', async () => {
    const off = (await open(browser, 'vac_max_no_mop')).page;
    eq(await root(off, '.mopoff .row'), 1, 'water dimmed');
    eq(await root(off, '.mopnote'), 1, 'note');
    await off.close();
    const on = (await open(browser, 'vac_max')).page;
    eq(await root(on, '.mopoff'), 0, 'not dimmed without the sensor');
    await on.close();
  });

  await test('after Clean, the button stays grey until the robot cleans', async () => {
    const { page } = await open(browser, 'vac_max');
    const setState = (v) => page.evaluate((state) => {
      const card = document.querySelector('yeedi-map-card');
      const states = { ...window.hass.states, 'vacuum.robot': { ...window.hass.states['vacuum.robot'], state } };
      window.hass = { ...window.hass, states };
      card.hass = window.hass;
    }, v);
    await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('[data-act="clean"]').click());
    await page.waitForTimeout(30);
    eq(await root(page, '.btn.main.pending[disabled]'), 1, 'grey at once');
    eq(await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('.btn.main.pending').textContent.trim()), 'Starting…', 'says it is starting');
    await setState('idle'); // leaving the dock: not there yet
    await page.waitForTimeout(30);
    eq(await root(page, '.btn.main.pending'), 1, 'still grey when idle');
    await setState('cleaning');
    await page.waitForTimeout(30);
    eq(await root(page, '.btn.main.pending'), 0, 'not grey once cleaning');
    eq(await root(page, '[data-act="pause"]'), 1, 'pause');
    await page.close();
  });

  await test('vac station cleaning rooms: order badges of the plan', async () => {
    const { page } = await open(browser, 'vac_station');
    eq(await root(page, 'circle.badge'), 3, 'badges');
    eq(await root(page, 'circle.badge.job'), 2, 'rooms to come');
    eq(await root(page, 'path.band'), 1, 'trace');
    await page.close();
  });

  await test('paused: the robot\'s job, Resume and Stop; picked rooms start a new job', async () => {
    const stopPage = (await open(browser, 'vac2_paused')).page;
    await stopPage.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('[data-act="stop"]').click());
    eq((await stopPage.evaluate(() => window.calls)).some((c) => c[1] === 'stop'), true, 'stop sent');
    await stopPage.close();
    const { page } = await open(browser, 'vac2_paused');
    eq(await root(page, 'path.selring'), 2, 'rooms of the paused job');
    eq(await root(page, 'circle.badge.job'), 2, 'order of the paused job');
    eq(await root(page, '[data-act="resume"]'), 1, 'resume');
    eq(await root(page, '[data-act="stop"]'), 1, 'stop');
    await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('path.room[data-room="2"]').dispatchEvent(new MouseEvent('click', { bubbles: true, composed: true })));
    await page.waitForTimeout(30);
    eq(await root(page, '[data-act="resume"]'), 0, 'no resume once rooms are picked');
    eq(await root(page, '[data-act="stop"]'), 0, 'no stop once rooms are picked');
    eq(await root(page, 'circle.badge.job'), 0, 'only the pick is shown');
    eq(await root(page, 'path.selring'), 1, 'ring of the pick');
    await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('[data-act="clean"]').click());
    const calls = await page.evaluate(() => window.calls);
    const rooms = calls.find((c) => c[2] && c[2].params && c[2].params.rooms);
    eq(rooms && rooms[2].params.rooms, '2', 'new rooms sent');
    await page.close();
  });

  await test('docked with a paused job: Resume and stop, the state says so', async () => {
    const { page } = await open(browser, 'vac2_docked_paused');
    eq(await root(page, '.split [data-act="resume"]'), 1, 'resume');
    eq(await root(page, '.split [data-act="stop"]'), 1, 'stop joined to resume');
    eq(await root(page, 'path.selring'), 2, 'rooms of the paused job');
    const head = await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('ha-card').textContent);
    eq(/Docked \(paused\)/.test(head), true, 'state text');
    await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('[data-act="resume"]').click());
    eq((await page.evaluate(() => window.calls)).some((c) => c[1] === 'send_command' && c[2].command === 'resume'), true, 'an explicit resume');
    await page.close();
  });

  await test('M16: water slider, tank alert, station row', async () => {
    const { page } = await open(browser, 'm16');
    eq(await root(page, '.wrange'), 1, 'slider');
    eq(await root(page, '.tanks > *'), 1, 'one tank alert');
    eq(await root(page, '[data-station]'), 3, 'station buttons');
    await page.evaluate(() => {
      const r = document.querySelector('yeedi-map-card').shadowRoot.querySelector('.wrange');
      r.value = 37;
      r.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });
    const calls = await page.evaluate(() => window.calls);
    eq(calls.at(-1), ['number', 'set_value', { entity_id: 'number.robot_water', value: 37 }], 'water call');
    await page.close();
  });

  await test('M16: history only when asked', async () => {
    let { page } = await open(browser, 'm16');
    eq(await root(page, '.hist'), 0, 'hidden by default');
    await page.close();
    ({ page } = await open(browser, 'm16', { show: { history: true } }));
    eq(await root(page, '.hrow'), 1, 'one cleaning');
    await page.close();
  });

  await test('battery: percentage next to the icon, hidden with show.battery_percent', async () => {
    let { page } = await open(browser, 'vac_max');
    eq(await root(page, '.status .bat'), 1, 'icon');
    eq(await root(page, '.status .pct'), 1, 'percentage');
    await page.close();
    ({ page } = await open(browser, 'vac_max', { show: { battery_percent: false } }));
    eq(await root(page, '.status .bat'), 1, 'icon still there');
    eq(await root(page, '.status .pct'), 0, 'no percentage');
    await page.close();
  });

  await test('empty map: says the map comes with the first cleaning, only before one', async () => {
    const F = require('./fixtures.cjs');
    const empty = { ...F.vac_max, data: { ...F.vac_max.data, rooms: [], dock: null, robot: null } };
    FIXTURES._empty = empty;
    let { page } = await open(browser, '_empty');
    eq(await root(page, '.msg .hint'), 1, 'hint before any cleaning');
    await page.close();
    FIXTURES._empty = { ...empty, data: { ...empty.data, history: [{ end: Date.now() / 1000, minutes: 5, area: 3, rooms: [], result: 'stopped' }] } };
    ({ page } = await open(browser, '_empty'));
    eq(await root(page, '.msg .hint'), 0, 'no hint once a cleaning is recorded');
    await page.close();
    delete FIXTURES._empty;
  });

  await test('last cleaning: minutes, hours, yesterday, days, weeks, months', async () => {
    const { page } = await open(browser, 'vac_max');
    const got = await page.evaluate(() => {
      const C = customElements.get('yeedi-map-card');
      const now = new Date(2026, 11, 4, 12, 20).getTime();
      const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime();
      const f = (t, lang) => C._ago(t, now, lang);
      return [
        f(now - 5 * 60000, 'fr'), f(at(4, 8, 10), 'fr'), f(at(3, 23, 50), 'fr'), f(at(2, 20, 0), 'fr'),
        f(at(1, 9, 0), 'fr'), f(at(25, 9, 0) - 30 * 86400000, 'fr'), f(new Date(2026, 9, 1).getTime(), 'fr'),
        f(at(2, 20, 0), 'en'),
      ];
    });
    eq(got, ['il y a 5 minutes', 'il y a 4 heures', 'hier', 'il y a 2 jours', 'il y a 3 jours',
      'il y a 1 semaine', 'il y a 2 mois', '2 days ago'], 'wording');
    await page.close();
  });

  await test('M12 Pro+: slider, station row, no tank alert', async () => {
    const { page, errors } = await open(browser, 'm12_pro_plus');
    eq(errors, [], 'errors');
    eq(await root(page, '.wrange'), 1, 'slider');
    eq(await root(page, '.tanks > *'), 0, 'no tank alert');
    eq(await root(page, '[data-station]'), 3, 'station buttons');
    await page.close();
  });

  await test('hybrid: no outlines, rooms as buttons', async () => {
    const { page } = await open(browser, 'hybrid');
    eq(await root(page, 'path.room'), 0, 'no room shapes');
    eq(await root(page, 'button.chip'), 3, 'room buttons');
    await page.close();
  });

  await test('docked with a job paused long ago: still Resume and stop, the person chooses', async () => {
    const old = (await open(browser, 'vac2_docked_old_pause')).page;
    eq(await root(old, '.split [data-act="resume"]'), 1, 'resume, also after 6 hours');
    eq(await root(old, '.split [data-act="stop"]'), 1, 'stop joined to resume');
    eq(await root(old, 'path.selring'), 2, 'rooms of the paused job');
    await old.close();
  });

  await test('a start the robot refused shows why', async () => {
    const none = await open(browser, 'vac_max');
    eq(await root(none.page, '.refused'), 0, 'nothing when nothing was refused');
    await none.page.close();
    const { page, errors } = await open(browser, 'vac_max_refused');
    eq(await root(page, '.refused'), 1, 'reason shown');
    const txt = await page.evaluate(() => document.querySelector('yeedi-map-card').shadowRoot.querySelector('.refused').textContent);
    eq(/no dustbin/i.test(txt), true, 'problem in words: ' + txt);
    eq(errors, [], 'no page error');
    await page.close();
  });

  await test('show: parts can be hidden', async () => {
    const { page } = await open(browser, 'vac_max', { show: { map: false, name: false, suction: false } });
    eq(await root(page, 'svg.plan'), 0, 'no map');
    eq(await root(page, '.title'), 0, 'no name');
    eq(await root(page, '.nomap button.chip'), 3, 'rooms as buttons');
    await page.close();
  });

  await test('floor and walls of the robot map behind the rooms', async () => {
    const none = await open(browser, 'vac_max');
    eq(await root(none.page, 'svg.plan image.floor'), 0, 'no picture, no background');
    await none.page.close();
    const { page, errors } = await open(browser, 'vac_max_floor');
    eq(await root(page, 'svg.plan image.floor'), 1, 'picture drawn');
    const got = await page.evaluate(() => {
      const im = document.querySelector('yeedi-map-card').shadowRoot.querySelector('image.floor');
      return { size: [im.getAttribute('width'), im.getAttribute('height')], png: im.getAttribute('href').startsWith('data:image/png'), first: [...im.parentNode.children].indexOf(im) };
    });
    eq(got, { size: ['100', '100'], png: true, first: 0 }, 'two pixels of 5 cm, under the rooms');
    eq(errors, [], 'no page error');
    await page.close();
    const hidden = await open(browser, 'vac_max_floor', { show: { floor: false } });
    eq(await root(hidden.page, 'svg.plan image.floor'), 0, 'hidden with show.floor');
    await hidden.page.close();
  });

  await test('partial updates: the rooms are kept, the trace grows', async () => {
    const { page, errors } = await open(browser, 'vac_station');
    eq(await page.evaluate(() => window.subscribed.partial), true, 'asks for partial updates');
    const trace = () => page.evaluate(() => document.querySelector('yeedi-map-card')._data.trace.length);
    const push = (extra) => page.evaluate((e) => {
      const { rooms, walls, no_mop, trace, ...rest } = window.FIXTURE.data;
      window.push({ ...rest, ...e });
    }, extra);
    eq(await trace(), 3, 'trace at first');
    await push({ trace_add: [[4000, 2000]], robot: { x: 4000, y: 2000, a: 0 } });
    await page.waitForTimeout(50);
    eq(await root(page, 'path.room'), 3, 'rooms kept');
    eq(await trace(), 4, 'new point added');
    await push({});
    await page.waitForTimeout(50);
    eq(await trace(), 4, 'nothing new');
    eq(await root(page, 'path.room'), 3, 'rooms still there');
    await push({ trace: [[0, 0], [100, 0]] });
    await page.waitForTimeout(50);
    eq(await trace(), 2, 'a trace that starts again replaces the old one');
    await push({ rooms: [{ id: 1, name: 'Living Room', outline: [[0, 0], [5000, 0], [5000, 4000], [0, 4000]] }] });
    await page.waitForTimeout(50);
    eq(await root(page, 'path.room'), 1, 'new rooms replace the old ones');
    eq(errors, [], 'errors');
    await page.close();
  });

  await test('cleaning: a full render does not make the robot jump ahead', async () => {
    const { page, errors } = await open(browser, 'vac_station');
    const x = () => page.evaluate(() => {
      const g = document.querySelector('yeedi-map-card').shadowRoot.querySelector('.robotg');
      return new DOMMatrix(getComputedStyle(g).transform).m41;
    });
    const move = (dx) => page.evaluate((d) => {
      const data = { ...window.FIXTURE.data, robot: { ...window.FIXTURE.data.robot, x: window.FIXTURE.data.robot.x + d } };
      window.push(data);
    }, dx);
    const start = await x();
    await move(1500); // a new position: the robot glides there
    await page.waitForTimeout(300);
    const gliding = await x();
    if (!(gliding > start && gliding < start + 1400)) throw new Error(`not gliding: ${start} -> ${gliding}`);
    // A sensor of the robot changes: the whole card is drawn again.
    await page.evaluate(() => {
      const card = document.querySelector('yeedi-map-card');
      const st = window.hass.states['vacuum.robot'];
      window.hass = { ...window.hass, states: { ...window.hass.states, 'vacuum.robot': { ...st, last_updated: 'later' } } };
      card.hass = window.hass;
    });
    const after = await x();
    if (Math.abs(after - gliding) > 300) throw new Error(`jumped: ${gliding} -> ${after} (target ${start + 1500})`);
    await page.waitForTimeout(3500);
    const end = await x();
    if (Math.abs(end - (start + 1500)) > 5) throw new Error(`did not arrive: ${end} != ${start + 1500}`);
    // Positions one second apart: the glide gets shorter than the fixed 2.5 s.
    for (let i = 1; i <= 4; i++) { await move(1500 + i * 200); await page.waitForTimeout(1000); }
    const dur = await page.evaluate(() => parseFloat(document.querySelector('yeedi-map-card').shadowRoot.querySelector('.robotg').style.transitionDuration));
    if (!(dur > 0.8 && dur < 2)) throw new Error(`glide of ${dur}s for a position every second`);
    // The line that shows where the robot points turns there, by the shortest way.
    const tip = () => page.evaluate(() => {
      const l = document.querySelector('yeedi-map-card').shadowRoot.querySelector('.heading');
      const m = new DOMMatrix(getComputedStyle(l).transform);
      return Math.round(Math.atan2(m.b, m.a) * 180 / Math.PI);
    });
    const point = (a) => page.evaluate((angle) => {
      window.FIXTURE.data = { ...window.FIXTURE.data, robot: { ...window.FIXTURE.data.robot, a: angle } };
      window.push({ ...window.FIXTURE.data, robot: { ...window.FIXTURE.data.robot, x: window.FIXTURE.data.robot.x + 2300 } });
    }, a);
    await point(170); await page.waitForTimeout(2500);
    eq(await tip(), -170, 'points where the robot does');
    await point(-170); await page.waitForTimeout(350);
    const mid = await tip(); // through 180, not back through 0
    if (!(mid < -170 || mid > 170)) throw new Error(`turned the long way: ${mid}`);
    await page.waitForTimeout(2500);
    eq(await tip(), 170, 'arrived');
    eq(errors, [], 'errors');
    await page.close();
  });

  await test('editor writes only the changed parts', async () => {
    const { page } = await open(browser, 'vac_max');
    const got = await page.evaluate(() => {
      const ed = document.createElement('yeedi-map-card-editor');
      let out = null;
      ed.addEventListener('config-changed', (e) => { out = e.detail.config; });
      ed.setConfig({ entity: 'vacuum.robot', controls: false });
      ed.hass = window.hass;
      const d = ed.querySelector('ha-form').data;
      ed._changed({ ...d, show: { ...d.show, buttons: true, trace: false, history: true } });
      return out;
    });
    eq(got.show, { zone: false, suction: false, water: false, station: false, footer: false, trace: false, history: true }, 'show');
    eq('controls' in got, false, 'controls replaced');
    await page.close();
  });

  await browser.close();
  if (failed) { console.log(`${failed} failed`); process.exit(1); }
  console.log('all passed');
})();
