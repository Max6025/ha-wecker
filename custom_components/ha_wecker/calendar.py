"""Die beiden Kalender der Kalender-App (siehe kalender.py).

Zwei Stueck, weil man beides braucht, aber nicht gleichzeitig:
`calendar.kalender_termine` zeigt nur echte Termine, `calendar.kalender_vollstaendig`
dazu Anfahrt, Heimweg, geblockte Zeit und Arbeitszeit. Anfahrt, Termin und
Heimweg sind drei getrennte Eintraege - verschachteln kann ein Kalender in Home
Assistant nicht.

Anlegen, aendern und loeschen legen nur einen Auftrag in die Warteschlange des
Add-ons: der Termin erscheint (oder verschwindet), wenn das Handy abgeglichen
hat. Nichts wird vorab in die Liste gemalt.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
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
                KalenderKalender(obj, "termine", "Termine", False),
                KalenderKalender(obj, "vollstaendig", "Vollständig", True),
            ]
        )


def termin_zu_event(termin: dict[str, Any]) -> CalendarEvent | None:
    """Ein Termin der App als Kalendereintrag; None, wenn ihm die Zeiten fehlen.

    Ganztaegige Eintraege bekommen ein Datum statt eines Zeitpunkts, und ihr
    Ende ist in Home Assistant der Tag **danach**. Endet der Eintrag der App
    genau um Mitternacht, ist das schon dieser Tag; endet er irgendwann am
    letzten Tag, kommt einer dazu.
    """
    beginn, ende = zeitpunkt(termin, "beginn"), zeitpunkt(termin, "ende")
    if beginn is None or ende is None:
        return None
    start: date | datetime
    schluss: date | datetime
    if termin.get("ganztags"):
        start = dt_util.as_local(beginn).date()
        lokal = dt_util.as_local(ende)
        schluss = lokal.date() if lokal.time() == time(0) else lokal.date() + timedelta(days=1)
        if schluss <= start:
            schluss = start + timedelta(days=1)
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


class KalenderKalender(KalenderEntity, CalendarEntity):
    """Ein Kalender ueber der Kopie im Add-on."""

    _attr_supported_features = (
        CalendarEntityFeature.CREATE_EVENT
        | CalendarEntityFeature.DELETE_EVENT
        | CalendarEntityFeature.UPDATE_EVENT
    )

    def __init__(
        self, coordinator: KalenderCoordinator, key: str, name: str, mit_bloecken: bool
    ) -> None:
        super().__init__(coordinator, "calendar", key, name)
        self._mit_bloecken = mit_bloecken

    # --- Lesen --------------------------------------------------------

    @property
    def event(self) -> CalendarEvent | None:
        """Der laufende, sonst der naechste Eintrag."""
        jetzt = dt_util.utcnow()
        for termin in self.coordinator.termine(self._mit_bloecken):   # nach Beginn sortiert
            ende = zeitpunkt(termin, "ende")
            if ende is not None and ende > jetzt:
                ereignis = termin_zu_event(termin)
                if ereignis is not None:
                    return ereignis
        return None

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
        }
        if self._mit_bloecken:
            params["blockierungen"] = "1"
        daten = await self.coordinator.async_lesen("/termine", params)
        liste = daten.get("termine")
        if not isinstance(liste, list):
            return []
        return [e for t in liste if isinstance(t, dict) and (e := termin_zu_event(t)) is not None]

    # --- Schreiben: nur Auftraege -------------------------------------

    async def async_create_event(self, **kwargs: Any) -> None:
        """Einen Termin bestellen. Eine Serie (`rrule`) kennt die Schnittstelle nicht.

        Keine Anfahrt mitschicken: die Adresse genuegt, Anfahrt und Heimweg
        baut die App selbst.
        """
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

    def _kennung(self, uid: str) -> int:
        """Die Kennung der App aus der uid - und die Absage fuer Eintraege, die die App selbst baut."""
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

