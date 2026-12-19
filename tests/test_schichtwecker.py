"""Schicht-Wecker (App 2.17, Integration 2.68.0): Wecker, die am Schichtplan haengen.

Die App bekommt den Plan mit der Antwort auf ihre Meldung und plant selbst;
Home Assistant rechnet die naechste Weckzeit aus demselben Plan (ablauf.py).
"""
from __future__ import annotations

import copy
from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.ha_wecker.ablauf import _termin_rechnen, naechste_weckzeit
from custom_components.ha_wecker.const import SIGNAL_WECKER_ALLE
from custom_components.ha_wecker.kalender import tagesart, wecktage_aus
from test_ha_wecker import (  # noqa: F401 - die Fixtures gelten auch hier
    PAYLOAD,
    _setup,
    auto_enable_custom_integrations,
    kein_ereignisstrom,
)
from test_kalender import FRUEH, JETZT, URL, bruecke, einrichten, schichttag, status

WEBHOOK = "/api/webhook/hawecker_test123"
# Max' Plan vom 19.12.2026: Spaet, dann drei Naechte (Sonntag auf Montag die erste), dann frei
PLAN = {
    "2026-12-19": "spaet",
    "2026-12-20": "nacht12",
    "2026-12-21": "nacht",
    "2026-12-22": "nacht",
    "2026-12-23": "frei",
    "2026-12-24": "frei",
}
ARTEN = wecktage_aus(PLAN)


def _utc(text: str) -> datetime:
    return dt_util.as_utc(datetime.fromisoformat(text))


def _schichtwecker(stunde: int, minute: int, *schichten: str, **mehr) -> dict:
    return {
        "id": 7, "name": "Schicht", "label": "Schicht", "time": f"{stunde:02d}:{minute:02d}",
        "hour": stunde, "minute": minute, "enabled": True, "repeating": True,
        "days_mask": 0, "days_label": "Schicht", "days": [], "schichten": list(schichten),
        "skip_next": False, "snoozed": False, "snoozed_until": None, "ringing": False,
        "next_trigger": None, **mehr,
    }


def test_tagesart() -> None:
    assert tagesart({"schicht": "nacht12", "arbeitstag": True}) == "nacht12"
    assert tagesart({"schicht": "frei", "arbeitstag": False}) == "frei"
    # der gewoehnliche Plan ohne eingetragene Schicht
    assert tagesart({"schicht": None, "arbeitstag": True}) == "arbeit"
    assert tagesart({"schicht": None, "arbeitstag": False, "feiertag": "Neujahr"}) == "frei"


def test_wecktage() -> None:
    """Der Wecker einer Schicht klingelt am Tag nach ihr - bei jeder Schicht."""
    assert ARTEN == {
        "2026-12-20": "spaet",
        "2026-12-21": "nacht12",   # Nachtschicht Sonntag auf Montag: Montag
        "2026-12-22": "nacht",
        "2026-12-23": "nacht",
        "2026-12-24": "frei",
        "2026-12-25": "frei",      # der Tag nach dem letzten Tag des Plans
    }
    assert wecktage_aus({"2026-12-31": "arbeit", "kaputt": "frueh"}) == {"2027-01-01": "arbeit"}


async def test_termin_am_tag_nach_der_schicht(hass: HomeAssistant) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    jetzt = _utc("2026-12-19T10:00:00+01:00")
    nacht = _schichtwecker(14, 0, "nacht12", "nacht")
    # Nachtschicht Sonntag auf Montag: der Wecker klingelt am Montag
    assert _termin_rechnen(nacht, jetzt, ARTEN) == _utc("2026-12-21T14:00:00+01:00")
    # ist die Uhrzeit an dem Tag schon vorbei, gilt der naechste passende Tag
    assert _termin_rechnen(nacht, _utc("2026-12-21T15:00:00+01:00"), ARTEN) == _utc("2026-12-22T14:00:00+01:00")
    # "Nur heute aus" ueberspringt genau einen Termin
    assert _termin_rechnen({**nacht, "skip_next": True}, jetzt, ARTEN) == _utc("2026-12-22T14:00:00+01:00")
    assert _termin_rechnen(_schichtwecker(14, 0, "nacht12"), _utc("2026-12-21T15:00:00+01:00"), ARTEN) is None
    # nach der letzten Nacht klingelt noch der Nacht-Wecker, der Frei-Wecker erst nach dem freien Tag
    assert _termin_rechnen(_schichtwecker(9, 0, "frei"), jetzt, ARTEN) == _utc("2026-12-24T09:00:00+01:00")
    # gestern Spaet: der Spaet-Wecker klingelt am Tag danach, nicht am Tag der Schicht
    assert _termin_rechnen(_schichtwecker(13, 0, "spaet"), jetzt, ARTEN) == _utc("2026-12-20T13:00:00+01:00")
    # nichts Passendes im Plan, und ohne Plan gar nichts: dann gilt, was die App meldet
    assert _termin_rechnen(_schichtwecker(5, 0, "frueh"), jetzt, ARTEN) is None
    assert _termin_rechnen(nacht, jetzt, None) is None
    # ein gewoehnlicher Wecker fragt nicht nach dem Plan
    assert _termin_rechnen({"hour": 6, "minute": 30, "days_mask": 0}, jetzt, ARTEN) == _utc("2026-12-20T06:30:00+01:00")


