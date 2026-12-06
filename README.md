# <img src="custom_components/yeedi/brand/icon@2x.png" width="40" alt="" align="absmiddle"> yeedi for Home Assistant

Control your **yeedi** robot vacuum from Home Assistant: start, rooms, zones, suction and water, the station, and a live map card. It logs in with the account of the yeedi app.

[![HACS](https://img.shields.io/badge/HACS-default-41BDF5)](https://hacs.xyz) [![Release](https://img.shields.io/github/v/release/ciscouf-ops/ha-yeedi)](https://github.com/ciscouf-ops/ha-yeedi/releases/latest) [![Validate](https://github.com/ciscouf-ops/ha-yeedi/actions/workflows/validate.yml/badge.svg)](https://github.com/ciscouf-ops/ha-yeedi/actions/workflows/validate.yml)

<p align="center">
  <img src="docs/card-cleaning.png" width="280" alt="Map card during a cleaning: rooms, robot, dock and trace">&nbsp;&nbsp;
  <img src="docs/card-rooms.png" width="280" alt="Map card with two rooms selected for cleaning">
</p>

**Quick start:** HACS → search **yeedi** → download → restart Home Assistant → *Add integration* → **yeedi** → your yeedi e-mail and password. Details in [Installation](#installation).

## Which robots work

| Released | Model | Class | Dock | Status |
|---|---|---|---|---|
| 2020 | yeedi K650 | ? | charging dock | not supported yet (old XML protocol) |
| 2020 | yeedi 2 hybrid | `p5nx9u` | charging dock | ✅ tested by a user (#5), large rooms may miss a corner on the map card (fix being tested) |
| 2021 | yeedi vac | ? | charging dock | not supported yet (old XML protocol) |
| May 2021 | yeedi vac hybrid | `h041es` | auto-empty station | declared, not tried yet |
| Jun 2021 | yeedi vac max | `04z443` | auto-empty station | ✅ tested |
| Jul 2021 | yeedi vac station | `mnx7f4` | auto-empty station | ✅ tested by a user (#1, #3) |
| Aug 2021 | yeedi mop station | `vthpeg`, `zwvyi2` | mop-washing station | declared, not tried yet |
| May 2022 | yeedi vac 2 | `9t30w8` | auto-empty station | declared, not tried yet |
| May 2022 | yeedi vac 2 pro | `aaxesz` | auto-empty station (optional bundle) | ✅ tested by a user (#8) |
| 2022 | yeedi mop station pro | `vthpeg`, `zwvyi2` | mop-washing station | declared, not tried yet |
| Apr 2023 | yeedi Floor 3 Station / Floor 3+ | `t5e5o6`, `kd0una`, `t6kipw`, `u3bsxq`, `rwp09o` | mop-washing station | supported natively by deebot-client |
| Aug 2023 | yeedi cube | `6r6dbt` | auto-empty station | declared, not tried yet |
| Mar 2024 | yeedi M12 Pro+ | `6801mm` | omni station | ✅ tested by a user (#6) |
| Jun 2024 | yeedi C12 / C12 Plus / C12 Pro Plus | ? | charging dock / auto-empty station | experimental mode |
| Sep 2024 | yeedi C12 Combo | ? | auto-empty station + stick vacuum | experimental mode |
| Mar 2025 | yeedi S14 Plus | ? | omni station | experimental mode |
| May 2025 | yeedi M14 Plus | ? | omni station | experimental mode |
| Jul 2025 | yeedi S16 Plus | ? | omni station | experimental mode |
| Sep 2025 | yeedi S20 Infinity | ? | omni station | experimental mode |
| Mar 2026 | yeedi M16 Infinity | `4e64gs` | omni station (auto-empty, mop washing and drying) | ✅ tested by a user (#2) |
| May 2026 | yeedi S20 Infinity Ultra | ? | omni station | experimental mode |

Your robot works, or does not? Please open an issue with the diagnostics file (see [Troubleshooting](#troubleshooting)): a model moves to "tested" as soon as someone confirms it.

Release dates are the first launch found (Europe or US), so they can differ by a few months in your country. "?" means nobody has reported the class yet: these robots are set up in **experimental mode**, from the M16 Infinity base, and some entities may stay unavailable. Please open an issue with the class shown in the log and the diagnostics, so the model can be added. The M12 Max Plus, M12 Pro Gen 2 and C14 Pro Plus are announced but not sold yet.

yeedi is an Ecovacs brand: the robots speak the same protocol as the Deebots, but the official Ecovacs integration cannot log into a yeedi account. This integration logs in with the yeedi application identity and reuses [deebot-client](https://github.com/DeebotUniverse/client.py), the library behind the official integration, with the yeedi specifics added (login, model sheets, map discovery).

## Features

- Configuration in the UI (e-mail, password, country), credentials stored by Home Assistant
- In English, French, German, Spanish, Italian, Dutch and Polish (integration and map card)
- `vacuum` entity: start, pause, stop, return to dock, locate, fan speed (Standard / Max / Max+) and **mop only** (vacuum motor off)
- Room cleaning with the native **segments** of Home Assistant (`vacuum.clean_area`), rooms cleaned in the order given
- Actions **`yeedi.clean_rooms`** (by room number *or name*) and **`yeedi.clean_zone`** (a rectangle in metres), plus `vacuum.send_command` with `spot_area` / `custom_area`
- **Why a start was refused**: when the robot cannot start (dustbin not in place, lifted, low battery…), the reason stays on the map card for a quarter of an hour, in the `start_refused` attribute of the vacuum (`problem`, `code`, `at`) and in a `yeedi_start_refused` event, for a notification
- Sensors: battery, **problem** (what is wrong, in words: stuck, brush tangled, dustbin full, dock not found…, with the robot code as an attribute), error code, area and duration of the last cleaning, totals, consumables (main brush, filter, side brush, and on the robots that report them: dust bag, mop pad, cleaning solution, mop washing tray, strainer, station maintenance)
- **Last cleaning** sensor: when the last cleaning ended, with its duration, area, the rooms in the order they were cleaned and whether it finished on the dock; the last 10 cleanings are in its `history` attribute. Recorded by ha-yeedi from the moment you install this version.
- **Cleaning ended** event: fires `finished` (back on the dock) or `stopped`, with the same details, for a notification at the end of a cleaning (trigger on the state of the event entity)
- Mop-washing stations (M16 Infinity, M12 Pro+): "Wash the mop" and "Dry the mop" buttons, and "Clean water tank empty" and "Dirty water tank full" problem sensors. The station measures no water level, it only reports these as errors.
- During a cleaning: **current room**, **remaining time** and **estimated end** sensors, learned from the time the robot spent in each room on previous cleanings (the map card shows them under the controls, with a progress bar)
- Selects: **suction power** (Standard / Max / Max+ / mop only), **water flow level**, **cleaning mode** (vacuum, mop, both, mop after vacuum; recent models), **active map** (robots that keep one map per floor)
- Switches: **continuous cleaning**, **carpet boost**, **advanced mode**, and on the robots that have them **child lock**, **obstacle avoidance (TrueDetect)**, **voice assistant**, **edge cleaning**, **multiple maps**…; numbers: **volume**, and on recent models **passes per cleaning** and **mop wash interval**. Each robot only gets the settings its model declares. A do-not-disturb schedule is not available: deebot-client does not support it yet.
- Buttons: **relocate**, **reset** of each consumable counter, **clear the map** (disabled by default; ⚠️ it deletes the map on the robot, so in the yeedi app too, and you have to map your home again); with the *auto-empty station* option (integration → Configure): **empty the dustbin** button and **auto-empty** select
- **Map card included**: rooms on the **walls and floor of the robot's map**, dock, robot and trace of the current cleaning, room selection by tapping the map (numbered in the order they will be cleaned, also during a cleaning, the current room in colour), zone cleaning by drawing a rectangle, **x2** to clean them twice, no-mop zones and virtual walls, recent cleanings (optional)
- Diagnostics with the last exchanges with each robot (what it was sent and answered), and **Settings > Repairs** notices for an unknown model and for a consumable almost worn out (5 % or less)

## Installation

### HACS

[![Open your Home Assistant instance and open the yeedi repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ciscouf-ops&repository=ha-yeedi&category=integration)

1. In HACS, search for **yeedi** and download it (or use the button above).
2. Restart Home Assistant.
3. Settings → Devices & services → *Add integration* → **yeedi**, enter the account used in the yeedi app.

If yeedi does not show up in the search (an older HACS, for example), add it as a custom repository: HACS → ⋮ → *Custom repositories*, add `https://github.com/ciscouf-ops/ha-yeedi` as an *Integration*, then follow the steps above.

### Manual

Download `yeedi.zip` from the [latest release](https://github.com/ciscouf-ops/ha-yeedi/releases/latest), unzip it into `config/custom_components/yeedi/` and restart Home Assistant.

### Self-hosted server (Bumper, experimental)

The robot can talk to a local [Bumper](https://github.com/MVladislav/bumper) server instead of the yeedi cloud. Yeedi robots use the same Ecovacs servers (`ecouser.net`), and Bumper knows every yeedi model (they are in its product list).

**Experimental: works with a yeedi vac max** (`04z443`, firmware 1.2.9), confirmed on two setups. No other yeedi robot has been tried yet, and none is on Bumper's compatibility page. Keep the yeedi cloud unless you know you want this.

Nothing in the integration depends on the model. What changes from one robot to another is set up in Bumper:

1. **Run Bumper with its Docker setup and its nginx front**, as its documentation describes. Some robots send their MQTT on port **443**, where Bumper serves its web pages (the vac max asks for `mq-ww.ecouser.net` or, depending on the account's country, names like `jmq-ngiot-fr.area.ww.ecouser.net`, plus `iotin-ww.ecouser.net`); the nginx front passes it on to Bumper's MQTT port. Without it, point that name at a second address whose port 443 is forwarded to Bumper's port 8883.
2. **DNS**: send `ecouser.net`, `ecouser.com`, `ecovacs.com` and `ecovacs.net`, with all their subdomains, to Bumper. Only the robot needs this: with AdGuard Home, a rule such as `||ecouser.net^$dnsrewrite=<Bumper IP>,client=<robot IP>` leaves your phone and Home Assistant on the real cloud until you switch.
3. **Certificates**: start with RSA (`bash scripts/certs/create-cert.sh --rsa` in Bumper's folder, before the first start). Yeedi robots are built on older Ecovacs hardware, and the vac max did not accept Bumper's default (EC) certificates. `openssl x509 -in certs/bumper.crt -noout -text | grep 'Public Key Algorithm'` must say `rsaEncryption`.
4. **Restart the robot** and wait until it shows up in Bumper's web page (port 8007). Bumper only lists the robots that have connected to it, so Home Assistant finds nothing before that. A robot that never shows up may check the cloud's own certificate (pinning): nothing in Home Assistant can change that.

Then add the integration, choose **Local server (Bumper, experimental)** and fill in:

| Field | Example |
|---|---|
| REST address | `http://192.168.1.10:8007` |
| MQTT address | `mqtts://192.168.1.10:8883`, or `mqtt://192.168.1.10:1883` without TLS |
| Verify the MQTT server certificate | off (Bumper signs its certificate with its own authority) |

The e-mail and password may stay empty: Bumper accepts any account. The option names are the same as in Home Assistant's Ecovacs integration.

**Switching an existing robot** between the cloud and Bumper: on the integration's entry, choose **Reconfigure** and pick the other mode. The entry, the entities and their names stay as they are. (Before 0.2.15b10: delete the entry and add it again; Home Assistant gives the entities back their names, as long as the robot is the same.) A robot that has switched to Bumper no longer shows up in the yeedi app.

**Bumper in a Proxmox LXC container**: Docker inside an unprivileged container cannot raise the limits Bumper's Compose file asks for (`error setting rlimit type 8: operation not permitted`, then types 7, 1 and 9). Give them to the container on the Proxmox host, then restart it:

```
lxc.prlimit.memlock: unlimited
lxc.prlimit.nofile: 1048576
lxc.prlimit.fsize: unlimited
lxc.prlimit.as: unlimited
```

(lines added to `/etc/pve/lxc/<id>.conf`; the container also needs `nesting=1,keyctl=1`).

## Room and zone cleaning

The simplest way in an automation is the `yeedi.clean_rooms` action, which accepts room numbers or the names shown on the map:

```yaml
action: yeedi.clean_rooms
target:
  entity_id: vacuum.yeedi
data:
  rooms: ["Kitchen", 3]
  cleanings: 1          # 1 or 2 passes
```

and `yeedi.clean_zone` cleans a rectangle, given in metres from the map origin (the card shows the robot coordinates while you draw a zone). The robot works in millimetres, so use up to 3 decimals: `-1.051` is 1051 mm, the value you see in the logs:

```yaml
action: yeedi.clean_zone
target:
  entity_id: vacuum.yeedi
data:
  zone: [-1.5, 0.2, 1.0, 2.4]   # x1, y1, x2, y2
```

Rooms are also exposed as native segments: in the UI, the vacuum's more-info dialog lets you pick rooms, and in an automation:

```yaml
action: vacuum.clean_area
target:
  entity_id: vacuum.yeedi
data:
  segments:
    - "874128701_2"   # <map id>_<room id>, as listed by the entity
```

or with the raw room ids:

```yaml
action: vacuum.send_command
target:
  entity_id: vacuum.yeedi
data:
  command: spot_area
  params:
    rooms: "2,1,3"
    cleanings: 1
```

The room ids and names are in the `rooms` attribute of the vacuum entity.

### When the robot refuses to start

A robot that cannot start reports an error for about a second, then is "docked" again. The integration keeps the reason and fires an event, which an automation can turn into a notification:

```yaml
triggers:
  - trigger: event
    event_type: yeedi_start_refused
actions:
  - action: notify.mobile_app_phone
    data:
      title: Vacuum
      message: "Start refused: {{ trigger.event.data.problem }}"
```

The event carries `entity_id`, `problem` (the state of the problem sensor: `no_dustbin`, `lifted`, `low_battery`…), `code` (the robot's own code) and `at`.

## Map card

The integration ships its own Lovelace card, loaded automatically (no extra resource to add):

<p align="center">
  <img src="docs/card-zone.png" width="300" alt="Map card in zone mode: a rectangle drawn on the plan, no-mop zone and virtual wall">&nbsp;&nbsp;
  <img src="docs/card-dark.png" width="300" alt="Map card in a dark theme">
</p>

*Previews rendered with a fictional flat; the card draws the outlines your robot reports.*

```yaml
type: custom:yeedi-map-card
entity: vacuum.yeedi_vac_max
title: Vacuum          # optional
room_names:            # optional: your own room names (room id -> name)
  2: Living room
  3: Bedroom
show:                  # optional: everything is shown by default, hide what you don't want
  trace: false
  station: false
```

<p>
  <img src="docs/card-compact.png" width="300" alt="Compact map card: map and clean buttons only">&nbsp;&nbsp;
  <img src="docs/card-no-map.png" width="300" alt="Map card without the map: rooms as buttons, suction and water">
</p>

*Left: `show: {trace: false, zone: false, suction: false, water: false, station: false, footer: false}`. Right: `show: {map: false, footer: false}`.*

Parts you can hide with `show`: `name`, `status`, `battery`, `battery_percent` (the percentage next to the battery icon), `tanks` (station water alerts), `map`, `floor` (walls and floor of the robot's map behind the rooms), `room_names`, `restrictions` (no-mop zones and virtual walls), `dock`, `robot`, `trace`, `buttons` (clean, pause, resume, stop, dock), `zone`, `suction`, `water`, `station`, `footer` (last cleaning or progress), and `history` (the last 3 cleanings, hidden unless you set `history: true`). The card editor has the same switches under "What the card shows". Without the map, the rooms show as buttons. The older `controls: false` still works.

While the robot cleans, or is paused, the map shows the rooms (in their order) or the zone of the job the robot reports, wherever it was started. When it is paused, **Resume** carries on with that job, the square next to it ends it (the robot stays where it is) and **Dock** sends the robot back to its base, the job still paused. Rooms picked while the robot is paused start a new job: the paused one is stopped first. **Resume** always carries on with the paused job. `vacuum.start` (an automation) carries on with a job left paused on the dock for 6 hours; after that it cleans the whole home again (`vacuum.send_command` with `command: resume` resumes whatever the age).

<p align="center">
  <img src="docs/card-paused.png" width="300" alt="Map card with the robot paused: the rooms of its job, Resume with its stop button, and Dock">
</p>

Room names come, in this order, from `room_names`, from the Home Assistant area each room is associated with (vacuum entity settings → segments), and from the robot. The area names are also the ones of the sensors (current room, last cleaning), of the *cleaning ended* event and of `yeedi.clean_rooms`.

Tap rooms to choose them (the numbers give the cleaning order), then **Clean**; **x2** cleans them twice. With no room chosen, **Clean** starts a full cleaning. After a tap the button stays grey until the robot reports its new state. The trace is drawn from the positions the robot reports while it cleans, as a band the width of the robot. The robot only sends its outlines as coarse staircases: the card absorbs steps shorter than 22 cm and keeps the angles straight.

**Zone** switches the map to zone mode: draw a rectangle on the plan, then **Clean the zone** (the robot's `custom_area` command). The robot cleans a zone in strips of about 30 cm and does a thinner rectangle in a single straight line, so the card and `yeedi.clean_zone` widen each side to at least 1 m (around what you drew), as the yeedi app does. No-mop zones and virtual walls set in the yeedi app are drawn in red; the robot applies them whatever you start from Home Assistant.

yeedi robots only send the outline of their rooms now and then, mostly while cleaning. The integration asks for the outlines when a cleaning starts and keeps them once received, so the map may stay empty until the first cleaning after installation. Until then, the card shows the rooms as a list to choose from.

## Known limitations

- Only the yeedi vac max, the yeedi vac station, the yeedi M16 Infinity, the yeedi M12 Pro+ and the yeedi 2 hybrid have been tested. Other models may expose different settings or report their map differently.
- Room names are the generic ones reported by the robot (Living room, Bedroom…). Custom names from the yeedi app are not available through the cloud API.
- The walls and floor behind the rooms are the robot's map image, fetched when a card shows the map and after a cleaning; a robot that does not answer the image requests, or whose image has no wall (yeedi vac max: it only says where the robot went), only gets the outline of its rooms. The robot cuts the outline of a large room at about 2048 characters; such a room is rebuilt from the robot's map image when it can be, else closed with a right angle (#5).
- The remaining time is an estimate: it starts from the room areas (1.2 min/m²) and improves with each cleaning, as the integration learns how long each room takes. A zone cleaning is estimated from its area, for one pass.
- The robot does not report the mop-only setting: the integration keeps the last one set from Home Assistant. Changing the suction level in the yeedi app turns mop only off in Home Assistant.
- The account must not require a device verification e-mail more than once; if yeedi asks for a code, the flow will prompt for it.

## Troubleshooting

- **"Mop only" sends the robot straight back to the dock**: the robot refuses to start without the mop plate attached (it says so out loud). Attach the plate, or pick a suction level.
- **No "Empty the dustbin" button / auto-empty setting**: the station is optional on several models, so these entities are created only when you turn on *Auto-empty station* in the integration's options (Settings → Integrations → yeedi → Configure).

**No robot found after signing in.** Check that the robot shows up in the yeedi app with the same account and country. Robots the integration does not know yet are logged at startup (`Robot … is not supported yet`): open an issue with that log line.

**Reporting a problem.** Settings → Devices & services → yeedi → ⋮ → *Download diagnostics*, and attach the file to the issue. It holds the last exchanges with the robot (what it was sent, what it answered), which is often enough without a debug log. Your e-mail, the robot identifiers and network details are removed, and the map holds no coordinates.

**yeedi asks for a verification code.** New locations trigger an e-mail with a code; the setup flow prompts for it. If the code is refused, request a new one from the flow rather than reusing an old e-mail.

**The map card is empty (no rooms drawn).** The robot sends the room outlines mostly while cleaning. Start a cleaning from the card or the app; the outlines are requested at that moment and kept afterwards. Until then the card lists the rooms as buttons.

**Room names are wrong or generic.** Associate each room with a Home Assistant area in the vacuum entity settings (⚙ → *Clean rooms*); the card follows that. Names given in the yeedi app are not available through the cloud API.

**The card does not reflect an update.** The card URL carries a fingerprint of the file, so a Home Assistant restart is enough; if an old version still shows, hard-refresh the page (Ctrl+F5).

**Something else.** Download the diagnostics from the device page (⋮ → *Download diagnostics*; credentials and identifiers are redacted) and attach them to the issue, together with the Home Assistant log lines mentioning `yeedi` or `deebot_client`.

## Credits

- [deebot-client](https://github.com/DeebotUniverse/client.py) and the Home Assistant Ecovacs integration, which this integration is built on.
- [ecovacs-deebot.js](https://github.com/mrbungle64/ecovacs-deebot.js), whose yeedi support documented the login differences.

## License

This integration is licensed under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later).

- `auth.py` adapts the login methods of [deebot-client](https://github.com/DeebotUniverse/client.py) (GPL-3.0).
- `controller.py`, `entity.py` and parts of `config_flow.py` are derived from the Home Assistant Ecovacs integration, Copyright Home Assistant authors, licensed under the Apache License 2.0.

See [NOTICE](NOTICE) for details.

## Disclaimer

This is a community project, not affiliated with, endorsed by or supported by yeedi or Ecovacs. yeedi and Ecovacs are trademarks of their respective owners; the brand images are used only to identify the devices this integration works with.
