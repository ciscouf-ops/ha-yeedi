"""Tests for the room → Home Assistant area names sent to the card."""

from __future__ import annotations

from homeassistant.helpers import area_registry as ar, entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yeedi.const import DOMAIN
from custom_components.yeedi.websocket_api import _area_names, _find_map_data


async def test_area_names(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    areas = ar.async_get(hass)
    corridor = areas.async_create("Couloir")
    registry = er.async_get(hass)
    reg_entry = registry.async_get_or_create("vacuum", DOMAIN, "did123_vacuum", config_entry=entry)
    registry.async_update_entity_options(
        reg_entry.entity_id, "vacuum", {"area_mapping": {corridor.id: ["m1_1"], "ghost": ["m1_2"]}}
    )
    assert _area_names(hass, reg_entry.entity_id) == {"1": "Couloir"}
    assert _area_names(hass, "vacuum.unknown") == {}


async def test_find_map_data_needs_a_yeedi_entity(hass) -> None:
    registry = er.async_get(hass)
    other = registry.async_get_or_create("vacuum", "other", "x")
    assert _find_map_data(hass, other.entity_id) is None
    assert _find_map_data(hass, "vacuum.nope") is None


async def test_area_names_are_the_room_names_everywhere(hass, device) -> None:
    """Sensors, history and yeedi.clean_rooms use the area a room is associated with."""
    from custom_components.yeedi.map_data import YeediMapData

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    kitchen = ar.async_get(hass).async_create("Cuisine")
    registry = er.async_get(hass)
    did = device.device_info["did"]
    reg_entry = registry.async_get_or_create("vacuum", DOMAIN, f"{did}_vacuum", config_entry=entry)
    map_data = YeediMapData(hass, device)
    map_data._rooms = {
        1: {"id": 1, "name": "Living Room", "outline": []},
        2: {"id": 2, "name": "Kitchen", "outline": []},
    }
    assert map_data.room_names() == {1: "Living Room", 2: "Kitchen"}
    registry.async_update_entity_options(
        reg_entry.entity_id, "vacuum", {"area_mapping": {kitchen.id: ["m1_2", "m1_9"]}}
    )
    # Room 9 is not on the map: no name for it.
    assert map_data.room_names() == {1: "Living Room", 2: "Cuisine"}


async def _subscribed(hass, hass_ws_client, device, **subscribe):
    """A yeedi vacuum with its map data, and a WebSocket client subscribed to its map."""
    from unittest.mock import MagicMock

    from homeassistant.setup import async_setup_component

    from custom_components.yeedi.map_data import YeediMapData
    from custom_components.yeedi.websocket_api import async_register

    await async_setup_component(hass, "websocket_api", {})
    async_register(hass)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    map_data = YeediMapData(hass, device)
    map_data._map_id = "m1"
    map_data._rooms = {1: {"id": 1, "name": "Kitchen", "outline": [[0, 0], [1000, 0], [1000, 1000]]}}
    entry.runtime_data = MagicMock(map_data={device.device_info["did"]: map_data})
    vacuum = er.async_get(hass).async_get_or_create(
        "vacuum", DOMAIN, f"{device.device_info['did']}_vacuum", config_entry=entry
    )
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "yeedi/map/subscribe", "entity_id": vacuum.entity_id, **subscribe})
    assert (await client.receive_json())["success"]
    return map_data, client


async def test_the_card_gets_only_what_changed(hass, hass_ws_client, device) -> None:
    """Sent again at every position: the outlines only when they change, the trace as its new points."""
    map_data, client = await _subscribed(hass, hass_ws_client, device, partial=True)
    first = (await client.receive_json())["event"]
    assert first["rooms"][0]["name"] == "Kitchen"
    assert first["trace"] == [] and "trace_add" not in first

    map_data._trace.append([10, 20])
    map_data._notify()
    second = (await client.receive_json())["event"]
    assert "rooms" not in second and "walls" not in second and "no_mop" not in second
    assert "trace" not in second
    assert second["trace_add"] == [[10, 20]]

    map_data._notify()  # nothing new: no trace at all
    third = (await client.receive_json())["event"]
    assert "trace" not in third and "trace_add" not in third

    # A new outline goes; a trace that starts again goes whole.
    map_data._rooms[1]["outline"] = [[0, 0], [2000, 0], [2000, 2000]]
    map_data._trace = [[5, 5]]
    map_data._trace_version += 1
    map_data._notify()
    fourth = (await client.receive_json())["event"]
    assert fourth["rooms"][0]["outline"][1] == [2000, 0]
    assert fourth["trace"] == [[5, 5]]


async def test_an_older_card_gets_the_whole_map(hass, hass_ws_client, device) -> None:
    """A card still in a browser's cache does not ask for partial updates."""
    map_data, client = await _subscribed(hass, hass_ws_client, device)
    await client.receive_json()
    map_data._trace.append([10, 20])
    map_data._notify()
    again = (await client.receive_json())["event"]
    assert again["rooms"][0]["name"] == "Kitchen"
    assert again["trace"] == [[10, 20]]


async def test_area_names_of_the_current_map_only(hass) -> None:
    """The rooms of every map stay mapped: room 1 of another map is another room."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    areas = ar.async_get(hass)
    kitchen, bedroom = areas.async_create("Cuisine"), areas.async_create("Chambre")
    registry = er.async_get(hass)
    reg_entry = registry.async_get_or_create("vacuum", DOMAIN, "did123_vacuum", config_entry=entry)
    registry.async_update_entity_options(
        reg_entry.entity_id, "vacuum", {"area_mapping": {kitchen.id: ["m1_1"], bedroom.id: ["m2_1"]}}
    )
    assert _area_names(hass, reg_entry.entity_id, "m1") == {"1": "Cuisine"}
    assert _area_names(hass, reg_entry.entity_id, "m2") == {"1": "Chambre"}
