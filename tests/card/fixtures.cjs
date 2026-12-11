// Five robots as the card sees them: the yeedi vac max (rooms, water levels), the vac
// station (auto-empty, cleaning some rooms), the M16 Infinity (water flow number,
// mop-washing station), the M12 Pro+ (same base, tanks fine, dust bag and mop pad
// consumables) and the yeedi 2 hybrid (no room outlines, rooms as buttons).
const sq = (x, y, w, h) => [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
const ROOMS = [
  { id: 1, name: 'Living Room', outline: sq(0, 0, 5000, 4000) },
  { id: 2, name: 'Kitchen', outline: sq(5000, 0, 3000, 4000) },
  { id: 3, name: 'Bedroom', outline: sq(0, 4000, 4000, 3000) },
];
const base = (state, extra) => ({
  'vacuum.robot': { state, attributes: { friendly_name: 'Robot', fan_speed_list: ['quiet', 'normal', 'max'] } },
  'sensor.robot_battery': { state: '80', attributes: { device_class: 'battery' } },
  'select.robot_suction': { key: 'suction', state: 'normal', attributes: { options: ['quiet', 'normal', 'max', 'max_plus'] } },
  'sensor.robot_area': { key: 'stats_area', state: '23', attributes: { unit_of_measurement: 'm²' } },
  'sensor.robot_time': { key: 'stats_time', state: '31', attributes: { unit_of_measurement: 'min' } },
  ...extra,
});
const map = (extra) => ({ map_id: '1', rooms: ROOMS, robot: { x: 1000, y: 1000, a: 0 }, dock: { x: 7500, y: 500, a: 90 },
  no_mop: [], walls: [], trace: [], state: 'docked', history: [], ...extra });

module.exports = {
  vac_max: {
    entities: base('docked', {
      'select.robot_water': { key: 'water_amount', state: 'low', attributes: { options: ['low', 'medium', 'high', 'ultrahigh'] } },
    }),
    data: map(),
  },
  // The same robot just after it refused to start (dustbin not in place).
  vac_max_refused: {
    entities: (() => { const e = base('docked', {}); e['vacuum.robot'].attributes.start_refused = { problem: 'no_dustbin', code: 110, at: new Date().toISOString() }; return e; })(),
    data: map(),
  },
  // The same robot with the floor and walls of its map (a 2 x 2 picture: floor,
  // wall / carpet, nothing), as the websocket command sends them once.
  vac_max_floor: {
    entities: base('docked', {
      'select.robot_water': { key: 'water_amount', state: 'low', attributes: { options: ['low', 'medium', 'high', 'ultrahigh'] } },
    }),
    data: map({ image_key: 'k1', image: { x: 0, y: 4000, w: 2, h: 2, px: 50, rle: Buffer.from([1, 1, 2, 1, 3, 1, 0, 1]).toString('base64'), key: 'k1' } }),
  },
  vac_station: {
    entities: base('cleaning', {
      'button.robot_empty': { key: 'station_empty_dustbin', state: 'unknown' },
    }),
    data: map({ state: 'cleaning', trace: [[1000, 1000], [3000, 1000], [3000, 2000]],
      progress: { room_id: 2, room: 'Kitchen', remaining_minutes: 9, end: Date.now() / 1000 + 540, progress: 40, planned: [2, 1, 3] } }),
  },
  m16: {
    entities: base('docked', {
      'number.robot_water': { key: 'water_amount', state: '30', attributes: { min: 0, max: 50, step: 1 } },
      'binary_sensor.robot_clean': { key: 'clean_water_empty', state: 'on' },
      'binary_sensor.robot_dirty': { key: 'dirty_water_full', state: 'off' },
      'button.robot_empty': { key: 'station_empty_dustbin', state: 'unknown' },
      'button.robot_wash': { key: 'station_wash_mop', state: 'unknown' },
      'button.robot_dry': { key: 'station_dry_mop', state: 'unknown' },
    }),
    data: map({ history: [{ end: Date.now() / 1000 - 3600, minutes: 42, area: 35.5, rooms: ['Kitchen'], result: 'finished' }] }),
  },
  m12_pro_plus: {
    entities: base('docked', {
      'number.robot_water': { key: 'water_amount', state: '20', attributes: { min: 0, max: 50, step: 1 } },
      'binary_sensor.robot_clean': { key: 'clean_water_empty', state: 'off' },
      'binary_sensor.robot_dirty': { key: 'dirty_water_full', state: 'off' },
      'button.robot_empty': { key: 'station_empty_dustbin', state: 'unknown' },
      'button.robot_wash': { key: 'station_wash_mop', state: 'unknown' },
      'button.robot_dry': { key: 'station_dry_mop', state: 'unknown' },
      'sensor.robot_dust_bag': { key: 'lifespan_dust_bag', state: '100', attributes: { unit_of_measurement: '%' } },
      'sensor.robot_mop_pad': { key: 'lifespan_round_mop', state: '80', attributes: { unit_of_measurement: '%' } },
    }),
    data: map(),
  },
  // Mop plate not on the robot: the water setting is dimmed.
  vac_max_no_mop: {
    entities: base('docked', {
      'select.robot_water': { key: 'water_amount', state: 'low', attributes: { options: ['low', 'medium', 'high', 'ultrahigh'] } },
      'binary_sensor.robot_mop': { key: 'water_mop_attached', state: 'off' },
    }),
    data: map(),
  },
  // Paused on a job of two rooms that the robot reports (issue #9).
  vac2_paused: {
    entities: base('paused', {}),
    data: map({ state: 'paused', job: { kind: 'spotArea', rooms: [1, 3], zones: [], paused: true } }),
  },
  // Sent back to its dock in the middle of a job: docked, the job still paused.
  vac2_docked_paused: {
    entities: base('docked', {}),
    data: map({ state: 'docked', job: { kind: 'spotArea', rooms: [1, 3], zones: [], paused: true } }),
  },
  // The same, paused 7 hours ago: the card still offers Resume and stop.
  vac2_docked_old_pause: {
    entities: base('docked', {}),
    data: map({ state: 'docked', job: { kind: 'spotArea', rooms: [1, 3], zones: [], paused: true, paused_since: Date.now() / 1000 - 7 * 3600 } }),
  },
  hybrid: {
    entities: base('docked', {}),
    data: map({ rooms: ROOMS.map((r) => ({ ...r, outline: [] })) }),
  },
};
