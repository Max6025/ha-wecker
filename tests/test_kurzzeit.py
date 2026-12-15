"""Stoppuhr und Timer der App in Home Assistant (kurzzeit.py, App 2.14).

Die App schickt die Bloecke `timer` und `stoppuhr` im gewohnten Rumpf; Home
Assistant rechnet Restzeit, Nachlauf und laufende Zeit selbst.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from test_ha_wecker import (  # noqa: F401 - die Fixtures gelten auch hier
    PAYLOAD,
    SAEULE_URL,
    _setup,
    _setup_saeule,
    auto_enable_custom_integrations,
    kein_ereignisstrom,
    saeule_state,
)

WEBHOOK = "/api/webhook/hawecker_test123"
JETZT = "2026-12-15 10:00:00+00:00"
# Die Uhr des Handys geht in diesen Tests fuenf Sekunden nach
HANDY_NACH_MS = 5000


def _ha_ms() -> int:
    return int(dt_util.utcnow().timestamp() * 1000)


def _handy_ms() -> int:
    return _ha_ms() - HANDY_NACH_MS


def _timer(zustand: str = "neu", **mehr) -> dict:
    return {
        "zustand": zustand, "dauer_s": 60, "ende_ts": None, "rest_ms": None,
        "gestartet_ts": None, "angehalten_ts": None, "fortgesetzt_ts": None,
        "abgelaufen_ts": None, "gestoppt_ts": None, "nachlauf_ms": 0,
        "ereignis": None, "ereignis_ts": None, "zuletzt_s": [60, 300], **mehr,
    }


def _stoppuhr(zustand: str = "bereit", **mehr) -> dict:
    return {
        "zustand": zustand, "summe_ms": 0, "seit_ts": None, "gestartet_ts": None,
        "angehalten_ts": None, "fortgesetzt_ts": None, "zurueckgesetzt_ts": None,
        "ereignis": None, "ereignis_ts": None, "runden": [], **mehr,
    }


@pytest.fixture
async def melden(hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, freezer):
    """Schickt den Rumpf der App, wie er jetzt (nach der Uhr des Handys) aussaehe."""
    freezer.move_to(JETZT)
    await _setup(hass, options={"hauptlicht": "light.decke"})
    client = await hass_client_no_auth()

    async def _melden(timer: dict | None = None, stoppuhr: dict | None = None, **root) -> None:
        p = copy.deepcopy(PAYLOAD)
        p.update(
            timer=timer or _timer(), stoppuhr=stoppuhr or _stoppuhr(),
            device_ts=_handy_ms(), api_version=4, **root,
        )
        resp = await client.post(WEBHOOK, json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    return _melden


async def _weiter(hass: HomeAssistant, freezer, sekunden: float) -> None:
    freezer.tick(timedelta(seconds=sekunden))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


def _wert(hass: HomeAssistant, kennung: str) -> str:
    zustand = hass.states.get(kennung)
    assert zustand is not None, f"{kennung} fehlt"
    return zustand.state


def _zeit(hass: HomeAssistant, kennung: str) -> datetime:
    return dt_util.parse_datetime(_wert(hass, kennung))


async def test_alte_app_ohne_bloecke(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Eine App vor 2.14 schickt die Bloecke nicht: nicht verfuegbar, der Rest laeuft weiter."""
    await _setup(hass)
    client = await hass_client_no_auth()
    resp = await client.post(WEBHOOK, json=PAYLOAD)
    assert resp.status == 200
    await hass.async_block_till_done()

    assert _wert(hass, "sensor.ha_wecker_aktive_wecker") == "1"
    for kennung in (
        "sensor.ha_wecker_timer", "sensor.ha_wecker_timer_restzeit",
        "binary_sensor.ha_wecker_timer_abgelaufen", "sensor.ha_wecker_stoppuhr",
        "sensor.ha_wecker_stoppuhr_zeit", "binary_sensor.ha_wecker_stoppuhr_lauft",
    ):
        assert _wert(hass, kennung) == "unavailable", kennung


