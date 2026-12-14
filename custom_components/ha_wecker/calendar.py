"""Die beiden Kalender der Kalender-App (siehe kalender.py): Arbeit und Persoenlich.

Max am 12.12.2026: "zwei Kalender, einmal Arbeit und einmal persoenlich" - statt
der Teilung in "Termine" und "Vollstaendig" aus der Spezifikation.

- `calendar.kalender_arbeit`: was aus dem Schichtplan kommt - Arbeitszeit mit
  Anfahrt und Heimweg, Feiertage, und die freien Tage als ganztaegige Eintraege
  "Frei" (die App schickt freie Tage nicht als Eintraege, sie werden hier aus
  `/schichten` gebaut; aufeinanderfolgende Tage sind ein Eintrag). Nur zum
  Ansehen: geaendert wird der Schichtplan ueber `ha_wecker.kalender_schicht_setzen`.
- `calendar.kalender_persoenlich`: alles andere - Termine, geblockte Zeit und
  die Fahrten zu Terminen. Hier laesst sich anlegen, aendern und loeschen; das
  legt nur einen Auftrag in die Warteschlange des Add-ons, der Termin erscheint
  (oder verschwindet), wenn das Handy abgeglichen hat. Nichts wird vorab in die
  Liste gemalt.

Welcher Eintrag wohin gehoert, entscheidet `KalenderCoordinator.zur_arbeit`.
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityFeature,
    CalendarEvent,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .kalender import (
    ARTEN_DER_APP,
    KalenderCoordinator,
    KalenderEntity,
    ganztags_tage,
    zeit_text,
    zeitpunkt,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    obj = hass.data[DOMAIN][entry.entry_id]
    if isinstance(obj, KalenderCoordinator):
        async_add_entities(
            [
                KalenderKalender(obj, "arbeit", "Arbeit", True),
                KalenderKalender(obj, "persoenlich", "Persönlich", False),
            ]
        )


def termin_zu_event(termin: dict[str, Any]) -> CalendarEvent | None:
    """Ein Termin der App als Kalendereintrag; None, wenn ihm die Zeiten fehlen.

    Ganztaegige Eintraege bekommen ein Datum statt eines Zeitpunkts, und ihr
    Ende ist in Home Assistant der Tag **danach** - siehe `ganztags_tage`.
    """
    beginn, ende = zeitpunkt(termin, "beginn"), zeitpunkt(termin, "ende")
    if beginn is None or ende is None:
        return None
    start: date | datetime
    schluss: date | datetime
    if termin.get("ganztags"):
        tage = ganztags_tage(termin)
        if tage is None:
            return None
        start, schluss = tage
    else:
        start = dt_util.as_local(beginn)
        schluss = max(dt_util.as_local(ende), start)
    try:
        return CalendarEvent(
            start=start,
            end=schluss,
            summary=str(termin.get("titel") or "Termin"),
            location=termin.get("adresse") or None,
            description=termin.get("notiz") or None,
            uid=str(termin.get("id")),
        )
    except (TypeError, ValueError) as err:
        _LOGGER.debug("Termin %s lässt sich nicht darstellen: %s", termin.get("id"), err)
        return None


FREI_UID = "frei-"


def frei_zu_event(start: date, schluss: date) -> CalendarEvent:
    """Ein Block freier Tage aus dem Schichtplan als ganztaegiger Eintrag."""
    return CalendarEvent(start=start, end=schluss, summary="Frei", uid=f"{FREI_UID}{start.isoformat()}")


def _anfang(ereignis: CalendarEvent) -> datetime:
    return ereignis.start_datetime_local


def _schluss(ereignis: CalendarEvent) -> datetime:
    return ereignis.end_datetime_local


class KalenderKalender(KalenderEntity, CalendarEntity):
    """Ein Kalender ueber der Kopie im Add-on."""

    def __init__(
        self, coordinator: KalenderCoordinator, key: str, name: str, arbeit: bool
    ) -> None:
        super().__init__(coordinator, "calendar", key, name)
        self._arbeit = arbeit
        # Der Kalender "Arbeit" ist nur zum Ansehen: er kommt aus dem Schichtplan
        if not arbeit:
            self._attr_supported_features = (
                CalendarEntityFeature.CREATE_EVENT
                | CalendarEntityFeature.DELETE_EVENT
                | CalendarEntityFeature.UPDATE_EVENT
            )

    # --- Lesen --------------------------------------------------------

    @property
    def event(self) -> CalendarEvent | None:
        """Der laufende, sonst der naechste Eintrag."""
        jetzt = dt_util.now()
        kommend = [
            e
            for t in self.coordinator.termine_fuer(self._arbeit)
            if (e := termin_zu_event(t)) is not None and _schluss(e) > jetzt
        ]
        kommend += [e for e in self._ergaenzt() if _schluss(e) > jetzt]
        return min(kommend, key=_anfang, default=None)

    def _ergaenzt(self) -> list[CalendarEvent]:
        """Was nicht als Eintrag von der App kommt: freie Tage, und Dienste und Feiertage, die sie nicht schickt."""
        if not self._arbeit:
            return []
        dienste = [e for t in self.coordinator.aus_dem_schichtplan() if (e := termin_zu_event(t)) is not None]
        return dienste + self._frei()

    def _frei(self) -> list[CalendarEvent]:
        """Die freien Tage des Schichtplans - nur im Kalender "Arbeit"."""
        if not self._arbeit:
            return []
        return [frei_zu_event(start, schluss) for start, schluss in self.coordinator.frei]

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Die Kalenderansicht blaettert: mit ihrem eigenen Zeitraum direkt fragen.

        Ausserhalb des Fensters, das die App uebertraegt (7 Tage zurueck bis
        60 Tage voraus), kommt eine leere Liste - kein Fehler.
        """
        params = {
            "von": str(int(start_date.timestamp() * 1000)),
            "bis": str(int(end_date.timestamp() * 1000)),
            "blockierungen": "1",       # immer alles holen, geteilt wird hier
        }
        daten = await self.coordinator.async_lesen("/termine", params)
        liste = daten.get("termine")
        liste = [t for t in liste if isinstance(t, dict)] if isinstance(liste, list) else []
        ereignisse = [
            e for t in self.coordinator.termine_fuer(self._arbeit, liste) if (e := termin_zu_event(t)) is not None
        ]
        ereignisse += [e for e in self._ergaenzt() if _schluss(e) > start_date and _anfang(e) < end_date]
        # Die App schickt manche Arbeitszeit doppelt (am 14.12.2026 gesehen): gleiche Eintraege nur einmal
        gesehen: set[tuple[Any, Any, str]] = set()
        einmal = []
        for e in sorted(ereignisse, key=_anfang):
            marke = (e.start, e.end, e.summary)
            if marke not in gesehen:
                gesehen.add(marke)
                einmal.append(e)
        return einmal

    # --- Schreiben: nur Auftraege -------------------------------------

    async def async_create_event(self, **kwargs: Any) -> None:
        """Einen Termin bestellen. Eine Serie (`rrule`) kennt die Schnittstelle nicht.

        Keine Anfahrt mitschicken: die Adresse genuegt, Anfahrt und Heimweg
        baut die App selbst.
        """
        self._nur_persoenlich()
        beginn, ende = kwargs["dtstart"], kwargs["dtend"]
        await self.coordinator.async_auftrag(
            "POST",
            "/termine",
            {
                "titel": kwargs.get("summary") or "Termin",
                "beginn": zeit_text(beginn),
                "ende": zeit_text(ende),
                "adresse": kwargs.get("location") or "",
                "notiz": kwargs.get("description") or "",
                "ganztags": not isinstance(beginn, datetime),
            },
        )

    def _nur_persoenlich(self) -> None:
        if self._arbeit:
            raise HomeAssistantError(
                "Der Kalender „Arbeit“ kommt aus dem Schichtplan - Termine gehören in „Persönlich“, "
                "eine Schicht ändert die Aktion „Kalender: Schicht setzen“"
            )

    def _kennung(self, uid: str) -> int:
        """Die Kennung der App aus der uid - und die Absage fuer Eintraege, die die App selbst baut."""
        self._nur_persoenlich()
        if str(uid).startswith(FREI_UID):
            raise HomeAssistantError(
                "Freie Tage kommen aus dem Schichtplan - ändern lässt sich das über "
                "die Aktion „Kalender: Schicht setzen“"
            )
        try:
            kennung = int(uid)
        except (TypeError, ValueError) as err:
            raise HomeAssistantError(f"Unbekannter Termin: {uid}") from err
        termin = self.coordinator.termin(kennung)
        if termin is not None and termin.get("art") in ARTEN_DER_APP:
            raise HomeAssistantError(
                "Fahrten und Arbeitszeit legt die Kalender-App selbst an - "
                "ändern lässt sich nur der Termin, zu dem sie gehören"
            )
        return kennung

    async def async_delete_event(
        self,
        uid: str,
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        """Einen Termin loeschen lassen. Seine Fahrten loescht die App mit."""
        await self.coordinator.async_auftrag("DELETE", f"/termine/{self._kennung(uid)}")

    async def async_update_event(
        self,
        uid: str,
        event: dict[str, Any],
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        kennung = self._kennung(uid)
        koerper: dict[str, Any] = {}
        if event.get("summary") is not None:
            koerper["titel"] = event["summary"]
        if event.get("dtstart") is not None:
            koerper["beginn"] = zeit_text(event["dtstart"])
        if event.get("dtend") is not None:
            koerper["ende"] = zeit_text(event["dtend"])
        # Der Dialog schickt immer alle Felder: ein geleertes Feld heisst "leeren"
        koerper["adresse"] = event.get("location") or ""
        koerper["notiz"] = event.get("description") or ""
        await self.coordinator.async_auftrag("PATCH", f"/termine/{kennung}", koerper)