async def test_antwort_traegt_den_schichtplan(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, aioclient_mock, freezer
) -> None:
    await _setup(hass)
    client = await hass_client_no_auth()

    # ohne Kalender bleibt es beim schlichten "ok"
    resp = await client.post(WEBHOOK, json=PAYLOAD)
    assert resp.status == 200
    assert await resp.text() == "ok"

    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    resp = await client.post(WEBHOOK, json=PAYLOAD)
    assert resp.status == 200
    tage = (await resp.json())["schichtplan"]["tage"]
    # jeweils der Tag nach der Schicht: Frueh am 14., Nacht am 15., frei am 16.
    assert tage["2026-12-15"] == "frueh"
    assert tage["2026-12-16"] == "nacht"
    assert tage["2026-12-17"] == "frei"
    # Wochenende (19.) ohne Eintrag: frei - sein Wecker klingelt am 20.
    assert tage["2026-12-20"] == "frei"


async def test_weckzeit_folgt_dem_schichtplan(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, aioclient_mock, freezer
) -> None:
    await _setup(hass)
    bruecke(aioclient_mock)
    kalender = await einrichten(hass, freezer)  # Montag, 14.12.2026, 08:00
    client = await hass_client_no_auth()

    p = copy.deepcopy(PAYLOAD)
    p["alarms"] = [_schichtwecker(18, 0, "nacht")]
    assert (await client.post(WEBHOOK, json=p)).status == 200
    await hass.async_block_till_done()
    assert naechste_weckzeit(hass)[2] == _utc("2026-12-16T18:00:00+01:00")

    # Der Plan aendert sich: die Nachtschicht rueckt einen Tag weiter. Weckablauf und
    # Stromplan erfahren es ueber dasselbe Signal wie nach einer Meldung der App.
    gerufen: list[bool] = []
    async_dispatcher_connect(hass, SIGNAL_WECKER_ALLE, lambda: gerufen.append(True))
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{URL}/status", json=status(stand=status()["stand"] + 60000))
    aioclient_mock.get(f"{URL}/termine", json={"termine": []})
    aioclient_mock.get(f"{URL}/aufgaben", json={"aufgaben": []})
    aioclient_mock.get(f"{URL}/schichten", json={"tage": [
        FRUEH,
        schichttag("2026-12-15", "frei", "Frei"),
        schichttag("2026-12-16", "nacht", "Nachtdienst", "2026-12-16T21:40:00+01:00", "2026-12-17T06:00:00+01:00"),
    ]})
    await hass.data["ha_wecker"][kalender.entry_id].async_refresh()
    await hass.async_block_till_done()
    assert gerufen
    assert naechste_weckzeit(hass)[2] == _utc("2026-12-17T18:00:00+01:00")

    # derselbe Plan noch einmal: kein Signal
    gerufen.clear()
    await hass.data["ha_wecker"][kalender.entry_id].async_refresh()
    await hass.async_block_till_done()
    assert not gerufen


async def test_ohne_kalender_gilt_der_termin_der_app(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, freezer
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(JETZT)
    await _setup(hass)
    client = await hass_client_no_auth()
    p = copy.deepcopy(PAYLOAD)
    p["alarms"] = [_schichtwecker(18, 0, "nacht", next_trigger="2026-12-15T18:00:00+01:00")]
    assert (await client.post(WEBHOOK, json=p)).status == 200
    await hass.async_block_till_done()
    assert naechste_weckzeit(hass)[2] == _utc("2026-12-15T18:00:00+01:00")