async def test_timer_laeuft_und_zaehlt_herunter(hass: HomeAssistant, melden, freezer) -> None:
    await melden()
    assert _wert(hass, "sensor.ha_wecker_timer") == "bereit"
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "0"
    assert _wert(hass, "sensor.ha_wecker_timer_dauer") == "60"

    # Fuenf-Minuten-Timer, gerade gestartet. Die Uhr des Handys geht nach -
    # gerechnet wird trotzdem nach der von Home Assistant.
    start = _handy_ms()
    await melden(timer=_timer(
        "laeuft", dauer_s=300, ende_ts=start + 300_000, rest_ms=300_000,
        gestartet_ts=start, ereignis="gestartet", ereignis_ts=start,
    ))
    assert _wert(hass, "sensor.ha_wecker_timer") == "laeuft"
    assert _wert(hass, "binary_sensor.ha_wecker_timer_lauft") == "on"
    assert _wert(hass, "binary_sensor.ha_wecker_timer_abgelaufen") == "off"
    assert _wert(hass, "sensor.ha_wecker_timer_dauer") == "300"
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "300"
    assert hass.states.get("sensor.ha_wecker_timer_restzeit").attributes["text"] == "05:00"
    assert _zeit(hass, "sensor.ha_wecker_timer_ende") == dt_util.utcnow() + timedelta(seconds=300)
    assert _zeit(hass, "sensor.ha_wecker_timer_gestartet") == dt_util.utcnow()
    assert _wert(hass, "sensor.ha_wecker_timer_letztes_ereignis") == "gestartet"
    attribute = hass.states.get("sensor.ha_wecker_timer").attributes
    assert attribute["dauer"] == "05:00"
    assert attribute["zuletzt"] == ["01:00", "05:00"]
    assert attribute["zurueckgesetzt"] is False
    # ... und der Endzeitpunkt auf die Millisekunde, nach der Uhr von Home Assistant
    assert attribute["ende_ts"] == pytest.approx(dt_util.utcnow().timestamp() + 300, abs=0.002)
    assert attribute["rest_ms"] is None and attribute["abgelaufen_ts"] is None

    # Ohne ein Wort vom Handy zaehlt die Restzeit weiter
    await _weiter(hass, freezer, 10)
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "290"
    assert hass.states.get("sensor.ha_wecker_timer_restzeit").attributes["prozent_uebrig"] == 96.7
    await _weiter(hass, freezer, 400)
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "0"


async def test_timer_angehalten_und_fortgesetzt(hass: HomeAssistant, melden, freezer) -> None:
    start = _handy_ms()
    await melden(timer=_timer(
        "laeuft", ende_ts=start + 60_000, gestartet_ts=start, ereignis="gestartet", ereignis_ts=start,
    ))
    await _weiter(hass, freezer, 20)
    halt = _handy_ms()
    await melden(timer=_timer(
        "pause", rest_ms=40_000, gestartet_ts=start, angehalten_ts=halt,
        ereignis="angehalten", ereignis_ts=halt,
    ))
    assert _wert(hass, "sensor.ha_wecker_timer") == "angehalten"
    assert _wert(hass, "binary_sensor.ha_wecker_timer_lauft") == "off"
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "40"
    assert _wert(hass, "sensor.ha_wecker_timer_ende") == "unknown"
    angehalten = hass.states.get("sensor.ha_wecker_timer").attributes["angehalten_um"]
    assert dt_util.parse_datetime(angehalten) == dt_util.utcnow()

    # Angehalten laeuft nichts weiter
    await _weiter(hass, freezer, 30)
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "40"

    weiter = _handy_ms()
    await melden(timer=_timer(
        "laeuft", ende_ts=weiter + 40_000, gestartet_ts=start, angehalten_ts=halt,
        fortgesetzt_ts=weiter, ereignis="fortgesetzt", ereignis_ts=weiter,
    ))
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "40"
    await _weiter(hass, freezer, 5)
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "35"
    attribute = hass.states.get("sensor.ha_wecker_timer").attributes
    assert dt_util.parse_datetime(attribute["fortgesetzt_um"]) == dt_util.utcnow() - timedelta(seconds=5)
    assert dt_util.parse_datetime(attribute["angehalten_um"]) == dt_util.utcnow() - timedelta(seconds=35)


