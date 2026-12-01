"""Morgenphase: was nach dem Beenden des Weckrufs bleibt, bis Max aus dem Haus ist.

Der Weckablauf (ablauf.py) endet mit seinem letzten Schritt. Werktags soll
danach aber etwas stehen bleiben, und zwar nicht nach der Uhr, sondern bis
Max selbst etwas tut (Max, 30.11.2026):

    Licht   bleibt gedimmt an (der Ablauf hat es auf 50 % gestellt)
    Saeule  steht auf der Garagenampel und bleibt dort
    Taster  haelt das Licht: ein kurzer Druck schaltet nicht aus

Zwei Dinge beenden die Phase, jedes auf seine Art:

- **Der Taster am Hauptlicht.** Ein kurzer Druck macht das Licht nicht aus,
  sondern laesst es noch eine Minute brennen - dann geht es aus, und der
  Taster gehoert wieder dem Licht. Die Saeule bleibt auf der Ampel, denn das
  Auto steht noch in der Garage.
- **Die Ausfahrt.** Verlaesst der 206 die Garage (`auto_drin` am Garagen-ESP
  geht von wahr auf falsch), gehen zehn Sekunden spaeter Licht und Saeule aus:
  die Saeule verlaesst die Ampel und steht wieder auf Auto/Ruhe, ihre
  Steckdose bleibt an. Damit ist die Phase vorbei, und der Taster ist wieder
  mit dem Licht verbunden - falls er es nicht schon war.

Stand das Auto beim Beenden gar nicht in der Garage (oder gibt es keine
Garage in Home Assistant), kommt keine Ausfahrt. Dann beendet der Taster
alles: Licht nach einer Minute aus, Saeule zurueck auf Auto. Und kommt gar
nichts, raeumt `MORGEN_MAX_S` auf - ein Zimmer, das den ganzen Tag auf der
Ampel steht, will niemand.

Der Taster ist ein Shelly Dimmer. Ob er das Licht selbst schaltet, sagt ihm
ein Skript auf dem Geraet, das einen `input_select` in Home Assistant liest
(normal / halten / weiterleiten); die Druecke selbst meldet die
Shelly-Integration als `event`-Entitaet. Beides steht in den Optionen des
Weckers. Fehlt eines, laeuft die Phase trotzdem - nur ohne den Taster.

**Die Ampel wird nachgeholt.** Am 1.12.2026 war die Saeule beim Beenden noch
gar nicht im Netz (Strom seit 04:55, erreichbar erst 05:10): der Schritt
"betriebsart: ampel" fiel aus, und danach fragte niemand mehr. Jetzt sieht
die Phase alle `MORGEN_SAEULE_TAKT_S` nach: ist die Saeule da und steht nicht
auf der Ampel, wird sie gestellt. Nur wer die Ampel von Hand verlaesst,
waehrend die Saeule durchgehend da war, behaelt seinen Willen.

Gestartet wird die Phase aus der Ablaufdatei: `{"zeit": 0, "ab": "ende",
"morgen": {}}`. Was der Ablauf davor stellt (Licht, Ampel, Taster), stellt
er selbst; hier steht nur, was danach passiert.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, callback
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_TASTER_EVENT,
    DOMAIN,
    MODUS_AMPEL,
    MORGEN_LICHT_NACH_TASTER_S,
    MORGEN_MAX_S,
    MORGEN_NACH_AUSFAHRT_S,
    MORGEN_SAEULE_TAKT_S,
    STATUS_STANDARD,
    TASTER_KURZ,
    TASTER_NORMAL,
)

_LOGGER = logging.getLogger(__name__)


class Morgenphase:
    """Haelt, was nach dem Weckruf steht, bis Taster oder Ausfahrt es beenden."""

    def __init__(self, ablauf: Any) -> None:
        self.ablauf = ablauf
        self.hass = ablauf.hass
        self.aktiv = False
        self.seit: datetime | None = None
        self.auto_war_drin: bool | None = None   # stand der 206 beim Start drin?
        self.taster_um: datetime | None = None   # wann der Taster gedrueckt wurde
        self.licht_aus_um: datetime | None = None
        self.ausfahrt_um: datetime | None = None
        self.ende_grund: str | None = None
        self._nach_taster_s = MORGEN_LICHT_NACH_TASTER_S
        self._nach_ausfahrt_s = MORGEN_NACH_AUSFAHRT_S
        self._timer: list[CALLBACK_TYPE] = []
        self._ab_taster: CALLBACK_TYPE | None = None
        self._ab_garage: CALLBACK_TYPE | None = None
        self._ab_takt: CALLBACK_TYPE | None = None
        self._ampel_stand = False        # stand die Ampel in dieser Phase schon einmal?
        self._saeule_war_weg = False     # war die Saeule zwischendurch nicht da?

    # --- Geraete ------------------------------------------------------

    def garage(self) -> Any | None:
        from .garage import GarageCoordinator

        for obj in self.hass.data.get(DOMAIN, {}).values():
            if isinstance(obj, GarageCoordinator):
                return obj
        return None

    @property
    def taster_event(self) -> str | None:
        wert = self.ablauf.entry.options.get(CONF_TASTER_EVENT)
        return str(wert) if wert else None

    # --- Start --------------------------------------------------------

    async def async_start(self, wunsch: dict[str, Any] | None = None) -> None:
        """Die Phase beginnt - im Normalfall direkt nach dem Beenden des Weckrufs."""
        wunsch = wunsch if isinstance(wunsch, dict) else {}
        self._abraeumen()
        self.aktiv = True
        self.seit = dt_util.utcnow()
        self.taster_um = self.licht_aus_um = self.ausfahrt_um = None
        self.ende_grund = None
        self._nach_taster_s = int(wunsch.get("licht_nach_taster") or MORGEN_LICHT_NACH_TASTER_S)
        self._nach_ausfahrt_s = int(wunsch.get("nach_ausfahrt") or MORGEN_NACH_AUSFAHRT_S)
        hoechstens = int(wunsch.get("hoechstens") or MORGEN_MAX_S)

        garage = self.garage()
        if garage is not None and garage.last_update_success and garage.data:
            self.auto_war_drin = garage.ja("auto_drin")
            self._ab_garage = garage.async_add_listener(self._garage_gemeldet)
        else:
            self.auto_war_drin = None

        if self.taster_event:
            self._ab_taster = async_track_state_change_event(
                self.hass, [self.taster_event], self._taster_gemeldet
            )
            taster = "Taster hoert mit"
        else:
            taster = "kein Taster eingestellt"
        auto = {True: "Auto steht drin", False: "Auto nicht drin", None: "Garage unbekannt"}[
            self.auto_war_drin
        ]
        self._timer.append(
            async_track_point_in_utc_time(
                self.hass, self._zeit_um, self.seit + timedelta(seconds=hoechstens)
            )
        )
        # Die Saeule kann beim Beenden noch fehlen - dann die Ampel nachholen
        self._ampel_stand = False
        self._saeule_war_weg = False
        self._ab_takt = async_track_time_interval(
            self.hass, self._saeule_pruefen, timedelta(seconds=MORGEN_SAEULE_TAKT_S)
        )
        self.ablauf.notiz("Morgenphase", f"beginnt - {auto}, {taster}", "ok")
        self.ablauf.melden()

    # --- Die Ampel nachholen ------------------------------------------

    @callback
    def _saeule_pruefen(self, _jetzt: datetime) -> None:
        if not self.aktiv:
            return
        coordinator = self.ablauf.saeule()
        if coordinator is None or not coordinator.last_update_success:
            self._saeule_war_weg = True
            return
        ampel = getattr(coordinator, MODUS_AMPEL, None)
        if ampel is None:
            return
        if ampel.aktiv:
            self._ampel_stand = True
            self._saeule_war_weg = False
            return
        if self._ampel_stand and not self._saeule_war_weg:
            return                      # von Hand verlassen - so soll es bleiben
        self._saeule_war_weg = False
        self._ampel_stand = True        # ein Versuch je Anlass, kein Dauerfeuer
        self.hass.async_create_task(self._ampel_nachholen(coordinator))

    async def _ampel_nachholen(self, coordinator: Any) -> None:
        self.ablauf.notiz("Morgenphase", "Saeule ist da - Ampel wird nachgeholt", "ok")
        try:
            await self.ablauf._betriebsart(coordinator, MODUS_AMPEL)
        except Exception as err:  # noqa: BLE001
            self._ampel_stand = False   # beim naechsten Takt noch einmal
            self.ablauf.notiz("Signalsaeule", str(err), "fehler")
        self.ablauf.melden()

    # --- Der Taster ---------------------------------------------------

    @callback
    def _taster_gemeldet(self, event: Event) -> None:
        neu = event.data.get("new_state")
        if neu is None or not self.aktiv:
            return
        if neu.attributes.get("event_type") != TASTER_KURZ:
            return
        if self.taster_um is not None:
            return                      # schon gedrueckt, der Timer laeuft
        self.taster_um = dt_util.utcnow()
        self.licht_aus_um = self.taster_um + timedelta(seconds=self._nach_taster_s)
        self._timer.append(
            async_track_point_in_utc_time(self.hass, self._licht_aus_nach_taster, self.licht_aus_um)
        )
        self.ablauf.notiz("Morgenphase", f"Taster gedrueckt - Licht noch {self._nach_taster_s} s", "ok")
        self.ablauf.melden()

    @callback
    def _licht_aus_nach_taster(self, _jetzt: datetime) -> None:
        if not self.aktiv:
            return
        self.hass.async_create_task(self._nach_taster())

    async def _nach_taster(self) -> None:
        """Eine Minute nach dem Druck: Licht aus, Taster wieder dem Licht."""
        await self.ablauf._licht({"aus": True})
        await self.ablauf._taster({"modus": TASTER_NORMAL})
        self.licht_aus_um = None
        if self.auto_war_drin:
            # Die Saeule bleibt auf der Ampel, bis das Auto draussen ist
            self.ablauf.notiz("Morgenphase", "Licht aus, Saeule wartet auf die Ausfahrt", "ok")
            self.ablauf.melden()
            return
        await self._beenden("Taster", saeule_aus=True, licht_aus=False)

    # --- Die Ausfahrt -------------------------------------------------

    @callback
    def _garage_gemeldet(self) -> None:
        if not self.aktiv or self.ausfahrt_um is not None:
            return
        garage = self.garage()
        if garage is None or not garage.last_update_success:
            return
        drin = garage.ja("auto_drin")
        if drin is True:
            # Erst jetzt steht es drin (es kam spaeter): ab hier zaehlt die Ausfahrt
            self.auto_war_drin = True
            return
        if drin is False and self.auto_war_drin:
            self.ausfahrt_um = dt_util.utcnow()
            self._timer.append(
                async_track_point_in_utc_time(
                    self.hass,
                    self._nach_ausfahrt,
                    self.ausfahrt_um + timedelta(seconds=self._nach_ausfahrt_s),
                )
            )
            self.ablauf.notiz(
                "Morgenphase", f"Auto ausgefahren - in {self._nach_ausfahrt_s} s alles aus", "ok"
            )
            self.ablauf.melden()

    @callback
    def _nach_ausfahrt(self, _jetzt: datetime) -> None:
        if not self.aktiv:
            return
        self.hass.async_create_task(self._beenden("Ausfahrt", saeule_aus=True, licht_aus=True))

    @callback
    def _zeit_um(self, _jetzt: datetime) -> None:
        if not self.aktiv:
            return
        self.hass.async_create_task(self._beenden("Zeit um", saeule_aus=True, licht_aus=True))

    # --- Ende ---------------------------------------------------------

    async def _beenden(self, grund: str, saeule_aus: bool, licht_aus: bool) -> None:
        """Phase zu Ende: Licht und Saeule aus, Taster zurueck ans Licht."""
        self._abraeumen()
        self.aktiv = False
        self.ende_grund = grund
        if licht_aus:
            await self.ablauf._licht({"aus": True})
        if saeule_aus:
            await self._saeule_zurueck()
        await self.ablauf._taster({"modus": TASTER_NORMAL})
        self.ablauf.notiz("Morgenphase", f"beendet ({grund})", "ok")
        self.ablauf.melden()

    async def _saeule_zurueck(self) -> None:
        """Ampel verlassen und auf Auto/Ruhe: das normale Bild der Saeule.

        Nicht die Steckdose - die haengt am Stromplan und geht abends aus.
        """
        coordinator = self.ablauf.saeule()
        if coordinator is None:
            return
        try:
            coordinator.betriebsart_verlassen()
            await coordinator.async_status(STATUS_STANDARD)
            self.ablauf.notiz("Signalsaeule", "Ampel verlassen, zurueck auf Auto", "ok")
        except Exception as err:  # noqa: BLE001
            self.ablauf.notiz("Signalsaeule", str(err), "fehler")
            _LOGGER.warning("Morgenphase: Saeule zurueck: %s", err)

    @callback
    def abbrechen(self, grund: str) -> None:
        """Ohne zu schalten aufhoeren - ein neuer Weckruf oder der Abbruch-Knopf.

        Der Taster wird trotzdem freigegeben, sonst bliebe das Licht fuer den
        Rest des Tages ohne Aus-Schalter.
        """
        if not self.aktiv:
            return
        self._abraeumen()
        self.aktiv = False
        self.ende_grund = grund
        self.hass.async_create_task(self.ablauf._taster({"modus": TASTER_NORMAL}))
        self.ablauf.notiz("Morgenphase", f"abgebrochen ({grund})", "ok")

    @callback
    def async_stop(self) -> None:
        self._abraeumen()
        self.aktiv = False

    def _abraeumen(self) -> None:
        for t in self._timer:
            t()
        self._timer = []
        for name in ("_ab_taster", "_ab_garage", "_ab_takt"):
            ab = getattr(self, name)
            if ab is not None:
                ab()
                setattr(self, name, None)

    # --- Anzeige ------------------------------------------------------

    def attribute(self) -> dict[str, Any]:
        return {
            "aktiv": self.aktiv,
            "seit": self.seit.isoformat() if self.seit else None,
            "auto_war_drin": self.auto_war_drin,
            "taster_um": self.taster_um.isoformat() if self.taster_um else None,
            "licht_aus_um": self.licht_aus_um.isoformat() if self.licht_aus_um else None,
            "ausfahrt_um": self.ausfahrt_um.isoformat() if self.ausfahrt_um else None,
            "ende_grund": self.ende_grund,
            "taster": self.taster_event or "nicht eingestellt",
        }
