"""Capability sheets for Yeedi robots.

The 950-type sheet (yeedi vac max, class 04z443, and its siblings) was written from the
Deebot OZMO 950 sheet of deebot-client (yna5xi) and the yeedi models of ecovacs-deebot.js
(library/models.js: 950type, spot_area, custom_area, mopping_system, auto_empty_station,
clean_speed, map_image_supported). Suction levels: Standard / Max / Max+ (no quiet level
on these models, as in the yeedi app). The recent models reuse the sheet of the DEEBOT
they are built on (see ``_on_t90_omni``).
"""

from __future__ import annotations

from dataclasses import replace

from deebot_client.capabilities import (
    Capabilities,
    CapabilityClean,
    CapabilityCleanAction,
    CapabilityCustomCommand,
    CapabilityEvent,
    CapabilityExecute,
    CapabilityLifeSpan,
    CapabilityMap,
    CapabilitySet,
    CapabilitySetEnable,
    CapabilitySettings,
    CapabilitySetTypes,
    CapabilityStation,
    CapabilityStats,
    CapabilityExecuteTypes,
    CapabilityWater,
    DeviceType,
)
from deebot_client.commands.json.advanced_mode import GetAdvancedMode, SetAdvancedMode
from deebot_client.commands.json.battery import GetBattery
from deebot_client.commands.json.carpet import (
    GetCarpetAutoFanBoost,
    SetCarpetAutoFanBoost,
)
from deebot_client.commands import StationAction
from deebot_client.commands.json.auto_empty import GetAutoEmpty, SetAutoEmpty
from deebot_client.commands.json.charge import Charge
from deebot_client.commands.json.charge_state import GetChargeState
from deebot_client.commands.json.clean import GetCleanInfo
from deebot_client.commands.json.clean_logs import GetCleanLogs
from deebot_client.commands.json.clear_map import ClearMap
from deebot_client.commands.json.continuous_cleaning import (
    GetContinuousCleaning,
    SetContinuousCleaning,
)
from deebot_client.commands.json.custom import CustomCommand
from deebot_client.commands.json.error import GetError
from deebot_client.commands.json.fan_speed import GetFanSpeed, SetFanSpeed
from deebot_client.commands.json.life_span import GetLifeSpan, ResetLifeSpan
from deebot_client.commands.json.map import (
    GetMajorMap,
    GetMinorMap,
    SetMajorMap,
)
from deebot_client.commands.json.multimap_state import (
    GetMultimapState,
    SetMultimapState,
)
from deebot_client.commands.json.network import GetNetInfo
from deebot_client.commands.json.ota import GetOta
from deebot_client.commands.json.play_sound import PlaySound
from deebot_client.commands.json.pos import GetPos
from deebot_client.commands.json.relocation import SetRelocationState
from deebot_client.commands.json.stats import GetStats, GetTotalStats
from deebot_client.commands.json.volume import GetVolume, SetVolume
from deebot_client.commands.json.water_info import GetWaterInfo, SetWaterInfo
from deebot_client.const import DataType
from deebot_client.events import (
    AdvancedModeEvent,
    AvailabilityEvent,
    BatteryEvent,
    CachedMapInfoEvent,
    CarpetAutoFanBoostEvent,
    CleanLogEvent,
    ContinuousCleaningEvent,
    CustomCommandEvent,
    ErrorEvent,
    FanSpeedEvent,
    FanSpeedLevel,
    LifeSpan,
    LifeSpanEvent,
    MajorMapEvent,
    MapChangedEvent,
    MapTraceEvent,
    MultimapStateEvent,
    OtaEvent,
    PositionsEvent,
    ReportStatsEvent,
    RoomsEvent,
    StateEvent,
    StationEvent,
    StatsEvent,
    TotalStatsEvent,
    VolumeEvent,
    water_info,
)
from deebot_client.events import auto_empty
from deebot_client.events.auto_empty import AutoEmptyEvent
from deebot_client.events.network import NetworkInfoEvent
from deebot_client.models import StaticDeviceInfo

