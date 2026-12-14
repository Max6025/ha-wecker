"""Tests fuer den Kalender (kalender.py, calendar.py): Kalender-App ueber die Kalender-Bruecke.

Das Add-on wird mit `aioclient_mock` gespielt; die Antworten haben die Form aus
dessen SPEZIFIKATION.md (Fassung 1).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.ha_wecker.const import DOMAIN

URL = "http://127.0.0.1:8130"
SCHLUESSEL = "ein-langes-wort"
BERLIN = "Europe/Berlin"
# Montag, 14.12.2026, 08:00 in Berlin - mitten im Fruehdienst
JETZT = "2026-12-14 07:00:00+00:00"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _ms(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def termin(kennung: int, titel: str, beginn: str, ende: str, **mehr: Any) -> dict[str, Any]:
    return {
        "id": kennung, "titel": titel,
        "beginn": _ms(beginn), "ende": _ms(ende), "beginn_iso": beginn, "ende_iso": ende,
        "ganztags": False, "adresse": "", "telefon": "", "notiz": "", "privat": False,
        "art": "termin", "quelle": "Kalender", "erinnerung": 15, "fahrzeit": -1,
        "gehoert_zu": None, "farbe_hex": "#3B82F6", **mehr,
    }


def schichttag(tag: str, schicht: str | None, titel: str, beginn: str | None = None, ende: str | None = None) -> dict[str, Any]:
    eintrag: dict[str, Any] = {
        "tag": tag, "schicht": schicht, "titel": titel,
        "arbeitstag": beginn is not None, "feiertag": None, "gemeldet": False,
    }
    if beginn and ende:
        eintrag.update(beginn=_ms(beginn), ende=_ms(ende), beginn_iso=beginn, ende_iso=ende)
    return eintrag


ZAHNARZT = termin(
    42, "Zahnarzt", "2026-12-14T16:00:00+01:00", "2026-12-14T17:00:00+01:00",
    adresse="Hauptstr. 3, 82515 Wolfratshausen", notiz="Versichertenkarte", fahrzeit=22,
)
ANFAHRT = termin(
    43, "Anfahrt", "2026-12-14T15:38:00+01:00", "2026-12-14T16:00:00+01:00",
    art="block_anfahrt", gehoert_zu=42,
)
URLAUB = termin(
    50, "Urlaub", "2026-12-21T00:00:00+01:00", "2026-12-23T00:00:00+01:00", ganztags=True,
)
FRUEH = schichttag("2026-12-14", "frueh", "Frühdienst", "2026-12-14T05:40:00+01:00", "2026-12-14T14:00:00+01:00")
NACHT = schichttag("2026-12-15", "nacht", "Nachtdienst", "2026-12-15T21:40:00+01:00", "2026-12-16T06:00:00+01:00")
FREI = schichttag("2026-12-16", "frei", "Frei")
# So schickt die App freie Tage wirklich: mit dem Titel "Arbeit" (12.12.2026)
FREI_2 = schichttag("2026-12-17", "frei", "Arbeit")
WOCHENENDE = schichttag("2026-12-19", None, "Arbeit")
FREI_SPAETER = schichttag("2026-12-22", "frei", "Arbeit")


def status(**mehr: Any) -> dict[str, Any]:
    stand = _ms("2026-12-14T07:56:00+01:00")
    return {
        "api": 1, "stand": stand, "alter_ms": 240000, "frisch": True, "app": "2026.12.12",
        "naechster": ZAHNARZT, "laeuft": None, "arbeit": FRUEH,
        "offene_auftraege": 0, "gescheiterte_auftraege": 0, "aufgaben_offen": 1, **mehr,
    }


def bruecke(aioclient_mock, st: dict[str, Any] | None = None, termine: list[dict[str, Any]] | None = None) -> None:
    """Das Add-on mit einem vollen Stand."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{URL}/status", json=st or status())
    aioclient_mock.get(f"{URL}/termine", json={"termine": termine or [ANFAHRT, ZAHNARZT, URLAUB]})
    aioclient_mock.get(f"{URL}/schichten", json={"tage": [FRUEH, NACHT, FREI, FREI_2, WOCHENENDE, FREI_SPAETER]})
    aioclient_mock.get(
        f"{URL}/aufgaben",
        json={"aufgaben": [
            {"id": 9, "titel": "Wohnzimmer", "dauer": 120, "erledigt": False},
            {"id": 10, "titel": "Post", "dauer": 15, "erledigt": True},
        ]},
    )
    for methode in ("post", "put", "patch", "delete"):
        getattr(aioclient_mock, methode)(
            __import__("re").compile(rf"^{URL}/(termine|schichten|arbeit|aufgaben)"),
            json={"auftrag_id": "a1b2c3", "wartet": True},
        )


