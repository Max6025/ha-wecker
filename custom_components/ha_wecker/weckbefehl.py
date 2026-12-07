"""Befehle an den klingelnden Wecker: beenden oder schlummern.

Die App hat keinen Hintergrunddienst und keinen Server, Home Assistant kann
sie also nicht anrufen. Solange es klingelt, laeuft im Handy aber ohnehin der
Vordergrunddienst des Weckrufs - und der fragt in dieser Zeit ueber denselben
Webhook nach, ob es einen Befehl gibt (Feld ``befehl_frage`` im gewohnten
Rumpf). Home Assistant haelt die Anfrage bis zu ``WARTEN_MAX_S`` offen und
antwortet in dem Moment, in dem eine Aktion kommt. So ist der Wecker ohne
Verzoegerung still, und ausserhalb des Klingelns laeuft weiterhin nichts.

Aktionen: ``ha_wecker.weckruf_beenden`` und ``ha_wecker.weckruf_schlummern``,
dazu je ein Knopf am Geraet "Wecker".
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse

from .const import DOMAIN

BEFEHL_BEENDEN = "beenden"
BEFEHL_SCHLUMMERN = "schlummern"
DIENST_BEENDEN = "weckruf_beenden"
DIENST_SCHLUMMERN = "weckruf_schlummern"

WARTEN_MAX_S = 25           # so lange bleibt eine Frage der App hoechstens offen
BEFEHL_GILT_S = 20          # so lange wartet ein Befehl auf die naechste Frage


class Weckbefehl:
    """Haelt einen Befehl bereit, bis die App danach fragt."""

    def __init__(self, hass: HomeAssistant, data: Any) -> None:
        self.hass = hass
        self._data = data
        self._befehl: tuple[str, float] | None = None
        self._neu = asyncio.Event()
        self._wartende = 0
        self.letzte_frage: float = 0.0      # monotonic; 0 = die App hat nie gefragt

    @property
    def klingelt(self) -> bool:
        return bool((self._data.payload or {}).get("ringing"))

    @property
    def app_wartet(self) -> bool:
        """Die App hat gerade eine Frage offen - der Befehl kommt sofort an."""
        return self._wartende > 0

    def geben(self, befehl: str) -> dict[str, Any]:
        """Befehl hinlegen. Klingelt nichts, passiert nichts."""
        if not self.klingelt:
            return {"klingelt": False, "gesendet": False, "app_wartet": False}
        wartet = self.app_wartet
        self._befehl = (befehl, time.monotonic())
        self._neu.set()
        return {"klingelt": True, "gesendet": True, "app_wartet": wartet}

    def _nehmen(self) -> str | None:
        if self._befehl is None:
            return None
        befehl, seit = self._befehl
        self._befehl = None
        return befehl if time.monotonic() - seit <= BEFEHL_GILT_S else None

    async def abholen(self, warten_s: float) -> str | None:
        """Die Frage der App: sofort antworten, wenn etwas liegt, sonst warten."""
        self.letzte_frage = time.monotonic()
        befehl = self._nehmen()
        if befehl is not None or warten_s <= 0:
            return befehl
        self._neu.clear()
        self._wartende += 1
        try:
            await asyncio.wait_for(self._neu.wait(), min(float(warten_s), WARTEN_MAX_S))
        except (asyncio.TimeoutError, TimeoutError):
            return None
        finally:
            self._wartende -= 1
        return self._nehmen()

    def verwerfen(self) -> None:
        """Es klingelt nicht mehr (oder der Eintrag wird abgebaut): Wartende entlassen."""
        self._befehl = None
        self._neu.set()


def _wecker(hass: HomeAssistant) -> list[Weckbefehl]:
    return [
        obj.befehl
        for obj in hass.data.get(DOMAIN, {}).values()
        if isinstance(getattr(obj, "befehl", None), Weckbefehl)
    ]


def weckbefehl_dienste(hass: HomeAssistant) -> None:
    """Die beiden Aktionen anmelden - einmal, egal wie viele Wecker es gibt."""
    if hass.services.has_service(DOMAIN, DIENST_BEENDEN):
        return

    def geben(call: ServiceCall, befehl: str) -> ServiceResponse:
        antworten = [w.geben(befehl) for w in _wecker(hass)]
        antwort = {
            "klingelt": any(a["klingelt"] for a in antworten),
            "gesendet": any(a["gesendet"] for a in antworten),
            "app_wartet": any(a["app_wartet"] for a in antworten),
        }
        return antwort if call.return_response else None

    async def beenden(call: ServiceCall) -> ServiceResponse:
        return geben(call, BEFEHL_BEENDEN)

    async def schlummern(call: ServiceCall) -> ServiceResponse:
        return geben(call, BEFEHL_SCHLUMMERN)

    schema = vol.Schema({})
    antwort = SupportsResponse.OPTIONAL
    hass.services.async_register(DOMAIN, DIENST_BEENDEN, beenden, schema, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_SCHLUMMERN, schlummern, schema, supports_response=antwort)