from deebot_client.commands.json.clean import CleanV2
from deebot_client.hardware import cgkjbx as _deebot_t90_pro_omni

from .commands import (
    CleanAreaOrCleanAreaV2,
    CleanAreaV2OrCleanArea,
    CleanOrCleanV2,
    CleanV2OrClean,
    EmptyDustbin,
    GetCleanInfoJob,
    GetCleanInfoV2Job,
    GetLifeSpanOrEach,
    GetMapInfoV2,
    GetMapSetOrV2,
    GetMapTraceOrInfo,
    GetYeediMapSetV2,
    PlanSpotAreaV2,
    SpotAreaOrFreeCleanV2,
    OnYeediMapInfoV2,
    PushedLifeSpan,
    PushedMapSubSet,
    PushedMinorMap,
    StationActionOrEmptyDustbin,
    YeediReportStats,
)


def _station(*, act_start: bool = False) -> CapabilityStation:
    """Auto-empty station capabilities.

    With ``act_start`` (yeedi vac station) the dustbin is emptied with
    ``setAutoEmpty act:start`` and auto-empty is only on or off, without a frequency.
    """
    return CapabilityStation(
        action=CapabilityExecuteTypes(
            # Other stations: stationAction, or the vac station way if not supported.
            EmptyDustbin if act_start else StationActionOrEmptyDustbin,
            types=(StationAction.EMPTY_DUSTBIN,),
        ),
        auto_empty=CapabilitySetTypes(
            event=AutoEmptyEvent,
            get=[GetAutoEmpty()],
            set=SetAutoEmpty,
            types=()
            if act_start
            else (auto_empty.Frequency.AUTO, auto_empty.Frequency.SMART),
        ),
        # The yeedi stations do not answer getStationState: nothing to poll.
        state=CapabilityEvent(StationEvent, []),
    )


