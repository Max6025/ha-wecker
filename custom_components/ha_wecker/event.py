"""Ereignis-Entitaeten: die Quittierung an der Schaltbox (siehe quittung.py)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    from .box import BoxCoordinator, entitaeten as box_entitaeten

    obj = hass.data[DOMAIN][entry.entry_id]
    if isinstance(obj, BoxCoordinator):
        async_add_entities(box_entitaeten(obj, "event"))