async def test_timer_abgelaufen_nachlauf_und_gestoppt(hass: HomeAssistant, melden, freezer) -> None:
    start = _handy_ms() - 60_000
    ab = _handy_ms()
    abgelaufen = _timer(
        "fertig", ende_ts=ab, gestartet_ts=start, abgelaufen_ts=ab,
        ereignis="abgelaufen", ereignis_ts=ab,
    )
    await melden(timer=abgelaufen)
    assert _wert(hass, "sensor.ha_wecker_timer") == "abgelaufen"
    attribute = hass.states.get("sensor.ha_wecker_timer").attributes
    assert attribute["abgelaufen_ts"] == pytest.approx(dt_util.utcnow().timestamp(), abs=0.002)
    assert attribute["ende_ts"] is None
    assert _wert(hass, "binary_sensor.ha_wecker_timer_abgelaufen") == "on"
    assert _wert(hass, "sensor.ha_wecker_timer_restzeit") == "0"
    assert _wert(hass, "sensor.ha_wecker_timer_nachlauf") == "0"

    # Solange er klingelt, zaehlt der Nachlauf hoch
    await _weiter(hass, freezer, 12)
    assert _wert(hass, "sensor.ha_wecker_timer_nachlauf") == "12"
    assert hass.states.get("sensor.ha_wecker_timer_nachlauf").attributes["text"] == "00:12"

    # Abgeschaltet: der Nachlauf bleibt stehen, der Zeitpunkt steht da
    stopp = _handy_ms()
    await melden(timer=_timer(
        "neu", gestartet_ts=start, abgelaufen_ts=ab, gestoppt_ts=stopp, nachlauf_ms=12_300,
        ereignis="gestoppt", ereignis_ts=stopp,
    ))
    assert _wert(hass, "sensor.ha_wecker_timer") == "bereit"
    assert _wert(hass, "binary_sensor.ha_wecker_timer_abgelaufen") == "off"
    assert _wert(hass, "sensor.ha_wecker_timer_letztes_ereignis") == "gestoppt"
    assert _zeit(hass, "sensor.ha_wecker_timer_gestoppt") == dt_util.utcnow()
    assert hass.states.get("sensor.ha_wecker_timer").attributes["zurueckgesetzt"] is False
    await _weiter(hass, freezer, 30)
    assert _wert(hass, "sensor.ha_wecker_timer_nachlauf") == "12"


async def test_timer_zurueckgesetzt(hass: HomeAssistant, melden, freezer) -> None:
    """Abbrechen, solange er noch laeuft: zurueckgesetzt, kein Nachlauf."""
    start = _handy_ms()
    await melden(timer=_timer("laeuft", ende_ts=start + 60_000, gestartet_ts=start, ereignis="gestartet"))
    await _weiter(hass, freezer, 15)
    jetzt = _handy_ms()
    await melden(timer=_timer(
        "neu", gestartet_ts=start, gestoppt_ts=jetzt, ereignis="abgebrochen", ereignis_ts=jetzt,
    ))
    attribute = hass.states.get("sensor.ha_wecker_timer").attributes
    assert _wert(hass, "sensor.ha_wecker_timer") == "bereit"
    assert attribute["zurueckgesetzt"] is True
    assert attribute["letztes_ereignis"] == "abgebrochen"
    assert _wert(hass, "sensor.ha_wecker_timer_letztes_ereignis") == "abgebrochen"
    assert _wert(hass, "sensor.ha_wecker_timer_nachlauf") == "0"
    assert _zeit(hass, "sensor.ha_wecker_timer_gestoppt") == dt_util.utcnow()