def yeedi_950_capabilities(
    *,
    station: bool = True,
    act_start: bool = False,
    clean_v2_first: bool = False,
    multi_map: bool = True,
    map_set_v2: bool = False,
    round_mop: bool = False,
    plain_spot_area: bool = False,
) -> StaticDeviceInfo:
    """Return the capabilities of a Yeedi 950-type robot.

    With ``clean_v2_first`` cleaning is sent with ``clean_V2`` first, then ``clean`` if
    the robot does not know it: some robots answer "ok" to ``clean`` and do nothing.
    The rooms (ids and names) are asked with ``getMapSet``, then ``getMapSet_V2`` if the
    robot leaves it unanswered; with ``map_set_v2`` ``getMapSet_V2`` comes first, the
    only form some robots answer (the yeedi cube). Their outlines come with
    ``onMapInfo_V2`` either way. With ``round_mop`` the mop pad is among the consumables. With
    ``plain_spot_area`` a room cleaning is ``clean_V2`` ``spotArea`` with the type and
    the rooms alone, as the yeedi app sends it to the cube (issue #15): the full
    payload of ``PlanSpotAreaV2`` (the vac 2 pro way) is answered "ok" and ignored.
    """
    components = [LifeSpan.BRUSH, LifeSpan.FILTER, LifeSpan.SIDE_BRUSH]
    if round_mop:
        components.append(LifeSpan.ROUND_MOP)
    map_set = GetYeediMapSetV2 if map_set_v2 else GetMapSetOrV2
    return StaticDeviceInfo(
        DataType.JSON,
        Capabilities(
            device_type=DeviceType.VACUUM,
            availability=CapabilityEvent(
                AvailabilityEvent, [GetBattery(is_available_check=True)]
            ),
            battery=CapabilityEvent(BatteryEvent, [GetBattery()]),
            charge=CapabilityExecute(Charge),
            clean=CapabilityClean(
                # clean, or clean_V2 on a robot that only knows the latter
                # (clean_V2 first on the robots of _CLEAN_V2_FIRST).
                action=CapabilityCleanAction(
                    command=CleanV2OrClean,
                    area=CleanAreaV2OrCleanArea if plain_spot_area else PlanSpotAreaV2,
                )
                if clean_v2_first
                else CapabilityCleanAction(
                    command=CleanOrCleanV2, area=CleanAreaOrCleanAreaV2
                ),
                continuous=CapabilitySetEnable(
                    ContinuousCleaningEvent,
                    [GetContinuousCleaning()],
                    SetContinuousCleaning,
                ),
                log=CapabilityEvent(CleanLogEvent, [GetCleanLogs()]),
            ),
            custom=CapabilityCustomCommand(
                event=CustomCommandEvent, get=[], set=CustomCommand
            ),
            error=CapabilityEvent(ErrorEvent, [GetError()]),
            fan_speed=CapabilitySetTypes(
                event=FanSpeedEvent,
                get=[GetFanSpeed()],
                set=SetFanSpeed,
                types=(
                    FanSpeedLevel.NORMAL,
                    FanSpeedLevel.MAX,
                    FanSpeedLevel.MAX_PLUS,
                ),
            ),
            life_span=CapabilityLifeSpan(
                types=tuple(components),
                event=LifeSpanEvent,
                get=[GetLifeSpan(components)],
                reset=ResetLifeSpan,
            ),
            map=CapabilityMap(
                cached_info=CapabilityEvent(
                    CachedMapInfoEvent, [GetMapInfoV2(map_set=map_set)]
                ),
                changed=CapabilityEvent(MapChangedEvent, []),
                clear=CapabilityExecute(ClearMap),
                major=CapabilitySet(MajorMapEvent, [GetMajorMap()], SetMajorMap),
                minor=CapabilityExecute(GetMinorMap),
                multi_state=(
                    CapabilitySetEnable(
                        MultimapStateEvent, [GetMultimapState()], SetMultimapState
                    )
                    if multi_map
                    else None
                ),
                position=CapabilityEvent(PositionsEvent, [GetPos()]),
                relocation=CapabilityExecute(SetRelocationState),
                rooms=CapabilityEvent(RoomsEvent, [GetMapInfoV2(map_set=map_set)]),
                set=CapabilityExecute(map_set),
                trace=CapabilityEvent(
                    MapTraceEvent, [GetMapTraceOrInfo()]
                ),
            ),
            network=CapabilityEvent(NetworkInfoEvent, [GetNetInfo()]),
            play_sound=CapabilityExecute(PlaySound),
            settings=CapabilitySettings(
                advanced_mode=CapabilitySetEnable(
                    AdvancedModeEvent, [GetAdvancedMode()], SetAdvancedMode
                ),
                carpet_auto_fan_boost=CapabilitySetEnable(
                    CarpetAutoFanBoostEvent,
                    [GetCarpetAutoFanBoost()],
                    SetCarpetAutoFanBoost,
                ),
                ota=CapabilityEvent(OtaEvent, [GetOta()]),
                volume=CapabilitySet(VolumeEvent, [GetVolume()], SetVolume),
            ),
            # The clean info also tells the job (rooms, zone) for the map card;
            # getCleanInfo_V2 if the robot does not know getCleanInfo.
            state=CapabilityEvent(StateEvent, [GetChargeState(), GetCleanInfoJob()]),
            station=_station(act_start=act_start) if station else None,
            stats=CapabilityStats(
                clean=CapabilityEvent(StatsEvent, [GetStats()]),
                report=CapabilityEvent(ReportStatsEvent, []),
                total=CapabilityEvent(TotalStatsEvent, [GetTotalStats()]),
            ),
            water=CapabilityWater(
                amount=CapabilitySetTypes(
                    event=water_info.WaterAmountEvent,
                    get=[GetWaterInfo()],
                    set=SetWaterInfo,
                    types=(
                        water_info.WaterAmount.LOW,
                        water_info.WaterAmount.MEDIUM,
                        water_info.WaterAmount.HIGH,
                        water_info.WaterAmount.ULTRAHIGH,
                    ),
                ),
                mop_attached=CapabilityEvent(
                    water_info.MopAttachedEvent, [GetWaterInfo()]
                ),
            ),
        ),
    )


