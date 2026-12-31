# Changelog

## 0.2.17 (in progress)

### Rooms and Home Assistant areas
- **Rooms changed in the yeedi app: Home Assistant asks to map them again.** When the robot reports other rooms than the ones associated with areas (a room split, merged or added, a new map), Settings > Repairs shows Home Assistant's notice, which opens its dialog to associate them. As in the Ecovacs integration.
- **The rooms of the other maps stay associated with their areas.** The robot reports the rooms of its current map only: the rooms of its other maps are still listed, as last associated, unless the robot lists its maps and that map is gone. The yeedi models that answer `getMapInfo_V2` give their current map only: there, the rooms of the other maps always stay.
- **The rooms of another map are left out of a cleaning**, with a warning in the log; when they all are, the action says to switch the robot to that map first. Before, the robot got their room numbers, which on its current map are other rooms.
- **Room names of the right map.** With rooms of several maps associated with areas, room 1 of a map no longer takes the area name of room 1 of another map.

### Account without robot (#12)
- **Said in the setup form**, as a local server already was: a yeedi account that lists no robot gets an error at once, with what to check (the robot in the yeedi app with this account, the country chosen in the app). Also after the e-mail verification code.
- **A notice in Settings > Repairs** for an entry already set up, until the robot shows up.
- **The diagnostics say what the two robot lists of the account answered**: how many robots and which models, or the status of an answer with no list, which deebot-client only logs at the info level.

### Diagnostics
- **The deebot-client that runs**: Home Assistant may ship a newer one than the manifest asks for.
- **What the map answers are made of** (which fields, how many rooms, no data at all), without a coordinate, a room name or a piece of the map.

### End of a cleaning on the yeedi vac station (#16, #17)
- **No more "Could not parse reportStats" (`KeyError: 'cid'`).** The vac station (class `mnx7f4`, firmware 1.2.9) gives no cleaning id in the report it sends at the end of a cleaning, and deebot-client dropped the report: the start time of the cleaning is used as its id.
- **No more "Could not parse getMinorMap" and "getMapSubSet" after a cleaning.** The same robot pushes them with an empty body: they are left aside.

### Consumables of the yeedi vac station (#18)
- **No more "Could not parse getLifeSpan" (`wbHeap do not support`).** The vac station (class `mnx7f4`, firmware 1.2.9) pushes a refusal (code 20003) for a consumable it does not have: it is left aside, and the main brush, filter and side brush are read as before.
- **Also when the robot pushes these messages as `on...`.** `onMinorMap`, `onMapSubSet` and `onLifeSpan` went to deebot-client's own readers, past the ones of ha-yeedi, and were still logged as errors.
- **And as `report...`.** The vac station ends a cleaning with an empty `reportMinorMap_V2` and `reportMapSubSet_V2` (seen in its diagnostics), which still went past the readers of ha-yeedi.

### Less traffic
- **The map card gets only what changed.** The map is sent again at every position while the robot cleans: the room outlines, walls and no-mop zones now go only when they change, and the trace as its new points. A card of an older version, still in a browser's cache, keeps getting the whole map.
- **No position requests when the robot pushes its position**, as most models do while they move: the integration asked every 3 s on top of it.

## 0.2.16

### yeedi M12 Pro Gen2 (#13)
- **Known model**, class `8a5jkt`, on the M16 Infinity base (DEEBOT T90 Omni): tested by a user on firmware 1.13.0, every setting of the app works. It no longer starts in experimental mode.

