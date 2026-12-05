"""Schalter: die Leuchten der Signalsaeule und der Weckablauf am Wecker."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, FARBE_HINWEIS, ROLLE_NOTHALT, ROLLE_STUFE, ROLLE_TON, ROLLE_WARN, SIGNAL_ABLAUF
from .entity import SaeuleEntity, WeckerEntity
from .saeule import SaeuleCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    obj = hass.data[DOMAIN][entry.entry_id]
    if getattr(obj, "ablauf", None) is not None:
        async_add_entities([WeckablaufSwitch(obj)])
        return
    # Die Schaltbox bringt ihre Entitaeten selbst mit (box.py). Vor der Garage
    # pruefen: ihr Coordinator erbt von deren.
    from .box import BoxCoordinator, entitaeten as box_entitaeten

    if isinstance(obj, BoxCoordinator):
        async_add_entities(box_entitaeten(obj, "switch"))
        return
    if isinstance(obj, SaeuleCoordinator):
        saeule: list[SwitchEntity] = [
            LeuchteSwitch(obj, r["nr"]) for r in obj.leuchten(ROLLE_STUFE)
        ]
        saeule += [WarnleuchteSwitch(obj, r["nr"]) for r in obj.leuchten(ROLLE_WARN)]
        saeule += [TonSwitch(obj, r["nr"]) for r in obj.leuchten(ROLLE_TON)]
        saeule += [NotHaltLedSwitch(obj, r["nr"]) for r in obj.leuchten(ROLLE_NOTHALT)]
        # Je Stufe, fuer den Ton und die LED im Not-Halt ein Schalter "blinkt"
        saeule += [
            BlinktSwitch(obj, r["nr"])
            for r in [
                *obj.leuchten(ROLLE_STUFE),
                *obj.leuchten(ROLLE_TON),
                *obj.leuchten(ROLLE_NOTHALT),
            ]
        ]
        # Die Warnleuchte ist seit Firmware 1.26.0 raus. Ihr Schalter bliebe
        # sonst fuer immer als "nicht verfuegbar" in der Liste stehen.
        if not obj.leuchten(ROLLE_WARN) and obj.leuchten(ROLLE_NOTHALT):
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(hass)
            for eintrag in er.async_entries_for_config_entry(registry, entry.entry_id):
                if eintrag.domain == "switch" and "_warnleuchte_" in eintrag.unique_id:
                    registry.async_remove(eintrag.entity_id)
        saeule.append(SaeuleTestSwitch(obj))
        if any(r.get("farbe") == FARBE_HINWEIS for r in obj.leuchten(ROLLE_STUFE)):
            saeule.append(HinweisHaltenSwitch(obj))
        async_add_entities(saeule)
        return


# --- Signalsaeule -----------------------------------------------------------


class _SaeuleLeuchte(SaeuleEntity, SwitchEntity):
    """Grundlage der Leuchtenschalter: Zustand kommt aus /api/state."""

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: SaeuleCoordinator, nr: int, schluessel: str) -> None:
        super().__init__(coordinator, f"{schluessel}_{nr}")
        self.nr = nr

    @property
    def _leuchte(self) -> dict[str, Any] | None:
        return self.coordinator.relais(self.nr)

    @property
    def available(self) -> bool:
        return super().available and self._leuchte is not None

    @property
    def is_on(self) -> bool | None:
        r = self._leuchte
        # "an" ist der logische Zustand: er bleibt stehen, waehrend die Leuchte
        # blinkt. "live" ist der Pegel in diesem Augenblick - nur ein Attribut,
        # sonst wuerde Home Assistant im Sekundentakt flattern.
        return bool(r.get("an")) if r else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self._leuchte or {}
        return {
            "nr": self.nr,
            "pin": r.get("gpio"),
            "farbe": r.get("farbe"),
            "leuchtet_jetzt": bool(r.get("live")),
            "pegel": r.get("pegel"),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._schalten(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._schalten(False)

    async def _schalten(self, an: bool) -> None:
        try:
            await self.coordinator.async_schalten(self.nr, an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class LeuchteSwitch(_SaeuleLeuchte):
    """Eine Stufe der Saeule. Von Hand zu schalten stellt auf Manuell um."""

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, nr, "leuchte")
        r = coordinator.relais(nr) or {}
        self._attr_name = str(r.get("name") or f"Leuchte {nr}")

    async def _schalten(self, an: bool) -> None:
        # Eine Stufe von Hand zu schalten heisst: ich stelle selbst. Dann
        # endet jede Betriebsart aus Home Assistant - sonst zieht sie beim
        # naechsten Wort aus der Garage oder vom Drucker ihr Bild wieder
        # darueber. Die Warnleuchte und der Tongeber tun das nicht - sie
        # gehoeren zu keinem Bild (siehe ampel.py, drucker.py).
        self.coordinator.betriebsart_verlassen()
        await super()._schalten(an)

    @property
    def icon(self) -> str:
        r = self._leuchte or {}
        if not r.get("an"):
            return "mdi:lightbulb-outline"
        return "mdi:lightbulb-on" if r.get("live") else "mdi:lightbulb-on-outline"


class BlinktSwitch(SaeuleEntity, SwitchEntity):
    """Eine Lampe (oder den Ton) im Takt blinken lassen.

    Neben dem Schalter der Lampe selbst: der macht Dauerlicht, dieser hier
    Blinken im Takt der zugehoerigen Zahl "Blinktakt". Mehrere zugleich gehen -
    Rot und Gruen blinken dann nebeneinander, jede in ihrem Takt. Aus heisst
    aus. Fuer die Stufen gilt wie beim Schalten von Hand: die Saeule geht auf
    Manuell, und eine Betriebsart aus Home Assistant endet.
    """

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, f"blinkt_{nr}")
        self.nr = nr
        r = coordinator.relais(nr) or {}
        rolle = str(r.get("rolle") or ROLLE_STUFE)
        self._ton = rolle == ROLLE_TON
        # Ton und Not-Halt-LED gehoeren zu keinem Bild: die Betriebsart bleibt
        self._frei = rolle in (ROLLE_TON, ROLLE_NOTHALT)
        name = "Not-Halt LED" if rolle == ROLLE_NOTHALT else (r.get("name") or f"Leuchte {nr}")
        self._attr_name = f"{name} blinkt"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.relais(self.nr) is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.blinkt(self.nr)

    @property
    def icon(self) -> str:
        if self._ton:
            return "mdi:volume-vibrate" if self.is_on else "mdi:volume-off"
        return "mdi:lightbulb-on" if self.is_on else "mdi:lightbulb-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self.coordinator.relais(self.nr) or {}
        return {
            "nr": self.nr,
            "farbe": r.get("farbe"),
            "takt_ms": self.coordinator.takt_fuer(self.nr),
            "takt_am_geraet_ms": r.get("takt_ms"),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._blinken(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._blinken(False)

    async def _blinken(self, an: bool) -> None:
        if not self._frei:
            self.coordinator.betriebsart_verlassen()
        try:
            await self.coordinator.async_blinken(self.nr, an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class WarnleuchteSwitch(_SaeuleLeuchte):
    """Die Blitz-Warnleuchte. Eigener Schalter, gilt in beiden Betriebsarten.

    Im Status Alarm schaltet die Saeule sie selbst ein, sobald das Alarmbild
    laeuft; beim Verlassen bekommt sie wieder ihren Stand von vorher.
    """

    _attr_name = "Warnleuchte"

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, nr, "warnleuchte")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        werte = super().extra_state_attributes
        werte["vom_alarm"] = bool((self.coordinator.data or {}).get("warn_vom_alarm"))
        return werte

    @property
    def icon(self) -> str:
        return "mdi:alarm-light" if self.is_on else "mdi:alarm-light-off-outline"


class NotHaltLedSwitch(_SaeuleLeuchte):
    """Die LED im Not-Halt-Taster (Ausgang 5, bis Firmware 1.25.0 die Warnleuchte).

    Dauerlicht an oder aus; zum Blinken gibt es daneben den Schalter
    "Not-Halt LED blinkt". Ist der Taster gedrueckt, blinkt sie von selbst mit
    allen Stufen - das macht die Saeule, nicht Home Assistant, und es gilt
    auch ohne Netz. Sie haengt an keiner Betriebsart.
    """

    _attr_name = "Not-Halt LED"

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, nr, "nothalt_led")

    @property
    def icon(self) -> str:
        return "mdi:alarm-light" if self.is_on else "mdi:alarm-light-outline"


class TonSwitch(_SaeuleLeuchte):
    """Der Tongeber am Relais D7. Piept, solange Strom drauf ist.

    Haengt an keiner Choreografie: kein Status, kein Testmodus und kein
    Startablauf nehmen ihn mit, und die Saeule merkt ihn auch nicht - nach
    einem Stromausfall ist er aus. Nur dieser Schalter und der Weckablauf
    (Schritt "saeule": {"ton": true}) schalten ihn.
    """

    _attr_name = "Ton"

    def __init__(self, coordinator: SaeuleCoordinator, nr: int) -> None:
        super().__init__(coordinator, nr, "ton")

    @property
    def icon(self) -> str:
        return "mdi:bullhorn" if self.is_on else "mdi:bullhorn-outline"


class SaeuleTestSwitch(SaeuleEntity, SwitchEntity):
    """Testmodus: Lauflicht ueber alle Stufen, die Warnleuchte blitzt in Schueben."""

    _attr_name = "Testmodus"
    _attr_icon = "mdi:test-tube"

    def __init__(self, coordinator: SaeuleCoordinator) -> None:
        super().__init__(coordinator, "testmodus")

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data or {}).get("test"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._setzen(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._setzen(False)

    async def _setzen(self, an: bool) -> None:
        try:
            await self.coordinator.async_test(an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class HinweisHaltenSwitch(SaeuleEntity, SwitchEntity, RestoreEntity):
    """Die Hinweisleuchte dauerhaft dazuschalten - die Betriebsart laeuft weiter.

    Anders als der Schalter "Hinweis" (der stellt von Hand und beendet die
    Betriebsart) ist das eine Zugabe ueber jedem Bild: fuer Automationen, die
    etwas melden wollen, ohne der Saeule ihre Arbeit zu nehmen.
    """

    _attr_name = "Hinweis halten"

    def __init__(self, coordinator: SaeuleCoordinator) -> None:
        super().__init__(coordinator, "hinweis_halten")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        letzter = await self.async_get_last_state()
        # nur merken, nichts schicken: das naechste Bild bringt die Leuchte mit
        self.coordinator.hinweis_halten = letzter is not None and letzter.state == "on"

    @property
    def is_on(self) -> bool:
        return self.coordinator.hinweis_halten

    @property
    def icon(self) -> str:
        return "mdi:lightbulb-alert" if self.is_on else "mdi:lightbulb-alert-outline"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._setzen(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._setzen(False)

    async def _setzen(self, an: bool) -> None:
        try:
            await self.coordinator.async_hinweis_halten(an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err
        finally:
            self.async_write_ha_state()


class WeckablaufSwitch(WeckerEntity, SwitchEntity, RestoreEntity):
    """Weckablauf: an = Hauptlicht und Saeule folgen dem Wecker (siehe ablauf.py)."""

    _attr_name = "Weckablauf"

    def __init__(self, data) -> None:
        super().__init__(data, "weckablauf")

    @property
    def _ablauf(self):
        return self._data.ablauf

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        letzter = await self.async_get_last_state()
        self._ablauf.aktiv = letzter is None or letzter.state == "on"
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_ABLAUF.format(self._data.entry.entry_id), self.async_write_ha_state
            )
        )

    @property
    def available(self) -> bool:
        return True          # der Ablauf lebt auch, wenn die App laenger schweigt

    @property
    def is_on(self) -> bool:
        return bool(self._ablauf.aktiv)

    @property
    def icon(self) -> str:
        if not self.is_on:
            return "mdi:lightbulb-off-outline"
        return "mdi:lightbulb-on" if self._ablauf.laeuft else "mdi:lightbulb-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._ablauf.attribute()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._ablauf.async_setzen(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._ablauf.async_setzen(False)
        self.async_write_ha_state()