# Yeedi model classes using the 950-type JSON protocol, and what kind of dock they have.
# Sources: ecovacs-deebot.js (library/models.js, KnownYeediModels) and the yeedi product pages.
# The models tested on a real robot are marked in the README; the others share the same
# protocol family ("QRP"/"BL_QRP" in the Ecovacs cloud) and are declared on a
# best-effort basis, with the fallbacks of ``commands`` for what they may not know.
# The Floor 3 Station / Floor 3+ family (t5e5o6, kd0una, t6kipw, u3bsxq, rwp09o) is not
# listed here on purpose: deebot-client ships its own, more complete sheets for them.
#
# Dock kinds:
#   "empty"  - auto-empty station (dust bag) exists or is sold as an option; the station
#              entities are created only when the "station" option of the entry is on.
#   "mop"    - mop-washing/drying station: no auto-empty, so no station entities (yet).
#   "none"   - plain charging dock.
# Stations emptied with ``setAutoEmpty act:start`` instead of ``stationAction``
# (checked on a real yeedi vac station, firmware 1.2.9).
_EMPTY_WITH_ACT = {"mnx7f4"}
# Robots that answer "ok" to ``clean`` but do not move: cleaning goes with ``clean_V2``
# first. The yeedi vac 2 pro (firmware 1.7.8, issue #9) answered code 0 to ``clean``
# for a full and a room cleaning and stayed on its dock. The models released with it or
# after it on the same protocol get the same order (vac 2, sold with the vac 2 pro, and
# the cube): if one of them does not know clean_V2, ``clean`` is sent instead.
_CLEAN_V2_FIRST = {"aaxesz", "9t30w8", "6r6dbt"}
# Robots that only give their rooms (ids and names) to ``getMapSet_V2``: the yeedi cube
# (issue #15) leaves ``getMapSet`` unanswered, and pushes ``onMapSet_V2`` like the
# recent DEEBOTs; its outlines come with ``onMapInfo_V2`` as on the other yeedi. The
# vac 2 pro pushes ``onMapSet_V2`` too but answers ``getMapSet`` (issue #9 logs).
_MAP_SET_V2 = {"6r6dbt"}
# Robots that take a room cleaning as the app sends it to them, ``clean_V2`` with
# ``{"type": "spotArea", "value": "<rooms>"}`` and nothing else (issue #15, debug log
# of the app): the cube answers "ok" to the full payload of the vac 2 pro and stays put.
_PLAIN_SPOT_AREA = {"6r6dbt"}
# Robots with a mop pad among their consumables (the cube answers ``roundMop`` in
# ``getLifeSpan`` without being asked, issue #15).
_ROUND_MOP = {"6r6dbt"}
# Robots without the yeedi "mop only" setting (setMopMute answered errno 500 on the
# vac 2 pro, issue #9): the suction has no "mop only" level there.
NO_MOP_ONLY = {"aaxesz"}
# Robots that keep a single map: they do not answer ``getMultiMapState`` (checked on a
# real yeedi vac max, firmware 1.2.9: no answer, a warning at every start). No
# "several maps" switch and no "active map" select there.
_NO_MULTI_MAP = {"04z443"}
# Recent models built on an Ecovacs DEEBOT: they reuse its deebot-client sheet instead of
# the 950-type one. The M16 Infinity has the hardware of the DEEBOT T90 Omni (OZMO Roller
# 3.0 mop, TruEdge 3.0, omni station with hot-water washing and hot-air drying); its
# sheet (class cgkjbx, same as 7fpaed and k2iwaq) is the base. Checked on a real M16
# (issue #2): it answers "rcp not support" to ``clean``, so it cleans with ``clean_V2``
# like the DEEBOT T80 Omni.