### yeedi cube (#15)
- **Room names of the yeedi cube.** The cube leaves `getMapSet` unanswered and pushes `onMapSet_V2` like the recent DEEBOTs: its room list only comes with `getMapSet_V2`, while its outlines arrive with `onMapInfo_V2` as on the other yeedi. It answers with 9 fields per room, a form deebot-client does not know (it knows 10 to 12, and otherwise asks for each room with `getMapSubSet`, which fails): ha-yeedi reads it, with the name given in the app, or the name of the room's type (bathroom, kitchen...) for a room without one. Only the cube changes; the vac 2 pro pushes `onMapSet_V2` too but answers `getMapSet` (#9).
- **Room cleaning on the yeedi cube.** The cube answered "ok" to the room command and stayed on its dock. Its app sends `clean_V2` with `{"type": "spotArea", "value": "<rooms>"}` and nothing else (debug log of #15): the cube now gets that, instead of the full payload the vac 2 pro needs (`count`, `donotClean`, `mode`, `router`), which it ignores. Two passes are sent as `count`, as on the other robots; not checked on the cube yet.
- **What the cube taught, for the models nobody has tested yet.** The robots declared on a best-effort basis (vac 2, mop station, vac hybrid) ask their rooms with `getMapSet`, then `getMapSet_V2` if the robot leaves it unanswered, as the cube did. The unknown models (experimental mode) and the ones built on a DEEBOT (M12 Pro+, M16 Infinity) read their rooms with ha-yeedi's reader too, so a yeedi answering 9 fields per room gets its names; the 10- to 12-field answers of the DEEBOTs are read by deebot-client as before.
- **Mop pad among the cube's consumables** (`roundMop`, which it reports in `getLifeSpan`): lifespan sensor and reset button, as on the M12 Pro+.
- **No more "Could not parse getMapTrace" on the trace the robot pushes.** The vac 2 pro and the cube push `onMapTrace_V2` with `info` / `infoSize`, which deebot-client read with its `getMapTrace` reader (a warning at every map refresh, #9 and #15). 0.2.15 only accepted that form as the answer to the command; the pushed message is now read the same way.
- **A command the robot leaves unanswered now runs its fallback.** The yeedi cube answers `{"ret": "ok", "resp": null}` to the commands it does not know, where other robots refuse with a code ("rcp not support"): the fallbacks never ran there, and deebot-client logged "Could not parse" instead. Such an answer is now taken as "not supported": the station is emptied with `setAutoEmpty act:start` (the yeedi vac station way) and a cleaning sent with `clean_V2` goes on with `clean`, at once instead of after the 25-second check. Only the cube has been seen answering so far.

### Other
- **More models listed:** M12 Ultra Plus, C14 Pro Plus and M12 Max Plus, all on sale now: they start in experimental mode until someone reports them.

### Development
- **Tests on Home Assistant's own test plugin** (`pytest-homeassistant`), which replaces the retired `pytest-homeassistant-custom-component`: the tests ran on Home Assistant 2026.10, below the 2026.11 this integration needs. CI now tests the oldest supported Home Assistant (2026.11) and the latest one, each with the deebot-client it ships and the versions it pins, plus the latest deebot-client as an early warning.
- **The yeedi login is tested** against a fake yeedi cloud: yeedi servers, yeedi app keys and organisation. It replaces private methods of deebot-client, and a renamed one would have sent every login to Ecovacs after a Home Assistant update. A second test names every private part of deebot-client ha-yeedi uses, so the weekly CI run says what moved.
- The release workflow fails when the tag and `manifest.json` do not give the same version.

## 0.2.15

### Rooms and zones while the robot is paused (#9)
- **Rooms or a zone picked while the robot is paused are now cleaned.** A robot sent back to its dock in the middle of a job keeps it paused, and deebot-client turned any start into a "resume" while paused, dropping the rooms: the robot carried on with its old job (one room asked, the two rooms of the job before cleaned). A room or zone cleaning is now always a new job: the robot's current job (cleaning, paused, or paused on its dock) is stopped first, then the new one starts. "Start" alone still resumes a paused job.
- **A job the robot keeps paused on its dock is resumed.** Sent back in the middle of a job, the robot reports being docked but keeps the job: "Start" now sends a real "resume" then (deebot-client turned it into a new full cleaning), and the card shows "Resume" with the stop button, the state reading "Docked (paused)".
- **"Start" carries on with a job paused on the dock for 6 hours, then cleans the whole home again.** A robot keeps such a job for days: a start the next day (an automation, the button) finished the old job, a room or two, instead of a full cleaning. After 6 hours `vacuum.start` stops the old job and starts a new cleaning. The card does not change: it shows the paused job with **Resume** and its stop button whatever the age of the pause, and its Resume always carries on with it (`vacuum.send_command` with `command: resume`, which automations can use too). A robot paused where it stopped (not on its dock) is still resumed.
- **Stop and pause sent again with the action alone** when a `clean_V2` robot refuses them as deebot-client words them (`content: {"type": ""}`), before falling back to `clean`, which the vac 2 pro ignores.
- The robot state is asked with `getCleanInfo_V2` when a robot does not know `getCleanInfo`.

### Start refused by the robot
- **A start the robot refuses says why.** A robot that cannot start (dustbin not in place, lifted, low battery...) reports an error for about a second, then is "docked" again as if nothing had been asked. The reason is now kept: the card shows it under the buttons for a quarter of an hour ("Start refused: no dustbin"), the vacuum entity has a `start_refused` attribute (`problem`, `code`, `at`) until the robot starts, and a `yeedi_start_refused` event is fired for automations (a notification, a voice message).

### A start the robot accepts and then ignores
- **A start answered "ok" and followed by nothing is sent again the other way, once.** Some robots accept `clean` and stay on their dock (the vac 2 pro, #9); the models known for it get `clean_V2` first, but that list cannot know every model and firmware. Now, 20 seconds after a start the robot accepted, with no cleaning, no error and no refusal, the robot is asked where it stands; if it still has not moved 5 seconds later, the same cleaning (whole home, rooms or zone) is sent with `clean_V2` instead of `clean`, or the reverse. If the robot starts that way, it is used first from then on, until Home Assistant restarts, and a warning in the log asks to report the model. Nothing is sent again when the robot refused (no dustbin), when it reports a job, when the command did not reach it, or after a stop, pause or return to the dock.

### Fixes
- **What is not a problem no longer shows as an error.** Recent robots report "cleaning complete", "position updated" and the like through the same message as their errors: the vacuum went to "error" for them, and such a message right after a start counted as a refusal. They are now left aside, as the problem sensor already did.
- **No more reload each time the yeedi cloud renews the account credentials.** Every entity went unavailable for a few seconds, every few days. The entry now reloads only when its options change.
- The diagnostics no longer hold the identifiers of the robots found to keep a single map, only how many they are.
- **The diagnostics keep the exchanges that matter.** The battery asked every minute while the robot sits on its dock filled the list of the last exchanges in an hour, pushing out the start the robot had refused. An exchange repeated as is is now kept once, with how many times it came, and the firmware telemetry has a short list of its own.

### Consumables
- **Station consumables of the M12 Pro+ and M16 Infinity:** cleaning solution, mop washing tray, strainer and station maintenance get a sensor and a reset button, on the robots that report them (and in experimental mode). They were read from the robot but had no entity. Nothing changes for the other models.

### Robots that keep a single map
- **No more "No response received for command getMultiMapState" at every start.** A robot that keeps a single map does not answer this command: its "several maps" switch and "active map" select, which stayed unavailable, are gone.
- **Found on the robot, not from a list of models.** About a minute after the start, a robot that left this command unanswered while it answers another one is remembered as single-map, and its two entities are removed. A robot that is off or out of reach is left as it is and asked again at the next start. The yeedi vac max (checked on a real one) is known in advance; nothing changes for the robots that answer.

### Rooms cut short (#5)
- **Rooms the robot cut short are rebuilt from the image of its map.** Yeedi robots cut the outline of a large room at about 2048 characters. The robot also sends an image of its map, on the same 5 cm grid, saying where its floor is: the room is the floor along its cut outline that no other room covers, and its border is the outline the robot would have sent. Outlines of the rooms (and the doorways they cross) keep a room from running into the next one; when unsure (a doorway no outline crosses), nothing is rebuilt. The right angle of 0.2.15b3 stays meanwhile, and where the image cannot tell: it is a guess, wrong for an L-shaped room. A rebuilt room is kept until the robot sends another outline. The image is only asked for (`getMajorMap`, `getMinorMap`) when a room is cut short, a few times at most, and a room is never rebuilt from a part of it: a piece the robot did not send is asked for again first.

### Map card
- **The robot no longer moves in jerks on the map.** Each time one of its sensors changed (cleaned area, time, battery: every 15 seconds or so while it cleans) the card was drawn again and the robot jumped ahead to its last position, up to a metre from where it was gliding. It now carries on from where it is on screen. The glide also follows the pace of the positions (some robots report theirs every second, others are asked every three seconds) instead of a fixed 2.5 seconds.
- **The line that shows where the robot points turns smoothly too**, by the shortest way, at the pace of the glide.
- **The grey button reads "Starting…"** once a cleaning is asked, until the robot gets going. It read "Clean everything" whatever had been asked (rooms, a zone).
- **The map shows what the robot really cleans**: the rooms (in their order) or the zone of its current job, as the robot reports them, also for a job started from the yeedi app or carried on after a pause. Before, it showed what the card had sent. The progress estimate follows the same rooms.
- **Paused robot: picked rooms start a new job.** Once rooms are picked, the main button cleans them instead of "Resume", and the paused job's rooms are no longer drawn over the pick. A **stop** button, joined to "Resume", ends a paused job (the robot stays where it is).
- **The button stays grey until the robot gets going.** After Clean, Resume, Pause, Stop or Dock, the main button is grey with a spinner until the robot reports the state it leads to (20 s at most). It used to turn back on as soon as the state changed, for instance while the robot left its dock, and read "Clean everything" again for a few seconds.
- **x2 is now part of the Clean button** (its right end, dimmed while off, darker once on) instead of a separate grey pill.
- **x2: the picked rooms or the zone cleaned twice.** The number of passes is sent as `count` on `clean_V2` robots, as the app does (deebot-client left it out), and in each `freeClean` pair.
- **Water dimmed when the mop plate is not on the robot**, with "Mop not attached" under it (robots with a mop plate).
- In zone mode, the Clear button is gone: a new rectangle replaces the old one, and Zone leaves zone mode.
- **README screenshots redone** with the current card (battery, footer), and one of a paused robot. `tests/card/screenshots.cjs` makes them again.
- **Before the first cleaning, the card says the map comes with it**: the robot only sends the room outlines while it cleans, so a new install showed an empty map with no explanation (#8).
- **"Last cleaning" says it the way people do**: minutes, hours today, "yesterday", then days, weeks, months, instead of "40 hours ago".
- **"Last cleaning" no longer jumps to "a few hours ago" without a cleaning.** When it reconnects, the robot sends the stats of its last cleaning again, and the end time moved to that moment. The same stats sent again are now ignored.
- **Large rooms no longer lose a corner.** Yeedi robots send one point every 5 cm along the walls and cut each room at about 2048 characters, so a room more than about 10 m around stopped halfway and was closed with a diagonal across it (#5). The complete copy of the outline the robot also sends is used when there is one; otherwise the room is closed with a right angle, when that crosses none of its walls. A room cut too short to guess stays as it is.

### Self-hosted server (Bumper, experimental)
- **The integration can use a local [Bumper](https://github.com/MVladislav/bumper) server instead of the yeedi cloud** (#10, thanks @letigre2389). The setup now starts with a choice: *yeedi cloud* or *Local server (Bumper, experimental)*; only the second asks for the REST and MQTT addresses, with the same option names as Home Assistant's Ecovacs integration. Only tested with a yeedi vac max (`04z443`). Nothing in the integration depends on the model: Bumper knows every yeedi class, and what differs from one robot to another (DNS, certificates, MQTT port) is set up in Bumper.
- **Signing in again asks only for the password**; the country and a local server are kept.
- A local server address that is not valid says so ("The self-hosted address is not valid") instead of an unexpected error.
- **A local server that lists no robot stops the setup**, with what to check: a robot shows up there only once it has connected to the server (not when signing in again). Later on, the same shows in Settings > Repairs.
- **An MQTT address without `mqtt://` or `mqtts://` says it is not valid** (it was an unexpected error), and `mqtt://` (Bumper's port 1883, no TLS) works with the certificate check off.
- **Switch between the cloud and a local server without deleting the entry**: *Reconfigure* on the entry offers the same choice as the setup. The entry, its entities and their names stay, with what was found about the robots (a single map); going back to the cloud drops the local addresses.
- **On a local server the e-mail and password may stay empty** (Bumper accepts any account); a placeholder account is used.
- **No more "Expired user login" error in the log every 40 minutes on a local server.** deebot-client renews the login from the previous one first and falls back to the password; Bumper refuses that renewal each time, at start and then every 40 minutes (its login lasts that long), and the refusal was logged as an error although the password login that followed worked. On a local server the integration now logs in with the password straight away. Nothing changes with the yeedi cloud.
- `vacuum.send_command` with `spot_area` or `custom_area`: `cleanings` is kept to 1 or 2, as in the `yeedi.clean_rooms` and `yeedi.clean_zone` actions; a value that is not a number no longer fails.
- README: the Bumper section is shorter and leaves the server setup to Bumper's own documentation.

### Walls and floor on the map card
- **The card draws the walls and the floor of the robot's map behind the rooms**, as the yeedi app does: walls, doorways, carpets and what the robot mapped outside the rooms. It is the robot's own map image (one pixel per 5 cm), the one already used to rebuild the rooms cut short. Nothing more is asked of a robot nobody looks at: the image is fetched when a card shows the map (at most every 30 minutes) and when a cleaning ends, only the pieces that changed; it is kept across restarts. `show: {floor: false}` (or the card editor) hides it. Only tested with a made-up flat so far: feedback on real robots is welcome. **Not on the older robots (yeedi vac max):** their map image has no wall, it only says where the robot went during its last cleaning (checked on a real one), so nothing is drawn behind their rooms.

- **Map image of the older robots (yeedi vac max).** Their map image comes in pieces of 50 x 50 pixels of 10 cm, not 100 x 100 of 5 cm: every piece looked in use (64 requests instead of a handful) and none could be read, and a room cut short was never rebuilt from the image on these robots. Both sizes are read now.

### Room names and zone estimate
- **The Home Assistant area of a room is its name everywhere.** Rooms associated with an area (vacuum entity settings → *Clean rooms*) already showed that name on the card; the *current room* sensor, the rooms of the *last cleaning* sensor and of the *cleaning ended* event, and `yeedi.clean_rooms` by name now use it too (they used the robot's generic name, "Living Room"). The robot's name still works in `yeedi.clean_rooms`.
- **A zone cleaning has a remaining time**, from the area of the zone the robot reports and the rate learned from the rooms (for one pass).

### Help when something goes wrong
- **The diagnostics file has the last exchanges with each robot**: what was sent, what the robot answered (refusals such as 20003 "not supported" or 20011 "unknown type", timeouts) and what it pushed, most recent last. Testers no longer need a debug log for most issues. Map and position traffic is only counted (it holds the plan of the home), identifiers and network details are redacted, as for the rest of the file.
- **The robot no longer stays "in error" after an error that is over.** A start refused for a missing dustbin (error 110) is cleared by the robot within a second, and the vacuum stayed in error on its dock until its next report: its state is asked again as soon as the error is over.
- **Settings > Repairs: a consumable almost worn out.** A main brush, filter, side brush, dust bag or mop pad at 5 % or less shows there, with what to do; the notice goes away once its counter is reset.
- **Settings > Repairs**: a robot in experimental mode (unknown model) says so there, with a link to report it, until its model is known; and a local server that lists no robot.
- Diagnostics also say which rooms are cut short and rebuilt from the map image.

### Privacy and safety
- **Diagnostics: identifiers hidden in long answers too.** An answer of more than 500 characters is kept as text, where the redaction by key did nothing: serial number, MAC, Wi-Fi name could stay in a file attached to an issue. They are now replaced before the text is cut. The address of a self-hosted server is no longer in the file either, only its kind (`mqtt` / `mqtts`).
- **The map is only sent to users allowed to see the vacuum** (the card's WebSocket command now checks the user's read permission on the entity).
- **`vacuum.send_command` `spot_area` with no valid room is refused** instead of being sent with an empty list, and `custom_area` with missing or unreadable coordinates says so instead of an unexpected error.
- Firmware and MAC are given to the device registry the way Home Assistant now asks (deprecation warning of 2026.12).

### New entities
- **Cleaning ended** event: fires "finished" (back on its dock) or "stopped", with the rooms in the order they were cleaned, minutes, m², start and end. For a notification, trigger on its state.
- **Mop attached** (diagnostic): the mop plate is on the robot, as reported by the robot.

### Robots
- **yeedi vac 2 pro** (`aaxesz`): map and room outlines checked by a user (#8).
- **yeedi vac 2 pro, vac 2 and cube: cleaning sent with `clean_V2` first** (`clean` if the robot does not know it). The vac 2 and the cube, released with or after the vac 2 pro, get the same order. It answered "ok" to `clean`, for a full and a room cleaning, and stayed on its dock (#9).
- **Room cleaning on the vac 2 pro, vac 2 and cube: `spotArea` with the full payload of the app** (`count`, `donotClean`, `mode`, `router: "plan"`), as ecovacs-deebot.js sends it. With `spotArea` alone the vac 2 pro cleaned the whole house; it refuses `freeClean` ("unknow type") and ignores `clean`. `freeClean`, then `clean`, stay as fallbacks for robots that refuse it (#9).
- **M12 Pro+, M16 Infinity and experimental mode: rooms sent as `freeClean` when the robot refuses `spotArea`.** `spotArea` stays first, so nothing changes where it works. Some recent robots refuse it ("unknown type", seen on an Ecovacs DEEBOT X12S) and only take the rooms as `freeClean`; that refusal used to fall back to the older `clean`, which can clean the whole house.
- **No "mop only" suction level on robots that refuse it.** The vac 2 pro refuses `setMopMute` (errno 500), which was also sent each time the suction changed (#9). Any robot that refuses it now loses the level instead of failing at each change.
- **Fewer warnings in the log**: the empty `getMapInfo_V2` answer (no map id yet) and the `getMapTrace` answer with `info` / `infoSize` of the vac 2 pro are accepted, on every model, instead of being reported as errors (#9).

## 0.2.14

### yeedi M12 Pro+ (class 6801mm), by @dpackham (#6)
- **Known model**, no longer in experimental mode: M16 Infinity base (DEEBOT T90 Omni sheet), `clean_V2` first with `clean` as the fallback. Checked on a real robot, firmware 1.70.0, omni station: every query of the sheet is answered, `getCleanInfo` is "rcp not support" and `getCleanInfo_V2` works.
- **Consumables now work.** The robot refused the whole `getLifeSpan` list (code 20004, "call ManipulateFavoriteMap service error") because of three components it does not have (`dustBucket`, `dustContainerFilter`, `heavyDutyCleaningSolution`), so main brush, filter and side brush stayed unknown. Its sheet now asks for the nine it answers.

### Consumables
- **Lifespan fallback:** when a robot refuses a list of components, each one is asked alone, so the ones it knows still report. Used by the M16 Infinity, the M12 Pro+ and experimental mode.
- **Dust bag and mop pad** lifespan sensors and reset buttons, on the robots whose sheet has them (M16 Infinity, M12 Pro+ and experimental mode).

### Mop-washing stations (M16 Infinity, M12 Pro+)
- **"Wash the mop" and "Dry the mop" buttons.** The station is built in, so these buttons and "Empty the dustbin" are created without the station option.
- **"Clean water tank empty" and "Dirty water tank full"** problem sensors. The station measures no water level, it only reports these as errors (codes 301/322 and 302/305/318/323): the sensors turn on with them and off when the robot reports no error. Suggested by @majorbig4 (#2).

### New entities
- **Problem** sensor: what is wrong with the robot, in words (stuck, brush tangled, dustbin full, dock not found, clean water tank empty…), translated, with the robot code as an attribute. Handy for notifications. The error code sensor stays.
- **Last cleaning** sensor, recorded by ha-yeedi: end time, duration, area, rooms in the order they were cleaned, finished on the dock or stopped; the last 10 cleanings in the `history` attribute.
- **Active map** select, for robots that keep one map per floor (multiple maps switched on). Not tried on a robot yet: please report.
- The other settings deebot-client knows, created only for the robots that declare them: child lock, obstacle avoidance (TrueDetect), voice assistant, edge cleaning, edge spin, lift and map border warnings, safe protection, cleaning preference, multiple maps (switches); cleaning mode (select); passes per cleaning and mop wash interval (numbers). On the M16 Infinity: child lock, TrueDetect, voice assistant, cleaning mode, passes and mop wash interval.

### Map card
- **Choose what it shows.** Every part can be hidden, from the card editor ("What the card shows") or with `show:` in YAML: name, state, battery, battery percentage, water alerts, map, room names, no-mop zones and walls, dock, robot, trace, buttons, zone, suction, water, station, last cleaning line and recent cleanings. Without the map, the rooms show as buttons. `controls: false` still works.
- **Order of the rooms during a cleaning**: the planned rooms are numbered on the map, the current one in colour.
- **Recent cleanings** (optional, `show: {history: true}` or in the editor): the last 3 cleanings under the controls.
- **A "Station" row**, shown only while the robot is docked and only with the actions its station has: empty on auto-empty stations, plus wash and dry on mop-washing stations.
- **Water tank alerts**: an empty clean water tank or a full dirty water tank shows under the robot state, in orange, only while it lasts.
- **Battery easier to read**: the percentage is now written next to a small battery icon instead of inside it. `show: {battery_percent: false}` keeps only the icon (the percentage stays in its tooltip).
- **The water flow of the M16 Infinity is a slider** from 0 to 50, at the robot's own step (1). The value follows the finger and is sent when you let go. It was missing.

### Fixes
- **A docked robot no longer shows as in error** after a cleaning that ended on an alert with no error code: the robot keeps reporting the alert while it charges, and Home Assistant showed "Error" although it was on its dock. After a restart, the robot is asked again where it is. A real error, with a code, still shows.

### Other
- **Dutch and Polish**: the integration and the map card are now also in Dutch and Polish.
- **"Clear the map" button renamed "Clear the map (also in the yeedi app!)"**: it deletes the map on the robot, not only in Home Assistant. Reported by @kevingufler (#5).
- README: clearer start (pictures, quick start), all yeedi robots listed by release date, the yeedi 2 hybrid is tested by a user (#5), zones are in metres with up to 3 decimals (millimetres).
- **Device model from the model table**: the cloud names some robots just "yeedi", so the device page now shows the model name ha-yeedi knows ("yeedi M12 Pro+"), and the cloud name only for an unknown class.
- Map card tests run on GitHub for five robots (vac max, vac station, M16 Infinity, M12 Pro+, yeedi 2 hybrid).
- A test of the mop only mode no longer fails on a machine up for more than ~3 hours.

## 0.2.13

### yeedi M16 Infinity (class `4e64gs`)
- **Now supported.** It has the hardware of the Ecovacs DEEBOT T90 Omni (OZMO Roller 3.0 mop, omni station), so it uses the deebot-client capabilities of the DEEBOT T90 Pro Omni, cleaning with `clean_V2`. Tested by @majorbig4 on two robots: cleaning, return to dock, suction levels and mop only, water flow, battery, consumables and statistics work (#2).
- **Room outlines on the map.** Same cause as on the yeedi vac station: the outlines come in `onMapInfo_V2`, in the same format, but marked as an Ecovacs message, which ha-yeedi left to deebot-client. They are now read too, for every robot built on a recent Ecovacs.
- New **Water flow** number (0-50) for robots that set the water with a number instead of levels; the water select stays for the others.
- **Fix: downloading the diagnostics failed** on these robots.

### Models nobody has tested yet
Lessons from the yeedi vac station and the M16 Infinity:
- **Cleaning**: a robot that answers "rcp not support" to `clean` is sent `clean_V2` instead (start, pause, stop, rooms, zones).
- **Emptying the dustbin**: a station that does not know `stationAction` is emptied with `setAutoEmpty act:start`, the yeedi vac station way.
- **Auto-empty**: a station that reports auto-empty on without a frequency gets an Off / On select instead of the frequencies.

These only kick in when the robot rejects the usual command: nothing changes for the models that already work.
- **Unknown models are set up in experimental mode** instead of being left out: a yeedi robot whose class nobody has reported yet (for example a recent M12 Pro+ or S20 Infinity Ultra) starts from the M16 Infinity base, cleaning with `clean_V2` first then `clean`, and the log asks its owner to open an issue.

### HACS
- **HACS shows the number of downloads**: each release now carries a `yeedi.zip`, built by GitHub, which HACS installs and counts.

## 0.2.12
- **Fix: emptying the dustbin did nothing on the yeedi vac station (`mnx7f4`).** This robot does not know `stationAction`; it empties with `setAutoEmpty` and `act: start`. Its auto-empty has no frequency either, so the select offers only Off / On there. Thanks @slevin-7 (#1).
- The auto-empty select asks the robot again after a change, so it no longer keeps showing the old value.
- **Fix: no room outlines on the map of the yeedi vac station.** This model always answers `getMapSubSet` with an empty outline and sends the outlines in an `onMapInfo_V2` message instead, which is now read. Ecovacs messages are left to deebot-client. Thanks @slevin-7 (#3).

## 0.2.11
- **License: the integration is now GPL-3.0-or-later** (it was MIT). `auth.py` adapts login methods from deebot-client, which is GPL-3.0, so the project has to follow that license.
- A `NOTICE` file and file headers credit the code derived from deebot-client (GPL-3.0) and from the Home Assistant Ecovacs integration (Apache-2.0, Copyright Home Assistant authors).
- No functional change.

## 0.2.10
- **Fix: after a Home Assistant restart, "Last cleaning" showed the restart time and 0 min.** When it connects, the robot reports the statistics of an empty session (0 m², a few seconds). These are now ignored (under 60 s with no area), and the last cleaning's area and duration are restored after a restart, with the time it ended in an `end` attribute.
- Map card: "Last cleaning" uses that `end` attribute when it is there.

## 0.2.9

### Map card
- The surface of a drawn zone is shown in its middle, counting only the floor inside the rooms (not the empty space around the map).
- The zone or the rooms sent to the robot stay highlighted on the map until it is back on the dock.

## 0.2.8
- **Fix: zone cleaning (and `clean_rooms` with two-digit room numbers) sent garbage to the robot.** deebot-client's `CleanArea` joins the coordinates itself, and the integration handed it a string, which was split character by character: the robot received a rectangle like `0,1,3,6` instead of the zone drawn, cleaned a few strips near the dock and went back. Lists are passed now; `custom_area` checks it gets four values.
- New sensors during a cleaning: current room, remaining time and estimated end. The integration learns how long each room takes (kept in storage) and the order of a full cleaning; the map card shows the room, the end time and a progress bar under the controls.
- Map card: room outlines cleaned up (steps shorter than 22 cm absorbed, angles kept straight), room labels sized to the room and split on two lines when needed, map capped at 560 px wide on large screens.
- Map card: with no room selected the button reads "Clean everything"; in zone mode it stays greyed out until a rectangle is drawn.
- Map card: after Clean / Pause / Resume / Dock, the button is greyed out with a spinner until the robot reports its new state (15 s at most), so it cannot be tapped twice.
- Map card: the trace is a single band as wide as the robot on a smoothed path, and the robot glides between two reported positions instead of jumping; while cleaning, the card updates the robot, the trace and the footer in place rather than rebuilding itself.

## 0.2.7
- Zones: the robot does a rectangle thinner than ~1 m in one straight line, so the card and `yeedi.clean_zone` widen each side to at least 1 m around the rectangle drawn.

## 0.2.6
- Map card: with one room selected, the button names it ("Clean Kitchen").
- Option *Auto-empty station* (integration → Configure, off by default): the "Empty the dustbin" button and the auto-empty select exist only when it is on, since the station is optional on the vac max and others.
- Durations shown rounded (minutes without decimals, hours with one).
- New entities: buttons (empty the dustbin, relocate, reset each consumable counter, clear the map — disabled by default), switches (continuous cleaning, carpet boost, advanced mode), volume number, auto-empty select (off / automatic / smart).
- Actions `yeedi.clean_rooms` (room numbers or names, 1–2 passes) and `yeedi.clean_zone` (rectangle in metres), with UI schemas.
- README: entities, actions, four up-to-date screenshots of the card (cleaning, rooms, zone, dark theme).
- Model table: yeedi cube and mop station pro added, Floor 3 family left to deebot-client, README table of models and dock kinds.
- Map card: zone cleaning (draw a rectangle on the map); no-mop zones and virtual walls from the yeedi app are drawn.
- Test suite (pytest) run in CI; a segment id without a room number is ignored; the map is saved immediately when the integration unloads.
- German, Spanish and Italian translations (integration and card).
- Map card: drawn battery gauge in the header (level fill, percentage inside, colour: green ≥50 %, orange, red <20 %, blue with a bolt while charging).
- Map card: last cleaning (duration, area, when) under the settings; a bogus robot position no longer squashes the map.
- Diagnostics download from the device page (credentials and identifiers redacted).
- Card URL carries a fingerprint of the file: browsers reload the card after an update.
- Map card: selected rooms stand out (others dimmed, coloured outline, numbered badge).
- Map card: room names follow the Home Assistant area each room is associated with (vacuum entity settings), then the card's own `room_names`, then the robot.
- Map card: suction and water as level gauges (mop only toggles on the suction gauge), robot drawn on the dock, visual editor with room names.
- Room outlines kept in storage and requested again when a cleaning starts.
- Suction power select (shared with the vacuum fan speed, incl. mop only).
- Brand images.
- Robustness: a robot that fails to initialize no longer blocks the others; an unreadable saved map starts empty; mop only is cleared when the suction level is changed from the yeedi app.

## 0.1.0
- First version: yeedi account, vacuum entity, sensors, water level, rooms as segments.