async def test_abgelaufener_timer_ist_kein_weckruf(
    hass: HomeAssistant, aioclient_mock, melden, freezer
) -> None:
    """Der Timer klingelt am Handy - Licht, Weckablauf und Signalsaeule bleiben still."""
    licht_an = async_mock_service(hass, "light", "turn_on")
    licht_aus = async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    for pfad in ("/api/status", "/api/relais/5", "/api/stufen", "/api/piep"):
        aioclient_mock.post(f"{SAEULE_URL}{pfad}", json=saeule_state())
    await melden()

    def befehle_an_die_saeule() -> list:
        return [ruf for ruf in aioclient_mock.mock_calls if ruf[0].lower() == "post"]

    vorher = len(befehle_an_die_saeule())
    protokoll = len(hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"])

    ab = _handy_ms()
    await melden(timer=_timer("fertig", ende_ts=ab, abgelaufen_ts=ab, ereignis="abgelaufen", ereignis_ts=ab))
    await _weiter(hass, freezer, 20)
    stopp = _handy_ms()
    await melden(timer=_timer("neu", abgelaufen_ts=ab, gestoppt_ts=stopp, nachlauf_ms=20_000, ereignis="gestoppt"))

    assert _wert(hass, "binary_sensor.ha_wecker_klingelt") == "off"
    assert not licht_an and not licht_aus
    assert len(befehle_an_die_saeule()) == vorher
    ablauf = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert ablauf["beendet_um"] is None
    assert len(ablauf["protokoll"]) == protokoll


async def test_stoppuhr_laeuft_runden_und_pause(hass: HomeAssistant, melden, freezer) -> None:
    await melden()
    assert _wert(hass, "sensor.ha_wecker_stoppuhr") == "bereit"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "0.0"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_runden") == "0"

    start = _handy_ms()
    laeuft = _stoppuhr("laeuft", seit_ts=start, gestartet_ts=start, ereignis="gestartet", ereignis_ts=start)
    await melden(stoppuhr=laeuft)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr") == "laeuft"
    assert _wert(hass, "binary_sensor.ha_wecker_stoppuhr_lauft") == "on"
    assert _zeit(hass, "sensor.ha_wecker_stoppuhr_gestartet") == dt_util.utcnow()

    # Sie zaehlt mit, ohne dass das Handy sich meldet
    await _weiter(hass, freezer, 42)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "42"
    assert hass.states.get("sensor.ha_wecker_stoppuhr_zeit").attributes["text"] == "00:42"

    # Zwei Runden
    runde1 = {"nr": 1, "zeit_ms": 42_000, "gesamt_ms": 42_000, "ts": _handy_ms()}
    await melden(stoppuhr={**laeuft, "runden": [runde1], "ereignis": "runde", "ereignis_ts": _handy_ms()})
    await _weiter(hass, freezer, 30)
    runde2 = {"nr": 2, "zeit_ms": 30_500, "gesamt_ms": 72_500, "ts": _handy_ms()}
    await melden(stoppuhr={**laeuft, "runden": [runde1, runde2], "ereignis": "runde", "ereignis_ts": _handy_ms()})
    await _weiter(hass, freezer, 8)

    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "80"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_runden") == "2"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_laufende_runde") == "7"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_letztes_ereignis") == "runde"
    attribute = hass.states.get("sensor.ha_wecker_stoppuhr_runden").attributes
    assert [(r["nr"], r["zeit"], r["gesamt"]) for r in attribute["runden"]] == [
        (1, "00:42,00", "00:42,00"), (2, "00:30,50", "01:12,50"),
    ]
    assert attribute["letzte_runde"] == "00:30,50"
    assert dt_util.parse_datetime(attribute["runden"][1]["um"]) == dt_util.utcnow() - timedelta(seconds=8)

    # Angehalten: auf die Hundertstel genau, und es laeuft nichts weiter
    halt = _handy_ms()
    steht = _stoppuhr(
        "angehalten", summe_ms=80_340, gestartet_ts=start, angehalten_ts=halt,
        ereignis="angehalten", ereignis_ts=halt, runden=[runde1, runde2],
    )
    await melden(stoppuhr=steht)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr") == "angehalten"
    assert _wert(hass, "binary_sensor.ha_wecker_stoppuhr_lauft") == "off"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "80.34"
    assert hass.states.get("sensor.ha_wecker_stoppuhr_zeit").attributes["text"] == "01:20,34"
    assert _zeit(hass, "sensor.ha_wecker_stoppuhr_angehalten") == dt_util.utcnow()
    await _weiter(hass, freezer, 60)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "80.34"

    # Weiter: die gelaufene Zeit bleibt, der Zeitpunkt des Fortsetzens kommt dazu
    weiter = _handy_ms()
    await melden(stoppuhr={
        **steht, "zustand": "laeuft", "seit_ts": weiter, "fortgesetzt_ts": weiter,
        "ereignis": "fortgesetzt", "ereignis_ts": weiter,
    })
    await _weiter(hass, freezer, 10)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "90"
    assert _zeit(hass, "sensor.ha_wecker_stoppuhr_fortgesetzt") == dt_util.utcnow() - timedelta(seconds=10)
    assert _zeit(hass, "sensor.ha_wecker_stoppuhr_angehalten") == dt_util.utcnow() - timedelta(seconds=70)

    # Zurueckgesetzt
    jetzt = _handy_ms()
    await melden(stoppuhr=_stoppuhr(zurueckgesetzt_ts=jetzt, ereignis="zurueckgesetzt", ereignis_ts=jetzt))
    assert _wert(hass, "sensor.ha_wecker_stoppuhr") == "bereit"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_runden") == "0"
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_letztes_ereignis") == "zurueckgesetzt"
    zurueck = hass.states.get("sensor.ha_wecker_stoppuhr").attributes["zurueckgesetzt_um"]
    assert dt_util.parse_datetime(zurueck) == dt_util.utcnow()


async def test_lange_stoppuhr_zaehlt_langsamer(hass: HomeAssistant, melden, freezer) -> None:
    """Nach einer Stunde nur noch alle zehn Sekunden - sonst schreibt eine vergessene Uhr tagelang."""
    start = _handy_ms() - 3_600_000
    await melden(stoppuhr=_stoppuhr("laeuft", seit_ts=start, gestartet_ts=start, ereignis="gestartet"))
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "3600"
    await _weiter(hass, freezer, 4)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "3600"
    await _weiter(hass, freezer, 6)
    assert _wert(hass, "sensor.ha_wecker_stoppuhr_zeit") == "3610"