def _on_t90_omni(
    action: CapabilityCleanAction,
    life_spans: tuple[LifeSpan, ...] | None = None,
) -> StaticDeviceInfo:
    """T90 Omni sheet with the yeedi fallbacks.

    ``life_spans`` narrows the components to the ones the robot is known to answer;
    without it the twelve components of the T90 are kept. Either way they are asked
    with ``GetLifeSpanOrEach``, which asks for them one by one if the robot refuses
    the list (it refuses the whole list for one component it does not know).
    """
    info = _deebot_t90_pro_omni.get_device_info()
    caps = info.capabilities
    station = caps.station
    if station is not None:
        station = replace(
            station,
            action=replace(station.action, execute=StationActionOrEmptyDustbin),
        )
    types = life_spans if life_spans is not None else tuple(caps.life_span.types)
    life_span = replace(caps.life_span, types=types, get=[GetLifeSpanOrEach(types)])
    # Same clean info, which also tells the job (rooms, zone) for the map card.
    state = replace(
        caps.state,
        get=[
            GetCleanInfoV2Job() if isinstance(command, GetCleanInfo) else command
            for command in caps.state.get
        ],
    )
    # The rooms with ha-yeedi's reader: the T90 asks them with getMapSet_V2 (at start
    # and on every onMapSet_V2), and a yeedi may answer 9 fields per room, as the cube
    # does (issue #15), where deebot-client knows 10 to 12; those are left to it.
    map_ = replace(caps.map, set=CapabilityExecute(GetYeediMapSetV2))
    return replace(
        info,
        capabilities=replace(
            caps,
            clean=replace(caps.clean, action=action),
            life_span=life_span,
            map=map_,
            state=state,
            station=station,
        ),
    )


def _m16_infinity() -> StaticDeviceInfo:
    return _on_t90_omni(CapabilityCleanAction(command=CleanV2, area=SpotAreaOrFreeCleanV2))


# Components the yeedi M12 Pro+ (class 6801mm, firmware 1.70.0) answers to
# ``getLifeSpan``, each asked alone on a real robot. It refuses dustBucket,
# dustContainerFilter, heavyDutyCleaningSolution and dModule (code 20004).
_M12_PRO_PLUS_LIFE_SPANS = (
    LifeSpan.BRUSH,
    LifeSpan.CLEANING_SOLUTION,
    LifeSpan.DUST_BAG,
    LifeSpan.FILTER,
    LifeSpan.MOP_WASHING_TRAY,
    LifeSpan.ROUND_MOP,
    LifeSpan.SIDE_BRUSH,
    LifeSpan.STRAINER,
    LifeSpan.UNIT_CARE,
)


def _m12_pro_plus() -> StaticDeviceInfo:
    """yeedi M12 Pro+: omni station (dust bag, mop washing), on the T90 Omni base.

    Checked on a real robot: every query of the T90 sheet is answered except the
    lifespan list, and ``getCleanInfo`` is "rcp not support" while
    ``getCleanInfo_V2`` works, so it is a ``clean_V2`` robot; ``clean`` is kept as the
    fallback since starting a cleaning was not tried.
    """
    return _on_t90_omni(
        CapabilityCleanAction(command=CleanV2OrClean, area=SpotAreaOrFreeCleanV2),
        life_spans=_M12_PRO_PLUS_LIFE_SPANS,
    )


def experimental_device_info() -> StaticDeviceInfo:
    """Sheet for a yeedi model nobody has reported yet (unknown class).

    The recent yeedi models are built on recent Ecovacs DEEBOTs, so they start from
    the M16 Infinity base (DEEBOT T90 Omni), with the fallbacks of ``commands``
    (``clean_V2`` first, as recent robots expect it, or ``clean``; ``stationAction`` or
    ``setAutoEmpty act:start``): what the robot does not support stays unavailable.
    """
    return _on_t90_omni(
        CapabilityCleanAction(command=CleanV2OrClean, area=SpotAreaOrFreeCleanV2)
    )