async def einrichten(hass: HomeAssistant, freezer, wann: str = JETZT) -> MockConfigEntry:
    await hass.config.async_set_time_zone(BERLIN)
    freezer.move_to(wann)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kalender",
        unique_id="kalender_bruecke",
        data={"typ": "kalender", "name": "Kalender", "host": URL, "schluessel": SCHLUESSEL},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def rufe(aioclient_mock, methode: str) -> list[tuple[str, Any]]:
    """(Pfad mit Abfrage, Koerper) aller Aufrufe einer Methode."""
    return [
        (str(url).removeprefix(URL), daten)
        for m, url, daten, _kopf in aioclient_mock.mock_calls
        if m.lower() == methode.lower()
    ]


# --- Einrichtung ------------------------------------------------------------


async def test_kalender_einrichten(hass: HomeAssistant, aioclient_mock) -> None:
    """Menue -> Kalender -> Adresse und Schluessel; ein zweiter Kalender wird abgelehnt."""
    bruecke(aioclient_mock)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert "kalender" in result["menu_options"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "kalender"})
    assert result["type"] == "form" and result["step_id"] == "kalender"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Kalender", "host": URL, "schluessel": SCHLUESSEL}
    )
    assert result["type"] == "create_entry"
    assert result["data"] == {"typ": "kalender", "name": "Kalender", "host": URL, "schluessel": SCHLUESSEL}
    await hass.async_block_till_done()
    # Der Schluessel geht als Bearer mit
    kopf = aioclient_mock.mock_calls[0][3]
    assert kopf["Authorization"] == f"Bearer {SCHLUESSEL}"

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "kalender"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": URL})
    assert result["type"] == "abort" and result["reason"] == "already_configured"


async def test_kalender_einrichten_fehler(hass: HomeAssistant, aioclient_mock) -> None:
    """Falscher Schluessel und falsche Adresse stehen am richtigen Feld."""
    aioclient_mock.get(f"{URL}/status", status=401, json={"fehler": "Schlüssel fehlt oder stimmt nicht"})
    aioclient_mock.get("http://192.168.1.9/status", json={"hallo": "welt"})
    aioclient_mock.get("http://192.168.1.10/status", exc=TimeoutError())
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "kalender"})
    flow = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow, {"host": URL, "schluessel": "falsch"})
    assert result["type"] == "form" and result["errors"] == {"schluessel": "schluessel_falsch"}
    result = await hass.config_entries.flow.async_configure(flow, {"host": "192.168.1.9"})
    assert result["errors"] == {"host": "keine_bruecke"}
    result = await hass.config_entries.flow.async_configure(flow, {"host": "192.168.1.10"})
    assert result["errors"] == {"host": "keine_bruecke"}


async def test_kalender_optionen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Adresse und Schluessel lassen sich nachtraeglich aendern - geprueft wie beim Einrichten."""
    bruecke(aioclient_mock)
    entry = await einrichten(hass, freezer)
    aioclient_mock.get("http://192.168.1.155:8130/status", json=status())
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form" and result["step_id"] == "kalender"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"host": "192.168.1.155:8130", "schluessel": "neu"}
    )
    assert result["type"] == "create_entry"
    assert entry.options == {"host": "192.168.1.155:8130", "schluessel": "neu"}


async def test_kalender_addon_laeuft_nicht(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Ohne Add-on wartet der Eintrag und versucht es wieder - kein Fehler, der bleibt."""
    aioclient_mock.get(f"{URL}/status", exc=TimeoutError())
    entry = await einrichten(hass, freezer)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# --- Entitaeten -------------------------------------------------------------


