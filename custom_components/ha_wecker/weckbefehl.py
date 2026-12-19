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

Seit 2.41.0 (App 2.16) fragt auch der klingelnde **Timer** nach. Er bleibt
dabei, was er ist - kein Weckruf (siehe kurzzeit.py): ``weckruf_beenden``
ruehrt ihn nicht an, und ``ha_wecker.timer_stoppen`` ruehrt keinen Wecker an.
Der Befehl heisst darum anders (``timer_stoppen``); die App fuehrt ihn nur
aus, wenn wirklich der Timer klingelt.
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
BEFEHL_TIMER_STOPPEN = "timer_stoppen"
DIENST_BEENDEN = "weckruf_beenden"
DIENST_SCHLUMMERN = "weckruf_schlummern"
DIENST_TIMER_STOPPEN = "timer_stoppen"
# So nennt die App den Timer, solange er klingelt (kurzzeit.TIMER_ZUSTAND: "fertig"
# -> abgelaufen). Hier als Wort, weil kurzzeit.py dieses Modul ueber entity.py im
# Kreis einbinden wuerde.
TIMER_KLINGELT_APP = "fertig"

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
    def timer_klingelt(self) -> bool:
        """Der Timer der App ist abgelaufen und klingelt (Block ``timer``, nie ``ringing``)."""
        return timer_klingelt_in(self._data.payload)

    @property
    def app_wartet(self) -> bool:
        """Die App hat gerade eine Frage offen - der Befehl kommt sofort an."""
        return self._wartende > 0

    def geben(self, befehl: str) -> dict[str, Any]:
        """Befehl hinlegen. Klingelt nichts, passiert nichts."""
        # Home Assistant weckt gerade selbst, weil das Handy fehlt (Ersatz-Wecken): der Befehl wirkt hier
        if befehl != BEFEHL_TIMER_STOPPEN and self._data.ersatz_beenden(befehl == BEFEHL_SCHLUMMERN):
            return {"klingelt": True, "gesendet": True, "app_wartet": True}
        klingelt = self.timer_klingelt if befehl == BEFEHL_TIMER_STOPPEN else self.klingelt
        if not klingelt:
            return {"klingelt": False, "gesendet": False, "app_wartet": False}
        wartet = self.app_wartet
        self._befehl = (befehl, time.monotonic())
        self._neu.set()
        return {"klingelt": True, "gesendet": True, "app_wartet": wartet}

    def _nehmen(self, timer: bool = False) -> str | None:
        if self._befehl is None:
            return None
        befehl, seit = self._befehl
        # Fragt der Timer, bekommt er nur seinen Befehl - und ein Wecker nie den
        # des Timers. Der fremde Befehl bleibt fuer die richtige Frage liegen
        # (Wecker loest den klingelnden Timer ab, dessen Frage ist noch offen).
        if (befehl == BEFEHL_TIMER_STOPPEN) != timer:
            return None
        self._befehl = None
        return befehl if time.monotonic() - seit <= BEFEHL_GILT_S else None

    async def abholen(self, warten_s: float, timer: bool = False) -> str | None:
        """Die Frage der App: sofort antworten, wenn etwas liegt, sonst warten.

        ``timer``: es fragt der klingelnde Timer, nicht ein Wecker.
        """
        self.letzte_frage = time.monotonic()
        befehl = self._nehmen(timer)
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
        return self._nehmen(timer)

    def verwerfen(self) -> None:
        """Es klingelt nicht mehr (oder der Eintrag wird abgebaut): Wartende entlassen."""
        self._befehl = None
        self._neu.set()


def timer_klingelt_in(payload: Any) -> bool:
    """Sagt dieser Rumpf der App, dass ihr Timer gerade klingelt?"""
    t = (payload or {}).get("timer")
    return isinstance(t, dict) and str(t.get("zustand")) == TIMER_KLINGELT_APP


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

    async def timer_stoppen(call: ServiceCall) -> ServiceResponse:
        return geben(call, BEFEHL_TIMER_STOPPEN)

    schema = vol.Schema({})
    antwort = SupportsResponse.OPTIONAL
    hass.services.async_register(DOMAIN, DIENST_BEENDEN, beenden, schema, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_SCHLUMMERN, schlummern, schema, supports_response=antwort)
    hass.services.async_register(DOMAIN, DIENST_TIMER_STOPPEN, timer_stoppen, schema, supports_response=antwort)