# The M12 Pro Gen2 (class 8a5jkt, firmware 1.13.0, issue #13) answers like the M16
# Infinity: getCachedMapInfo, getMapSet_V2, quiet suction, water 0-50; every setting
# of the app works on that base, nothing to narrow.
_BASED_ON = {"4e64gs": _m16_infinity, "6801mm": _m12_pro_plus, "8a5jkt": _m16_infinity}
YEEDI_MODELS: dict[str, tuple[str, str]] = {
    "04z443": ("yeedi vac max", "empty"),  # station sold separately: entities behind the option
    "h041es": ("yeedi vac hybrid", "empty"),
    "mnx7f4": ("yeedi vac station", "empty"),
    "aaxesz": ("yeedi vac 2 pro", "empty"),  # station sold as an optional bundle
    "9t30w8": ("yeedi vac 2", "empty"),
    "6r6dbt": ("yeedi cube", "empty"),
    "p5nx9u": ("yeedi 2 hybrid", "none"),
    "vthpeg": ("yeedi mop station", "mop"),
    "zwvyi2": ("yeedi mop station pro", "mop"),
    # Checked on a real robot (issue #2), on the DEEBOT T90 Omni base: see _BASED_ON.
    "4e64gs": ("yeedi M16 Infinity", "empty"),
    # Checked on a real robot (firmware 1.70.0, omni station): see _m12_pro_plus.
    "6801mm": ("yeedi M12 Pro+", "empty"),
    # Checked on a real robot (firmware 1.13.0, issue #13), on the M16 Infinity base.
    "8a5jkt": ("yeedi M12 Pro Gen2", "empty"),
}


def model_name(class_: str) -> str | None:
    """Return the marketing name of a Yeedi class, if known."""
    return YEEDI_MODELS.get(class_, (None, ""))[0]


def register_yeedi_models() -> None:
    """Make the Yeedi models known to deebot-client, and the yeedi message readers.

    deebot-client loads its own sheets only when a robot of that class shows up, so the
    sheets registered here are the ones used for the classes of ``YEEDI_MODELS``. None of
    them has a sheet in deebot-client (the Floor 3 family, which has, is left out), and
    a class already in its table (loaded before, or registered at an earlier start) is
    left as it is.
    """
    from deebot_client import hardware  # noqa: PLC0415
    from deebot_client.messages.json import MESSAGES  # noqa: PLC0415

    MESSAGES[OnYeediMapInfoV2.NAME] = OnYeediMapInfoV2
    # The trace the vac 2 pro and the cube push (``onMapTrace_V2``, with ``info`` /
    # ``infoSize``) is read by deebot-client's ``getMapTrace`` reader, which does not
    # know that form (a warning at every refresh, issues #9 and #15): read it as the
    # answer to ``getMapTrace`` is, and left aside.
    MESSAGES["onMapTrace"] = GetMapTraceOrInfo
    # What the vac station pushes at the end of a cleaning: its report without a
    # cleaning id, and map messages with an empty body. Also the refusal it pushes for
    # a consumable it does not have.
    MESSAGES[YeediReportStats.NAME] = YeediReportStats
    for reader in (PushedMinorMap, PushedMapSubSet, PushedLifeSpan):
        # Pushed as ``get...``, ``on...`` or ``report...`` (the vac station ends a
        # cleaning with ``reportMinorMap_V2`` and ``reportMapSubSet_V2``): a name not
        # found here is looked up by deebot-client among its own commands.
        for prefix in ("get", "on", "report"):
            MESSAGES[prefix + reader.NAME.removeprefix("get")] = reader
    for model, (_name, dock) in YEEDI_MODELS.items():
        if model not in hardware._DEVICES:  # noqa: SLF001
            hardware._DEVICES[model] = (  # noqa: SLF001
                _BASED_ON[model]()
                if model in _BASED_ON
                else yeedi_950_capabilities(
                    station=dock == "empty",
                    act_start=model in _EMPTY_WITH_ACT,
                    clean_v2_first=model in _CLEAN_V2_FIRST,
                    multi_map=model not in _NO_MULTI_MAP,
                    map_set_v2=model in _MAP_SET_V2,
                    round_mop=model in _ROUND_MOP,
                    plain_spot_area=model in _PLAIN_SPOT_AREA,
                )
            )
        hardware._NOT_FOUND.discard(model)  # noqa: SLF001