async def test_kalender_entitaeten(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Die Entitaets-IDs stehen fest, die Werte kommen aus /status und den Listen."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)

    naechster = hass.states.get("sensor.kalender_naechster_termin")
    assert naechster.state == "Zahnarzt"
    assert naechster.attributes["adresse"] == "Hauptstr. 3, 82515 Wolfratshausen"
    assert naechster.attributes["fahrzeit"] == 22
    assert naechster.attributes["beginn"] == "2026-12-14T16:00:00+01:00"
    assert naechster.attributes["laeuft"] is False
    assert hass.states.get("sensor.kalender_naechster_beginn").state == "2026-12-14T15:00:00+00:00"

    schicht = hass.states.get("sensor.kalender_schicht")
    assert schicht.state == "Frühdienst" and schicht.attributes["schicht"] == "frueh"
    assert hass.states.get("sensor.kalender_dienstbeginn").state == "2026-12-14T04:40:00+00:00"
    assert hass.states.get("sensor.kalender_dienstende").state == "2026-12-14T13:00:00+00:00"
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "on"

    aufgaben = hass.states.get("sensor.kalender_aufgaben_offen")
    assert aufgaben.state == "1"
    assert [a["id"] for a in aufgaben.attributes["aufgaben"]] == [9, 10]

    plan = hass.states.get("sensor.kalender_schichtplan")
    assert plan.state == "6"
    assert plan.attributes["tage"][1] == {
        "tag": "2026-12-15", "schicht": "nacht", "titel": "Nachtdienst", "arbeitstag": True,
        "feiertag": None, "beginn": "2026-12-15T21:40:00+01:00", "ende": "2026-12-16T06:00:00+01:00",
        "gemeldet": False,
    }

    assert hass.states.get("sensor.kalender_wartende_auftraege").state == "0"
    assert hass.states.get("binary_sensor.kalender_handy_frisch").state == "on"
    abgleich = hass.states.get("sensor.kalender_letzter_abgleich")
    assert abgleich.state == "2026-12-14T06:56:00+00:00" and abgleich.attributes["app"] == "2026.12.12"

    # Zwei Kalender: Persoenlich (Termine samt ihrer Anfahrt) und Arbeit. Die App hat hier keine
    # Arbeitszeit-Eintraege geschickt - der laufende Fruehdienst kommt aus dem Schichtplan
    privat = hass.states.get("calendar.kalender_persoenlich")
    assert privat.attributes["message"] == "Anfahrt" and privat.state == "off"      # sie laeuft noch nicht
    arbeit = hass.states.get("calendar.kalender_arbeit")
    assert arbeit.state == "on" and arbeit.attributes["message"] == "Frühdienst"
    assert arbeit.attributes["start_time"] == "2026-12-14 05:40:00"
    assert hass.states.get("calendar.kalender_termine") is None

    # Die Listen kommen in einem Zug mit Blockierungen
    assert ("/termine?blockierungen=1", None) in rufe(aioclient_mock, "get")


async def test_kalender_noch_nie_abgeglichen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """`stand == 0`: die Inhalte sind unbekannt, nicht "nicht verfuegbar"."""
    aioclient_mock.get(f"{URL}/status", json=status(
        stand=0, alter_ms=None, frisch=False, app=None, naechster=None, arbeit=None, aufgaben_offen=0))
    aioclient_mock.get(f"{URL}/termine", json={"termine": []})
    aioclient_mock.get(f"{URL}/schichten", json={"tage": []})
    aioclient_mock.get(f"{URL}/aufgaben", json={"aufgaben": []})
    await einrichten(hass, freezer)
    for kennung in (
        "sensor.kalender_naechster_termin", "sensor.kalender_naechster_beginn", "sensor.kalender_schicht",
        "sensor.kalender_dienstbeginn", "sensor.kalender_aufgaben_offen", "sensor.kalender_schichtplan",
        "binary_sensor.kalender_arbeitet", "sensor.kalender_letzter_abgleich",
    ):
        assert hass.states.get(kennung).state == "unknown", kennung
    assert hass.states.get("binary_sensor.kalender_handy_frisch").state == "off"
    assert hass.states.get("sensor.kalender_wartende_auftraege").state == "0"


async def test_kalender_handy_lange_still(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Nicht mehr frisch: die Werte aus dem letzten Stand bleiben stehen, nur "Handy frisch" geht aus."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    assert hass.states.get("sensor.kalender_schicht").state == "Frühdienst"

    bruecke(aioclient_mock, status(frisch=False, alter_ms=3 * 3600 * 1000, offene_auftraege=2))
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kalender_naechster_termin").state == "Zahnarzt"
    assert hass.states.get("sensor.kalender_schicht").state == "Frühdienst"
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "on"
    assert hass.states.get("sensor.kalender_schichtplan").state == "6"
    assert hass.states.get("calendar.kalender_persoenlich").attributes["message"] == "Anfahrt"
    assert hass.states.get("calendar.kalender_arbeit").state != "unavailable"
    assert hass.states.get("binary_sensor.kalender_handy_frisch").state == "off"
    assert hass.states.get("sensor.kalender_wartende_auftraege").state == "2"
    assert hass.states.get("sensor.kalender_letzter_abgleich").state == "2026-12-14T06:56:00+00:00"

    # Das Add-on antwortet gar nicht mehr: alles faellt aus
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{URL}/status", exc=TimeoutError())
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.kalender_handy_frisch").state == "unavailable"
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "unavailable"


async def test_kalender_listen_nur_bei_neuem_stand(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Jede Minute nur /status; die Listen nach fuenf Minuten oder sobald das Handy abgeglichen hat."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)

    def listen() -> int:
        return len([p for p, _ in rufe(aioclient_mock, "get") if p.startswith("/termine")])

    assert listen() == 1
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert listen() == 1
    # Das Handy schickt einen neuen Stand
    aioclient_mock.get(f"{URL}/status", json=status(stand=_ms("2026-12-14T08:02:00+01:00")))
    aioclient_mock._mocks.insert(0, aioclient_mock._mocks.pop())  # noqa: SLF001 - der neue Status gilt
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert listen() == 2
    # ... und ohne neuen Stand nach fuenf Minuten
    for _ in range(5):
        freezer.tick(timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert listen() == 3


async def test_kalender_nachtschicht_ueber_mitternacht(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Um drei Uhr frueh laeuft die Nachtschicht von gestern noch - sie steht am Tag davor."""
    bruecke(aioclient_mock, status(arbeit=FREI, naechster=None))
    await einrichten(hass, freezer, "2026-12-16 02:00:00+00:00")       # 03:00 in Berlin
    # Heute ist frei - aber die Schicht von gestern laeuft noch, und die gilt
    assert hass.states.get("sensor.kalender_schicht").state == "Nachtdienst"
    assert hass.states.get("sensor.kalender_dienstbeginn").state == "2026-12-15T20:40:00+00:00"
    assert hass.states.get("sensor.kalender_dienstende").state == "2026-12-16T05:00:00+00:00"
    # ... auch im Kalender "Arbeit": der laufende Dienst (aus dem Schichtplan) geht vor dem freien Tag
    voll = hass.states.get("calendar.kalender_arbeit")
    assert voll.state == "on" and voll.attributes["message"] == "Nachtdienst"
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "on"
    freezer.move_to("2026-12-16 05:30:00+00:00")                       # 06:30: vorbei
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "off"
    assert hass.states.get("sensor.kalender_schicht").state == "Frei"
    assert hass.states.get("sensor.kalender_dienstbeginn").state == "unknown"
    assert hass.states.get("sensor.kalender_dienstende").state == "unknown"
    # Jetzt steht der Kalender "Arbeit" auf "Frei" (heute und morgen), und zwar an
    voll = hass.states.get("calendar.kalender_arbeit")
    assert voll.state == "on" and voll.attributes["message"] == "Frei" and voll.attributes["all_day"] is True
    assert voll.attributes["start_time"] == "2026-12-16 00:00:00" and voll.attributes["end_time"] == "2026-12-18 00:00:00"


# --- Kalenderansicht ------------------------------------------------------


async def test_kalender_zeitraum_abfragen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Die Kalenderansicht fragt mit ihrem eigenen Zeitraum; ganztaegig wird zum Datum."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    antwort = await hass.services.async_call(
        "calendar", "get_events",
        {
            "entity_id": ["calendar.kalender_persoenlich", "calendar.kalender_arbeit"],
            "start_date_time": "2026-12-14T00:00:00+01:00",
            "end_date_time": "2026-12-31T00:00:00+01:00",
        },
        blocking=True, return_response=True,
    )
    von, bis = _ms("2026-12-14T00:00:00+01:00"), _ms("2026-12-31T00:00:00+01:00")
    pfade = [p for p, _ in rufe(aioclient_mock, "get")]
    assert f"/termine?von={von}&bis={bis}&blockierungen=1" in pfade      # immer alles, geteilt wird in der Integration
    ereignisse = antwort["calendar.kalender_persoenlich"]["events"]
    assert ereignisse[1] == {
        "start": "2026-12-14T16:00:00+01:00", "end": "2026-12-14T17:00:00+01:00",
        "summary": "Zahnarzt", "description": "Versichertenkarte",
        "location": "Hauptstr. 3, 82515 Wolfratshausen",
    }
    # Persoenlich: der Termin mit seiner Anfahrt und der Urlaub - kein freier Tag des Schichtplans
    assert [e["summary"] for e in ereignisse] == ["Anfahrt", "Zahnarzt", "Urlaub"]
    # Zwei Tage Urlaub: Ende ist in Home Assistant der Tag danach
    assert ereignisse[2]["start"] == "2026-12-21" and ereignisse[2]["end"] == "2026-12-23"
    # Arbeit: die Dienste aus dem Schichtplan (die App hat keine Eintraege dafuer geschickt) und die freien
    # Tage als ganztaegige Eintraege - der 16. und 17. als ein Block, der 22. fuer sich, das Wochenende nicht
    assert [(e["summary"], e["start"], e["end"]) for e in antwort["calendar.kalender_arbeit"]["events"]] == [
        ("Frühdienst", "2026-12-14T05:40:00+01:00", "2026-12-14T14:00:00+01:00"),
        ("Nachtdienst", "2026-12-15T21:40:00+01:00", "2026-12-16T06:00:00+01:00"),
        ("Frei", "2026-12-16", "2026-12-18"), ("Frei", "2026-12-22", "2026-12-23"),
    ]


def test_ganztags_ende() -> None:
    """Endet ein ganztaegiger Eintrag am letzten Tag statt um Mitternacht, kommt ein Tag dazu."""
    from custom_components.ha_wecker.calendar import termin_zu_event

    dt_util.set_default_time_zone(dt_util.get_time_zone(BERLIN))
    try:
        e = termin_zu_event(termin(1, "A", "2026-12-21T00:00:00+01:00", "2026-12-22T23:59:59+01:00", ganztags=True))
        assert (e.start, e.end) == (date(2026, 12, 21), date(2026, 12, 23))
        e = termin_zu_event(termin(2, "B", "2026-12-21T00:00:00+01:00", "2026-12-21T00:00:00+01:00", ganztags=True))
        assert (e.start, e.end) == (date(2026, 12, 21), date(2026, 12, 22))
        assert termin_zu_event({"id": 3, "titel": "ohne Zeit"}) is None
        # Wie die App wirklich schickt: Feiertag in Ortszeit bis 23:59:59.999 ...
        e = termin_zu_event(termin(5, "Feiertag", "2026-12-25T00:00:00+01:00", "2026-12-25T23:59:59.999+01:00", ganztags=True))
        assert (e.start, e.end) == (date(2026, 12, 25), date(2026, 12, 26))
        # ... und ein Geburtstag aus dem Android-Kalender in UTC: ein Tag, der 16.
        e = termin_zu_event(termin(6, "Geburtstag", "2026-12-16T01:00:00+01:00", "2026-12-17T00:59:59.999+01:00", ganztags=True))
        assert (e.start, e.end) == (date(2026, 12, 16), date(2026, 12, 17))
        # Nur die ISO-Form, ohne Millisekunden
        e = termin_zu_event({"id": 4, "titel": "C", "beginn_iso": "2026-12-21T10:00:00+01:00", "ende_iso": "2026-12-21T11:00:00+01:00"})
        assert e.start.isoformat() == "2026-12-21T10:00:00+01:00" and e.uid == "4"
    finally:
        dt_util.set_default_time_zone(dt_util.UTC)


# --- Schreiben: immer nur ein Auftrag ---------------------------------------


async def test_kalender_termin_anlegen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Anlegen bestellt nur; danach wird gleich und nach einer Minute nachgesehen."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    await hass.services.async_call(
        "calendar", "create_event",
        {
            "entity_id": "calendar.kalender_persoenlich", "summary": "Impfpass",
            "start_date_time": "2026-12-20T15:00:00+01:00", "end_date_time": "2026-12-20T16:00:00+01:00",
            "location": "Hauptstr. 3",
        },
        blocking=True,
    )
    assert rufe(aioclient_mock, "post") == [(
        "/termine",
        {
            "titel": "Impfpass", "beginn": "2026-12-20T15:00:00+01:00", "ende": "2026-12-20T16:00:00+01:00",
            "adresse": "Hauptstr. 3", "notiz": "", "ganztags": False,
        },
    )]
    # Sofort die Listen neu ...
    assert len([p for p, _ in rufe(aioclient_mock, "get") if p.startswith("/termine")]) == 2
    # ... und nach einer Minute noch einmal
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len([p for p, _ in rufe(aioclient_mock, "get") if p.startswith("/termine")]) >= 3

    # Ganztaegig: reine Daten, Ende wie in Home Assistant der Tag danach
    await hass.services.async_call(
        "calendar", "create_event",
        {"entity_id": "calendar.kalender_persoenlich", "summary": "Frei", "start_date": "2026-12-28", "end_date": "2026-12-30"},
        blocking=True,
    )
    assert rufe(aioclient_mock, "post")[-1][1] == {
        "titel": "Frei", "beginn": "2026-12-28", "ende": "2026-12-30", "adresse": "", "notiz": "", "ganztags": True,
    }


async def test_kalender_termin_aendern_und_loeschen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Aendern und loeschen gehen an die Kennung der App; was die App selbst baut, bleibt unberuehrt."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    kalender = hass.data["calendar"].get_entity("calendar.kalender_persoenlich")

    await kalender.async_update_event(
        "42",
        {
            "summary": "Zahnarzt (neu)",
            "dtstart": dt_util.parse_datetime("2026-12-14T17:00:00+01:00"),
            "dtend": dt_util.parse_datetime("2026-12-14T18:00:00+01:00"),
            "location": "Hauptstr. 3",
        },
    )
    assert rufe(aioclient_mock, "patch") == [(
        "/termine/42",
        {
            "titel": "Zahnarzt (neu)", "beginn": "2026-12-14T17:00:00+01:00", "ende": "2026-12-14T18:00:00+01:00",
            "adresse": "Hauptstr. 3", "notiz": "",
        },
    )]
    await kalender.async_delete_event("42")
    assert rufe(aioclient_mock, "delete") == [("/termine/42", None)]

    # Ein freier Tag ist kein Termin der App: kein Auftrag, sondern eine Absage mit Hinweis
    with pytest.raises(HomeAssistantError, match="Schicht setzen"):
        await kalender.async_delete_event("frei-2026-12-16")
    # Die Anfahrt gehoert der App
    with pytest.raises(HomeAssistantError):
        await kalender.async_delete_event("43")
    with pytest.raises(HomeAssistantError):
        await kalender.async_update_event("43", {"summary": "x"})
    with pytest.raises(HomeAssistantError):
        await kalender.async_delete_event("keine-zahl")
    assert len(rufe(aioclient_mock, "delete")) == 1 and len(rufe(aioclient_mock, "patch")) == 1


async def test_kalender_aktionen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Schicht setzen, Arbeitszeit melden und verwerfen, Aufgabe abhaken."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)

    antwort = await hass.services.async_call(
        DOMAIN, "kalender_schicht_setzen", {"tag": "2026-12-17", "schicht": "spaet"},
        blocking=True, return_response=True,
    )
    assert antwort == {"auftrag_id": "a1b2c3", "wartet": True}
    # "plan" nimmt den Eintrag zurueck (null), ohne Tag gilt heute
    await hass.services.async_call(DOMAIN, "kalender_schicht_setzen", {"schicht": "plan"}, blocking=True)
    assert rufe(aioclient_mock, "put") == [
        ("/schichten/2026-12-17", {"schicht": "spaet"}),
        ("/schichten/2026-12-14", {"schicht": None}),
    ]

    # Beginn heute frueh: gehoert zum Fruehdienst von heute
    await hass.services.async_call(
        DOMAIN, "kalender_arbeit_melden", {"beginn": "2026-12-14T05:52:00+01:00"}, blocking=True
    )
    # Ende der Nachtschicht am 16. um 06:05: gehoert zum 15., an dem sie begann
    await hass.services.async_call(
        DOMAIN, "kalender_arbeit_melden", {"ende": "2026-12-16T06:05:00+01:00"}, blocking=True
    )
    # Eine Zeit weitab jeder Schicht: ihr eigenes Datum; ein genannter Tag gilt immer
    await hass.services.async_call(
        DOMAIN, "kalender_arbeit_melden", {"beginn": "2026-12-19T09:00:00+01:00"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN, "kalender_arbeit_melden", {"tag": "2026-12-18", "ende": "2026-12-19T01:00:00+01:00"}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "kalender_arbeit_zuruecksetzen", {}, blocking=True)
    await hass.services.async_call(DOMAIN, "kalender_aufgabe_erledigt", {"id": 9}, blocking=True)
    assert rufe(aioclient_mock, "post") == [
        ("/arbeit/2026-12-14", {"beginn": "2026-12-14T05:52:00+01:00"}),
        ("/arbeit/2026-12-15", {"ende": "2026-12-16T06:05:00+01:00"}),
        ("/arbeit/2026-12-19", {"beginn": "2026-12-19T09:00:00+01:00"}),
        ("/arbeit/2026-12-18", {"ende": "2026-12-19T01:00:00+01:00"}),
        ("/arbeit/2026-12-14", {"zuruecksetzen": True}),
        ("/aufgaben/9/erledigt", None),
    ]

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "kalender_arbeit_melden", {}, blocking=True)


async def test_kalender_auftrag_ohne_addon(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Antwortet das Add-on nicht, sagt die Aktion das - statt still nichts zu tun."""
    bruecke(aioclient_mock)
    await einrichten(hass, freezer)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/aufgaben/9/erledigt", exc=TimeoutError())
    aioclient_mock.get(f"{URL}/status", exc=TimeoutError())
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "kalender_aufgabe_erledigt", {"id": 9}, blocking=True)


async def test_kalender_abbauen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Der Eintrag laesst sich entladen, auch wenn noch ein Nachfassen aussteht."""
    bruecke(aioclient_mock)
    entry = await einrichten(hass, freezer)
    await hass.services.async_call(DOMAIN, "kalender_aufgabe_erledigt", {"id": 9}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_kalender_freier_tag_heisst_frei(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Die App nennt freie Tage "Arbeit" - der Sensor sagt trotzdem Frei bzw. Feiertag."""
    bruecke(aioclient_mock, status(arbeit=FREI_2, naechster=None))
    await einrichten(hass, freezer, "2026-12-17 09:00:00+00:00")
    assert hass.states.get("sensor.kalender_schicht").state == "Frei"
    assert hass.states.get("binary_sensor.kalender_arbeitet").state == "off"

    feiertag = dict(schichttag("2026-12-25", "frei", "Arbeit"), feiertag="1. Weihnachtsfeiertag")
    bruecke(aioclient_mock, status(arbeit=feiertag, naechster=None))
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kalender_schicht").state == "Feiertag"


async def test_kalender_ganztags_beginn_ist_mitternacht_hier(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Ein Geburtstag liegt in UTC - "Naechster Beginn" ist trotzdem Mitternacht in Berlin."""
    geburtstag = termin(776, "Mein Geburtstag", "2026-12-16T01:00:00+01:00", "2026-12-17T00:59:59.999+01:00", ganztags=True)
    bruecke(aioclient_mock, status(naechster=geburtstag))
    await einrichten(hass, freezer)
    assert hass.states.get("sensor.kalender_naechster_beginn").state == "2026-12-15T23:00:00+00:00"


async def test_kalender_abfahrt_und_heimkehr(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Losfahren ist der Beginn der Anfahrt zur Arbeit, zu Hause das Ende des Heimwegs - nach der Uhr gesucht."""
    def arbeit(kennung: int, titel: str, beginn: str, ende: str, los: str, daheim: str) -> list[dict[str, Any]]:
        return [
            termin(kennung + 1, f"Anfahrt: {titel}", los, beginn, art="block_anfahrt", gehoert_zu=kennung, adresse="Werk"),
            termin(kennung, titel, beginn, ende, art="info"),
            termin(kennung + 2, f"Heimweg: {titel}", ende, daheim, art="block_heimweg", gehoert_zu=kennung, adresse="Zuhause"),
        ]

    alle = sorted(
        [ANFAHRT, ZAHNARZT]
        + arbeit(100, "Frühdienst", "2026-12-14T05:40:00+01:00", "2026-12-14T14:00:00+01:00",
                 "2026-12-14T04:50:00+01:00", "2026-12-14T14:50:00+01:00")
        + arbeit(110, "Nachtdienst", "2026-12-15T21:40:00+01:00", "2026-12-16T06:00:00+01:00",
                 "2026-12-15T20:50:00+01:00", "2026-12-16T06:50:00+01:00"),
        key=lambda e: e["beginn"],
    )
    bruecke(aioclient_mock, termine=alle)
    await einrichten(hass, freezer)                                    # Mo 08:00, mitten im Fruehdienst

    # Der Kalender "Arbeit" zeigt die laufende Schicht, "Persoenlich" die Anfahrt zum Zahnarzt
    arbeit = hass.states.get("calendar.kalender_arbeit")
    assert arbeit.state == "on" and arbeit.attributes["message"] == "Frühdienst"
    assert hass.states.get("calendar.kalender_persoenlich").attributes["message"] == "Anfahrt"
    antwort = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": ["calendar.kalender_arbeit", "calendar.kalender_persoenlich"],
         "start_date_time": "2026-12-14T00:00:00+01:00", "end_date_time": "2026-12-15T00:00:00+01:00"},
        blocking=True, return_response=True,
    )
    # (das gespielte Add-on schneidet nicht auf den Zeitraum zu, darum auch die Nachtschicht)
    assert [e["summary"] for e in antwort["calendar.kalender_arbeit"]["events"]] == [
        "Anfahrt: Frühdienst", "Frühdienst", "Heimweg: Frühdienst",
        "Anfahrt: Nachtdienst", "Nachtdienst", "Heimweg: Nachtdienst"]
    assert [e["summary"] for e in antwort["calendar.kalender_persoenlich"]["events"]] == ["Anfahrt", "Zahnarzt"]
    # Der Kalender "Arbeit" ist nur zum Ansehen
    kalender = hass.data["calendar"].get_entity("calendar.kalender_arbeit")
    assert not kalender.supported_features
    with pytest.raises(HomeAssistantError, match="Persönlich"):
        await kalender.async_create_event(summary="x", dtstart=dt_util.now(), dtend=dt_util.now())
    with pytest.raises(HomeAssistantError):
        await kalender.async_delete_event("100")
    # Die Anfahrt zum Zahnarzt um 15:38 zaehlt nicht; die naechste zur Arbeit ist morgen Abend
    abfahrt = hass.states.get("sensor.kalender_abfahrt")
    assert abfahrt.state == "2026-12-15T19:50:00+00:00"
    assert abfahrt.attributes["schicht"] == "Nachtdienst" and abfahrt.attributes["fahrzeit"] == 50
    assert abfahrt.attributes["ankunft"] == "2026-12-15T21:40:00+01:00"
    assert abfahrt.attributes["ziel"] == "Werk" and abfahrt.attributes["unterwegs"] is False
    # Zu Hause: nach dem Fruehdienst von heute
    heim = hass.states.get("sensor.kalender_heimkehr")
    assert heim.state == "2026-12-14T13:50:00+00:00" and heim.attributes["schicht"] == "Frühdienst"
    assert heim.attributes["losfahren"] == "2026-12-14T14:00:00+01:00"

    # Unterwegs zur Nachtschicht: die Abfahrt bleibt stehen, bis man da ist
    freezer.move_to("2026-12-15 20:10:00+00:00")                       # 21:10
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    abfahrt = hass.states.get("sensor.kalender_abfahrt")
    assert abfahrt.state == "2026-12-15T19:50:00+00:00" and abfahrt.attributes["unterwegs"] is True

    # Um drei in der Nachtschicht: keine Abfahrt mehr im Plan, zu Hause heute frueh um 06:50
    freezer.move_to("2026-12-16 02:00:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kalender_abfahrt").state == "unknown"
    assert hass.states.get("sensor.kalender_heimkehr").state == "2026-12-16T05:50:00+00:00"


async def test_kalender_arbeit_ergaenzt_aus_dem_schichtplan(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Die App schickt nur manche Dienste als Eintrag (und einen doppelt) - der Rest kommt aus dem Schichtplan."""
    frueh = termin(100, "Frühdienst", "2026-12-14T05:35:00+01:00", "2026-12-14T13:55:00+01:00", art="info", quelle="Arbeitszeit")
    doppelt = dict(frueh, id=101)
    heim = termin(102, "Heimweg: Frühdienst", "2026-12-14T13:55:00+01:00", "2026-12-14T14:45:00+01:00",
                  art="block_heimweg", gehoert_zu=100, quelle="Arbeitszeit")
    bruecke(aioclient_mock, termine=[frueh, doppelt, heim, ZAHNARZT])
    feiertag = dict(schichttag("2026-12-25", "frei", "Arbeit"), feiertag="1. Weihnachtsfeiertag")
    aioclient_mock.get(f"{URL}/schichten", json={"tage": [FRUEH, NACHT, FREI, feiertag]})
    aioclient_mock._mocks.insert(0, aioclient_mock._mocks.pop())  # noqa: SLF001 - dieser Plan gilt
    await einrichten(hass, freezer)
    antwort = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": "calendar.kalender_arbeit",
         "start_date_time": "2026-12-14T00:00:00+01:00", "end_date_time": "2026-12-27T00:00:00+01:00"},
        blocking=True, return_response=True,
    )
    assert [(e["summary"], e["start"]) for e in antwort["calendar.kalender_arbeit"]["events"]] == [
        # der Fruehdienst wie ihn die App schickt (gemeldete Zeit), einmal - nicht noch einmal aus dem Plan
        ("Frühdienst", "2026-12-14T05:35:00+01:00"),
        ("Heimweg: Frühdienst", "2026-12-14T13:55:00+01:00"),
        # den Nachtdienst und den Feiertag schickt sie nicht: aus dem Schichtplan
        ("Nachtdienst", "2026-12-15T21:40:00+01:00"),
        ("Frei", "2026-12-16"),
        ("Feiertag: 1. Weihnachtsfeiertag", "2026-12-25"),
        ("Frei", "2026-12-25"),
    ]
