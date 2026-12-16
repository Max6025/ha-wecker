"""Meldungen an der Schaltbox, die am Starttaster quittiert werden.

Max am 7.12.2026: Automationen sollen der Box etwas melden koennen - eine
Stoerung, einen Not-Halt -, und er quittiert es am Starttaster. Jede Meldung
einzeln: zehn Stoerungen heissen zehn Mal druecken. Erst wenn alle quittiert
sind, zeigen die LEDs "frei", und die Integration sagt es weiter, damit eine
Automation darauf warten kann.

Was die LEDs zeigen

    Meldungen offen      Not-Aus-LED blinkt ruhig (QUITT_TAKT_MS), Start-LED aus
    eine quittiert,      die Start-LED blitzt kurz auf: der Druck hat gezaehlt
    weitere offen
    die letzte           beide LEDs blinken ein paar Sekunden im Wechsel
    quittiert            (die Bestaetigung), danach sind beide aus

Blitz und Bestaetigung laufen in der Box (Firmware 1.6.0: `dauer=`,
`wechsel=1`) - Home Assistant schickt je einen Befehl und taktet nichts.

Was Automationen bekommen

    Aktionen   ha_wecker.schaltbox_stoerung / _nothalt / _quittieren /
               _zuruecksetzen / _blinken / _animation (siehe services.yaml).
               Stoerung und Not-Halt koennen mit `warten: true` so lange
               stehen bleiben, bis quittiert ist - das "Okay" als Antwort.
    Ereignis   `ha_wecker_schaltbox` auf dem Bus mit `ereignis`: gemeldet,
               quittiert, alle_quittiert, zurueckgesetzt - dazu art, text,
               kennung, offen. Dasselbe als Ereignis-Entitaet "Quittierung".
    Zustand    Sensor "Offene Meldungen" (Zahl, Liste als Attribut) und
               Binaersensor "Meldung offen".

Gezaehlt werden die Druecke am Zaehler des Starttasters aus `/api/state`,
nicht am Zustand: zwei schnelle Druecke zwischen zwei Abfragen waeren sonst
einer. Die offenen Meldungen ueberstehen einen Neustart von Home Assistant
(Store); kommt die Box neu hoch, wird die Anzeige nachgezogen.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import matrix as mx
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

EREIGNIS = f"{DOMAIN}_schaltbox"
E_GEMELDET = "gemeldet"
E_QUITTIERT = "quittiert"
E_ALLE = "alle_quittiert"
E_ZURUECK = "zurueckgesetzt"
EREIGNIS_ARTEN = [E_GEMELDET, E_QUITTIERT, E_ALLE, E_ZURUECK]

ART_STOERUNG = "stoerung"
ART_NOTHALT = "nothalt"

QUITT_TAKT_MS = 1000          # Not-Aus-LED, solange etwas offen ist: ruhig
QUITT_BLITZ_MS = 250          # Start-LED: "der Druck hat gezaehlt"
BESTAETIGUNG_TAKT_MS = 300    # beide im Wechsel ...
BESTAETIGUNG_S = 3            # ... so lange, dann aus
MELDUNGEN_MAX = 200

LED_START = "start"
LED_NOTHALT = "nothalt"
LED_ALLE = "alle"


class Quittierung:
    """Haelt die offenen Meldungen einer Schaltbox und stellt ihre LEDs danach."""

    def __init__(self, hass: HomeAssistant, coordinator: Any) -> None:
        self.hass = hass
        self.box = coordinator
        self.offen: list[dict[str, Any]] = []
        self.quittiert_gesamt = 0
        self.letztes: dict[str, Any] | None = None
        self._lfd = 0
        self._taster_zaehler: int | None = None
        self._laufzeit: int | None = None
        self._bestaetigung_bis = 0.0
        self._sperre = asyncio.Lock()
        self._store: Store = Store(hass, 1, f"{DOMAIN}.schaltbox_meldungen.{coordinator.entry.entry_id}")
        self._warter: dict[int, asyncio.Future] = {}
        self._zuhoerer: list[Callable[[str, dict[str, Any]], None]] = []
        self._abmelden: Callable[[], None] | None = None

    # --- Auf und ab ---------------------------------------------------

    async def async_start(self) -> None:
        alt = await self._store.async_load()
        if isinstance(alt, dict):
            self.offen = [m for m in alt.get("offen") or [] if isinstance(m, dict)]
            self.quittiert_gesamt = int(alt.get("quittiert_gesamt") or 0)
            self._lfd = max([int(m.get("nr") or 0) for m in self.offen] or [0])
        self._abmelden = self.box.async_add_listener(self._box_gemeldet)
        self._box_gemeldet()
        if self.offen:
            await self._anzeige_versuchen()

    async def async_stop(self) -> None:
        if self._abmelden is not None:
            self._abmelden()
            self._abmelden = None
        # Sofort sichern: die verzoegerte Speicherung wartet eine Sekunde, und
        # ein Neuladen kurz nach einer Meldung haette sie sonst verloren.
        await self._store.async_save(self._daten())
        for f in self._warter.values():
            if not f.done():
                f.cancel()
        self._warter.clear()

    @callback
    def zuhoeren(self, rueckruf: Callable[[str, dict[str, Any]], None]) -> Callable[[], None]:
        """Entitaeten haengen sich hier an: (ereignis, daten) bei jeder Aenderung."""
        self._zuhoerer.append(rueckruf)

        def ab() -> None:
            if rueckruf in self._zuhoerer:
                self._zuhoerer.remove(rueckruf)

        return ab

    # --- Lesen --------------------------------------------------------

    @property
    def kann(self) -> bool:
        """Kann die Firmware Blitz und Bestaetigung selbst? (R4 ab 1.6.0)"""
        return bool((self.box.data or {}).get("led_dauer"))

    @property
    def anzahl(self) -> int:
        return len(self.offen)

    def attribute(self) -> dict[str, Any]:
        return {
            "meldungen": [
                {"nr": m.get("nr"), "art": m.get("art"), "text": m.get("text"),
                 "kennung": m.get("kennung"), "seit": m.get("seit")}
                for m in self.offen[:20]
            ],
            "naechste": (self.offen[0].get("text") or self.offen[0].get("art")) if self.offen else None,
            "quittiert_gesamt": self.quittiert_gesamt,
        }

    # --- Melden -------------------------------------------------------

    async def async_melden(
        self, art: str, text: str | None = None, kennung: str | None = None, anzahl: int = 1
    ) -> list[dict[str, Any]]:
        """Eine oder mehrere Meldungen dazulegen. Jede will einzeln quittiert werden."""
        if not self.kann:
            raise HomeAssistantError(
                "Die Schaltbox braucht dafür Firmware 1.6.0 (Blitz und Bestätigung laufen in der Box)"
            )
        neu: list[dict[str, Any]] = []
        async with self._sperre:
            for _ in range(max(1, min(int(anzahl), 50))):
                if len(self.offen) >= MELDUNGEN_MAX:
                    raise HomeAssistantError(f"Es sind schon {MELDUNGEN_MAX} Meldungen offen")
                self._lfd += 1
                m = {
                    "nr": self._lfd, "art": art, "text": text or None, "kennung": kennung or None,
                    "seit": dt_util.now().isoformat(timespec="seconds"),
                }
                self.offen.append(m)
                neu.append(m)
            self._bestaetigung_bis = 0.0
            self._speichern()
            await self._anzeige_versuchen()
        for m in neu:
            self._sagen(E_GEMELDET, m)
        return neu

    async def async_warten(self, meldungen: list[dict[str, Any]], frist_s: float | None) -> bool:
        """Stehen bleiben, bis diese Meldungen quittiert sind. False = Frist um."""
        warten = []
        for m in meldungen:
            nr = int(m["nr"])
            if any(o.get("nr") == nr for o in self.offen):
                warten.append(self._warter.setdefault(nr, self.hass.loop.create_future()))
        if not warten:
            return True
        try:
            async with asyncio.timeout(frist_s):
                await asyncio.gather(*warten)
        except TimeoutError:
            return False
        return True

    # --- Quittieren ---------------------------------------------------

    async def async_quittieren(self, alle: bool = False, von: str = "aktion") -> int:
        """Die aelteste Meldung quittieren (oder alle). Gibt zurueck, wie viele es waren."""
        erledigt: list[dict[str, Any]] = []
        async with self._sperre:
            if not self.offen:
                return 0
            while self.offen:
                erledigt.append(self.offen.pop(0))
                if not alle:
                    break
            self.quittiert_gesamt += len(erledigt)
            self._speichern()
            if self.offen:
                await self._befehl(LED_START, {"an": 1, "dauer": QUITT_BLITZ_MS})
            else:
                self._bestaetigung_bis = self.hass.loop.time() + BESTAETIGUNG_S
                await self._befehl(
                    LED_ALLE,
                    {"an": 1, "blinken": BESTAETIGUNG_TAKT_MS, "wechsel": 1, "dauer": BESTAETIGUNG_S * 1000},
                )
        for m in erledigt:
            f = self._warter.pop(int(m["nr"]), None)
            if f is not None and not f.done():
                f.set_result(True)
            self._sagen(E_QUITTIERT, m, von=von)
        if not self.offen:
            self._sagen(E_ALLE, erledigt[-1], von=von, quittiert=len(erledigt))
        return len(erledigt)

    async def async_zuruecksetzen(self) -> int:
        """Alles verwerfen, ohne Bestaetigung - die LEDs gehen aus."""
        async with self._sperre:
            weg = len(self.offen)
            self.offen = []
            self._bestaetigung_bis = 0.0
            self._speichern()
            await self._befehl(LED_ALLE, {"an": 0})
        for f in self._warter.values():
            if not f.done():
                f.set_result(False)
        self._warter.clear()
        self._sagen(E_ZURUECK, {"art": None, "text": None, "kennung": None}, verworfen=weg)
        return weg

    # --- Anzeige ------------------------------------------------------

    async def _befehl(self, led: str, params: dict[str, Any]) -> bool:
        try:
            await self.box._post(f"/api/led/{led}", params)  # noqa: SLF001 - derselbe Weg wie die Schalter
        except Exception as err:  # noqa: BLE001 - die Meldung bleibt, die Anzeige wird nachgezogen
            _LOGGER.warning("Schaltbox: LED-Befehl %s %s ging nicht durch: %s", led, params, err)
            return False
        return True

    async def _anzeige_versuchen(self) -> None:
        """Das stehende Bild: etwas offen -> Not-Aus-LED blinkt ruhig, Start-LED aus."""
        if not self.offen or not self.box.last_update_success:
            return
        await self._befehl(LED_START, {"an": 0})
        # Farbe der RGB-LED (Box ab 1.15.0): Not-Halt-Meldungen rot (wichtig), alles andere orange (mittel)
        farbe = "rot" if any(m.get("art") == ART_NOTHALT for m in self.offen) else "orange"
        await self._befehl(LED_NOTHALT, {"an": 1, "blinken": QUITT_TAKT_MS, "farbe": farbe, "effekt": "fest", "hell": 100})

    def _bild_steht(self) -> bool:
        led = self.box.led(LED_NOTHALT) or {}
        return bool(led.get("an")) and int(led.get("takt_ms") or 0) == QUITT_TAKT_MS

    # --- Die Box meldet sich -----------------------------------------

    @callback
    def _box_gemeldet(self) -> None:
        """Druecke am Starttaster zaehlen; die Anzeige nachziehen, wenn die Box neu ist."""
        if not self.box.last_update_success or not self.box.data:
            return
        taster = self.box.eingang(LED_START) or {}
        zaehler = int(taster.get("zaehler") or 0)
        laufzeit = int(self.box.data.get("uptime_s") or 0)
        neu_gestartet = self._laufzeit is not None and laufzeit + 5 < self._laufzeit
        self._laufzeit = laufzeit
        if self._taster_zaehler is None or zaehler < self._taster_zaehler or neu_gestartet:
            # erster Stand oder die Box hat neu angefangen: ab hier zaehlen
            self._taster_zaehler = zaehler
            if self.offen and not self._bild_steht():
                self.hass.async_create_task(self._nachziehen())
            return
        druecke = zaehler - self._taster_zaehler
        self._taster_zaehler = zaehler
        if druecke > 0 and self.offen:
            self.hass.async_create_task(self._taster(druecke))
        elif self.offen and not self._bild_steht() and self.hass.loop.time() > self._bestaetigung_bis:
            # jemand hat die LED verstellt, waehrend noch etwas offen ist
            self.hass.async_create_task(self._nachziehen())

    async def _taster(self, druecke: int) -> None:
        for _ in range(druecke):
            if not await self.async_quittieren(von="taster"):
                break

    async def _nachziehen(self) -> None:
        async with self._sperre:
            if self._bild_steht():
                return
            await self._anzeige_versuchen()

    # --- Weitersagen --------------------------------------------------

    @callback
    def _speichern(self) -> None:
        self._store.async_delay_save(self._daten, 1)

    def _daten(self) -> dict[str, Any]:
        return {"offen": self.offen, "quittiert_gesamt": self.quittiert_gesamt}

    @callback
    def _sagen(self, ereignis: str, meldung: dict[str, Any], **mehr: Any) -> None:
        daten: dict[str, Any] = {
            "ereignis": ereignis,
            "art": meldung.get("art"),
            "text": meldung.get("text"),
            "kennung": meldung.get("kennung"),
            "nr": meldung.get("nr"),
            "offen": len(self.offen),
            "box": self.box.entry.title,
            "entry_id": self.box.entry.entry_id,
            **mehr,
        }
        self.letztes = daten
        self.hass.bus.async_fire(EREIGNIS, daten)
        for rueckruf in list(self._zuhoerer):
            rueckruf(ereignis, daten)
        self.box.async_update_listeners()


# ---------------------------------------------------------------------------
# Aktionen
# ---------------------------------------------------------------------------

DIENST_STOERUNG = "schaltbox_stoerung"
DIENST_NOTHALT = "schaltbox_nothalt"
DIENST_QUITTIEREN = "schaltbox_quittieren"
DIENST_ZURUECK = "schaltbox_zuruecksetzen"
DIENST_BLINKEN = "schaltbox_blinken"
DIENST_ANIMATION = "schaltbox_animation"
DIENST_MATRIX = "schaltbox_matrix"

_BOX = {vol.Optional("device_id"): cv.string}
_MELDEN = {
    **_BOX,
    vol.Optional("text"): cv.string,
    vol.Optional("kennung"): cv.string,
    vol.Optional("warten", default=False): cv.boolean,
    vol.Optional("timeout"): vol.All(vol.Coerce(float), vol.Range(min=1, max=86400)),
}
SCHEMA_STOERUNG = vol.Schema(
    {**_MELDEN, vol.Optional("anzahl", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=50))}
)
SCHEMA_NOTHALT = vol.Schema(_MELDEN)
SCHEMA_QUITTIEREN = vol.Schema({**_BOX, vol.Optional("alle", default=False): cv.boolean})
SCHEMA_ZURUECK = vol.Schema(_BOX)
SCHEMA_BLINKEN = vol.Schema(
    {
        **_BOX,
        vol.Optional("led", default=LED_ALLE): vol.In([LED_START, LED_NOTHALT, LED_ALLE]),
        vol.Optional("an", default=True): cv.boolean,
        vol.Optional("takt", default=1000): vol.All(vol.Coerce(int), vol.Range(min=0, max=60000)),
        vol.Optional("dauer", default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=600)),
        vol.Optional("wechsel", default=False): cv.boolean,
    }
)
SCHEMA_MATRIX = vol.Schema(
    {
        **_BOX,
        vol.Optional("bild"): vol.In(mx.OPTIONEN),
        vol.Optional("text"): cv.string,
        vol.Optional("punkte"): vol.Any(cv.string, [cv.string]),
        vol.Optional("dauer", default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=600)),
        vol.Optional("tempo"): vol.All(vol.Coerce(int), vol.Range(min=mx.TEMPO_MIN_MS, max=mx.TEMPO_MAX_MS)),
    }
)
SCHEMA_ANIMATION = vol.Schema(
    {**_BOX, vol.Optional("dauer", default=BESTAETIGUNG_S): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=60))}
)


def _box_finden(hass: HomeAssistant, call: ServiceCall) -> Any:
    """Die Schaltbox zu diesem Aufruf: die genannte, sonst die einzige."""
    boxen = [o for o in hass.data.get(DOMAIN, {}).values() if getattr(o, "quittung", None) is not None]
    wunsch = call.data.get("device_id")
    if wunsch:
        geraet = dr.async_get(hass).async_get(wunsch)
        if geraet is not None:
            for box in boxen:
                if box.entry.entry_id in geraet.config_entries:
                    return box
        raise HomeAssistantError("Dieses Gerät ist keine eingerichtete Schaltbox")
    if len(boxen) == 1:
        return boxen[0]
    if not boxen:
        raise HomeAssistantError("Es ist keine Schaltbox eingerichtet (oder sie ist gerade nicht geladen)")
    raise HomeAssistantError("Es gibt mehrere Schaltboxen - bitte das Gerät angeben")


@callback
def dienste_einrichten(hass: HomeAssistant) -> None:
    """Die Aktionen der Schaltbox anmelden - einmal, egal wie viele Boxen es gibt."""
    if hass.services.has_service(DOMAIN, DIENST_STOERUNG):
        return

    async def melden(call: ServiceCall, art: str) -> ServiceResponse:
        box = _box_finden(hass, call)
        q: Quittierung = box.quittung
        neu = await q.async_melden(art, call.data.get("text"), call.data.get("kennung"), call.data.get("anzahl", 1))
        antwort: dict[str, Any] = {"gemeldet": len(neu), "offen": q.anzahl, "nummern": [m["nr"] for m in neu]}
        if call.data.get("warten"):
            antwort["quittiert"] = await q.async_warten(neu, call.data.get("timeout"))
            antwort["offen"] = q.anzahl
        return antwort if call.return_response else None

    async def stoerung(call: ServiceCall) -> ServiceResponse:
        return await melden(call, ART_STOERUNG)

    async def nothalt(call: ServiceCall) -> ServiceResponse:
        return await melden(call, ART_NOTHALT)

    async def quittieren(call: ServiceCall) -> ServiceResponse:
        q: Quittierung = _box_finden(hass, call).quittung
        anzahl = await q.async_quittieren(alle=call.data.get("alle", False))
        return {"quittiert": anzahl, "offen": q.anzahl} if call.return_response else None

    async def zurueck(call: ServiceCall) -> ServiceResponse:
        q: Quittierung = _box_finden(hass, call).quittung
        weg = await q.async_zuruecksetzen()
        return {"verworfen": weg} if call.return_response else None

    async def blinken(call: ServiceCall) -> None:
        box = _box_finden(hass, call)
        an = call.data["an"]
        params: dict[str, Any] = {"an": 1 if an else 0}
        if an:
            if call.data["takt"] > 1:
                params["blinken"] = max(100, call.data["takt"])
            if call.data["dauer"] > 0:
                params["dauer"] = int(call.data["dauer"] * 1000)
            if call.data["wechsel"] and call.data["led"] == LED_ALLE:
                params["wechsel"] = 1
            if ("dauer" in params or "wechsel" in params) and not box.quittung.kann:
                raise HomeAssistantError("Dauer und Wechselblinken brauchen Firmware 1.6.0 auf der Schaltbox")
        try:
            await box._post(f"/api/led/{call.data['led']}", params)  # noqa: SLF001
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err

    async def animation(call: ServiceCall) -> None:
        box = _box_finden(hass, call)
        if not box.quittung.kann:
            raise HomeAssistantError("Die Bestätigung braucht Firmware 1.6.0 auf der Schaltbox")
        try:
            await box._post(  # noqa: SLF001
                f"/api/led/{LED_ALLE}",
                {"an": 1, "blinken": BESTAETIGUNG_TAKT_MS, "wechsel": 1, "dauer": int(call.data["dauer"] * 1000)},
            )
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err

    async def matrix(call: ServiceCall) -> None:
        box = _box_finden(hass, call)
        punkte = None
        if "punkte" in call.data:
            try:
                punkte = mx.hex_aus_zeilen(call.data["punkte"])
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err
        if "text" not in call.data and punkte is None and "bild" not in call.data:
            raise HomeAssistantError("Bild, Text oder Punkte angeben")
        try:
            await box.async_matrix(
                wahl=call.data.get("bild"), text=call.data.get("text"), punkte=punkte,
                dauer_s=call.data["dauer"], tempo_ms=call.data.get("tempo"),
            )
        except HomeAssistantError:
            raise
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err

    hass.services.async_register(DOMAIN, DIENST_MATRIX, matrix, SCHEMA_MATRIX)
    antwort = SupportsResponse.OPTIONAL
    hass.services.async_register(DOMAIN, DIENST_STOERUNG, stoerung, SCHEMA_STOERUNG, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_NOTHALT, nothalt, SCHEMA_NOTHALT, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_QUITTIEREN, quittieren, SCHEMA_QUITTIEREN, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_ZURUECK, zurueck, SCHEMA_ZURUECK, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_BLINKEN, blinken, SCHEMA_BLINKEN)
    hass.services.async_register(DOMAIN, DIENST_ANIMATION, animation, SCHEMA_ANIMATION)
