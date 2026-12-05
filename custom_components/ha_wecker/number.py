"""Blinktakt je Lampe der Signalsaeule.

Zu jedem Schalter "blinkt" (switch.py) gehoert eine Zahl: die Periode in
Millisekunden, halb an, halb aus. 1000 ist ein Hertz. Sie ist eine Einstellung
in Home Assistant und bleibt ueber Neustarts erhalten; getaktet wird in der
Saeule. Wer sie aendert, waehrend die Lampe blinkt, sieht den neuen Takt
sofort.
"""
from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    BLINK_TAKT_MAX_MS,
    BLINK_TAKT_MIN_MS,
    BLINK_TAKT_STANDARD_MS,
    DOMAIN,
    ROLLE_NOTHALT,
    ROLLE_STUFE,
    ROLLE_TON,
)
from .entity import SaeuleEntity
from .saeule import SaeuleCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    obj = hass.data[DOMAIN][entry.entry_id]
    from .box import BoxCoordinator, entitaeten as box_entitaeten

    if isinstance(obj, BoxCoordinator):
        async_add_entities(box_entitaeten(obj, "number"))
        return
    if not isinstance(obj, SaeuleCoordinator):
        return
    async_add_entities(
        BlinktaktNumber(obj, r["nr"])
        for r in [
            *obj.leuchten(ROLLE_STUFE),
            *obj.leuchten(ROLLE_TON),
            *obj.leuchten(ROLLE_NOTHALT),
        ]
    )


class BlinktaktNumber(SaeuleEntity, RestoreNumber):
    """Die Blinkperiode eines Ausgangs in Millisekunden."""

    _attr_native_min_value = BLINK_TAKT_MIN_MS
    _attr_native_max_value = BLINK_TAKT_MAX_MS
    _attr_native_step = 100
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:metronome"

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, f"blinktakt_{nr}")
        self.nr = nr
        r = coordinator.relais(nr) or {}
        name = "Not-Halt LED" if r.get("rolle") == ROLLE_NOTHALT else (r.get("name") or f"Leuchte {nr}")
        self._attr_name = f"{name} Blinktakt"

    @property
    def available(self) -> bool:
        # Eine Einstellung: sie gilt auch, wenn die Saeule gerade vom Netz ist
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        alt = await self.async_get_last_number_data()
        if alt is not None and alt.native_value is not None:
            self.coordinator.blink_takt[self.nr] = int(alt.native_value)

    @property
    def native_value(self) -> float:
        return float(self.coordinator.blink_takt.get(self.nr) or BLINK_TAKT_STANDARD_MS)

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.blink_takt[self.nr] = int(value)
        self.async_write_ha_state()
        # Blinkt die Lampe gerade, gilt der neue Takt sofort
        if self.coordinator.last_update_success and self.coordinator.blinkt(self.nr):
            try:
                await self.coordinator.async_blinken(self.nr, True)
            except Exception as err:  # noqa: BLE001
                raise HomeAssistantError(str(err)) from err
