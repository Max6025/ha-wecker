"""Durchlauf der HA-Wecker-Integration in einem echten Home-Assistant-Testkern."""
from __future__ import annotations

import asyncio
import copy
from unittest.mock import patch

import re

import pytest
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

DOMAIN = "ha_wecker"

PAYLOAD = {
    "state": "2026-11-08T06:30:00+01:00",
    "next_alarm": {"id": 1, "name": "Arbeit", "time": "06:30", "enabled": True},
    "next_alarm_time": "06:30",
    "next_alarm_name": "Arbeit",
    "next_alarm_in": "12 Std 13 Min",
    "next_alarm_ts": 1762580000,
    "total_count": 2,
    "active_count": 1,
    "inactive_count": 1,
    "skipped_count": 0,
    "ringing": False,
    "ringing_id": None,
    "snoozed": False,
    "alarms": [
        {
            "id": 1, "name": "Arbeit", "label": "Arbeit", "time": "06:30",
            "hour": 6, "minute": 30, "enabled": True, "repeating": True,
            "days_mask": 31, "days_label": "Mo-Fr", "days": ["Mo", "Di", "Mi", "Do", "Fr"],
            "vibrate": True, "snooze_minutes": 10, "skip_next": False,
            "snoozed": False, "snoozed_until": None, "ringing": False,
            "next_trigger": "2026-11-08T06:30:00+01:00", "next_trigger_ts": 1762580000,
            "next_trigger_in": "12 Std 13 Min", "next_trigger_in_minutes": 733,
        },
        {
            "id": 2, "name": "", "label": "", "time": "08:00",
            "hour": 8, "minute": 0, "enabled": False, "repeating": True,
            "days_mask": 96, "days_label": "Sa+So", "days": ["Sa", "So"],
            "vibrate": True, "snooze_minutes": 10, "skip_next": False,
            "snoozed": False, "snoozed_until": None, "ringing": False,
            "next_trigger": None, "next_trigger_ts": None,
            "next_trigger_in": None, "next_trigger_in_minutes": None,
        },
    ],
    "active_alarms": [],
    "inactive_alarms": [],
    "summary": "AN   06:30  Mo-Fr  (Arbeit)\nAUS  08:00  Sa+So",
    "sleep": {"enabled": True, "active": False, "start": "22:30", "end": "06:30", "days_mask": 127,
              "next_start": "2026-11-07T22:30:00+01:00", "next_end": "2026-11-08T06:30:00+01:00",
              "remaining_minutes": None},
    "sleep_active": False,
    "prewarn_minutes": 5,
    "device_time": "2026-11-07T18:17:00+01:00",
    "timezone": "Europe/Berlin",
    "api_version": 2,
}


@pytest.fixture(autouse=True)
def kein_ereignisstrom():
    """Der Ereignisstrom haelt eine Verbindung offen - im Test abschalten."""
    from unittest.mock import patch

    with patch("custom_components.ha_wecker.saeule.SaeuleCoordinator.async_start_events"), \
         patch("custom_components.ha_wecker.garage.GarageCoordinator.async_start_events"):
        yield


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(hass, enable_custom_integrations):
    # HA haengt beim Start sein Test-config_dir ein und importiert dessen
    # custom_components; hier gegen den Projektordner austauschen.
    import importlib
    import sys

    sys.modules.pop("custom_components", None)
    importlib.invalidate_caches()
    importlib.import_module("custom_components")
    from homeassistant import loader

    hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
    yield


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="HA Wecker",
        data={"typ": "wecker", "name": "HA Wecker", CONF_WEBHOOK_ID: "hawecker_test123"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_webhook_fills_entities(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    entry = await _setup(hass)

    # Vor dem ersten Push: Hauptsensoren nicht verfuegbar, Webhook-Sensor schon
    assert hass.states.get("sensor.ha_wecker_naechster_wecker").state == "unavailable"
    wh = hass.states.get("sensor.ha_wecker_webhook")
    assert wh.state == "hawecker_test123"
    assert "hawecker_test123" in wh.attributes["adresse_fuer_die_app"]
    # Der Wecker hat den Probelauf-Knopf und den Schalter fuer den Weckablauf;
    # abzufragen gibt es bei ihm nichts, der Rest kommt ueber den Webhook.
    assert sorted(
        st.entity_id for st in hass.states.async_all("button") if "wecker" in st.entity_id
    ) == [
        "button.ha_wecker_ablauf_abbrechen", "button.ha_wecker_probelauf",
        "button.ha_wecker_weckruf_beenden", "button.ha_wecker_weckruf_schlummern",
    ]
    assert hass.states.get("switch.ha_wecker_weckablauf").state == "on"

    client = await hass_client_no_auth()
    resp = await client.post("/api/webhook/hawecker_test123", json=PAYLOAD)
    assert resp.status == 200
    await hass.async_block_till_done()

    assert hass.states.get("sensor.ha_wecker_naechster_wecker").state == "2026-11-08T05:30:00+00:00"
    assert hass.states.get("sensor.ha_wecker_naechster_wecker_in").state == "12 Std 13 Min"
    aktiv = hass.states.get("sensor.ha_wecker_aktive_wecker")
    assert aktiv.state == "1"
    assert len(aktiv.attributes["alarms"]) == 2
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"
    schlaf = hass.states.get("binary_sensor.ha_wecker_schlafenszeit")
    assert schlaf.state == "off" and schlaf.attributes["von"] == "22:30"

    # Je Wecker eine Entitaet
    a1 = hass.states.get("binary_sensor.ha_wecker_06_30_arbeit")
    assert a1 is not None, [s.entity_id for s in hass.states.async_all("binary_sensor")]
    assert a1.state == "on"
    assert a1.attributes["tage"] == "Mo-Fr"
    assert a1.attributes["friendly_name"] == "HA Wecker 06:30 Arbeit"
    a2 = hass.states.get("binary_sensor.ha_wecker_08_00")
    assert a2.state == "off"
    assert a2.attributes["icon"] == "mdi:alarm-off"

    # Alle haengen am selben Geraet
    reg = er.async_get(hass)
    devices = {reg.async_get(s.entity_id).device_id for s in hass.states.async_all()
               if reg.async_get(s.entity_id) is not None}
    assert len(devices) == 1

    # Zweiter Push: Wecker 2 geloescht, Wecker 3 neu, Wecker 1 klingelt
    p2 = copy.deepcopy(PAYLOAD)
    p2["alarms"] = [p2["alarms"][0], dict(p2["alarms"][1], id=3, time="09:15", label="Sonntag")]
    p2["alarms"][0]["ringing"] = True
    p2["ringing"] = True
    p2["ringing_id"] = 1
    p2["sleep"] = dict(p2["sleep"], active=True, remaining_minutes=412)
    p2["sleep_active"] = True
    resp = await client.post("/api/webhook/hawecker_test123", json=p2)
    assert resp.status == 200
    await hass.async_block_till_done()

    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").attributes["name"] == "Arbeit"
    schlaf = hass.states.get("binary_sensor.ha_wecker_schlafenszeit")
    assert schlaf.state == "on" and schlaf.attributes["rest_minuten"] == 412
    assert hass.states.get("binary_sensor.ha_wecker_08_00") is None
    assert reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_alarm_2") is None
    a3 = hass.states.get("binary_sensor.ha_wecker_09_15_sonntag")
    assert a3 is not None and a3.state == "off"
    assert hass.states.get("binary_sensor.ha_wecker_06_30_arbeit").attributes["icon"] == "mdi:alarm-bell"

    # Ungueltiger Rumpf
    resp = await client.post("/api/webhook/hawecker_test123", data="kaputt")
    assert resp.status == 400

    # Neu laden: Stand kommt aus dem Store, Wecker-Entitaeten aus dem Register
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ha_wecker_aktive_wecker").state == "1"
    assert hass.states.get("binary_sensor.ha_wecker_09_15_sonntag").state == "off"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_wecker_options_zeigt_webhook(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    assert "hawecker_test123" in result["description_placeholders"]["webhook_url"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"


async def test_config_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "wecker"})
    assert result["type"] == "form" and result["step_id"] == "wecker"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Handy Max"})
    assert result["type"] == "create_entry", result
    assert result["title"] == "Handy Max"
    assert result["data"][CONF_WEBHOOK_ID]
    await hass.async_block_till_done()
    # Geraetename folgt dem Titel
    st = hass.states.get("sensor.handy_max_webhook")
    assert st is not None


# ---------------------------------------------------------------------------
# Relaisbox
# ---------------------------------------------------------------------------

RELAIS_URL = "http://192.168.1.60"


def relais_state(an1=False, muster1="aus", an3=False, muster3="aus", eingang=False, led_dunkel=None):
    d = _relais_state(an1, muster1, an3, muster3, eingang)
    if led_dunkel is not None:
        d["led_dunkel"] = led_dunkel
    return d

# ---------------------------------------------------------------------------
# Signalsaeule (Arduino UNO R4 WiFi)
# ---------------------------------------------------------------------------




def _letzter_aufruf(aioclient_mock, methode="post"):
    aufrufe = [c for c in aioclient_mock.mock_calls if c[0].lower() == methode]
    assert aufrufe, "kein Aufruf"
    return aufrufe[-1][1]  # URL mit Query


SAEULE_URL = "http://192.168.1.70"


def saeule_state(modus="auto", status="ruhe", warn=False, test=False, diagnose=None,
                 warn_vom_alarm=False, ton=False, mit_farbe=True):
    stufen = {
        "ruhe":     [True,  False, False, False],
        "hinweis":  [True,  False, False, True],
        "achtung":  [False, True,  False, True],
        "stoerung": [False, False, True,  True],
        "alarm":    [False, False, True,  True],
        "kreuz":    [True,  True,  True,  True],
        "blinker":  [True,  True,  True,  True],
    }[status]
    if modus != "auto":
        stufen = [False, False, False, False]
    namen = ["Gruen", "Orange", "Rot", "Hinweis"]
    farben = ["gruen", "orange", "rot", "hinweis"]
    relais = [
        {"nr": i + 1, "gpio": 3 + i, "name": namen[i], "rolle": "stufe",
         "farbe": farben[i] if mit_farbe else None, "defekt": False,
         "an": stufen[i], "live": stufen[i], "pegel": int(stufen[i]),
         "muster": "dauer" if stufen[i] else "aus", "rest_s": -1}
        for i in range(4)
    ]
    relais.append(
        {"nr": 5, "gpio": 2, "name": "Warnleuchte", "rolle": "warn",
         "farbe": "warn" if mit_farbe else None, "defekt": False,
         "an": warn, "live": warn, "pegel": int(warn),
         "muster": "dauer" if warn else "aus", "rest_s": -1}
    )
    relais.append(
        {"nr": 6, "gpio": 7, "name": "Ton", "rolle": "ton",
         "farbe": "ton" if mit_farbe else None, "defekt": False,
         "an": ton, "live": ton, "pegel": int(ton),
         "muster": "dauer" if ton else "aus", "rest_s": -1}
    )
    return {
        "name": "Signalsäule", "typ": "saeule", "version": "1.3.0",
        "mac": "34:85:18:aa:bb:cc", "ip": "192.168.1.70", "rssi": -58,
        "uptime_s": 300, "events_port": 8081, "ram_frei": 21000,
        "phase": "betrieb", "modus": modus, "status": status,
        "status_name": {"ruhe": "Ruhe", "hinweis": "Hinweis", "achtung": "Achtung",
                        "stoerung": "Störung", "alarm": "Alarm",
                        "kreuz": "Kreuzwechsel", "blinker": "Blinker"}[status],
        "wechsel": False, "warn": warn, "warn_vom_alarm": warn_vom_alarm, "test": test,
        "ton": ton,
        "status_liste": [
            {"id": "ruhe", "name": "Ruhe"}, {"id": "hinweis", "name": "Hinweis"},
            {"id": "achtung", "name": "Achtung"}, {"id": "stoerung", "name": "Störung"},
            {"id": "alarm", "name": "Alarm"}, {"id": "kreuz", "name": "Kreuzwechsel"},
            {"id": "blinker", "name": "Blinker"},
        ],
        "diagnose": diagnose or {"laeuft": False, "fertig": False, "ok": False,
                                 "vor_s": 0, "punkte": []},
        "relais": relais,
    }


async def _setup_saeule(hass: HomeAssistant, aioclient_mock, state=None) -> MockConfigEntry:
    aioclient_mock.get(f"{SAEULE_URL}/api/state", json=state or saeule_state())
    entry = MockConfigEntry(
        domain=DOMAIN, title="Signalsaeule", unique_id="34:85:18:aa:bb:cc",
        data={"typ": "saeule", "name": "Signalsaeule", "host": "192.168.1.70"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_saeule_entities(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_saeule(hass, aioclient_mock)

    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    status = hass.states.get("select.signalsaeule_status")
    assert status.state == "Ruhe"
    assert status.attributes["options"] == [
        "Ruhe", "Hinweis", "Achtung", "Störung", "Alarm", "Kreuzwechsel", "Blinker",
    ]

    # In Ruhe brennt nur die gruene Stufe, die Warnleuchte ist aus
    assert hass.states.get("switch.signalsaeule_gruen").state == "on"
    assert hass.states.get("switch.signalsaeule_orange").state == "off"
    assert hass.states.get("switch.signalsaeule_warnleuchte").state == "off"
    assert hass.states.get("switch.signalsaeule_testmodus").state == "off"
    assert hass.states.get("button.signalsaeule_selbstdiagnose") is not None
    assert hass.states.get("button.signalsaeule_alles_aus") is not None
    assert hass.states.get("sensor.signalsaeule_anzeige").state == "Ruhe"
    assert hass.states.get("binary_sensor.signalsaeule_wechsel_laeuft").state == "off"
    # Die Relaisbox-Entitaeten duerfen nicht mitkommen
    assert hass.states.get("switch.signalsaeule_weckerlampe") is None


async def test_saeule_status_waehlen(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="stoerung"))

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Störung"},
        blocking=True,
    )
    assert "status=stoerung" in str(_letzter_aufruf(aioclient_mock))
    assert hass.states.get("select.signalsaeule_status").state == "Störung"
    assert hass.states.get("switch.signalsaeule_rot").state == "on"
    assert hass.states.get("switch.signalsaeule_gruen").state == "off"


async def test_saeule_manuell_und_warnleuchte(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_saeule(hass, aioclient_mock)

    aioclient_mock.post(f"{SAEULE_URL}/api/modus", json=saeule_state(modus="manuell"))
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_betriebsart", "option": "Manuell"},
        blocking=True,
    )
    assert "modus=manuell" in str(_letzter_aufruf(aioclient_mock))
    assert hass.states.get("sensor.signalsaeule_anzeige").state == "Manuell"
    assert hass.states.get("switch.signalsaeule_gruen").state == "off"

    # Einzelne Leuchte in Manuell
    aioclient_mock.post(f"{SAEULE_URL}/api/relais/2", json=saeule_state(modus="manuell"))
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_orange"}, blocking=True
    )
    assert "an=1" in str(_letzter_aufruf(aioclient_mock))

    # Die Warnleuchte laeuft ueber ihren eigenen Schalter
    aioclient_mock.post(f"{SAEULE_URL}/api/relais/5", json=saeule_state(modus="manuell", warn=True))
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_warnleuchte"}, blocking=True
    )
    url = str(_letzter_aufruf(aioclient_mock))
    assert "/api/relais/5" in url and "an=1" in url
    warnleuchte = hass.states.get("switch.signalsaeule_warnleuchte")
    assert warnleuchte.state == "on"
    assert warnleuchte.attributes["vom_alarm"] is False


async def test_saeule_warnleuchte_im_alarm(hass: HomeAssistant, aioclient_mock) -> None:
    """Im Alarm schaltet die Saeule die Warnleuchte selbst ein."""
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(
        f"{SAEULE_URL}/api/status",
        json=saeule_state(status="alarm", warn=True, warn_vom_alarm=True),
    )
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Alarm"},
        blocking=True,
    )
    warnleuchte = hass.states.get("switch.signalsaeule_warnleuchte")
    assert warnleuchte.state == "on"
    assert warnleuchte.attributes["vom_alarm"] is True


async def test_saeule_diagnose_und_test(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_saeule(hass, aioclient_mock)
    assert hass.states.get("sensor.signalsaeule_selbstdiagnose").state == "nie gelaufen"
    assert hass.states.get("binary_sensor.signalsaeule_beanstandung").state == "unavailable"

    fertig = {
        "laeuft": False, "fertig": True, "ok": False, "vor_s": 3,
        "punkte": [
            {"name": "WLAN", "ok": 1, "text": "SAS00, -58 dBm"},
            {"name": "Geraet", "ok": 1, "text": "signalsaeule, Firmware 1.0.0"},
            {"name": "Rot", "ok": 0, "text": "Pin D5 liest 0"},
        ],
    }
    aioclient_mock.post(f"{SAEULE_URL}/api/diagnose", json=saeule_state(diagnose=fertig))
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.signalsaeule_selbstdiagnose"}, blocking=True
    )
    assert hass.states.get("sensor.signalsaeule_selbstdiagnose").state == "1 Beanstandung(en)"
    assert hass.states.get("binary_sensor.signalsaeule_beanstandung").state == "on"

    aioclient_mock.post(f"{SAEULE_URL}/api/test", json=saeule_state(test=True))
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_testmodus"}, blocking=True
    )
    assert "an=1" in str(_letzter_aufruf(aioclient_mock))
    assert hass.states.get("switch.signalsaeule_testmodus").state == "on"
    assert hass.states.get("sensor.signalsaeule_anzeige").state == "Testmodus"


async def test_saeule_config_flow(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(f"{SAEULE_URL}/api/state", json=saeule_state())
    ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"next_step_id": "saeule"}
    )
    assert ergebnis["step_id"] == "saeule"
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"name": "Signalsaeule", "host": "192.168.1.70"}
    )
    assert ergebnis["type"] == "create_entry"
    assert ergebnis["data"]["typ"] == "saeule"
    assert ergebnis["result"].unique_id == "34:85:18:aa:bb:cc"


async def test_saeule_neue_status(hass: HomeAssistant, aioclient_mock) -> None:
    """Kreuzwechsel und Blinker lassen alle vier Stufen als "an" gelten."""
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="kreuz"))
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Kreuzwechsel"},
        blocking=True,
    )
    assert "status=kreuz" in str(_letzter_aufruf(aioclient_mock))
    assert hass.states.get("select.signalsaeule_status").state == "Kreuzwechsel"
    for name in ("gruen", "orange", "rot", "hinweis"):
        assert hass.states.get(f"switch.signalsaeule_{name}").state == "on"
    # Die Warnleuchte bleibt dabei aussen vor
    assert hass.states.get("switch.signalsaeule_warnleuchte").state == "off"


# ---------------------------------------------------------------------------
# Weckablauf am Wecker: Hauptlicht und Saeule, geraeteuebergreifend
# ---------------------------------------------------------------------------


def _lichtrufe(calls):
    return [(c.service, c.data.get("brightness_pct"), c.data.get("transition")) for c in calls]


async def test_probelauf_faehrt_vorlauf_und_nachlauf(hass: HomeAssistant, freezer) -> None:
    """Der Probelauf spielt beide Haelften: ab dem Weckruf und ab dem Beenden.

    Am Wochenende - werktags endet der Weckruf seit 2.18.0 in der
    Morgenphase, siehe test_werktags_* weiter unten.
    """
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

    await _berlin(hass, freezer, "2026-11-21 08:00:00")       # Samstag
    an = async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    await _setup(hass, options={"hauptlicht": "light.decke"})

    schalter = hass.states.get("switch.ha_wecker_weckablauf")
    assert schalter is not None and schalter.state == "on"
    assert schalter.attributes["hauptlicht"] == "light.decke"
    assert schalter.attributes["saeule"] == "nicht eingerichtet"
    assert not an and not aus

    start = dt_util.utcnow()
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()

    # Vorlauf: sofort auf 5 %, der Uebergang ueber die ganze Minute
    assert _lichtrufe(an) == [("turn_on", 5, 60)]
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["laeuft"] is True and zustand["probelauf"] is True
    assert zustand["block"] == "Wochenende"

    # Eine Minute spaeter klingelt es - am Licht aendert das nichts
    async_fire_time_changed(hass, start + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert _lichtrufe(an) == [("turn_on", 5, 60)]

    # Nach weiteren 30 s gilt der Weckruf als beendet: Licht auf 70 %
    async_fire_time_changed(hass, start + timedelta(seconds=91))
    await hass.async_block_till_done()
    assert _lichtrufe(an)[-1] == ("turn_on", 70, 10)
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["beendet_um"]

    # Sieben Minuten nach dem Beenden geht das Licht aus
    async_fire_time_changed(hass, start + timedelta(seconds=91 + 421))
    await hass.async_block_till_done()
    assert len(aus) == 1

    eintraege = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    assert [e["ergebnis"] for e in eintraege if e["was"].startswith("Hauptlicht")] == ["ok"] * 3


async def test_abbrechen_raeumt_auf(hass: HomeAssistant) -> None:
    """Der Abbruch stoppt die Timer und schaltet das Licht aus."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    await _setup(hass, options={"hauptlicht": "light.decke"})
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["laeuft"] is True

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_ablauf_abbrechen"}, blocking=True
    )
    await hass.async_block_till_done()
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["laeuft"] is False and zustand["probelauf"] is False
    assert len(aus) == 1


async def test_ablauf_ohne_hauptlicht_meldet_den_fehler(hass: HomeAssistant) -> None:
    """Ist keine Entitaet eingestellt, steht das im Protokoll - nicht nur im Log."""
    await _setup(hass)
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    eintraege = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    fehler = [e for e in eintraege if e["ergebnis"] == "fehler"]
    assert fehler and fehler[0]["text"] == "keine Entitaet eingestellt"


async def test_weckzeit_wird_selbst_gerechnet() -> None:
    """Aus Stunde, Minute und Wochentagsmaske - nicht aus dem Zeitstempel der App."""
    from datetime import datetime, timezone

    from custom_components.ha_wecker.ablauf import _termin_rechnen

    jetzt = datetime(2026, 11, 16, 22, 0, tzinfo=timezone.utc)   # Montag, 23 Uhr lokal
    # Maske Bit 0 = Montag; Dienstag und Donnerstag
    alarm = {"hour": 5, "minute": 30, "days_mask": 0b0001010}
    termin = _termin_rechnen(alarm, jetzt)
    assert termin is not None
    from homeassistant.util import dt as dt_util

    lokal = dt_util.as_local(termin)
    assert (lokal.hour, lokal.minute) == (5, 30)
    assert lokal.weekday() == 1                                   # Dienstag

    # skip_next ueberspringt genau einen Termin
    alarm_uebersprungen = dict(alarm, skip_next=True)
    weiter = _termin_rechnen(alarm_uebersprungen, jetzt)
    assert dt_util.as_local(weiter).weekday() == 3                # Donnerstag


async def test_ablauf_json_wird_geprueft() -> None:
    """Unsinn in der Datei faellt auf den Standardablauf zurueck und wird gemeldet."""
    from custom_components.ha_wecker.ablauf import STANDARD_ABLAUF, ablauf_lesen

    daten, fehler = ablauf_lesen("{kein json")
    assert daten is STANDARD_ABLAUF and "nicht lesbar" in fehler
    daten, fehler = ablauf_lesen('{"bloecke": [{"schritte": [{"zeit": 0}]}]}')
    assert daten is STANDARD_ABLAUF and "tut nichts" in fehler
    daten, fehler = ablauf_lesen('{"bloecke": [{"schritte": [{"zeit": 5, "licht": {"aus": true}}]}]}')
    assert fehler is None and daten["bloecke"][0]["schritte"][0]["zeit"] == 5


async def test_ablauf_steuert_die_saeule(hass: HomeAssistant, aioclient_mock) -> None:
    """Der Ablauf am Wecker schaltet die Saeule - ein anderes Geraet, andere Eintrag."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    licht = async_mock_service(hass, "light", "turn_on")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="hinweis"))
    await _setup(hass, options={"hauptlicht": "light.decke"})

    schalter = hass.states.get("switch.ha_wecker_weckablauf")
    assert schalter.attributes["saeule"] == "verbunden"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()

    # Der erste Schritt des Standardablaufs stellt die Saeule auf "hinweis"
    url = _letzter_aufruf(aioclient_mock)
    assert url.path == "/api/status"
    assert url.query["status"] == "hinweis"
    assert licht, "das Hauptlicht wurde nicht geschaltet"

    eintraege = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    saeulenschritte = [e for e in eintraege if e["was"] == "Signalsaeule"]
    assert saeulenschritte and saeulenschritte[0]["ergebnis"] == "ok"


async def test_ersatz_wecken_ohne_handy(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator, freezer
) -> None:
    """Max am 19.12.2026: ist das Handy leer, klingelt der Wecker trotzdem - Home Assistant weckt selbst,
    wenn sich das Handy zur Weckzeit nicht meldet. Beenden wirkt dann hier."""
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    await _berlin(hass, freezer, "2026-11-23 05:00:00")       # Montag 06:00 Ortszeit, der Wecker steht auf 06:30
    await _setup_saeule(hass, aioclient_mock)
    for pfad in ("/api/status", "/api/relais/5"):
        aioclient_mock.post(f"{SAEULE_URL}{pfad}", json=saeule_state(status="alarm", warn=True))
    await _setup(hass)
    client = await hass_client_no_auth()
    resp = await client.post("/api/webhook/hawecker_test123", json=copy.deepcopy(PAYLOAD))
    assert resp.status == 200
    await hass.async_block_till_done()

    async def uhr(zeit: str) -> None:                          # Ortszeit Berlin (im November UTC+1)
        freezer.move_to(dt_util.as_utc(dt_util.parse_datetime(zeit + "+01:00")))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()

    await uhr("2026-11-23 06:30:10")                           # das Handy hat noch Vorrang
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"
    await uhr("2026-11-23 06:30:31")                           # es meldet sich nicht: es klingelt von hier
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"
    assert _letzter_aufruf(aioclient_mock).query["status"] == "alarm"
    protokoll = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    assert any(e["was"] == "Ersatz-Wecken" for e in protokoll)

    # Beenden (Not-Aus, Knopf): wirkt hier, der Nachlauf beginnt
    antwort = await hass.services.async_call("ha_wecker", "weckruf_beenden", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert antwort["klingelt"] and antwort["gesendet"]
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["beendet_um"] is not None

    # Am naechsten Morgen meldet sich das Handy selbst: dann klingelt hier nichts doppelt
    await uhr("2026-11-24 06:30:02")
    p = copy.deepcopy(PAYLOAD)
    p["ringing"] = p["alarms"][0]["ringing"] = True
    await client.post("/api/webhook/hawecker_test123", json=p)
    await client.post("/api/webhook/hawecker_test123", json=copy.deepcopy(PAYLOAD))   # gleich wieder beendet
    await hass.async_block_till_done()
    await uhr("2026-11-24 06:30:40")
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"

    # Ohne Beenden hoert es nach einer Viertelstunde von selbst auf
    await uhr("2026-11-25 06:30:31")
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"
    await uhr("2026-11-25 06:45:40")
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"


async def test_ersatz_wecken_nur_zu_hause(hass: HomeAssistant, aioclient_mock, monkeypatch, hass_client_no_auth, freezer) -> None:
    """Max am 19.12.2026: das Ersatz-Wecken gilt nur, wenn er zu Hause ist - steht das Auto nicht in der Garage,
    bleibt es still."""
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    await _berlin(hass, freezer, "2026-11-23 05:00:00")
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=0)
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=copy.deepcopy(PAYLOAD))
    hass.states.async_set("binary_sensor.auto_drin", "off")
    await hass.async_block_till_done()

    async def um(zeit: str) -> None:
        freezer.move_to(dt_util.as_utc(dt_util.parse_datetime(zeit + "+01:00")))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()

    await um("2026-11-23 06:30:31")
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"
    hass.states.async_set("binary_sensor.auto_drin", "on")
    await um("2026-11-24 06:30:31")
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"


async def test_beenden_des_weckrufs_startet_den_nachlauf(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator, freezer
) -> None:
    """Der echte Fall: die App meldet klingeln, dann beendet - und erst dann laeuft der Nachlauf."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _berlin(hass, freezer, "2026-11-21 08:00:00")       # Samstag: alter Nachlauf
    an = async_mock_service(hass, "light", "turn_on")
    await _setup_saeule(hass, aioclient_mock)
    for pfad in ("/api/status", "/api/relais/5"):
        aioclient_mock.post(f"{SAEULE_URL}{pfad}", json=saeule_state(status="alarm", warn=True))
    await _setup(hass, options={"hauptlicht": "light.decke"})

    client = await hass_client_no_auth()

    async def melden(**aenderung):
        p = copy.deepcopy(PAYLOAD)
        p.update(aenderung.pop("root", {}))
        p["alarms"][0].update(aenderung)
        resp = await client.post("/api/webhook/hawecker_test123", json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    # Es klingelt: die Saeule geht in den Alarm
    await melden(ringing=True, root={"ringing": True})
    assert _letzter_aufruf(aioclient_mock).query["status"] == "alarm"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["beendet_um"] is None

    # Beendet: Kreuzwechsel und Licht auf 70 %
    vorher = len(an)
    await melden(ringing=False, root={"ringing": False})
    assert _letzter_aufruf(aioclient_mock).query["status"] == "kreuz"
    assert _lichtrufe(an[vorher:]) == [("turn_on", 70, 10)]
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["beendet_um"] is not None
    geplant = [e for e in zustand["protokoll"] if e["was"] == "Geplant"]
    assert "ab dem Beenden" in geplant[0]["text"]


async def test_nach_dem_ablauf_wieder_frei(hass: HomeAssistant, freezer) -> None:
    """Nach dem letzten Schritt ist der Ablauf wieder aufnahmebereit.

    Vorher blieb "laeuft" stehen und "probelauf" dazu - danach wurde kein
    Vorlauf mehr geplant und echte Weckrufe wurden stillschweigend ignoriert.
    """
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

    await _berlin(hass, freezer, "2026-11-21 08:00:00")       # Samstag
    async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    await _setup(hass, options={"hauptlicht": "light.decke"})

    start = dt_util.utcnow()
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    async_fire_time_changed(hass, start + timedelta(seconds=91))
    await hass.async_block_till_done()
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["probelauf"] is True

    # Nach dem letzten Schritt (acht Minuten nach dem Beenden) ist Schluss
    async_fire_time_changed(hass, start + timedelta(seconds=91 + 482))
    await hass.async_block_till_done()
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["probelauf"] is False and zustand["laeuft"] is False
    assert zustand["beendet_um"] is None
    assert [e for e in zustand["protokoll"] if e["was"] == "Fertig"]


async def test_schlummern_dimmt_auf_fuenf_prozent(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Beim Schlummern: Saeule zurueck auf Ruhe, Licht auf 5 % - nicht dunkel.

    Max' Mo-Fr-Wecker schlummert zwei Minuten. Dazwischen soll es nicht
    stockdunkel werden, aber auch nicht hell bleiben.
    """
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import (
        async_fire_time_changed,
        async_mock_service,
    )

    an = async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm", warn=True))
    await _setup(hass, options={"hauptlicht": "light.decke"})

    client = await hass_client_no_auth()

    async def melden(**aenderung):
        p = copy.deepcopy(PAYLOAD)
        p.update(aenderung.pop("root", {}))
        p["alarms"][0].update(aenderung)
        resp = await client.post("/api/webhook/hawecker_test123", json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    await melden(ringing=True, root={"ringing": True})
    assert _letzter_aufruf(aioclient_mock).query["status"] == "alarm"

    geschlummert = dt_util.utcnow()
    await melden(ringing=False, snoozed=True, root={"ringing": False, "snoozed": True})
    assert _letzter_aufruf(aioclient_mock).query["status"] == "ruhe"
    assert _lichtrufe(an)[-1] == ("turn_on", 5, 10), "Licht auf 5 %, nicht aus"
    assert not aus
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert [e for e in zustand["protokoll"] if e["was"] == "Schlummern"]
    assert [e for e in zustand["protokoll"] if "ab dem Schlummern" in e["text"]]

    # Kommt 19 Minuten lang nichts mehr, geht das Licht aus
    async_fire_time_changed(hass, geschlummert + timedelta(seconds=1145))
    await hass.async_block_till_done()
    assert len(aus) == 1


async def test_neues_klingeln_beendet_das_schlummern(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Klingelt es nach zwei Minuten wieder, gilt der Weckruf - nicht das Schlummern."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import (
        async_fire_time_changed,
        async_mock_service,
    )

    async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))
    await _setup(hass, options={"hauptlicht": "light.decke"})

    client = await hass_client_no_auth()

    async def melden(**aenderung):
        p = copy.deepcopy(PAYLOAD)
        p.update(aenderung.pop("root", {}))
        p["alarms"][0].update(aenderung)
        resp = await client.post("/api/webhook/hawecker_test123", json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    await melden(ringing=True, root={"ringing": True})
    geschlummert = dt_util.utcnow()
    await melden(ringing=False, snoozed=True, root={"ringing": False, "snoozed": True})
    await melden(ringing=True, snoozed=False, root={"ringing": True, "snoozed": False})
    assert _letzter_aufruf(aioclient_mock).query["status"] == "alarm"

    # Der 19-Minuten-Timer des Schlummerns ist damit vom Tisch
    async_fire_time_changed(hass, geschlummert + timedelta(seconds=1145))
    await hass.async_block_till_done()
    assert not aus, "das neue Klingeln hat den Schlummer-Timer abgeraeumt"


# ---------------------------------------------------------------------------
# Stromplan: die Steckdose der Saeule folgt demselben Weckplan
# ---------------------------------------------------------------------------


def _schaltrufe(hass: HomeAssistant, dienst: str) -> list[str]:
    """Mitschnitt der Aufrufe von switch.<dienst> am Bus.

    async_mock_service hilft hier nicht: die Integration richtet selbst die
    Plattform "switch" ein, und deren echter Dienst ueberschreibt den Mock.
    """
    from homeassistant.const import EVENT_CALL_SERVICE
    from homeassistant.core import Event

    treffer: list[str] = []

    @callback
    def _mitschreiben(event: Event) -> None:
        if event.data.get("domain") != "switch" or event.data.get("service") != dienst:
            return
        ziel = (event.data.get("service_data") or {}).get("entity_id")
        treffer.append(ziel)

    hass.bus.async_listen(EVENT_CALL_SERVICE, _mitschreiben)
    return treffer


async def test_stromplan_json_wird_geprueft() -> None:
    """Unsinn faellt auf den Standardplan zurueck und wird gemeldet."""
    from custom_components.ha_wecker.strom import STANDARD_STROMPLAN, stromplan_lesen

    daten, fehler = stromplan_lesen("{kein json")
    assert daten is STANDARD_STROMPLAN and "nicht lesbar" in fehler
    daten, fehler = stromplan_lesen('{"vorlauf": 60}')
    assert daten is STANDARD_STROMPLAN and "aus" in fehler
    daten, fehler = stromplan_lesen('{"aus": [{"wochentage": ["mo"], "zeit": "halb neun"}]}')
    assert daten is STANDARD_STROMPLAN and "keine Uhrzeit" in fehler
    daten, fehler = stromplan_lesen('{"vorlauf": 120, "aus": [{"zeit": "20:15"}]}')
    assert fehler is None and daten["vorlauf"] == 120


async def test_ausschaltzeit_folgt_dem_wochentag() -> None:
    """Werktags um 21 Uhr, am Wochenende um 22 - aus dem Standardplan."""
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    from custom_components.ha_wecker.strom import STANDARD_STROMPLAN, naechstes_aus

    def ortszeit(tag: int, stunde: int) -> datetime:
        return datetime(2026, 11, tag, stunde, tzinfo=dt_util.DEFAULT_TIME_ZONE)

    def aus(tag: int, stunde: int):
        treffer = naechstes_aus(STANDARD_STROMPLAN, ortszeit(tag, stunde))
        lokal = dt_util.as_local(treffer)
        return lokal.weekday(), lokal.hour

    assert aus(20, 7) == (4, 21)      # Freitag frueh -> heute um 21
    assert aus(20, 23) == (5, 22)     # Freitag nach 21 -> Samstag um 22
    assert aus(22, 23) == (0, 21)     # Sonntag nach 22 -> Montag um 21
    assert aus(21, 9) == (5, 22)      # Samstag frueh -> heute um 22


def _wochenend_payload() -> dict:
    """Max' Fall: ein Wecker um 9 Uhr an Samstag und Sonntag."""
    p = copy.deepcopy(PAYLOAD)
    p["alarms"] = [
        dict(
            p["alarms"][0],
            hour=9,
            minute=0,
            days_mask=0b1100000,
            days_label="Sa+So",
            next_trigger=None,
            enabled=True,
        )
    ]
    return p


async def _berlin(hass: HomeAssistant, freezer, wann: str) -> None:
    """Feste Zeitzone und fester Zeitpunkt - sonst haengt der Test am Kalender."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(wann)


async def _vorspulen(hass: HomeAssistant, freezer, wann: str) -> None:
    """Uhr stellen und die faelligen Timer feuern."""
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    freezer.move_to(wann)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_stromwache_schaltet_die_haengende_saeule_aus_und_an(hass: HomeAssistant, aioclient_mock, freezer, monkeypatch) -> None:
    """19.12.2026: die Saeule haengt (nicht erreichbar, Steckdose an) - nach zehn Minuten Strom aus und wieder an,
    hoechstens dreimal; ist die Steckdose aus oder die Saeule da, passiert nichts."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from custom_components.ha_wecker import strom as strom_modul
    from custom_components.ha_wecker.const import DOMAIN

    monkeypatch.setattr(strom_modul, "WACHE_AUS_S", 0)
    await _setup_saeule(hass, aioclient_mock)
    await _setup(hass, options={"strom": "switch.dose"})
    an = _schaltrufe(hass, "turn_on")
    aus = _schaltrufe(hass, "turn_off")
    plan = next(o.strom for o in hass.data[DOMAIN].values() if getattr(o, "strom", None) is not None)
    assert plan._saeule_erreichbar() is True         # die Saeule aus dem Testaufbau antwortet
    da = {"wert": True}                              # ab hier bestimmt der Test, ob sie erreichbar ist
    monkeypatch.setattr(plan, "_saeule_erreichbar", lambda: da["wert"])
    start = dt_util.utcnow()
    hass.states.async_set("switch.dose", "on")
    freezer.move_to(start + timedelta(minutes=30))

    async def minuten(n: int) -> None:
        for _ in range(n):
            freezer.tick(60)
            plan._wache(dt_util.utcnow())
        await hass.async_block_till_done()

    await minuten(15)                                # erreichbar: nichts
    assert not aus
    da["wert"] = False
    await minuten(9)
    assert not aus                                   # noch keine zehn Minuten
    await minuten(2)
    assert aus == ["switch.dose"] and an == ["switch.dose"]
    await minuten(120)                               # sie bleibt weg: hoechstens dreimal
    assert len(aus) == 3
    da["wert"] = True                # wieder da: der Zaehler beginnt neu
    await minuten(1)
    assert plan.wache_versuche == 0
    hass.states.async_set("switch.dose", "off")      # ohne Strom ist sie nicht "haengend"
    da["wert"] = False
    await minuten(40)
    assert len(aus) == 3


async def test_strom_geht_vor_dem_weckruf_an(hass: HomeAssistant, freezer) -> None:
    """Fuenf Minuten vor dem Weckruf bekommt die Saeule Strom - Standardplan."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    # Samstag, 8 Uhr Berlin. Der Wecker steht auf 9, die Ausschaltzeit auf 22.
    await _berlin(hass, freezer, "2026-11-21 07:00:00")
    entry = await _setup(hass, options={"strom": "switch.dose"})
    an = _schaltrufe(hass, "turn_on")
    aus = _schaltrufe(hass, "turn_off")
    hass.data[DOMAIN][entry.entry_id].async_set_payload(_wochenend_payload())
    await hass.async_block_till_done()
    assert not an and not aus, "eine Stunde vorher darf nichts geschaltet werden"

    strom = hass.states.get("switch.ha_wecker_weckablauf").attributes["strom"]
    assert strom["entitaet"] == "switch.dose"
    assert strom["vorlauf_minuten"] == 5.0
    assert strom["naechstes_an"].startswith("2026-11-21T07:55")
    assert strom["naechstes_aus"].startswith("2026-11-21T21:00")

    await _vorspulen(hass, freezer, "2026-11-21 07:55:05")
    assert an == ["switch.dose"]
    assert not aus

    zeilen = [
        e
        for e in hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
        if e["was"].startswith("Strom")
    ]
    assert zeilen and zeilen[0]["ergebnis"] == "ok"
    assert "vor dem Weckruf" in zeilen[0]["text"]


async def test_strom_geht_zur_ausschaltzeit_aus(hass: HomeAssistant, freezer) -> None:
    """Am Wochenende um 22 Uhr geht die Steckdose aus, danach gilt der Folgetag.

    Zugleich der Nachholfall: steht das Ausschalten vor dem naechsten
    Einschalten, laeuft eine An-Phase - beim Start wird eingeschaltet.
    """
    from pytest_homeassistant_custom_component.common import async_mock_service

    # Samstag, 11 Uhr Berlin: der Weckruf ist durch, aus kommt um 22 Uhr
    await _berlin(hass, freezer, "2026-11-21 10:00:00")
    entry = await _setup(hass, options={"strom": "switch.dose"})
    an = _schaltrufe(hass, "turn_on")
    aus = _schaltrufe(hass, "turn_off")
    hass.data[DOMAIN][entry.entry_id].async_set_payload(_wochenend_payload())
    await hass.async_block_till_done()

    assert an == ["switch.dose"]
    zeilen = [
        e["text"]
        for e in hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
        if e["was"].startswith("Strom")
    ]
    assert "nachgeholt" in zeilen[0]

    await _vorspulen(hass, freezer, "2026-11-21 21:00:05")
    assert aus == ["switch.dose"]

    # Danach steht der Sonntag an: erst 8:55 an, dann 22 Uhr aus
    strom = hass.states.get("switch.ha_wecker_weckablauf").attributes["strom"]
    assert strom["naechstes_an"].startswith("2026-11-22T07:55")
    assert strom["naechstes_aus"].startswith("2026-11-22T21:00")


async def test_strom_wird_nicht_nachtraeglich_ausgeschaltet(
    hass: HomeAssistant, freezer
) -> None:
    """Eine verpasste Ausschaltzeit wird nicht nachgeholt - sonst stirbt die Saeule."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    # Samstag, 23 Uhr Berlin: 22 Uhr ist vorbei, Home Assistant war gerade aus
    await _berlin(hass, freezer, "2026-11-21 22:00:00")
    entry = await _setup(hass, options={"strom": "switch.dose"})
    aus = _schaltrufe(hass, "turn_off")
    hass.states.async_set("switch.dose", "on")
    hass.data[DOMAIN][entry.entry_id].async_set_payload(_wochenend_payload())
    await hass.async_block_till_done()
    assert not aus


async def test_probelauf_schaltet_den_strom_ein(hass: HomeAssistant) -> None:
    """Ohne Strom antwortet die Saeule nicht - der Probelauf sorgt dafuer."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    async_mock_service(hass, "light", "turn_on")
    await _setup(hass, options={"strom": "switch.dose", "hauptlicht": "light.decke"})
    an = _schaltrufe(hass, "turn_on")

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    assert an == ["switch.dose"]


async def test_ohne_steckdose_schaltet_nichts(hass: HomeAssistant, freezer) -> None:
    """Ist keine Entitaet eingestellt, bleibt der Stromplan still."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _berlin(hass, freezer, "2026-11-21 07:50:00")
    entry = await _setup(hass)
    an = _schaltrufe(hass, "turn_on")
    hass.data[DOMAIN][entry.entry_id].async_set_payload(_wochenend_payload())
    await hass.async_block_till_done()
    assert not an
    strom = hass.states.get("switch.ha_wecker_weckablauf").attributes["strom"]
    assert strom["entitaet"] == "nicht eingestellt"


# ---------------------------------------------------------------------------
# Tongeber (Relais an D7, Nr. 6): eigener Schalter, Schritt im Weckablauf
# ---------------------------------------------------------------------------


async def test_saeule_tonschalter(hass: HomeAssistant, aioclient_mock) -> None:
    """Der Ton hat seinen eigenen Schalter und steht nicht bei den Stufen."""
    await _setup_saeule(hass, aioclient_mock)

    ton = hass.states.get("switch.signalsaeule_ton")
    assert ton is not None and ton.state == "off"
    assert ton.attributes["pin"] == 7
    # Die vier Stufen und die Warnleuchte sind eigene Entitaeten, der Ton
    # gehoert zu keiner Stufe
    assert hass.states.get("switch.signalsaeule_gruen") is not None
    assert hass.states.get("switch.signalsaeule_warnleuchte") is not None

    aioclient_mock.post(f"{SAEULE_URL}/api/relais/6", json=saeule_state(ton=True))
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_ton"}, blocking=True
    )
    url = _letzter_aufruf(aioclient_mock)
    assert url.path == "/api/relais/6"
    assert url.query["an"] == "1"
    assert hass.states.get("switch.signalsaeule_ton").state == "on"


async def test_ton_nummer_kommt_aus_der_rolle(hass: HomeAssistant, aioclient_mock) -> None:
    """Die Nummer wird gesucht, nicht geraten - eine Saeule ohne Ton faellt auf."""
    from custom_components.ha_wecker.const import DOMAIN as D, ROLLE_TON, ROLLE_WARN

    entry = await _setup_saeule(hass, aioclient_mock)
    coordinator = hass.data[D][entry.entry_id]
    assert coordinator.nummer_fuer(ROLLE_TON) == 6
    assert coordinator.nummer_fuer(ROLLE_WARN) == 5

    # Aeltere Firmware ohne Tongeber: kein Ausgang, keine geratene Nummer
    ohne = saeule_state()
    ohne["relais"] = [r for r in ohne["relais"] if r["nr"] != 6]
    coordinator.async_set_updated_data(ohne)
    assert coordinator.nummer_fuer(ROLLE_TON) is None


TON_ABLAUF = """
{"version": 1, "bloecke": [{"name": "Mit Ton", "schritte": [
  {"zeit": 0, "saeule": {"status": "alarm", "ton": true}},
  {"zeit": 0, "ab": "ende", "saeule": {"status": "kreuz", "ton": false}}]}]}
"""


async def test_standardablauf_laesst_den_ton_in_ruhe(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Der Ton gehoert nicht in den Weckruf - er hat seinen eigenen Knopf."""
    from custom_components.ha_wecker.ablauf import STANDARD_ABLAUF

    schritte = [s for b in STANDARD_ABLAUF["bloecke"] for s in b["schritte"]]
    assert schritte, "der Standardablauf ist leer"
    assert not any("ton" in (s.get("saeule") or {}) for s in schritte)

    # Und auch beim Abbruch wird ein von Hand gedrueckter Ton nicht ausgemacht
    from pytest_homeassistant_custom_component.common import async_mock_service

    async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock, state=saeule_state(ton=True))
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(ton=True))
    await _setup(hass, options={"hauptlicht": "light.decke"})
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_ablauf_abbrechen"}, blocking=True
    )
    await hass.async_block_till_done()
    assert not [
        u for _, u, *_ in aioclient_mock.mock_calls if u.path == "/api/relais/6"
    ], "der Ablauf darf den Tonschalter nicht anfassen"


async def test_ablauf_schaltet_den_ton(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Steht "ton" in der Ablaufdatei, piept es beim Klingeln und endet beim Beenden."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))
    aioclient_mock.post(f"{SAEULE_URL}/api/relais/6", json=saeule_state(ton=True))
    await _setup(hass, options={"hauptlicht": "light.decke", "ablauf": TON_ABLAUF})

    client = await hass_client_no_auth()

    async def melden(**aenderung):
        p = copy.deepcopy(PAYLOAD)
        p.update(aenderung.pop("root", {}))
        p["alarms"][0].update(aenderung)
        resp = await client.post("/api/webhook/hawecker_test123", json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    def tonrufe():
        return [
            u for _, u, *_ in aioclient_mock.mock_calls if u.path == "/api/relais/6"
        ]

    await melden(ringing=True, root={"ringing": True})
    assert [u.query["an"] for u in tonrufe()] == ["1"], "beim Klingeln muss es piepen"

    await melden(ringing=False, root={"ringing": False})
    assert [u.query["an"] for u in tonrufe()] == ["1", "0"], "beim Beenden sofort still"

    protokoll = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    tonzeilen = [e["text"] for e in protokoll if e["text"].startswith("Ton ")]
    assert tonzeilen == ["Ton aus", "Ton an"]      # neueste zuerst


async def test_sicherheitsnetz_macht_den_ton_aus(hass: HomeAssistant, aioclient_mock) -> None:
    """Kommt nie ein Beenden, darf es nicht zwei Stunden weiterpiepen."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import (
        async_fire_time_changed,
        async_mock_service,
    )

    from custom_components.ha_wecker.const import ABLAUF_MAX_S

    async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))
    aioclient_mock.post(f"{SAEULE_URL}/api/relais/6", json=saeule_state(ton=True))
    entry = await _setup(
        hass, options={"hauptlicht": "light.decke", "ablauf": TON_ABLAUF}
    )
    data = hass.data[DOMAIN][entry.entry_id]

    start = dt_util.utcnow()
    p = copy.deepcopy(PAYLOAD)
    p["ringing"] = True
    p["alarms"][0]["ringing"] = True
    data.async_set_payload(p)
    await hass.async_block_till_done()
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["laeuft"] is True

    # Die App meldet sich nie wieder - nach ABLAUF_MAX_S greift das Netz
    async_fire_time_changed(hass, start + timedelta(seconds=ABLAUF_MAX_S + 5))
    await hass.async_block_till_done()

    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert [e for e in zustand["protokoll"] if e["was"] == "Sicherheitsnetz"]
    letzte = [u for _, u, *_ in aioclient_mock.mock_calls if u.path == "/api/relais/6"]
    assert letzte and letzte[-1].query["an"] == "0", "der Ton muss aus sein"
    assert any(
        u.query.get("status") == "ruhe"
        for _, u, *_ in aioclient_mock.mock_calls
        if u.path == "/api/status"
    ), "und die Saeule zurueck auf Ruhe"
    assert len(aus) == 1, "und das Licht aus"
    # "laeuft" steht danach wieder: _fertig plant gleich den naechsten Vorlauf.
    # Der alte Lauf ist aber zu Ende - der Nullpunkt zeigt auf den naechsten
    # Weckruf, nicht mehr auf den verpassten.
    assert zustand["beendet_um"] is None


async def test_vorlauf_zieht_bei_geaenderter_weckzeit_mit(
    hass: HomeAssistant, aioclient_mock, freezer
) -> None:
    """Wird der Wecker verstellt, waehrend der Vorlauf steht, gilt die neue Zeit.

    Max' Fall vom 16.11.: abends 05:00 auf 04:50 umgestellt. Der Vorlauf stand
    noch auf 04:59, und weil "laeuft" gesetzt war, plante der Ablauf nicht neu.
    Um 04:50 klingelte es, die alten Timer wurden abgeraeumt, und Hinweis und
    die 5 % Licht fielen ganz aus.
    """
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _berlin(hass, freezer, "2026-11-16T21:00:00")
    an = async_mock_service(hass, "light", "turn_on")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="hinweis"))
    entry = await _setup(hass, options={"hauptlicht": "light.decke"})
    data = hass.data[DOMAIN][entry.entry_id]

    def mit_weckzeit(stunde, minute):
        p = copy.deepcopy(PAYLOAD)
        p["alarms"] = [
            dict(p["alarms"][0], hour=stunde, minute=minute, days_mask=31,
                 next_trigger=None, enabled=True)
        ]
        return p

    data.async_set_payload(mit_weckzeit(5, 0))
    await hass.async_block_till_done()
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["laeuft"] is True
    assert zustand["nullpunkt"].startswith("2026-11-17T04:00")   # 05:00 Berlin

    # Jetzt auf 04:50 umstellen - der Ablauf muss den Nullpunkt nachziehen
    data.async_set_payload(mit_weckzeit(4, 50))
    await hass.async_block_till_done()
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["nullpunkt"].startswith("2026-11-17T03:50")   # 04:50 Berlin

    # Eine Minute vor dem neuen Termin laeuft der Vorlauf wirklich
    await _vorspulen(hass, freezer, "2026-11-17T03:49:05")
    assert [(c.service, c.data.get("brightness_pct")) for c in an] == [("turn_on", 5)]
    assert _letzter_aufruf(aioclient_mock).query["status"] == "hinweis"


async def test_vorlauf_bleibt_waehrend_des_nachlaufs_stehen(
    hass: HomeAssistant, aioclient_mock, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Der Nachlauf darf nicht vom naechsten Wecker ueberschrieben werden."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    await _setup_saeule(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="kreuz"))
    await _setup(hass, options={"hauptlicht": "light.decke"})

    client = await hass_client_no_auth()

    async def melden(**aenderung):
        p = copy.deepcopy(PAYLOAD)
        p.update(aenderung.pop("root", {}))
        p["alarms"][0].update(aenderung)
        resp = await client.post("/api/webhook/hawecker_test123", json=p)
        assert resp.status == 200
        await hass.async_block_till_done()

    await melden(ringing=True, root={"ringing": True})
    await melden(ringing=False, root={"ringing": False})
    beendet = hass.states.get("switch.ha_wecker_weckablauf").attributes["beendet_um"]
    assert beendet

    # Noch eine Meldung der App, waehrend der Nachlauf laeuft: er bleibt stehen
    await melden(ringing=False, root={"ringing": False})
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["beendet_um"] == beendet
    assert len([e for e in zustand["protokoll"] if "ab dem Beenden" in e["text"]]) == 1


# ---------------------------------------------------------------------------
# Garage (ESP32 an der Lichtschranke)
# ---------------------------------------------------------------------------

GARAGE_URL = "http://192.168.1.110"


def garage_state(ampel="stopp", auto_drin=True, strom=True, tor="auf", auto=True,
                 verriegelt=False, zuendung=True, rueckwaerts=False, lampe=True):
    return {
        "typ": "garage", "name": "Garage", "version": "ls-1.8", "mac": "24:6f:28:aa:bb:cc",
        "ip": "192.168.1.110", "events_port": 8081,
        "ampel": ampel, "ampel_grund": "Lichtschranke durchtrennt, Tor auf",
        "auto_drin": auto_drin, "strom": strom, "lampe": lampe, "lampe_blinkt": False, "lampe_rest_s": 10,
        "tor": tor, "tor_entitaet": "cover.garagentor", "tor_gelesen_s": 2,
        "auto_zu_hoeren": auto, "auto_zuletzt_s": 1 if auto else None, "auto_pakete": 1234,
        "auto_verriegelt": verriegelt if auto else None, "auto_zuendung": zuendung if auto else None,
        "auto_rueckwaerts": rueckwaerts if auto else None, "auto_aufgesperrt": auto and not verriegelt,
        "funk_kanal": 1, "wlan_rssi": -61, "laufzeit_s": 4200, "ha_ok": True, "ha_angemeldet": True,
    }


async def _setup_garage(hass: HomeAssistant, aioclient_mock, state=None) -> MockConfigEntry:
    aioclient_mock.get(f"{GARAGE_URL}/api/state", json=state or garage_state())
    entry = MockConfigEntry(
        domain=DOMAIN, title="Garage", unique_id="24:6f:28:aa:bb:cc",
        data={"typ": "garage", "name": "Garage", "host": "192.168.1.110"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_garage_entities(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_garage(hass, aioclient_mock)

    ampel = hass.states.get("sensor.garage_ampel")
    assert ampel.state == "stopp"
    assert ampel.attributes["tor"] == "auf"
    assert hass.states.get("binary_sensor.garage_auto_in_der_garage").state == "on"
    assert hass.states.get("binary_sensor.garage_auto_esp_verbunden").state == "on"
    assert hass.states.get("binary_sensor.garage_auto_esp_verbunden").attributes["pakete"] == 1234
    # device_class lock: "on" heisst entriegelt - das Auto ist nicht verriegelt
    assert hass.states.get("binary_sensor.garage_auto_verriegelt").state == "on"
    assert hass.states.get("binary_sensor.garage_zundung_des_autos").state == "on"
    assert hass.states.get("binary_sensor.garage_ruckwartsgang").state == "off"
    assert hass.states.get("binary_sensor.garage_lichtschranke_strom").state == "on"
    assert hass.states.get("binary_sensor.garage_rote_lampe").state == "on"
    assert hass.states.get("binary_sensor.garage_tor_laut_esp").state == "on"
    assert hass.states.get("sensor.garage_pakete_vom_auto").state == "1234"
    assert hass.states.get("sensor.garage_auto_zuletzt_gehort").state != "unknown"
    assert hass.states.get("button.garage_lampe_testen") is not None
    assert hass.states.get("button.garage_neustart") is not None
    # Nichts von der Saeule oder vom Wecker haengt am Garagen-Geraet
    assert hass.states.get("switch.garage_weckerlampe") is None
    assert hass.states.get("select.garage_status") is None


async def test_garage_ohne_auto(hass: HomeAssistant, aioclient_mock) -> None:
    """Ohne Auto in Funkreichweite sind dessen Werte nicht verfuegbar, nicht etwa 'aus'."""
    await _setup_garage(hass, aioclient_mock, garage_state(ampel="aus", auto=False, tor="zu", lampe=False, auto_drin=False))
    assert hass.states.get("sensor.garage_ampel").state == "aus"
    assert hass.states.get("binary_sensor.garage_auto_esp_verbunden").state == "off"
    assert hass.states.get("binary_sensor.garage_auto_verriegelt").state == "unavailable"
    assert hass.states.get("binary_sensor.garage_zundung_des_autos").state == "unavailable"
    assert hass.states.get("sensor.garage_auto_zuletzt_gehort").state == "unknown"
    assert hass.states.get("binary_sensor.garage_tor_laut_esp").state == "off"


async def test_garage_lampe_testen(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_garage(hass, aioclient_mock)
    aioclient_mock.post(f"{GARAGE_URL}/api/lampe", json=garage_state(lampe=True))
    await hass.services.async_call("button", "press", {"entity_id": "button.garage_lampe_testen"}, blocking=True)
    await hass.async_block_till_done()
    url = _letzter_aufruf(aioclient_mock)
    assert url.path == "/api/lampe" and url.query["an"] == "1"


async def test_garage_config_flow_wie_der_esp(hass: HomeAssistant, aioclient_mock) -> None:
    """Genau die drei Schritte, die der ESP ueber die REST-Schnittstelle geht."""
    aioclient_mock.get(f"{GARAGE_URL}/api/state", json=garage_state())
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu"
    assert "garage" in result["menu_options"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "garage"})
    assert result["type"] == "form" and result["step_id"] == "garage"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Garage", "host": "192.168.1.110"})
    assert result["type"] == "create_entry"
    assert result["data"] == {"typ": "garage", "name": "Garage", "host": "192.168.1.110"}
    await hass.async_block_till_done()
    # Zweiter Anlauf mit neuer IP: kein zweites Geraet, nur die Adresse wird nachgezogen
    aioclient_mock.get("http://192.168.1.111/api/state", json=garage_state())
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "garage"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Garage", "host": "192.168.1.111"})
    assert result["type"] == "abort" and result["reason"] == "already_configured"
    eintraege = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("typ") == "garage"]
    assert len(eintraege) == 1 and eintraege[0].data["host"] == "192.168.1.111"


# --- Betriebsart "Ampel": die Saeule zeigt die Garagenampel ------------------


@pytest.fixture
def schnelle_phasen():
    """Gelb steht drei echte Sekunden - im Test im Zeitraffer.

    Die Schritte und ihre Reihenfolge bleiben, nur die Standzeiten fallen
    weg: sonst dauerte jeder Ampeltest mehr als zehn Sekunden.
    """
    from unittest.mock import patch

    from custom_components.ha_wecker import ampel as ampel_modul

    kurz = tuple((bild, 1) for bild, _ in ampel_modul.AMPEL_START)
    with patch.object(ampel_modul, "AMPEL_START", kurz), \
         patch.object(ampel_modul, "AMPEL_GELB_MS", 1), \
         patch.object(ampel_modul, "AMPEL_ROT_GELB_MS", 1):
        yield


def _bilder(aioclient_mock, ab: int = 0) -> list[set[str]]:
    """Die Stufenbilder, die nacheinander gestellt wurden, nach Farbe.

    Die Integration setzt sie in einem Ruf (/api/stufen?rot=1&orange=1), damit
    ein Phasenwechsel gleichzeitig geschieht; dieser Helfer macht daraus
    wieder Mengen, damit die Tests nicht an der Reihenfolge der Parameter
    haengen.
    """
    return [{farbe for farbe in b} for b in _takte(aioclient_mock, ab)]


def _takte(aioclient_mock, ab: int = 0) -> list[dict[str, str]]:
    """Dieselben Bilder, aber mit dem Takt je Lampe.

    Die Saeule nimmt ab Firmware 1.15.0 je Farbe "1" (dauerhaft an), eine
    Periode in ms oder "Periode:Versatz". Getaktet wird im Geraet; hier steht
    nur, was bestellt wurde - und genau das pruefen die Tests der
    Bildsprache (siehe drucker.py).
    """
    bilder: list[dict[str, str]] = []
    for pfad in _postpfade(aioclient_mock)[ab:]:
        if not pfad.startswith("/api/stufen"):
            continue
        _, _, query = pfad.partition("?")
        bilder.append(
            dict(t.split("=", 1) for t in query.split("&") if t)  # type: ignore[misc]
        )
    return bilder


def _welle(bild: dict[str, str]) -> list[str]:
    """Die Farben einer Welle in der Reihenfolge, in der sie aufleuchten.

    Die Saeule schaltet eine Lampe ein, wenn `(t + versatz) % periode` in der
    ersten Haelfte liegt - sie faengt also bei `(periode - versatz) % periode`
    an. Danach wird hier sortiert, und heraus kommt der Weg des Lichts.
    """
    teile = {f: w.split(":") for f, w in bild.items()}
    perioden = {int(t[0]) for t in teile.values()}
    assert len(perioden) == 1, f"keine Welle, verschiedene Perioden: {bild}"
    periode = perioden.pop()

    def beginn(farbe: str) -> int:
        t = teile[farbe]
        versatz = int(t[1]) if len(t) > 1 else 0
        return (periode - versatz) % periode

    return sorted(teile, key=beginn)


def _postpfade(aioclient_mock) -> list[str]:
    """Pfad samt Query jedes POST an ein Geraet, in der Reihenfolge."""
    pfade = []
    for c in aioclient_mock.mock_calls:
        if c[0].lower() != "post":
            continue
        url = c[1]
        pfade.append(url.path + (f"?{url.query_string}" if url.query_string else ""))
    return pfade


def _saeule_posts(aioclient_mock, **kw) -> None:
    """Die Antworten, die die Saeule auf die Befehle der Ampel gibt.

    Der Piep antwortet noch mit dem Zustand von vorher - er stellt ja nichts
    um. Erst der Modusbefehl bringt die Saeule auf manuell.
    """
    antwort = saeule_state(modus="manuell", **kw)
    aioclient_mock.post(f"{SAEULE_URL}/api/piep", json=saeule_state(**kw))
    aioclient_mock.post(f"{SAEULE_URL}/api/modus", json=antwort)
    aioclient_mock.post(f"{SAEULE_URL}/api/stufen", json=antwort)
    for nr in range(1, 7):
        aioclient_mock.post(f"{SAEULE_URL}/api/relais/{nr}", json=antwort)


def _garage_melden(hass: HomeAssistant, entry, **kw) -> None:
    """Dem Garagen-Coordinator einen neuen Stand unterschieben."""
    hass.data[DOMAIN][entry.entry_id].async_set_updated_data(garage_state(**kw))


async def _betriebsart(hass: HomeAssistant, wahl: str) -> None:
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_betriebsart", "option": wahl},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_ampel_eroeffnung_fahrt_einmal_vor(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Beim Einschalten: gelb blinkt, dann gruen, rot, gruen, dann das Bild."""
    await _setup_garage(hass, aioclient_mock)          # Auto steht drin
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    assert _bilder(aioclient_mock) == [
        {"orange"},                 # Inbetriebnahme
        {"rot"},
        {"rot", "orange"},          # rot -> rot+gelb -> gruen
        {"gruen"},
        {"orange"},                 # und von dort zum echten Bild,
        {"rot"},                    # auch ueber die Zwischenphase
    ]


async def test_ampel_fehlt_ohne_garage(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Ohne Garagen-ESP hat der Schalter nur Auto und Manuell."""
    await _setup_saeule(hass, aioclient_mock)
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.attributes["options"] == ["Auto", "Manuell"]
    assert st.attributes["garage"] == "nicht eingerichtet"


async def test_ampel_umschalten_piept_und_zeigt_rot(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Auto steht drin: zwei kurze Toene, dann rot - und nur rot."""
    await _setup_garage(hass, aioclient_mock)          # ampel = stopp
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)

    st = hass.states.get("select.signalsaeule_betriebsart")
    assert "Ampel" in st.attributes["options"]

    await _betriebsart(hass, "Ampel")

    pfade = _postpfade(aioclient_mock)
    # Der Quittungston kommt vor dem Bild
    assert pfade[0] == "/api/piep"
    # Zuletzt steht Rot, und nur Rot
    assert _bilder(aioclient_mock)[-1] == {"rot"}
    # Die Warnleuchte und der Tongeber gehoeren zu keinem Bild
    assert not [p for p in pfade if p.startswith("/api/relais/")]

    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.state == "Ampel"
    assert st.attributes["lage"] == "besetzt"
    assert st.attributes["geraet"] == "manuell"
    assert st.attributes["ampel_fehler"] is None


async def test_ampel_folgt_der_garage(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Wird die Garage frei, wird die Saeule gruen - ohne Zutun."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False, lampe=False)
    await hass.async_block_till_done()

    # Rot auf Gruen geht ueber Rot und Gelb zusammen - das ist das Deutsche daran
    assert _bilder(aioclient_mock, vorher) == [{"rot", "orange"}, {"gruen"}]
    assert hass.states.get("select.signalsaeule_betriebsart").attributes["lage"] == "frei"

    # Dasselbe noch einmal gemeldet schaltet nicht wieder - das Bild steht schon
    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False, lampe=False)
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[vorher:] == []


async def test_ampel_folgt_dem_platz_nicht_der_lampe(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Die Lampe des ESP geht aus, wenn niemand einparkt - rot bleibt.

    Genau das ging am 17.11. schief: das Auto stand in der Garage, die
    Lichtschranke war durchtrennt, und der ESP meldete "ampel: aus" ("Tor zu
    und kein Auto zu hoeren"). Die Statusanzeige im Zimmer muss trotzdem rot
    zeigen - sie folgt dem Stellplatz, nicht der Lampe.
    """
    await _setup_garage(
        hass, aioclient_mock,
        garage_state(ampel="aus", auto_drin=True, strom=True, tor="zu",
                     auto=False, lampe=False),
    )
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    assert _postpfade(aioclient_mock)[0] == "/api/piep"
    assert _bilder(aioclient_mock)[-1] == {"rot"}
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.attributes["lage"] == "besetzt"
    assert st.attributes["ampel"] == "aus"           # was der ESP seiner Lampe sagt


async def test_ampel_ohne_urteil_blinkt_gelb(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Weiss der ESP nichts ueber den Platz, ist das eine Stoerung."""
    daten = garage_state(ampel="aus", strom=True)
    daten["auto_drin"] = None
    await _setup_garage(hass, aioclient_mock, daten)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    # Lieber eine Stoerung zeigen als faelschlich gruen
    assert _bilder(aioclient_mock) == [{"orange", "hinweis"}]


async def test_ampel_gruen_auf_rot_ueber_gelb(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Das Auto faehrt herein: gruen, gelb, rot - wie an der Kreuzung."""
    garage = await _setup_garage(
        hass, aioclient_mock, garage_state(ampel="frei", auto_drin=False),
    )
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="stopp", auto_drin=True)
    await hass.async_block_till_done()

    assert _bilder(aioclient_mock, vorher) == [{"orange"}, {"rot"}]


async def test_ampel_stoerung_ohne_ueberblenden(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Zu einer Stoerung wird nicht ueberblendet - die muss sofort da sein."""
    garage = await _setup_garage(
        hass, aioclient_mock, garage_state(ampel="frei", auto_drin=False),
    )
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="kein_strom", strom=False, auto_drin=False)
    await hass.async_block_till_done()

    assert _bilder(aioclient_mock, vorher) == [{"orange", "hinweis"}]


async def test_ampel_stoerung_blinkt_gelb(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Kein Strom am Tor: gelb blinkt im Sekundentakt, Hinweis sehr schnell."""
    await _setup_garage(hass, aioclient_mock, garage_state(ampel="kein_strom", strom=False, auto_drin=False))
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    # Gelb und die Hinweisleuchte oben, ohne Eroeffnung: eine Stoerung sofort
    assert _bilder(aioclient_mock) == [{"orange", "hinweis"}]
    assert _postpfade(aioclient_mock)[0] == "/api/piep"


async def test_ampel_ueberlebt_ein_neuladen_der_garage(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Nach einem Reload der Garage haengt der Listener am neuen Coordinator."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    alt = hass.data[DOMAIN][garage.entry_id]
    await hass.config_entries.async_reload(garage.entry_id)
    await hass.async_block_till_done()
    neu_coordinator = hass.data[DOMAIN][garage.entry_id]
    assert neu_coordinator is not alt          # wirklich ein neues Objekt

    # Und die Saeule folgt dem neuen: ein Wort aus der Garage wirkt wieder
    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    assert {"gruen"} in _bilder(aioclient_mock, vorher)
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"


async def test_ampel_ohne_esp_blinkt_rot(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Antwortet der ESP nicht, fehlen ihm die 5 V: rot im Takt der gelben."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    vorher = len(_postpfade(aioclient_mock))
    from homeassistant.helpers.update_coordinator import UpdateFailed

    coordinator = hass.data[DOMAIN][garage.entry_id]
    coordinator.async_set_update_error(UpdateFailed("weg"))
    await hass.async_block_till_done()

    # Rot und die Hinweisleuchte oben, ohne Ueberblenden
    assert _bilder(aioclient_mock, vorher) == [{"rot", "hinweis"}]
    assert hass.states.get("select.signalsaeule_betriebsart").attributes["lage"] == "kein_esp"


async def test_ampel_endet_bei_status_von_hand(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Einen Status zu waehlen heisst: ich stelle selbst."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Alarm"}, blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.signalsaeule_betriebsart").state != "Ampel"

    # Und die Garage schaltet jetzt nichts mehr
    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[vorher:] == []


async def test_ampel_endet_bei_stufe_von_hand_nicht_beim_ton(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Eine Stufe von Hand beendet die Ampel, Warnleuchte und Ton nicht."""
    await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")

    # Tongeber: gehoert zu keinem Bild, die Ampel bleibt
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_ton"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    # Warnleuchte: dasselbe
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_warnleuchte"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    # Eine Stufe dagegen beendet sie
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_orange"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.signalsaeule_betriebsart").state != "Ampel"


async def test_ampel_endet_wenn_die_saeule_vom_netz_geht(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Abends nimmt der Stromplan der Saeule den Strom - dann endet die Ampel.

    Sonst stuende sie morgens um 4:55 auf Rot, sobald die Steckdose angeht.
    """
    await _setup_garage(hass, aioclient_mock)
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    from datetime import timedelta

    from homeassistant.helpers.update_coordinator import UpdateFailed
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.ha_wecker.const import SAEULE_WEG_MAX_S

    coordinator = hass.data[DOMAIN][saeule.entry_id]
    # Die Saeule ist wirklich weg: auch die naechste Abfrage laeuft ins Leere
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SAEULE_URL}/api/state", exc=TimeoutError())
    coordinator.async_set_update_error(UpdateFailed("stromlos"))
    await hass.async_block_till_done()
    # Nicht beim ersten Aussetzer - erst wenn sie laenger stumm bleibt
    assert coordinator.ampel.aktiv is True

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SAEULE_WEG_MAX_S + 5))
    await hass.async_block_till_done()
    assert coordinator.ampel.aktiv is False
    assert hass.states.get("select.signalsaeule_betriebsart").state != "Ampel"


async def test_ampel_uebersteht_einen_kurzen_aussetzer(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """15 s ohne Antwort beenden die Ampel nicht - danach wird das Bild neu gestellt.

    Der Funk der Saeule ist schwach; am 1.12.2026 fiel sie zweimal kurz aus und
    stand danach jedes Mal auf "Manuell" mit eingefrorenem Bild.
    """
    from datetime import timedelta

    from homeassistant.helpers.update_coordinator import UpdateFailed
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.ha_wecker.const import SAEULE_WEG_MAX_S

    await _setup_garage(hass, aioclient_mock)
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")
    coordinator = hass.data[DOMAIN][saeule.entry_id]

    coordinator.async_set_update_error(UpdateFailed("kurz weg"))
    await hass.async_block_till_done()
    assert coordinator.ampel.aktiv is True

    vorher = len(_postpfade(aioclient_mock))
    coordinator.async_set_updated_data(saeule_state(modus="manuell"))
    await hass.async_block_till_done()
    assert coordinator.ampel.aktiv is True
    assert {"rot"} in _bilder(aioclient_mock, vorher), "nach der Rueckkehr steht das Bild wieder"
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    # Und die Frist von vorhin ist abgeraeumt
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SAEULE_WEG_MAX_S + 5))
    await hass.async_block_till_done()
    assert coordinator.ampel.aktiv is True


async def test_drucker_uebersteht_einen_kurzen_aussetzer(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Dasselbe fuer den Drucker: kurzer Aussetzer, Betriebsart bleibt, Bild kommt wieder."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    saeule = await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                                remaining_time="1")
    await _betriebsart(hass, "Drucker")
    coordinator = hass.data[DOMAIN][saeule.entry_id]

    coordinator.async_set_update_error(UpdateFailed("kurz weg"))
    await hass.async_block_till_done()
    assert coordinator.drucker.aktiv is True

    vorher = len(_postpfade(aioclient_mock))
    coordinator.async_set_updated_data(saeule_state(modus="manuell"))
    await hass.async_block_till_done()
    assert coordinator.drucker.aktiv is True
    assert _bilder(aioclient_mock, vorher)[-1] == {"gruen"}
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Drucker"


async def test_ampel_endet_bei_alles_aus(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Alles aus heisst alles aus - sonst waere der Knopf wirkungslos."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/alarm/stop", json=saeule_state(modus="manuell"))
    await _betriebsart(hass, "Ampel")

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.signalsaeule_alles_aus"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.signalsaeule_betriebsart").state != "Ampel"

    # Und die Garage schaltet die Saeule nicht wieder an
    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[vorher:] == []


async def test_ampel_ruht_waehrend_des_weckrufs(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Der Weckruf hat Vorrang und gibt die Ampel danach wieder frei."""
    garage = await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock)
    entry = await _setup(hass)
    _saeule_posts(aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))
    await _betriebsart(hass, "Ampel")

    ablauf = hass.data[DOMAIN][entry.entry_id].ablauf
    saeule = ablauf.saeule()

    # Ein Schritt des Weckablaufs fasst die Saeule an
    await ablauf._saeule({"status": "alarm"})
    assert saeule.ampel.pausiert is True
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    # Jetzt wird die Garage frei - das darf den Weckruf nicht stoeren
    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[vorher:] == []

    # Am Ende des Laufs zieht die Ampel ihr Bild nach
    from homeassistant.util import dt as dt_util

    ablauf._fertig(dt_util.utcnow())
    await hass.async_block_till_done()
    assert saeule.ampel.pausiert is False
    assert {"gruen"} in _bilder(aioclient_mock, vorher)   # die Garage ist frei
    assert any(n["was"] == "Betriebsart Ampel" for n in ablauf.protokoll)


async def test_ampel_braucht_die_farben_der_firmware(hass: HomeAssistant, aioclient_mock, schnelle_phasen) -> None:
    """Eine alte Firmware ohne Farben: kein Bild, aber eine klare Auskunft."""
    await _setup_garage(hass, aioclient_mock)
    await _setup_saeule(hass, aioclient_mock, saeule_state(mit_farbe=False))
    _saeule_posts(aioclient_mock, mit_farbe=False)
    await _betriebsart(hass, "Ampel")

    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.state == "Ampel"
    assert "1.3.0" in st.attributes["ampel_fehler"]
    assert not [p for p in _postpfade(aioclient_mock) if p.startswith("/api/stufen")]


# --- Betriebsart "Drucker": die Saeule zeigt den 3D-Drucker ------------------
#
# Die Daten kommen nicht von einem Geraet, sondern aus den Entitaeten der
# Bambu-Lab-Integration. Die Tests legen sie in der Registry an (Plattform
# "bambu_lab", mit translation_key - genau daran findet drucker.py sie) und
# setzen ihre Zustaende von Hand.


# translation_key -> (Domain, Standardwert, Attribute)
DRUCKER_TK = {
    "print_status": ("sensor", "idle", {}),
    "stage": ("sensor", "idle", {}),
    "print_progress": ("sensor", "0", {"unit_of_measurement": "%"}),
    # Die Bambu-Integration meldet die Restzeit in STUNDEN - das ist die
    # Falle, die `minuten()` auffaengt.
    "remaining_time": ("sensor", "0", {"unit_of_measurement": "h"}),
    "current_layer": ("sensor", "0", {}),
    "total_layers": ("sensor", "0", {}),
    "subtask_name": ("sensor", "Testteil", {}),
    "active_tray": ("sensor", "Generic PETG", {}),
    "online": ("binary_sensor", "on", {}),
    "print_error": ("binary_sensor", "off", {}),
    "hms_errors": ("binary_sensor", "off", {}),
    "door_open": ("binary_sensor", "off", {}),
    "extruder_filament_state": ("binary_sensor", "on", {}),
    "humidity_index": ("sensor", "2", {}),
    "print_type": ("sensor", "cloud", {}),
}


@pytest.fixture
def schneller_selbsttest():
    """Der Selbsttest laeuft vier mal 250 ms - im Test im Zeitraffer."""
    from unittest.mock import patch

    from custom_components.ha_wecker import drucker as drucker_modul

    with patch.object(drucker_modul, "DRUCKER_VORLAUF_MS", 1):
        yield


def _drucker_anlegen(hass: HomeAssistant) -> dict[str, str]:
    """Die Entitaeten eines Bambu-Druckers in der Registry anlegen."""
    registry = er.async_get(hass)
    ids: dict[str, str] = {}
    for tk, (domain, _wert, _attr) in DRUCKER_TK.items():
        eintrag = registry.async_get_or_create(
            domain,
            "bambu_lab",
            f"TESTDRUCKER_{tk}",
            suggested_object_id=f"bambu_{tk}",
            translation_key=tk,
        )
        ids[tk] = eintrag.entity_id
    return ids


def _drucker_setzen(hass: HomeAssistant, **werte: str) -> None:
    """Zustaende des Druckers setzen; nicht genannte bleiben auf Standard."""
    registry = er.async_get(hass)
    for tk, (domain, standard, attr) in DRUCKER_TK.items():
        eintrag = registry.async_get_or_create(
            domain, "bambu_lab", f"TESTDRUCKER_{tk}", translation_key=tk
        )
        if tk in werte or hass.states.get(eintrag.entity_id) is None:
            hass.states.async_set(
                eintrag.entity_id, str(werte.get(tk, standard)), dict(attr)
            )


async def _mit_drucker(hass: HomeAssistant, aioclient_mock, **werte):
    """Saeule einrichten, Drucker danebenstellen, Antworten vorbereiten."""
    _drucker_anlegen(hass)
    _drucker_setzen(hass, **werte)
    entry = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    return entry


async def _drucker_melden(hass: HomeAssistant, **werte: str) -> None:
    _drucker_setzen(hass, **werte)
    await hass.async_block_till_done()


async def test_drucker_fehlt_ohne_drucker(hass: HomeAssistant, aioclient_mock) -> None:
    """Ohne Bambu-Integration hat der Schalter nur Auto und Manuell."""
    await _setup_saeule(hass, aioclient_mock)
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.attributes["options"] == ["Auto", "Manuell"]
    # und der Sensor behauptet nichts
    assert hass.states.get("sensor.signalsaeule_drucker").state == "unavailable"


async def test_drucker_steht_im_schalter(hass: HomeAssistant, aioclient_mock) -> None:
    """Mit Drucker kommt der vierte Platz dazu."""
    await _mit_drucker(hass, aioclient_mock)
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.attributes["options"] == ["Auto", "Manuell", "Drucker"]


async def test_drucker_selbsttest_und_bild(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Beim Umschalten: Ton, Selbsttest von unten nach oben, dann das Bild."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1.5")
    await _betriebsart(hass, "Drucker")

    assert _postpfade(aioclient_mock)[0] == "/api/piep"
    assert _bilder(aioclient_mock) == [
        {"gruen"}, {"orange"}, {"rot"}, {"hinweis"},   # Selbsttest
        {"gruen"},                                     # und dann: es druckt
    ]
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.state == "Drucker"
    assert st.attributes["lage"] == "druckt"
    assert st.attributes["geraet"] == "manuell"


async def test_drucker_ruht_zeigt_hinweis(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Nichts zu tun: nur die Hinweisleuchte oben."""
    await _mit_drucker(hass, aioclient_mock)
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"


async def test_drucker_heizt_als_welle_nach_oben(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Vorlauf ohne eigenes Zeichen (seit 2.73.0): nur Gruen blinkt langsam."""
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="heatbed_preheating")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "2000"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "heizt"


async def test_drucker_kuehlt_als_welle_nach_unten(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Der Nachlauf am Ende: alle vier blinken weiter (Max, 26.12.2026)."""
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="cooling", print_progress="100")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "600", "orange": "600", "rot": "600", "hinweis": "600"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "endspurt"


async def test_drucker_vermisst_im_wechsel(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Die Schritte des Vorlaufs, die Max einzeln sehen will: Gruen blinkt langsam, die Orangen sagen den Schritt."""
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="auto_bed_leveling")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "2000", "orange": "2000", "hinweis": "2000"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "bett"

    for stufe, lage, bild in (
        ("changing_filament", "filament", {"gruen": "2000", "orange": "1"}),
        ("calibrating_extrusion_flow", "fluss", {"gruen": "2000", "orange": "2000"}),
        ("cleaning_nozzle_tip", "duese", {"gruen": "2000", "hinweis": "400"}),
        ("sweeping_xy_mech_mode", "vibration", {"gruen": "2000", "orange": "400", "hinweis": "400:200"}),
        ("print_calibration_lines", "linie", {"gruen": "1", "orange": "1500:0:150"}),
        ("homing_toolhead", "vermisst", {"gruen": "2000"}),
    ):
        ab = len(_postpfade(aioclient_mock))
        await _drucker_melden(hass, print_status="running", stage=stufe)
        assert hass.states.get("sensor.signalsaeule_drucker").state == lage, stufe
        assert _takte(aioclient_mock, ab)[-1] == bild, stufe


async def test_drucker_material_blinkt_schnell(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Filament laden: Gruen blinkt langsam, Orange steht."""
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="filament_loading")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "2000", "orange": "1"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "filament"


async def test_drucker_unbekannter_schritt_bleibt_orange(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Sagt `stage` nichts Naeheres, bleibt es beim Grundbild des Vorlaufs."""
    await _mit_drucker(hass, aioclient_mock, print_status="prepare",
                       stage="preparing_the_print")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "2000"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruestet"


async def test_drucker_restzeit_in_stunden(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Die Restzeit kommt in Stunden - und der Endspurt braucht Prozent UND Minuten.

    Max, 26.12.2026: nicht nach Minuten allein (ein Fuenf-Minuten-Druck wuerde sofort blinken) und nicht nach
    Prozent allein (ein langer Druck blinkte eine halbe Stunde).
    """
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="printing", remaining_time="0.5")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "1"}
    assert hass.states.get("sensor.signalsaeule_drucker").attributes["rest_min"] == 30

    # Drei Minuten uebrig, aber erst am Anfang (kurzer Druck): kein Endspurt
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="20", remaining_time="0.05")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"

    # 98 %, aber noch eine halbe Stunde (langer Druck): der volle Balken, kein Blinken
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="98", remaining_time="0.5")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1", "orange": "1", "rot": "1", "hinweis": "1"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"

    # 98 % und drei Minuten: alle vier blinken
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="98", remaining_time="0.05")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "600", "orange": "600", "rot": "600", "hinweis": "600"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "endspurt"


async def test_drucker_fertig_wartet_auf_abholung(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Fertig: das Licht laeuft von unten nach oben - bis die Tuer aufgeht, ohne Zeitgrenze."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    await _betriebsart(hass, "Drucker")

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1200:0:300", "orange": "1200:900:300", "rot": "1200:600:300", "hinweis": "1200:300:300"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "fertig"

    # Auch nach Stunden laeuft es noch (bis 2.72.0 war nach einer Viertelstunde Schluss)
    await _weiter(hass, 3 * 3600)
    await _drucker_melden(hass, print_status="finish", stage="idle", print_progress="100")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "fertig"

    # Tuer auf heisst: gesehen und geholt
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle", door_open="on")
    assert _bilder(aioclient_mock, ab)[-1] == {"hinweis"}
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "ruht" and st.attributes["abgeholt"] is True


async def test_drucker_balken_waechst_mit_dem_fortschritt(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Im Druck sind die vier Lampen ein Balken: Orange ab 30 %, Rot ab 60 %, die obere Orange ab 90 %."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       print_progress="5", remaining_time="2")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"gruen"}
    for prozent, bild in ((29, None), (30, {"gruen", "orange"}), (59, None),
                          (60, {"gruen", "orange", "rot"}), (89, None),
                          (90, {"gruen", "orange", "rot", "hinweis"})):
        ab = len(_postpfade(aioclient_mock))
        await _drucker_melden(hass, print_status="running", stage="printing",
                              print_progress=str(prozent), remaining_time="2")
        if bild is None:
            assert not _bilder(aioclient_mock, ab), f"bei {prozent} % darf sich nichts aendern"
        else:
            assert _bilder(aioclient_mock, ab)[-1] == bild, prozent
        assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"


async def test_drucker_abbruch_blinkt_rot_und_steht_dann(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Abbruch: nur Rot blinkt 60 s, dann steht es - bis die Tuer aufgeht."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       print_progress="40", remaining_time="1")
    await _betriebsart(hass, "Drucker")

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="failed", stage="idle")
    assert _takte(aioclient_mock, ab)[-1] == {"rot": "500"}

    ab = len(_postpfade(aioclient_mock))
    await _weiter(hass, 65)
    assert _takte(aioclient_mock, ab)[-1] == {"rot": "1"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "fehler"

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="failed", stage="idle", door_open="on")
    assert _bilder(aioclient_mock, ab)[-1] == {"hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"


async def test_drucker_kalibrierung_ohne_druck(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Eine Kalibrierung vom Drucker aus (Drucktyp "system"): eigenes Bild, und danach nichts zum Abholen."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", print_type="system",
                       stage="auto_bed_leveling")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"rot": "600:0:120", "orange": "1200", "hinweis": "1200:600"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "kalibrierung"

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", print_type="system", stage="idle")
    assert _bilder(aioclient_mock, ab)[-1] == {"hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"


async def test_drucker_gibt_keinen_ton(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Jeder Arbeitsschritt hat sein Licht - gehoert wird nichts.

    Max will kein akustisches Signal mehr, auch nicht tagsueber und auch
    nicht beim fertigen Teil (20.11.2026). Der einzige Ton bleibt der
    Quittungston beim Umschalten auf die Betriebsart - das ist eine
    Bedienung, keine Meldung des Druckers.
    """
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    await _betriebsart(hass, "Drucker")
    assert _postpfade(aioclient_mock)[0] == "/api/piep", "die Quittung bleibt"

    ab = len(_postpfade(aioclient_mock))
    for werte in (
        {"print_status": "finish", "stage": "idle"},
        {"print_status": "running", "stage": "printing", "door_open": "on"},
        {"print_status": "pause", "stage": "paused_nozzle_clog", "door_open": "off"},
        {"print_status": "pause", "stage": "paused_filament_runout"},
        {"print_status": "offline", "stage": "offline", "online": "off"},
    ):
        await _drucker_melden(hass, **werte)
    assert "/api/piep" not in _postpfade(aioclient_mock)[ab:]
    # ... und die Blitz-Warnleuchte ruehrt die Betriebsart ohnehin nie an
    assert not [p for p in _postpfade(aioclient_mock) if p.startswith("/api/relais/")]


async def test_drucker_pause_von_hand(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Selbst angehalten: orange und Hinweis, kein Alarm."""
    await _mit_drucker(hass, aioclient_mock, print_status="pause", stage="paused_user")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"orange", "hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "pause"


async def test_drucker_eingriff_bei_filamentende(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Material fehlt: wie die Pause, aber oben blinkt es - "komm jetzt"."""
    await _mit_drucker(hass, aioclient_mock, print_status="pause",
                       stage="paused_filament_runout")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"orange": "1", "hinweis": "600"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "eingriff"
    # Der Unterschied zur Pause ist allein der Takt oben, nicht die Farbe:
    # "es wartet etwas" gegen "komm jetzt".
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="pause", stage="paused_user")
    assert _takte(aioclient_mock, ab)[-1] == {"orange": "1", "hinweis": "1"}


async def test_drucker_fehler_bei_duesenproblem(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Ein Maschinenproblem ist rot, nicht orange."""
    await _mit_drucker(hass, aioclient_mock, print_status="pause",
                       stage="paused_nozzle_clog")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"rot": "500"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "fehler"
    # Die Blitz-Warnleuchte bleibt aus - die gehoert zum Alarm, nicht zum Druck
    assert not [p for p in _postpfade(aioclient_mock) if p.startswith("/api/relais/")]


async def test_drucker_hms_macht_kein_bild(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """HMS-Meldungen stehen im Attribut, aber nicht auf der Saeule.

    Der Drucker meldet darunter auch Bagatellen; eine Signalsaeule, die davon
    rot wird, ist nach einer Woche Tapete.
    """
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1", hms_errors="on")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"gruen"}
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "druckt" and st.attributes["hms"] is True


async def test_drucker_aus_ist_kein_alarm(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Ein ausgeschalteter Drucker ruht - er ist keine Stoerung."""
    await _mit_drucker(hass, aioclient_mock, print_status="offline", online="off")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"


async def test_drucker_verschwindet_mitten_im_druck(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Weg, waehrend ein Druck lief: rot und Hinweis - keine Auskunft."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    await _betriebsart(hass, "Drucker")

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="offline", stage="offline", online="off")
    assert _takte(aioclient_mock)[-1] == {"rot": "1500", "hinweis": "1500:750"}
    assert _bilder(aioclient_mock, ab)[-1] == {"rot", "hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "weg"


async def test_drucker_endet_bei_status_von_hand(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Wer selbst einen Status waehlt, will selbst stellen."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="alarm"))
    await _betriebsart(hass, "Drucker")

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Alarm"},
        blocking=True,
    )
    await hass.async_block_till_done()

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle")
    assert _bilder(aioclient_mock, ab) == []       # kein Bild mehr
    assert hass.states.get("select.signalsaeule_betriebsart").state != "Drucker"
    # Der Sensor gilt weiter: er sagt, wie es dem Drucker geht, nicht der Saeule
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "fertig" and st.attributes["saeule_zeigt_drucker"] is False


async def test_drucker_endet_bei_alles_aus(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """"Alles aus" heisst alles aus - auch diese Betriebsart."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    aioclient_mock.post(f"{SAEULE_URL}/api/alarm/stop", json=saeule_state(modus="manuell"))
    await _betriebsart(hass, "Drucker")

    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.signalsaeule_alles_aus"}, blocking=True,
    )
    await hass.async_block_till_done()

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle")
    assert _bilder(aioclient_mock, ab) == []


async def test_drucker_und_ampel_schliessen_sich_aus(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen, schneller_selbsttest
) -> None:
    """Zwei Betriebsarten, eine Saeule: der Wechsel beendet die andere."""
    await _setup_garage(hass, aioclient_mock)
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.attributes["options"] == ["Auto", "Manuell", "Ampel", "Drucker"]

    await _betriebsart(hass, "Ampel")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"
    await _betriebsart(hass, "Drucker")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Drucker"

    # Ein Wort aus der Garage schreibt jetzt kein Bild mehr
    ab = len(_postpfade(aioclient_mock))
    _garage_melden(hass, hass.config_entries.async_entries(DOMAIN)[0], auto_drin=False)
    await hass.async_block_till_done()
    assert {"gruen"} not in _bilder(aioclient_mock, ab)[1:]


async def test_drucker_sensor_hat_die_einzelheiten(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Ein Sensor statt siebzig: Lage plus alles, was dazugehoert."""
    await _mit_drucker(
        hass, aioclient_mock, print_status="running", stage="printing",
        remaining_time="0.25", print_progress="76", current_layer="226",
        total_layers="465", subtask_name="Gehaeuse", humidity_index="5",
    )
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "druckt"
    assert st.attributes["aufgabe"] == "Gehaeuse"
    assert st.attributes["fortschritt"] == 76
    assert st.attributes["rest_min"] == 15
    assert st.attributes["schicht"] == "226/465"
    assert st.attributes["filament"] == "Generic PETG"
    assert st.attributes["filament_feucht"] is True
    assert st.attributes["saeule_zeigt_drucker"] is False


async def test_drucker_nachlauf_ist_kuehlen(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Am Ende eines Drucks reinigt der Drucker die Kammerluft und kuehlt.

    Am 20.11.2026 am laufenden Druck gesehen: bei 465/465 Schichten und Restzeit null steht `stage` auf
    `purifying_chamber_air`. Seit 2.73.0 blinken dabei alle vier weiter wie im Endspurt (Max, 26.12.2026) -
    am Anfang eines Drucks dagegen ist Kuehlen nur Vorlauf.
    """
    await _mit_drucker(hass, aioclient_mock, print_status="running",
                       stage="purifying_chamber_air", print_progress="100",
                       remaining_time="0.0", current_layer="465", total_layers="465")
    await _betriebsart(hass, "Drucker")
    assert _takte(aioclient_mock)[-1] == {"gruen": "600", "orange": "600", "rot": "600", "hinweis": "600"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "endspurt"

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="cooling_chamber", print_progress="0")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "2000"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "kuehlt"


async def test_drucker_echter_druck_von_anfang_bis_abholen(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Der Verlauf eines echten Drucks, Schritt fuer Schritt.

    Die Werte sind am 20.11.2026 am P2S mitgeschrieben worden: 82 % mitten
    im Druck, dann die Nachlaufphase bei 100 %, dann `finish`.
    """
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       print_progress="82", remaining_time="0.416666666666667")
    await _betriebsart(hass, "Drucker")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"
    assert _bilder(aioclient_mock)[-1] == {"gruen", "orange", "rot"}

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="purifying_chamber_air",
                          print_progress="100", remaining_time="0.0")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "endspurt"
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "600", "orange": "600", "rot": "600", "hinweis": "600"}

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle",
                          print_progress="100", remaining_time="0.0")
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "fertig" and st.attributes["abgeholt"] is False
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1200:0:300", "orange": "1200:900:300", "rot": "1200:600:300", "hinweis": "1200:300:300"}

    # Und so ging es weiter: zwischen zwei Abfragen stand die Gehaeusetuer
    # offen - Max hatte das Teil geholt. Mehr braucht die Saeule nicht.
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle", door_open="on")
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "ruht" and st.attributes["abgeholt"] is True
    assert _bilder(aioclient_mock, ab)[-1] == {"hinweis"}


async def test_drucker_tuer_offen_beim_drucken(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Tuer auf, waehrend gedruckt wird: gruen bleibt, rot blinkt hektisch."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       print_progress="40", remaining_time="1.5")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"gruen", "orange"}

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="40", remaining_time="1.5", door_open="on")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1", "rot": "300"}
    st = hass.states.get("sensor.signalsaeule_drucker")
    assert st.state == "tuer" and st.attributes["tuer_offen"] is True

    # Tuer zu: weiter wie vorher
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="40", remaining_time="1.5", door_open="off")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1", "orange": "1"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"

    # Und noch einmal auf: dasselbe Bild wieder
    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing",
                          print_progress="40", remaining_time="1.5", door_open="on")
    assert _takte(aioclient_mock, ab)[-1] == {"gruen": "1", "rot": "300"}


async def test_drucker_tuer_offen_ohne_druck_ist_still(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Steht der Drucker, ist eine offene Tuer kein Signal wert."""
    await _mit_drucker(hass, aioclient_mock, door_open="on")
    await _betriebsart(hass, "Drucker")
    assert _bilder(aioclient_mock)[-1] == {"hinweis"}
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"

    ab = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, door_open="off")
    await _drucker_melden(hass, door_open="on")
    assert _bilder(aioclient_mock, ab)[-1:] in ([], [{"hinweis"}])
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"


async def test_drucker_jedes_bild_ist_eindeutig() -> None:
    """Jede Lage hat ein Bild, und keine zwei sehen gleich aus - ausser dem Grundbild des Vorlaufs.

    Seit 2.73.0 teilen sich die Schritte ohne eigenes Zeichen (ruesten, heizen, antasten, Material, kuehlen)
    ein Bild: Gruen blinkt langsam. Alles andere gibt es nur einmal.
    """
    from custom_components.ha_wecker.drucker import DRUCKER_BILD, GRUND, LAGE_ALLE

    assert set(DRUCKER_BILD) == set(LAGE_ALLE), "jede Lage braucht ihr Bild"
    gesehen: dict[frozenset, str] = {}
    for lage, bild in DRUCKER_BILD.items():
        assert bild, f"{lage} waere dunkel"
        if bild == GRUND:
            continue
        schluessel = frozenset(bild.items())
        assert schluessel not in gesehen, f"{lage} sieht aus wie {gesehen.get(schluessel)}"
        gesehen[schluessel] = lage


# ---------------------------------------------------------------------------
# Werktags: die Morgenphase nach dem Beenden (morgen.py)
# ---------------------------------------------------------------------------
#
# Max, 30.11.2026: nach dem Beenden bleibt das Licht gedimmt an, die Saeule
# steht auf der Garagenampel und der Taster haelt das Licht. Ein kurzer Druck
# laesst es noch eine Minute brennen; faehrt das Auto aus der Garage, gehen
# zehn Sekunden spaeter Licht und Saeule aus.

TASTER_OPTIONEN = {
    "hauptlicht": "light.decke",
    "taster_modus": "input_select.taster",
    "taster_event": "event.taster",
}


async def _werktag(hass: HomeAssistant, freezer) -> None:
    await _berlin(hass, freezer, "2026-11-18 05:00:00")       # Mittwoch


@pytest.fixture
def ampel_sofort():
    """Die Ampel ohne Eroeffnung und ohne Zwischenphasen.

    Unter der eingefrorenen Uhr kaeme ein `asyncio.sleep` nie zurueck - die
    Schleife misst ihre Zeit mit derselben Uhr. Fuer die Morgenphase zaehlt
    nur, dass die Ampel steht, nicht wie sie hinfaehrt (siehe test_ampel_*).
    """
    from unittest.mock import patch

    from custom_components.ha_wecker import ampel as ampel_modul

    with patch.object(ampel_modul, "AMPEL_START", ()), \
         patch.object(ampel_modul, "AMPEL_GELB_MS", 0), \
         patch.object(ampel_modul, "AMPEL_ROT_GELB_MS", 0):
        yield


def _taster_druecken(hass: HomeAssistant, art: str = "single_push") -> None:
    """Die Shelly-Integration meldet einen Druck als neuen Zustand der event-Entitaet."""
    from homeassistant.util import dt as dt_util

    hass.states.async_set(
        "event.taster",
        dt_util.utcnow().isoformat(),
        {"event_type": art, "event_types": ["single_push", "long_push", "double_push"]},
    )


def _tasterrufe(calls) -> list[str]:
    return [c.data.get("option") for c in calls]


async def _morgen_bis_zum_beenden(hass: HomeAssistant, freezer, aioclient_mock, mit_garage=True, auto_drin=True):
    """Werktag, Saeule (und Garage), Probelauf bis zum Beenden des Weckrufs."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _werktag(hass, freezer)
    an = async_mock_service(hass, "light", "turn_on")
    aus = async_mock_service(hass, "light", "turn_off")
    taster = async_mock_service(hass, "input_select", "select_option")
    garage = await _setup_garage(hass, aioclient_mock, garage_state(auto_drin=auto_drin)) if mit_garage else None
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="ruhe"))
    entry = await _setup(hass, options=TASTER_OPTIONEN)

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["block"] == "Werktags"
    # Es klingelt (Licht auf 100 %), 30 s spaeter gilt der Weckruf als beendet
    await _vorspulen(hass, freezer, "2026-11-18 05:01:01")
    assert _lichtrufe(an)[-1] == ("turn_on", 100, 20)
    await _vorspulen(hass, freezer, "2026-11-18 05:01:31")
    return entry, garage, an, aus, taster


async def test_werktags_beenden_dimmt_und_stellt_die_ampel(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Nach dem Beenden: Licht auf 50 % und an, Saeule auf der Ampel, Taster haelt."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)

    assert _lichtrufe(an)[-1] == ("turn_on", 50, 10)
    assert not aus, "das Licht bleibt an"
    assert _tasterrufe(taster) == ["halten"]
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"
    assert hass.states.get("sensor.signalsaeule_anzeige").state == "Ampel", "nicht 'Manuell'"
    assert "/api/piep" not in _postpfade(aioclient_mock), "morgens kein Quittungston"
    assert {"rot"} in _bilder(aioclient_mock), "das Auto steht drin: rot"

    morgen = hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]
    assert morgen["aktiv"] is True and morgen["auto_war_drin"] is True

    # Der Lauf selbst ist durch, die Morgenphase bleibt
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["laeuft"] is False and zustand["morgen"]["aktiv"] is True
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"


async def test_werktags_taster_laesst_das_licht_noch_eine_minute(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Kurzer Druck: Licht bleibt 60 s, dann aus und der Taster gehoert wieder dem Licht."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")

    _taster_druecken(hass)
    await hass.async_block_till_done()
    assert not aus
    morgen = hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]
    assert morgen["taster_um"] and morgen["licht_aus_um"]

    # Ein zweiter Druck aendert nichts am Timer
    await _vorspulen(hass, freezer, "2026-11-18 05:02:30")
    _taster_druecken(hass)
    await hass.async_block_till_done()
    assert not aus

    await _vorspulen(hass, freezer, "2026-11-18 05:03:01")
    assert len(aus) == 1, "nach einer Minute geht das Licht aus"
    assert _tasterrufe(taster) == ["halten", "normal"]
    # Die Saeule bleibt auf der Ampel, bis das Auto draussen ist
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["aktiv"] is True


async def test_werktags_ausfahrt_macht_alles_aus(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Das Auto faehrt raus: zehn Sekunden spaeter Licht aus, Saeule auf Auto, Taster frei."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")

    vorher = len(_postpfade(aioclient_mock))
    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    assert not aus, "erst nach zehn Sekunden"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["ausfahrt_um"]

    await _vorspulen(hass, freezer, "2026-11-18 05:02:11")
    assert len(aus) == 1
    assert _tasterrufe(taster) == ["halten", "normal"]
    # Die Saeule verlaesst die Ampel und steht auf Auto/Ruhe - nicht die Steckdose
    status = [p for p in _postpfade(aioclient_mock)[vorher:] if p.startswith("/api/status")]
    assert status == ["/api/status?status=ruhe"]
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    morgen = hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]
    assert morgen["aktiv"] is False and morgen["ende_grund"] == "Ausfahrt"


async def test_werktags_taster_dann_ausfahrt(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Erst der Taster (Licht aus), dann die Ausfahrt (Saeule aus) - Max' Alltag."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    _taster_druecken(hass)
    await hass.async_block_till_done()
    await _vorspulen(hass, freezer, "2026-11-18 05:03:01")
    assert len(aus) == 1
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    _garage_melden(hass, garage, ampel="frei", auto_drin=False)
    await hass.async_block_till_done()
    await _vorspulen(hass, freezer, "2026-11-18 05:10:00")
    assert len(aus) == 2       # noch einmal aus - schadet nicht, sichert ab
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["aktiv"] is False


async def test_werktags_ohne_auto_beendet_der_taster_alles(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Steht kein Auto drin, kommt keine Ausfahrt - dann beendet der Taster alles."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(
        hass, freezer, aioclient_mock, auto_drin=False
    )
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["auto_war_drin"] is False

    _taster_druecken(hass)
    await hass.async_block_till_done()
    await _vorspulen(hass, freezer, "2026-11-18 05:03:01")
    assert len(aus) == 1
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["aktiv"] is False


async def test_werktags_ohne_garage_laeuft_die_phase_trotzdem(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Ohne Garage gibt es keine Ampel - aber Licht, Taster und Phase laufen."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(
        hass, freezer, aioclient_mock, mit_garage=False
    )
    assert _lichtrufe(an)[-1] == ("turn_on", 50, 10)
    assert _tasterrufe(taster) == ["halten"]
    protokoll = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    assert any(e["was"] == "Signalsaeule" and e["ergebnis"] == "fehler" for e in protokoll)
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["aktiv"] is True


async def test_werktags_spaetestens_nach_vier_stunden_ist_schluss(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Kommt weder Taster noch Ausfahrt, raeumt die Zeit auf."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 09:01:35")
    assert len(aus) == 1
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    morgen = hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]
    assert morgen["aktiv"] is False and morgen["ende_grund"] == "Zeit um"


async def test_abbruch_beendet_die_morgenphase(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Der Knopf "Ablauf abbrechen" raeumt auch die Morgenphase ab - samt Ampel."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_ablauf_abbrechen"}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(aus) == 1
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    assert _tasterrufe(taster)[-1] == "normal"
    assert hass.states.get("switch.ha_wecker_weckablauf").attributes["morgen"]["aktiv"] is False


async def test_ablauf_prueft_taster_und_betriebsart() -> None:
    """Unsinn bei "taster" und "betriebsart" wird beim Speichern abgelehnt."""
    from custom_components.ha_wecker.ablauf import STANDARD_ABLAUF, ablauf_lesen

    def lesen(schritt: str):
        return ablauf_lesen('{"bloecke": [{"schritte": [' + schritt + ']}]}')

    daten, fehler = lesen('{"zeit": 0, "taster": {"modus": "irgendwas"}}')
    assert daten is STANDARD_ABLAUF and "taster" in fehler
    daten, fehler = lesen('{"zeit": 0, "saeule": {"betriebsart": "disco"}}')
    assert daten is STANDARD_ABLAUF and "betriebsart" in fehler
    daten, fehler = lesen('{"zeit": 0, "morgen": {}}')
    assert fehler is None
    daten, fehler = lesen('{"zeit": 0, "taster": {"modus": "halten"}, "saeule": {"betriebsart": "ampel"}}')
    assert fehler is None


# ---------------------------------------------------------------------------
# Drucker: die Saeule kommt von selbst, wenn ein Druck anfaengt
# ---------------------------------------------------------------------------


async def test_drucker_kommt_von_selbst_mit_blitz(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Ein Druck faengt an: kein Ton, alle Stufen einmal kurz an, dann das Bild."""
    from unittest.mock import patch

    from custom_components.ha_wecker import drucker as drucker_modul

    await _mit_drucker(hass, aioclient_mock)          # idle, Saeule auf Auto/Ruhe
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"

    with patch.object(drucker_modul, "DRUCKER_BLITZ_MS", 1):
        await _drucker_melden(hass, print_status="running", stage="printing", remaining_time="1.5")
        await hass.async_block_till_done()

    pfade = _postpfade(aioclient_mock)
    assert "/api/piep" not in pfade, "von selbst gibt es keinen Quittungston"
    assert _bilder(aioclient_mock) == [
        {"gruen", "orange", "rot", "hinweis"},     # der Blitz
        {"gruen"},                                 # es druckt
    ]
    st = hass.states.get("select.signalsaeule_betriebsart")
    assert st.state == "Drucker" and st.attributes["von_selbst"] is True
    assert hass.states.get("sensor.signalsaeule_anzeige").state == "Drucker", "nicht 'Manuell'"


async def test_drucker_geht_von_selbst_wieder(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Teil abgeholt: die Saeule steht wieder auf Auto - nur, wenn sie von selbst kam."""
    from unittest.mock import patch

    from custom_components.ha_wecker import drucker as drucker_modul

    await _mit_drucker(hass, aioclient_mock)
    aioclient_mock.post(f"{SAEULE_URL}/api/status", json=saeule_state(status="ruhe"))
    with patch.object(drucker_modul, "DRUCKER_BLITZ_MS", 1):
        await _drucker_melden(hass, print_status="running", stage="printing", remaining_time="1.5")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Drucker"

    await _drucker_melden(hass, print_status="finish", stage="idle")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "fertig"
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Drucker"

    vorher = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="finish", stage="idle", door_open="on")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"
    assert _postpfade(aioclient_mock)[vorher:] == ["/api/status?status=ruhe"]
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"


async def test_drucker_von_hand_bleibt(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Von Hand gewaehlt, bleibt die Betriebsart auch nach dem Abholen."""
    await _mit_drucker(hass, aioclient_mock, print_status="running", stage="printing",
                       remaining_time="1")
    await _betriebsart(hass, "Drucker")
    assert hass.states.get("select.signalsaeule_betriebsart").attributes["von_selbst"] is False
    await _drucker_melden(hass, print_status="finish", stage="idle")
    await _drucker_melden(hass, print_status="finish", stage="idle", door_open="on")
    assert hass.states.get("sensor.signalsaeule_drucker").state == "ruht"
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Drucker"


async def test_drucker_kommt_nicht_von_selbst_ueber_die_ampel(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen, schneller_selbsttest
) -> None:
    """Steht die Saeule auf der Ampel, stoert ein Druck sie nicht."""
    await _setup_garage(hass, aioclient_mock)
    await _mit_drucker(hass, aioclient_mock)
    await _betriebsart(hass, "Ampel")
    vorher = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing", remaining_time="1.5")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"
    assert _postpfade(aioclient_mock)[vorher:] == []
    # Der Sensor weiss es trotzdem
    assert hass.states.get("sensor.signalsaeule_drucker").state == "druckt"


async def test_drucker_kommt_nicht_von_selbst_im_alarm(
    hass: HomeAssistant, aioclient_mock, schneller_selbsttest
) -> None:
    """Klingelt gerade der Wecker (Status alarm), bleibt der Druck still."""
    await _mit_drucker(hass, aioclient_mock, )
    # Die Saeule steht im Alarm
    hass.data[DOMAIN][
        next(e.entry_id for e in hass.config_entries.async_entries(DOMAIN))
    ].async_set_updated_data(saeule_state(status="alarm", warn=True))
    await hass.async_block_till_done()
    vorher = len(_postpfade(aioclient_mock))
    await _drucker_melden(hass, print_status="running", stage="printing", remaining_time="1.5")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"
    assert _postpfade(aioclient_mock)[vorher:] == []


async def test_werktags_ampel_wird_nachgeholt(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Die Saeule fehlt beim Beenden und kommt spaeter: die Ampel wird nachgeholt.

    Am 1.12.2026 genau so: Strom seit 04:55, erreichbar erst 05:10 - der Schritt
    "betriebsart: ampel" fiel aus, und die Saeule blieb bis zur Ausfahrt dunkel.
    """
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _werktag(hass, freezer)
    async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    async_mock_service(hass, "input_select", "select_option")
    await _setup_garage(hass, aioclient_mock, garage_state(auto_drin=True))
    await _setup(hass, options=TASTER_OPTIONEN)

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_probelauf"}, blocking=True
    )
    await hass.async_block_till_done()
    await _vorspulen(hass, freezer, "2026-11-18 05:01:01")
    await _vorspulen(hass, freezer, "2026-11-18 05:01:31")
    zustand = hass.states.get("switch.ha_wecker_weckablauf").attributes
    assert zustand["morgen"]["aktiv"] is True
    assert any(e["was"] == "Signalsaeule" and e["ergebnis"] == "uebersprungen"
               for e in zustand["protokoll"])

    # Jetzt kommt die Saeule ins Netz
    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"
    assert {"rot"} in _bilder(aioclient_mock)
    assert "/api/piep" not in _postpfade(aioclient_mock)
    protokoll = hass.states.get("switch.ha_wecker_weckablauf").attributes["protokoll"]
    assert any("nachgeholt" in e["text"] for e in protokoll)


async def test_werktags_ampel_von_hand_verlassen_bleibt(
    hass: HomeAssistant, aioclient_mock, freezer, ampel_sofort
) -> None:
    """Wer die Ampel in der Morgenphase von Hand verlaesst, bekommt sie nicht zurueck."""
    entry, garage, an, aus, taster = await _morgen_bis_zum_beenden(hass, freezer, aioclient_mock)
    await _vorspulen(hass, freezer, "2026-11-18 05:02:00")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Ampel"

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.signalsaeule_status", "option": "Ruhe"}, blocking=True,
    )
    await hass.async_block_till_done()
    await _vorspulen(hass, freezer, "2026-11-18 05:03:00")
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"


async def test_anmeldung_weckt_den_wartenden_eintrag(hass: HomeAssistant, aioclient_mock) -> None:
    """Meldet sich die Saeule an, waehrend ihr Eintrag noch wartet, wird er sofort geladen."""
    from homeassistant.config_entries import ConfigEntryState

    # Beim Start von Home Assistant ist die Saeule ohne Strom
    aioclient_mock.get(f"{SAEULE_URL}/api/state", exc=TimeoutError())
    entry = MockConfigEntry(
        domain=DOMAIN, title="Signalsaeule", unique_id="34:85:18:aa:bb:cc",
        data={"typ": "saeule", "name": "Signalsaeule", "host": "192.168.1.70"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    # Sie bekommt Strom und meldet sich selbst an - wie es die Firmware tut
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SAEULE_URL}/api/state", json=saeule_state())
    ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"next_step_id": "saeule"}
    )
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"name": "Signalsaeule", "host": "192.168.1.70"}
    )
    assert ergebnis["type"] == "abort" and ergebnis["reason"] == "already_configured"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("select.signalsaeule_betriebsart").state == "Auto"


# ---------------------------------------------------------------------------
# Blinken von Hand: je Lampe ein Schalter "blinkt" und ein Blinktakt (2.19.0)
# ---------------------------------------------------------------------------
#
# Max, 1.12.2026: "jede LED einzeln blinken lassen ... alle vier plus den Ton
# Blinktakt einzeln und auch, dass rot und gruen blinken soll".


def _stand(modus="manuell", ton_takt=None, **lampen):
    """Ein Zustand der Saeule mit gestellten Lampen.

    `gruen=0` heisst dauerhaft an, `rot=1000` blinkt mit dieser Periode. Mit
    `ton_takt` meldet der Ton `takt_ms` - so tut es die Firmware ab 1.25.0.
    """
    stand = saeule_state(modus=modus)
    for r in stand["relais"]:
        if r["farbe"] in lampen:
            takt = lampen[r["farbe"]]
            r["an"] = r["live"] = True
            r["muster"] = "takt" if takt else "dauer"
            if takt:
                r["takt_ms"] = takt
                r["versatz_ms"] = 0
        if r["rolle"] == "ton" and ton_takt is not None:
            r["takt_ms"] = ton_takt
            r["an"] = bool(ton_takt)
    return stand


async def _schalte(hass: HomeAssistant, entitaet: str, an: bool = True) -> None:
    await hass.services.async_call(
        "switch", "turn_on" if an else "turn_off", {"entity_id": entitaet}, blocking=True
    )
    await hass.async_block_till_done()


async def test_blinken_schalter_und_takt_sind_da(hass: HomeAssistant, aioclient_mock) -> None:
    """Je Stufe und fuer den Ton: ein Schalter "blinkt" und eine Zahl "Blinktakt"."""
    await _setup_saeule(hass, aioclient_mock)
    for name in ("gruen", "orange", "rot", "hinweis", "ton"):
        assert hass.states.get(f"switch.signalsaeule_{name}_blinkt").state == "off"
        takt = hass.states.get(f"number.signalsaeule_{name}_blinktakt")
        assert takt.state == "1000.0" and takt.attributes["unit_of_measurement"] == "ms"
    # Die Warnleuchte blitzt selbst - sie bekommt keinen Takt
    assert hass.states.get("switch.signalsaeule_warnleuchte_blinkt") is None


async def test_blinken_eine_lampe_aus_auto(hass: HomeAssistant, aioclient_mock) -> None:
    """Rot soll blinken: das Bild von Auto bleibt (gruen), rot kommt im Takt dazu."""
    await _setup_saeule(hass, aioclient_mock)          # Auto, Ruhe: gruen brennt
    _saeule_posts(aioclient_mock)
    await _schalte(hass, "switch.signalsaeule_rot_blinkt")
    assert _takte(aioclient_mock)[-1] == {"gruen": "1", "rot": "1000"}


async def test_blinken_zwei_lampen_jede_in_ihrem_takt(hass: HomeAssistant, aioclient_mock) -> None:
    """Rot blinkt schon; gruen dazu mit eigenem Takt - beide stehen im selben Bild."""
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    coordinator = hass.data[DOMAIN][saeule.entry_id]
    coordinator.async_set_updated_data(_stand(rot=1000))
    await hass.async_block_till_done()
    assert hass.states.get("switch.signalsaeule_rot_blinkt").state == "on"
    assert hass.states.get("switch.signalsaeule_gruen_blinkt").state == "off"

    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.signalsaeule_gruen_blinktakt", "value": 400}, blocking=True,
    )
    await _schalte(hass, "switch.signalsaeule_gruen_blinkt")
    assert _takte(aioclient_mock)[-1] == {"gruen": "400", "rot": "1000"}


async def test_blinktakt_aendern_gilt_sofort(hass: HomeAssistant, aioclient_mock) -> None:
    """Wer den Takt aendert, waehrend die Lampe blinkt, sieht ihn sofort."""
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    coordinator = hass.data[DOMAIN][saeule.entry_id]
    coordinator.async_set_updated_data(_stand(rot=1000, gruen=0))
    await hass.async_block_till_done()

    vorher = len(_postpfade(aioclient_mock))
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.signalsaeule_rot_blinktakt", "value": 300}, blocking=True,
    )
    await hass.async_block_till_done()
    assert _takte(aioclient_mock, vorher) == [{"gruen": "1", "rot": "300"}]

    # Blinkt die Lampe nicht, geht auch kein Befehl ans Geraet
    vorher = len(_postpfade(aioclient_mock))
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.signalsaeule_orange_blinktakt", "value": 700}, blocking=True,
    )
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[vorher:] == []
    assert hass.states.get("number.signalsaeule_orange_blinktakt").state == "700.0"


async def test_blinken_aus_heisst_aus(hass: HomeAssistant, aioclient_mock) -> None:
    """Blinken beenden macht die Lampe aus - die anderen behalten ihr Bild."""
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    coordinator = hass.data[DOMAIN][saeule.entry_id]
    coordinator.async_set_updated_data(_stand(rot=1000, gruen=0, orange=600))
    await hass.async_block_till_done()
    await _schalte(hass, "switch.signalsaeule_rot_blinkt", an=False)
    assert _takte(aioclient_mock)[-1] == {"gruen": "1", "orange": "600"}


async def test_blinken_beendet_die_ampel(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Wer eine Lampe blinken laesst, stellt selbst - die Ampel endet."""
    await _setup_garage(hass, aioclient_mock)
    saeule = await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")
    await _schalte(hass, "switch.signalsaeule_hinweis_blinkt")
    assert hass.data[DOMAIN][saeule.entry_id].ampel.aktiv is False


async def test_ton_im_takt_braucht_die_neue_firmware(hass: HomeAssistant, aioclient_mock) -> None:
    """Eine Saeule vor 1.25.0 meldet keinen Takt am Ton - dann gibt es eine klare Absage."""
    from homeassistant.exceptions import HomeAssistantError

    await _setup_saeule(hass, aioclient_mock)
    _saeule_posts(aioclient_mock)
    vorher = len(_postpfade(aioclient_mock))
    with pytest.raises(HomeAssistantError, match="1.25.0"):
        await _schalte(hass, "switch.signalsaeule_ton_blinkt")
    assert _postpfade(aioclient_mock)[vorher:] == []


async def test_ton_im_takt(hass: HomeAssistant, aioclient_mock) -> None:
    """Mit Firmware 1.25.0: der Ton piept im eigenen Takt, die Betriebsart bleibt."""
    saeule = await _setup_saeule(hass, aioclient_mock, _stand(modus="auto", ton_takt=0))
    _saeule_posts(aioclient_mock)
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.signalsaeule_ton_blinktakt", "value": 800}, blocking=True,
    )
    await _schalte(hass, "switch.signalsaeule_ton_blinkt")
    assert _postpfade(aioclient_mock)[-1] == "/api/relais/6?an=1&blinken=800"

    coordinator = hass.data[DOMAIN][saeule.entry_id]
    coordinator.async_set_updated_data(_stand(modus="auto", ton_takt=800))
    await hass.async_block_till_done()
    assert hass.states.get("switch.signalsaeule_ton_blinkt").state == "on"

    await _schalte(hass, "switch.signalsaeule_ton_blinkt", an=False)
    assert _postpfade(aioclient_mock)[-1] == "/api/relais/6?an=0"


# ---------------------------------------------------------------------------
# Not-Halt an der Saeule (Firmware 1.26.0, Integration 2.20.0)
# ---------------------------------------------------------------------------
#
# Max, 2.12.2026: die Warnleuchte fliegt raus, an ihrem Ausgang haengt die LED
# im Not-Halt-Taster, der Taster selbst an Pin 8. Gedrueckt blinken alle
# Leuchten (das macht die Saeule); sonst laesst sich die LED schalten und
# blinken, und der Zustand des Tasters ist abzufragen.


def _nothalt_stand(gedrueckt=False, led=False, led_takt=0, modus="auto"):
    """Zustand, wie ihn Firmware 1.26.0 meldet: Ausgang 5 ist die LED im Not-Halt."""
    stand = saeule_state(modus=modus)
    for r in stand["relais"]:
        if r["nr"] == 5:
            r.update(name="Not-Halt", rolle="nothalt", farbe="nothalt",
                     an=led, live=led, muster="takt" if led_takt else ("dauer" if led else "aus"),
                     takt_ms=led_takt if led else 0)
        if r["rolle"] == "ton":
            r["takt_ms"] = 0
    stand["version"] = "1.26.0"
    stand["nothalt"] = gedrueckt
    stand["nothalt_pegel"] = 0 if gedrueckt else 1
    return stand


async def test_nothalt_entitaeten(hass: HomeAssistant, aioclient_mock) -> None:
    """Taster als Sensor, LED als Schalter mit Blinken - und keine Warnleuchte mehr."""
    await _setup_saeule(hass, aioclient_mock, _nothalt_stand())
    taster = hass.states.get("binary_sensor.signalsaeule_not_halt")
    assert taster.state == "off" and taster.attributes["device_class"] == "safety"
    assert taster.attributes["pegel"] == 1
    assert hass.states.get("switch.signalsaeule_not_halt_led").state == "off"
    assert hass.states.get("switch.signalsaeule_not_halt_led_blinkt").state == "off"
    assert hass.states.get("number.signalsaeule_not_halt_led_blinktakt").state == "1000.0"
    assert hass.states.get("switch.signalsaeule_warnleuchte") is None


async def test_nothalt_fehlt_bei_alter_firmware(hass: HomeAssistant, aioclient_mock) -> None:
    """Vor 1.26.0 gibt es keinen Taster - dann auch keinen Sensor, und die Warnleuchte bleibt."""
    await _setup_saeule(hass, aioclient_mock)
    assert hass.states.get("binary_sensor.signalsaeule_not_halt") is None
    assert hass.states.get("switch.signalsaeule_warnleuchte") is not None


async def test_nothalt_gedrueckt_kommt_an(hass: HomeAssistant, aioclient_mock) -> None:
    """Der Zustand des Tasters kommt ueber den Ereignisstrom sofort."""
    saeule = await _setup_saeule(hass, aioclient_mock, _nothalt_stand())
    coordinator = hass.data[DOMAIN][saeule.entry_id]
    coordinator.async_set_updated_data(_nothalt_stand(gedrueckt=True))
    await hass.async_block_till_done()
    taster = hass.states.get("binary_sensor.signalsaeule_not_halt")
    assert taster.state == "on" and taster.attributes["pegel"] == 0
    coordinator.async_set_updated_data(_nothalt_stand(gedrueckt=False))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.signalsaeule_not_halt").state == "off"


async def test_nothalt_led_schalten_und_blinken(
    hass: HomeAssistant, aioclient_mock, schnelle_phasen
) -> None:
    """Die LED an, aus und im Takt - und die Betriebsart bleibt dabei, wie sie ist."""
    await _setup_garage(hass, aioclient_mock)
    saeule = await _setup_saeule(hass, aioclient_mock, _nothalt_stand())
    _saeule_posts(aioclient_mock)
    await _betriebsart(hass, "Ampel")
    coordinator = hass.data[DOMAIN][saeule.entry_id]

    await _schalte(hass, "switch.signalsaeule_not_halt_led")
    assert _postpfade(aioclient_mock)[-1] == "/api/relais/5?an=1"

    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.signalsaeule_not_halt_led_blinktakt", "value": 500}, blocking=True,
    )
    coordinator.async_set_updated_data(_nothalt_stand(modus="manuell"))
    await hass.async_block_till_done()
    await _schalte(hass, "switch.signalsaeule_not_halt_led_blinkt")
    assert _postpfade(aioclient_mock)[-1] == "/api/relais/5?an=1&blinken=500"
    assert coordinator.ampel.aktiv is True, "die LED gehoert zu keinem Bild"

    coordinator.async_set_updated_data(_nothalt_stand(led=True, led_takt=500, modus="manuell"))
    await hass.async_block_till_done()
    assert hass.states.get("switch.signalsaeule_not_halt_led_blinkt").state == "on"
    await _schalte(hass, "switch.signalsaeule_not_halt_led_blinkt", an=False)
    assert _postpfade(aioclient_mock)[-1] == "/api/relais/5?an=0"


async def test_warnleuchte_wird_aufgeraeumt(hass: HomeAssistant, aioclient_mock) -> None:
    """Nach dem Firmware-Wechsel verschwindet der Schalter der alten Warnleuchte."""
    saeule = await _setup_saeule(hass, aioclient_mock)          # alte Firmware
    assert hass.states.get("switch.signalsaeule_warnleuchte") is not None

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SAEULE_URL}/api/state", json=_nothalt_stand())
    assert await hass.config_entries.async_reload(saeule.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get("switch.signalsaeule_warnleuchte") is None
    assert hass.states.get("switch.signalsaeule_not_halt_led") is not None


# ---------------------------------------------------------------------------
# Schaltbox: ESP32-S3 mit Hauptschalter, Starttaster und Not-Aus (2.21.0)
# ---------------------------------------------------------------------------

BOX_URL = "http://192.168.1.61"


def box_state(hauptschalter=False, start=False, nothalt=False, leds=None):
    """Zustand, wie ihn die Firmware der Schaltbox meldet. leds: {key: takt_ms} (0 = Dauerlicht)."""
    leds = leds or {}
    werte = {"hauptschalter": hauptschalter, "start": start, "nothalt": nothalt}
    namen = {"hauptschalter": ("Hauptschalter", 1), "start": ("Starttaster", 2), "nothalt": ("Not-Aus", 42)}
    return {
        "name": "Schaltbox", "typ": "box", "version": "1.0.0", "mac": "1C:DB:D4:5B:D2:D4",
        "ip": "192.168.1.61", "rssi": -48, "uptime_s": 120, "events_port": 8081,
        "start_grund": "Einschalten", "starts": 3, "wlan_verbindungen": 1, "wlan_grund": 0,
        "ha_anmeldung": {"ok": True, "text": "192.168.1.61 - Adresse steht"},
        **werte,
        "eingaenge": [
            {"key": k, "name": namen[k][0], "gpio": namen[k][1], "an": v, "pegel": 0 if v else 1,
             "seit_s": 5, "zaehler": 1 if v else 0}
            for k, v in werte.items()
        ],
        "leds": [
            {"key": k, "name": n, "gpio": g, "an": k in leds, "live": k in leds,
             "takt_ms": leds.get(k, 0)}
            for k, n, g in (("start", "LED Starttaster", 41), ("nothalt", "LED Not-Aus", 40))
        ],
    }


async def _setup_box(hass: HomeAssistant, aioclient_mock, state=None) -> MockConfigEntry:
    aioclient_mock.get(f"{BOX_URL}/api/state", json=state or box_state())
    entry = MockConfigEntry(
        domain=DOMAIN, title="Schaltbox", unique_id="1c:db:d4:5b:d2:d4",
        data={"typ": "box", "name": "Schaltbox", "host": "192.168.1.61"},
    )
    entry.add_to_hass(hass)
    with patch_box_events():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def patch_box_events():
    from unittest.mock import patch

    return patch("custom_components.ha_wecker.box.BoxCoordinator.async_start_events")


async def test_box_entitaeten(hass: HomeAssistant, aioclient_mock) -> None:
    """Drei Eingaenge, zwei LEDs mit Blinken und Takt - alles im Ruhezustand aus."""
    await _setup_box(hass, aioclient_mock)
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "off"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"
    nothalt = hass.states.get("binary_sensor.schaltbox_not_aus")
    assert nothalt.state == "off" and nothalt.attributes["device_class"] == "safety"
    assert nothalt.attributes["gpio"] == 42 and nothalt.attributes["pegel"] == 1
    for led in ("start_led", "not_aus_led"):
        assert hass.states.get(f"switch.schaltbox_{led}").state == "off"
        assert hass.states.get(f"switch.schaltbox_{led}_blinkt").state == "off"
        assert hass.states.get(f"number.schaltbox_{led}_blinktakt").state == "1000.0"
    assert hass.states.get("sensor.schaltbox_wlan_signal").state == "-48"
    assert hass.states.get("button.schaltbox_neustart") is not None


async def test_box_eingaenge_kommen_an(hass: HomeAssistant, aioclient_mock) -> None:
    """Jede Aenderung an der Box steht sofort in Home Assistant."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    coordinator.async_set_updated_data(box_state(hauptschalter=True, nothalt=True))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"
    assert hass.states.get("binary_sensor.schaltbox_not_aus").state == "on"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"


async def test_box_led_schalten_und_blinken(hass: HomeAssistant, aioclient_mock) -> None:
    """LED an, im eigenen Takt, Takt im Lauf aendern, aus."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    for key in ("start", "nothalt"):
        aioclient_mock.post(f"{BOX_URL}/api/led/{key}", json=box_state())

    await _schalte(hass, "switch.schaltbox_start_led")
    assert _postpfade(aioclient_mock)[-1] == "/api/led/start?an=1"

    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.schaltbox_not_aus_led_blinktakt", "value": 400}, blocking=True,
    )
    await _schalte(hass, "switch.schaltbox_not_aus_led_blinkt")
    assert _postpfade(aioclient_mock)[-1] == "/api/led/nothalt?an=1&blinken=400"

    coordinator.async_set_updated_data(box_state(leds={"nothalt": 400}))
    await hass.async_block_till_done()
    assert hass.states.get("switch.schaltbox_not_aus_led_blinkt").state == "on"
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.schaltbox_not_aus_led_blinktakt", "value": 900}, blocking=True,
    )
    await hass.async_block_till_done()
    assert _postpfade(aioclient_mock)[-1] == "/api/led/nothalt?an=1&blinken=900"

    await _schalte(hass, "switch.schaltbox_not_aus_led_blinkt", an=False)
    assert _postpfade(aioclient_mock)[-1] == "/api/led/nothalt?an=0"


async def test_box_config_flow_wie_die_box(hass: HomeAssistant, aioclient_mock) -> None:
    """Die Box meldet sich selbst an: Menue -> box -> name und host; ein zweites Mal zieht die Adresse nach."""
    aioclient_mock.get(f"{BOX_URL}/api/state", json=box_state())
    with patch_box_events():
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"next_step_id": "box"}
        )
        assert ergebnis["step_id"] == "box"
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Schaltbox", "host": "192.168.1.61"}
        )
        assert ergebnis["type"] == "create_entry" and ergebnis["data"]["typ"] == "box"
        await hass.async_block_till_done()

        aioclient_mock.get("http://192.168.1.99/api/state", json=box_state())
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"next_step_id": "box"}
        )
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Schaltbox", "host": "192.168.1.99"}
        )
        await hass.async_block_till_done()
    assert ergebnis["type"] == "abort" and ergebnis["reason"] == "already_configured"
    eintrag = hass.config_entries.async_entries(DOMAIN)[0]
    assert eintrag.data["host"] == "192.168.1.99"


async def test_box_ist_keine_garage(hass: HomeAssistant, aioclient_mock) -> None:
    """Der Garagen-Schritt nimmt keine Box an und umgekehrt."""
    aioclient_mock.get(f"{BOX_URL}/api/state", json=box_state())
    ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"next_step_id": "garage"}
    )
    ergebnis = await hass.config_entries.flow.async_configure(
        ergebnis["flow_id"], {"name": "Garage", "host": "192.168.1.61"}
    )
    assert ergebnis["type"] == "form" and ergebnis["errors"] == {"host": "keine_garage"}


async def test_saeule_hinweis_halten(hass: HomeAssistant, aioclient_mock) -> None:
    """"Hinweis halten" legt die Hinweisleuchte ueber das Bild, ohne es zu ersetzen.

    Max, 5.12.2026: die Garage meldet sich an der Saeule, und die Saeule soll
    dabei weiterarbeiten. Also: die Betriebsart bleibt, jedes Bild bekommt die
    Leuchte als Dauerlicht dazu, und beim Ausschalten steht das Bild von vorher.
    """
    await _setup_saeule(hass, aioclient_mock, saeule_state(modus="manuell"))
    _saeule_posts(aioclient_mock)
    saeule = next(o for o in hass.data[DOMAIN].values() if hasattr(o, "hinweis_halten"))
    assert hass.states.get("switch.signalsaeule_hinweis_halten").state == "off"

    await saeule.async_stufen_stellen({"gruen": (0, 0), "hinweis": (200, 0)})
    assert _takte(aioclient_mock)[-1] == {"gruen": "1", "hinweis": "200"}

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.signalsaeule_hinweis_halten"}, blocking=True
    )
    assert hass.states.get("switch.signalsaeule_hinweis_halten").state == "on"
    assert _takte(aioclient_mock)[-1] == {"gruen": "1", "hinweis": "1"}

    # ein neues Bild der Betriebsart: die Leuchte bleibt dabei
    await saeule.async_stufen_stellen({"rot"})
    assert _takte(aioclient_mock)[-1] == {"rot": "1", "hinweis": "1"}

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.signalsaeule_hinweis_halten"}, blocking=True
    )
    assert _takte(aioclient_mock)[-1] == {"rot": "1"}
    assert not [p for p in _postpfade(aioclient_mock) if p.startswith("/api/modus")]


async def test_box_nennt_ihre_hardware(hass: HomeAssistant, aioclient_mock) -> None:
    """Ab Firmware 1.4.1 meldet die Box ihr Board - Geraet und Sensor zeigen es.

    Die Box zog am 5.12.2026 vom ESP32-S3 auf einen Pico W um; mit den Pins
    wechselt die Belegung, darum steht sie als Attribut am Sensor "Hardware".
    """
    from homeassistant.helpers import device_registry as dr

    state = box_state()
    state.update({"board": "Raspberry Pi Pico W", "version": "1.4.1", "start_grund": "Einschalten"})
    entry = await _setup_box(hass, aioclient_mock, state)
    hw = hass.states.get("sensor.schaltbox_hardware")
    assert hw.state == "Raspberry Pi Pico W"
    assert "Not-Aus" in hw.attributes["pins"]
    assert hass.states.get("sensor.schaltbox_firmware").state == "1.4.1"
    assert hass.states.get("sensor.schaltbox_letzter_start").state == "Einschalten"
    geraet = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    assert geraet.model == "Schaltbox (Raspberry Pi Pico W)"


async def test_saeule_neue_hardware_uebernimmt_den_eintrag(hass: HomeAssistant, aioclient_mock) -> None:
    """Die Saeule zieht auf ein anderes Board - der Eintrag bleibt, mit allen Namen.

    Max, 6.12.2026: Pico W statt Arduino. Die MAC ist die Kennung; ohne das
    Uebernehmen entstuende ein zweites Geraet, und das Dashboard zeigte auf
    das tote alte. Antwortet das alte nicht mehr und meldet sich ein neues
    derselben Art, werden Eintrag, Geraet und Entitaeten umgehaengt.
    """
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    alt = await _setup_saeule(hass, aioclient_mock)
    # eine von Hand eingetragene Adresse des alten Boards darf nicht vorgehen
    hass.config_entries.async_update_entry(alt, options={"host": "http://192.168.1.70"})
    await hass.async_block_till_done()
    reg = er.async_get(hass)
    vorher = {e.entity_id for e in er.async_entries_for_config_entry(reg, alt.entry_id)}
    assert "switch.signalsaeule_gruen" in vorher

    # das alte Board ist weg, das neue antwortet unter einer anderen Adresse
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SAEULE_URL}/api/state", exc=TimeoutError())
    neu = saeule_state()
    neu.update({"mac": "28:CD:C1:11:22:33", "board": "Raspberry Pi Pico W", "version": "2.0.0",
                "ip": "192.168.1.201", "start_grund": "Strom"})
    aioclient_mock.get("http://192.168.1.201/api/state", json=neu)

    with patch("custom_components.ha_wecker.saeule.SaeuleCoordinator.async_start_events"):
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"next_step_id": "saeule"}
        )
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Signalsaeule", "host": "192.168.1.201"}
        )
        await hass.async_block_till_done()
    assert ergebnis["type"] == "abort" and ergebnis["reason"] == "already_configured"

    eintraege = hass.config_entries.async_entries(DOMAIN)
    assert len(eintraege) == 1 and eintraege[0].entry_id == alt.entry_id
    assert alt.unique_id == "28:cd:c1:11:22:33"
    assert alt.data["host"] == "192.168.1.201"
    assert "host" not in alt.options
    nachher = {e.entity_id for e in er.async_entries_for_config_entry(reg, alt.entry_id)}
    assert vorher <= nachher                       # kein Name hat sich geaendert
    assert reg.async_get("switch.signalsaeule_gruen").unique_id.startswith("28:CD:C1:11:22:33_")
    assert hass.states.get("switch.signalsaeule_gruen").state == "on"
    assert hass.states.get("sensor.signalsaeule_hardware").state == "Raspberry Pi Pico W"
    geraete = dr.async_entries_for_config_entry(dr.async_get(hass), alt.entry_id)
    assert len(geraete) == 1
    assert geraete[0].model == "Signalsäule (Raspberry Pi Pico W)"


async def test_saeule_zweite_bleibt_eine_zweite(hass: HomeAssistant, aioclient_mock) -> None:
    """Lebt die alte Saeule noch, ist eine neue ein zweites Geraet, kein Ersatz."""
    await _setup_saeule(hass, aioclient_mock)
    neu = saeule_state()
    neu.update({"mac": "28:CD:C1:11:22:33", "ip": "192.168.1.201"})
    aioclient_mock.get("http://192.168.1.201/api/state", json=neu)
    with patch("custom_components.ha_wecker.saeule.SaeuleCoordinator.async_start_events"):
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"next_step_id": "saeule"}
        )
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Zweite", "host": "192.168.1.201"}
        )
        await hass.async_block_till_done()
    assert ergebnis["type"] == "create_entry"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_box_board_mit_saeulen_programm_aendert_nichts(hass: HomeAssistant, aioclient_mock) -> None:
    """Auf dem Board der Schaltbox laeuft ploetzlich das Saeulen-Programm: nichts wird umgehaengt.

    Am 15.12.2026 lief durch einen Fehlgriff anderthalb Minuten das falsche Programm auf der Box;
    bis 2.41.0 gab Home Assistant dabei den Eintrag der Box frei und haengte den der Saeule auf
    die Box um (die echte Saeule antwortete gerade nicht). Jetzt bleibt alles, wie es ist.
    """
    saeule = await _setup_saeule(hass, aioclient_mock)
    saeule_kennung, saeule_host = saeule.unique_id, saeule.data["host"]
    reg = er.async_get(hass)
    kennungen = {e.entity_id: e.unique_id for e in er.async_entries_for_config_entry(reg, saeule.entry_id)}
    box = MockConfigEntry(
        domain=DOMAIN, title="Schaltbox", unique_id="28:cd:c1:13:5f:b1",
        data={"typ": "box", "name": "Schaltbox", "host": "192.168.1.200"},
    )
    box.add_to_hass(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SAEULE_URL}/api/state", exc=TimeoutError())      # die echte Saeule antwortet nicht
    neu = saeule_state()
    neu.update({"mac": "28:CD:C1:13:5F:B1", "board": "Arduino UNO R4 WiFi", "ip": "192.168.1.200"})
    aioclient_mock.get("http://192.168.1.200/api/state", json=neu)
    for _ in range(2):                                                    # das Geraet versucht es immer wieder
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"next_step_id": "saeule"}
        )
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Signalsaeule", "host": "192.168.1.200"}
        )
        await hass.async_block_till_done()
        assert ergebnis["type"] == "abort" and ergebnis["reason"] == "anderes_geraet"
    assert saeule.unique_id == saeule_kennung and saeule.data["host"] == saeule_host
    assert box.unique_id == "28:cd:c1:13:5f:b1" and box.data["host"] == "192.168.1.200"
    assert {e.entity_id: e.unique_id for e in er.async_entries_for_config_entry(reg, saeule.entry_id)} == kennungen
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2
    from homeassistant.components import persistent_notification
    meldungen = persistent_notification._async_get_or_create_notifications(hass)
    assert list(meldungen) == ["ha_wecker_anderes_geraet_28cdc1135fb1"]


async def test_saeulen_board_wird_zur_box_erst_nach_dem_loeschen(hass: HomeAssistant, aioclient_mock) -> None:
    """Der R4 der Saeule soll wirklich Schaltbox werden: erst abgelehnt, nach dem Loeschen des alten Eintrags geht es.

    Saeule und Box benutzen beide `MAC_rssi` (am 6.12.2026 gab das einen Fehler 500). Mit dem alten
    Eintrag gehen auch dessen Entitaeten, die Box bekommt ihr eigenes Geraet.
    """
    from homeassistant.helpers import device_registry as dr

    saeule = await _setup_saeule(hass, aioclient_mock)
    reg = er.async_get(hass)
    alt_rssi = next(e for e in er.async_entries_for_config_entry(reg, saeule.entry_id) if e.unique_id.endswith("_rssi"))
    aioclient_mock.clear_requests()
    box = box_state()
    box.update({"mac": "34:85:18:AA:BB:CC", "ip": "192.168.1.70", "board": "Arduino UNO R4 WiFi"})
    aioclient_mock.get(f"{SAEULE_URL}/api/state", json=box)

    async def anmelden():
        ergebnis = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        ergebnis = await hass.config_entries.flow.async_configure(ergebnis["flow_id"], {"next_step_id": "box"})
        ergebnis = await hass.config_entries.flow.async_configure(
            ergebnis["flow_id"], {"name": "Schaltbox", "host": "192.168.1.70"}
        )
        await hass.async_block_till_done()
        return ergebnis

    with patch_box_events():
        ergebnis = await anmelden()
        assert ergebnis["type"] == "abort" and ergebnis["reason"] == "anderes_geraet"
        assert saeule.unique_id == "34:85:18:aa:bb:cc"
        assert not reg.async_get(alt_rssi.entity_id).unique_id.startswith("ehemals-")
        assert hass.states.get("binary_sensor.schaltbox_not_aus") is None

        await hass.config_entries.async_remove(saeule.entry_id)
        await hass.async_block_till_done()
        ergebnis = await anmelden()
    assert ergebnis["type"] == "create_entry"
    assert hass.states.get("binary_sensor.schaltbox_not_aus").state == "off"
    geraete = dr.async_get(hass)
    neue = dr.async_entries_for_config_entry(geraete, ergebnis["result"].entry_id)
    assert len(neue) == 1 and neue[0].model == "Schaltbox (Arduino UNO R4 WiFi)"


async def test_box_alle_leds_blinken(hass: HomeAssistant, aioclient_mock) -> None:
    """Ein Schalter laesst beide LEDs im Gleichschritt blinken - mit einem Befehl.

    Max, 7.12.2026: ein Knopf im Dashboard, beide blinken gleichzeitig. Zwei
    einzelne Befehle laegen um eine Anfrage auseinander, darum stellt die Box
    beide selbst (/api/led/alle). Nur Firmware, die das meldet, bekommt den
    Schalter.
    """
    await _setup_box(hass, aioclient_mock)
    assert hass.states.get("switch.schaltbox_alle_leds_blinken") is None      # alte Firmware

    for e in list(hass.config_entries.async_entries(DOMAIN)):
        await hass.config_entries.async_remove(e.entry_id)
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    state = box_state()
    state["led_alle"] = True
    await _setup_box(hass, aioclient_mock, state)
    assert hass.states.get("switch.schaltbox_alle_leds_blinken").state == "off"
    assert hass.states.get("number.schaltbox_alle_leds_blinktakt") is not None

    blinkt = box_state(leds={"start": 600, "nothalt": 600})
    blinkt["led_alle"] = True
    aioclient_mock.post(f"{BOX_URL}/api/led/alle", json=blinkt)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.schaltbox_alle_leds_blinktakt", "value": 600}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.schaltbox_alle_leds_blinken"}, blocking=True
    )
    assert _postpfade(aioclient_mock)[-1] in ("/api/led/alle?an=1&blinken=600", "/api/led/alle?blinken=600&an=1")
    assert hass.states.get("switch.schaltbox_alle_leds_blinken").state == "on"
    assert hass.states.get("switch.schaltbox_start_led_blinkt").state == "on"


# ---------------------------------------------------------------------------
# Schaltbox: Meldungen melden und am Starttaster quittieren (2.26.0)
# ---------------------------------------------------------------------------

def _box_mit_taster(druecke: int = 0, **kw):
    """Zustand einer Box mit Firmware 1.6.0; `druecke` ist der Zaehler des Starttasters."""
    state = box_state(**kw)
    state.update({"led_alle": True, "led_dauer": True, "version": "1.6.0", "uptime_s": 120 + druecke})
    for e in state["eingaenge"]:
        if e["key"] == "start":
            e["zaehler"] = druecke
    return state


async def _box_quittung(hass, aioclient_mock):
    entry = await _setup_box(hass, aioclient_mock, _box_mit_taster())
    for led in ("start", "nothalt", "alle"):
        aioclient_mock.post(f"{BOX_URL}/api/led/{led}", json={"ok": True})
    ereignisse: list[dict] = []
    hass.bus.async_listen("ha_wecker_schaltbox", lambda e: ereignisse.append(dict(e.data)))
    return entry, hass.data[DOMAIN][entry.entry_id], ereignisse


def _led_befehle(aioclient_mock, ab: int = 0) -> list[str]:
    return [p for p in _postpfade(aioclient_mock)[ab:] if p.startswith("/api/led/")]


async def test_box_stoerungen_einzeln_quittieren(hass: HomeAssistant, aioclient_mock) -> None:
    """Drei Stoerungen wollen drei Druecke - erst nach dem letzten kommt die Bestaetigung.

    Max, 7.12.2026: "wenn es zehn Mal Stoerungen gibt, dann muss ich zehn Mal
    quittieren", und danach ein Zeichen, das eine Automation aufgreifen kann.
    """
    _, box, ereignisse = await _box_quittung(hass, aioclient_mock)
    antwort = await hass.services.async_call(
        DOMAIN, "schaltbox_stoerung", {"text": "Filament fehlt", "anzahl": 3},
        blocking=True, return_response=True,
    )
    await hass.async_block_till_done()
    assert antwort["gemeldet"] == 3 and antwort["offen"] == 3
    assert hass.states.get("sensor.schaltbox_offene_meldungen").state == "3"
    assert hass.states.get("binary_sensor.schaltbox_meldung_offen").state == "on"
    # das stehende Bild: Start-LED aus, Not-Aus-LED blinkt ruhig
    befehle = _led_befehle(aioclient_mock)
    assert "/api/led/start?an=0" in befehle
    assert any(b.startswith("/api/led/nothalt?") and "blinken=1000" in b for b in befehle)
    assert [e["ereignis"] for e in ereignisse] == ["gemeldet"] * 3

    # erster und zweiter Druck: je eine weg, die Start-LED blitzt, noch keine Bestaetigung
    for druck, rest in ((1, 2), (2, 1)):
        vorher = len(_postpfade(aioclient_mock))
        box.async_set_updated_data(_box_mit_taster(druck, leds={"nothalt": 1000}))
        await hass.async_block_till_done()
        assert hass.states.get("sensor.schaltbox_offene_meldungen").state == str(rest)
        neu = _led_befehle(aioclient_mock, vorher)
        assert len(neu) == 1 and neu[0].startswith("/api/led/start?") and "dauer=250" in neu[0]
    assert "alle_quittiert" not in [e["ereignis"] for e in ereignisse]

    # dritter Druck: alles quittiert - Bestaetigung im Wechsel, dann von selbst aus
    vorher = len(_postpfade(aioclient_mock))
    box.async_set_updated_data(_box_mit_taster(3, leds={"nothalt": 1000}))
    await hass.async_block_till_done()
    neu = _led_befehle(aioclient_mock, vorher)
    assert len(neu) == 1 and neu[0].startswith("/api/led/alle?")
    assert "wechsel=1" in neu[0] and "dauer=3000" in neu[0]
    assert hass.states.get("binary_sensor.schaltbox_meldung_offen").state == "off"
    arten = [e["ereignis"] for e in ereignisse]
    assert arten.count("quittiert") == 3 and arten[-1] == "alle_quittiert"
    assert ereignisse[-1]["offen"] == 0 and ereignisse[-2]["text"] == "Filament fehlt"
    ereignis = hass.states.get("event.schaltbox_quittierung")
    assert ereignis.attributes["event_type"] == "alle_quittiert"

    # ein weiterer Druck ohne offene Meldung tut nichts
    vorher = len(_postpfade(aioclient_mock))
    box.async_set_updated_data(_box_mit_taster(4))
    await hass.async_block_till_done()
    assert not _led_befehle(aioclient_mock, vorher)


async def test_box_zwei_schnelle_druecke_zaehlen_doppelt(hass: HomeAssistant, aioclient_mock) -> None:
    """Gezaehlt wird am Zaehler des Tasters, nicht am Zustand: zwei Druecke zwischen zwei Abfragen sind zwei."""
    _, box, _ = await _box_quittung(hass, aioclient_mock)
    await hass.services.async_call(DOMAIN, "schaltbox_stoerung", {"anzahl": 3}, blocking=True)
    box.async_set_updated_data(_box_mit_taster(2, leds={"nothalt": 1000}))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.schaltbox_offene_meldungen").state == "1"


async def test_box_nothalt_warten_bis_quittiert(hass: HomeAssistant, aioclient_mock) -> None:
    """`warten: true` haelt die Aktion an, bis am Starttaster quittiert ist - das "Okay"."""
    _, box, ereignisse = await _box_quittung(hass, aioclient_mock)
    aufgabe = hass.async_create_task(
        hass.services.async_call(
            DOMAIN, "schaltbox_nothalt", {"text": "Not-Halt Drucker", "warten": True},
            blocking=True, return_response=True,
        )
    )
    # nicht async_block_till_done: die Aktion wartet ja absichtlich weiter
    for _ in range(50):
        await asyncio.sleep(0.01)
        if hass.states.get("sensor.schaltbox_offene_meldungen").state == "1":
            break
    assert not aufgabe.done()
    assert hass.states.get("sensor.schaltbox_offene_meldungen").attributes["meldungen"][0]["art"] == "nothalt"

    box.async_set_updated_data(_box_mit_taster(1, leds={"nothalt": 1000}))
    antwort = await asyncio.wait_for(aufgabe, 5)
    assert antwort["quittiert"] is True and antwort["offen"] == 0
    assert ereignisse[-1]["ereignis"] == "alle_quittiert" and ereignisse[-1]["art"] == "nothalt"


async def test_box_warten_mit_frist(hass: HomeAssistant, aioclient_mock) -> None:
    """Laeuft die Frist ab, geht es ohne Quittung weiter - die Meldung bleibt offen."""
    await _box_quittung(hass, aioclient_mock)
    antwort = await hass.services.async_call(
        DOMAIN, "schaltbox_stoerung", {"warten": True, "timeout": 1},
        blocking=True, return_response=True,
    )
    assert antwort["quittiert"] is False and antwort["offen"] == 1


async def test_box_quittieren_und_verwerfen_per_aktion(hass: HomeAssistant, aioclient_mock) -> None:
    _, _, ereignisse = await _box_quittung(hass, aioclient_mock)
    await hass.services.async_call(DOMAIN, "schaltbox_stoerung", {"anzahl": 4}, blocking=True)
    antwort = await hass.services.async_call(
        DOMAIN, "schaltbox_quittieren", {}, blocking=True, return_response=True
    )
    assert antwort == {"quittiert": 1, "offen": 3}
    vorher = len(_postpfade(aioclient_mock))
    antwort = await hass.services.async_call(
        DOMAIN, "schaltbox_zuruecksetzen", {}, blocking=True, return_response=True
    )
    assert antwort == {"verworfen": 3}
    assert _led_befehle(aioclient_mock, vorher) == ["/api/led/alle?an=0"]
    assert ereignisse[-1]["ereignis"] == "zurueckgesetzt"
    assert hass.states.get("sensor.schaltbox_offene_meldungen").state == "0"
    # alle auf einmal
    await hass.services.async_call(DOMAIN, "schaltbox_stoerung", {"anzahl": 2}, blocking=True)
    antwort = await hass.services.async_call(
        DOMAIN, "schaltbox_quittieren", {"alle": True}, blocking=True, return_response=True
    )
    assert antwort == {"quittiert": 2, "offen": 0}
    assert ereignisse[-1]["ereignis"] == "alle_quittiert" and ereignisse[-1]["quittiert"] == 2


async def test_box_meldungen_brauchen_neue_firmware(hass: HomeAssistant, aioclient_mock) -> None:
    """Ohne Firmware 1.6.0 gibt es eine klare Absage statt einer halben Anzeige."""
    await _setup_box(hass, aioclient_mock)
    with pytest.raises(Exception, match="1.6.0"):
        await hass.services.async_call(DOMAIN, "schaltbox_stoerung", {}, blocking=True)


async def test_box_blinken_und_animation(hass: HomeAssistant, aioclient_mock) -> None:
    await _box_quittung(hass, aioclient_mock)
    await hass.services.async_call(
        DOMAIN, "schaltbox_blinken", {"led": "alle", "takt": 400, "dauer": 5, "wechsel": True}, blocking=True
    )
    letzter = _led_befehle(aioclient_mock)[-1]
    assert letzter.startswith("/api/led/alle?") and all(t in letzter for t in ("an=1", "blinken=400", "dauer=5000", "wechsel=1"))
    await hass.services.async_call(DOMAIN, "schaltbox_blinken", {"led": "start", "an": False}, blocking=True)
    assert _led_befehle(aioclient_mock)[-1] == "/api/led/start?an=0"
    await hass.services.async_call(DOMAIN, "schaltbox_animation", {"dauer": 2}, blocking=True)
    letzter = _led_befehle(aioclient_mock)[-1]
    assert "wechsel=1" in letzter and "dauer=2000" in letzter


async def test_box_meldungen_ueberstehen_neustart(hass: HomeAssistant, aioclient_mock, hass_storage) -> None:
    """Offene Meldungen liegen im Store: nach dem Neuladen sind sie noch da, und die Anzeige wird nachgezogen."""
    entry, _, _ = await _box_quittung(hass, aioclient_mock)
    await hass.services.async_call(DOMAIN, "schaltbox_stoerung", {"text": "bleibt", "anzahl": 2}, blocking=True)
    with patch_box_events():
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("sensor.schaltbox_offene_meldungen").state == "2"
    assert hass.states.get("sensor.schaltbox_offene_meldungen").attributes["naechste"] == "bleibt"
    befehle = _led_befehle(aioclient_mock)
    assert sum(1 for b in befehle if b.startswith("/api/led/nothalt?")) >= 2      # beim Melden und nach dem Neuladen


# ---------------------------------------------------------------------------
# Befehle an den klingelnden Wecker (weckbefehl.py)
# ---------------------------------------------------------------------------

def _klingelt_payload() -> dict:
    p = copy.deepcopy(PAYLOAD)
    p["ringing"] = True
    p["ringing_id"] = 1
    p["alarms"][0]["ringing"] = True
    return p


async def test_weckruf_beenden_erreicht_die_wartende_app(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Die App fragt beim Klingeln nach, die Aktion beantwortet die offene Frage sofort."""
    await _setup(hass)
    client = await hass_client_no_auth()
    assert (await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())).status == 200
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"

    # Ohne Befehl und ohne Warten: sofort "nichts"
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert resp.status == 200 and await resp.json() == {"befehl": None}

    # Die App wartet - die Aktion kommt dazwischen
    frage["befehl_frage"] = {"warten": 20}
    offen = asyncio.ensure_future(client.post("/api/webhook/hawecker_test123", json=frage))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if any(w.app_wartet for w in [o.befehl for o in hass.data[DOMAIN].values()]):
            break
    antwort = await hass.services.async_call(
        DOMAIN, "weckruf_beenden", {}, blocking=True, return_response=True
    )
    assert antwort == {"klingelt": True, "gesendet": True, "app_wartet": True}
    resp = await asyncio.wait_for(offen, 5)
    assert await resp.json() == {"befehl": "beenden"}

    # Der Befehl ist verbraucht, die naechste Frage bekommt nichts
    frage["befehl_frage"] = {"warten": 0}
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert await resp.json() == {"befehl": None}
    # Die Frage hat den gemeldeten Stand nicht veraendert
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"


def _timer_klingelt_payload() -> dict:
    """Der Timer der App ist abgelaufen und klingelt - gemeldet als Block, nie als ringing."""
    p = copy.deepcopy(PAYLOAD)
    p["timer"] = {"zustand": "fertig", "dauer_s": 50}
    return p


async def test_timer_stoppen_erreicht_die_wartende_app(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Seit App 2.16 fragt auch der klingelnde Timer nach; timer_stoppen beantwortet die offene Frage."""
    await _setup(hass)
    client = await hass_client_no_auth()
    assert (await client.post("/api/webhook/hawecker_test123", json=_timer_klingelt_payload())).status == 200
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"      # kein Weckruf

    # Der Wecker-Befehl gilt dem Timer nicht - und bleibt auch nicht liegen
    antwort = await hass.services.async_call(DOMAIN, "weckruf_beenden", {}, blocking=True, return_response=True)
    assert antwort == {"klingelt": False, "gesendet": False, "app_wartet": False}
    frage = dict(_timer_klingelt_payload(), befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert resp.status == 200 and await resp.json() == {"befehl": None}

    # Die App wartet - die Aktion kommt dazwischen
    frage["befehl_frage"] = {"warten": 20}
    offen = asyncio.ensure_future(client.post("/api/webhook/hawecker_test123", json=frage))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if any(w.app_wartet for w in [o.befehl for o in hass.data[DOMAIN].values()]):
            break
    antwort = await hass.services.async_call(DOMAIN, "timer_stoppen", {}, blocking=True, return_response=True)
    assert antwort == {"klingelt": True, "gesendet": True, "app_wartet": True}
    resp = await asyncio.wait_for(offen, 5)
    assert await resp.json() == {"befehl": "timer_stoppen"}


async def test_timer_stoppen_wartet_auf_die_naechste_frage(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Zwischen zwei Fragen gegeben, liegt der Befehl bereit - auch wenn die App dazwischen etwas meldet."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=_timer_klingelt_payload())
    await hass.services.async_call(DOMAIN, "timer_stoppen", {}, blocking=True)
    await client.post("/api/webhook/hawecker_test123", json=_timer_klingelt_payload())      # gewoehnliche Meldung
    frage = dict(_timer_klingelt_payload(), befehl_frage={"warten": 20})
    resp = await asyncio.wait_for(client.post("/api/webhook/hawecker_test123", json=frage), 5)
    assert await resp.json() == {"befehl": "timer_stoppen"}


async def test_timer_stoppen_ohne_klingelnden_timer_tut_nichts(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Klingelt ein Wecker (und kein Timer), beendet timer_stoppen ihn nicht."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())
    antwort = await hass.services.async_call(DOMAIN, "timer_stoppen", {}, blocking=True, return_response=True)
    assert antwort == {"klingelt": False, "gesendet": False, "app_wartet": False}
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert await resp.json() == {"befehl": None}


async def test_offene_timer_frage_nimmt_keinen_weckerbefehl(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Ein Wecker loest den klingelnden Timer ab: dessen Frage ist noch offen und laesst "beenden" liegen."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=_timer_klingelt_payload())
    alt_frage = dict(_timer_klingelt_payload(), befehl_frage={"warten": 20})
    offen = asyncio.ensure_future(client.post("/api/webhook/hawecker_test123", json=alt_frage))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if any(w.app_wartet for w in [o.befehl for o in hass.data[DOMAIN].values()]):
            break
    await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())           # der Wecker klingelt
    await hass.services.async_call(DOMAIN, "weckruf_beenden", {}, blocking=True)
    resp = await asyncio.wait_for(offen, 5)
    assert await resp.json() == {"befehl": None}
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert await resp.json() == {"befehl": "beenden"}


async def test_timer_frage_holt_die_verlorene_meldung_nach(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Ging die Meldung "abgelaufen" verloren, bringt die erste Frage den Stand mit."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=PAYLOAD)
    frage = dict(_timer_klingelt_payload(), befehl_frage={"warten": 0})
    await client.post("/api/webhook/hawecker_test123", json=frage)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.ha_wecker_timer_abgelaufen").state == "on"


async def test_weckruf_befehl_wartet_auf_die_naechste_frage(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Kommt die Aktion zwischen zwei Fragen, liegt der Befehl fuer die naechste bereit."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.ha_wecker_weckruf_schlummern"}, blocking=True
    )
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 20})
    resp = await asyncio.wait_for(client.post("/api/webhook/hawecker_test123", json=frage), 5)
    assert await resp.json() == {"befehl": "schlummern"}


async def test_weckruf_beenden_ohne_klingeln_tut_nichts(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=PAYLOAD)
    antwort = await hass.services.async_call(
        DOMAIN, "weckruf_beenden", {}, blocking=True, return_response=True
    )
    assert antwort == {"klingelt": False, "gesendet": False, "app_wartet": False}
    # ... und es bleibt nichts liegen, das den naechsten Weckruf sofort beendete
    await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert await resp.json() == {"befehl": None}


async def test_weckruf_frage_endet_mit_dem_klingeln(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Am Handy beendet: die offene Frage kommt leer zurueck, ein alter Befehl verfaellt."""
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=_klingelt_payload())
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 20})
    offen = asyncio.ensure_future(client.post("/api/webhook/hawecker_test123", json=frage))
    await asyncio.sleep(0.05)
    await client.post("/api/webhook/hawecker_test123", json=PAYLOAD)
    resp = await asyncio.wait_for(offen, 5)
    assert await resp.json() == {"befehl": None}


async def test_weckruf_frage_holt_verlorenes_klingeln_nach(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    await _setup(hass)
    client = await hass_client_no_auth()
    await client.post("/api/webhook/hawecker_test123", json=PAYLOAD)
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "off"
    frage = dict(_klingelt_payload(), befehl_frage={"warten": 0})
    await client.post("/api/webhook/hawecker_test123", json=frage)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.ha_wecker_klingelt").state == "on"


# ---------------------------------------------------------------------------
# LED-Matrix der Schaltbox (matrix.py, Firmware 1.7.0)
# ---------------------------------------------------------------------------

def _matrix_state(modus="aus", text="", punkte="0" * 24) -> dict:
    return dict(box_state(), version="1.7.0",
                matrix={"modus": modus, "text": text, "punkte": punkte, "tempo": 90, "befristet": False})


def _matrix_befehle(aioclient_mock) -> list[str]:
    return [str(c[1]).split("192.168.1.61", 1)[1] for c in aioclient_mock.mock_calls
            if c[0] == "POST" and "/api/matrix" in str(c[1])]


async def test_box_matrix_auswahl_text_und_aktion(hass: HomeAssistant, aioclient_mock) -> None:
    from custom_components.ha_wecker import matrix as mx

    await _setup_box(hass, aioclient_mock, _matrix_state())
    assert hass.states.get("select.schaltbox_matrix").state == "aus"
    assert hass.states.get("text.schaltbox_matrix_text").state == ""

    # Ein Bild aus der Auswahl geht als Punkte an die Box
    aioclient_mock.post(f"{BOX_URL}/api/matrix", json=_matrix_state("punkte", punkte=mx.BILD_HEX["haken"]))
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.schaltbox_matrix", "option": "haken"}, blocking=True
    )
    assert _matrix_befehle(aioclient_mock)[-1] == f"/api/matrix?punkte={mx.BILD_HEX['haken']}"
    assert hass.states.get("select.schaltbox_matrix").state == "haken"

    # Text eintragen zeigt ihn sofort, Umlaute werden umgeschrieben
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BOX_URL}/api/state", json=_matrix_state("text", "Gruesse"))
    aioclient_mock.post(f"{BOX_URL}/api/matrix", json=_matrix_state("text", "Gruesse"))
    await hass.services.async_call(
        "text", "set_value", {"entity_id": "text.schaltbox_matrix_text", "value": "Grüße"}, blocking=True
    )
    assert _matrix_befehle(aioclient_mock)[-1] == "/api/matrix?text=Gruesse"
    assert hass.states.get("select.schaltbox_matrix").state == "text"
    assert hass.states.get("text.schaltbox_matrix_text").state == "Gruesse"

    # Aktion: eigenes Bild mit Dauer, Text mit Tempo, aus
    await hass.services.async_call(
        DOMAIN, "schaltbox_matrix", {"punkte": "/".join(mx.BILDER["kreuz"]), "dauer": 3}, blocking=True
    )
    letzter = _matrix_befehle(aioclient_mock)[-1]
    assert f"punkte={mx.BILD_HEX['kreuz']}" in letzter and "dauer=3000" in letzter
    await hass.services.async_call(DOMAIN, "schaltbox_matrix", {"text": "Hallo", "tempo": 60}, blocking=True)
    letzter = _matrix_befehle(aioclient_mock)[-1]
    assert "text=Hallo" in letzter and "tempo=60" in letzter
    await hass.services.async_call(DOMAIN, "schaltbox_matrix", {"bild": "aus"}, blocking=True)
    assert _matrix_befehle(aioclient_mock)[-1] == "/api/matrix?modus=aus"
    await hass.services.async_call(DOMAIN, "schaltbox_matrix", {"bild": "eingaenge"}, blocking=True)
    assert _matrix_befehle(aioclient_mock)[-1] == "/api/matrix?modus=eingaenge"

    # Falsche Punkte und ein leerer Aufruf werden abgelehnt
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "schaltbox_matrix", {"punkte": "###"}, blocking=True)
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "schaltbox_matrix", {}, blocking=True)


async def test_box_ohne_matrix_firmware_hat_keine_matrix_entitaeten(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_box(hass, aioclient_mock)
    assert hass.states.get("select.schaltbox_matrix") is None
    assert hass.states.get("text.schaltbox_matrix_text") is None
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "schaltbox_matrix", {"bild": "haken"}, blocking=True)


def test_matrix_bilder_sind_wohlgeformt() -> None:
    from custom_components.ha_wecker import matrix as mx

    assert all(len(z) == 8 and all(len(r) == 12 for r in z) for z in mx.BILDER.values())
    assert len(set(mx.BILD_HEX.values())) == len(mx.BILDER)
    assert mx.BILD_HEX["voll"] == "FFF" * 8
    assert mx.auswahl({"modus": "punkte", "punkte": "123456789ABC123456789ABC"}) is None


async def test_testweckruf_klingelt_ohne_weckablauf(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """Der Testweckruf der App (2.12) gilt als Klingeln und laesst sich beenden, startet aber keinen Ablauf."""
    from homeassistant.components.light import DOMAIN as LIGHT

    rufe = []
    hass.services.async_register(LIGHT, "turn_on", lambda call: rufe.append(call))
    entry = await _setup(hass)
    client = await hass_client_no_auth()
    p = copy.deepcopy(PAYLOAD)
    p.update(ringing=True, ringing_id=None, ringing_test=True)
    assert (await client.post("/api/webhook/hawecker_test123", json=p)).status == 200
    await hass.async_block_till_done()
    st = hass.states.get("binary_sensor.ha_wecker_klingelt")
    assert st.state == "on" and st.attributes["test"] is True
    # kein Schritt des Weckablaufs: kein Licht
    assert rufe == []
    antwort = await hass.services.async_call(
        DOMAIN, "weckruf_beenden", {}, blocking=True, return_response=True
    )
    assert antwort["klingelt"] is True and antwort["gesendet"] is True
    frage = dict(p, befehl_frage={"warten": 0})
    resp = await client.post("/api/webhook/hawecker_test123", json=frage)
    assert await resp.json() == {"befehl": "beenden"}


async def test_box_anlauf_sensor(hass: HomeAssistant, aioclient_mock) -> None:
    """Die Box nennt, wo ihr Anlauf steht (R4 1.8.0); aeltere Firmware meldet nichts."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert hass.states.get("sensor.schaltbox_anlauf").state == "unknown"
    s = box_state(hauptschalter=True)
    s["anlauf"] = {"phase": "schalter", "hinweis": "Not-Aus herausziehen", "ha": True, "anzeige": True, "ohne_anzeige": False}
    coordinator.async_set_updated_data(s)
    await hass.async_block_till_done()
    st = hass.states.get("sensor.schaltbox_anlauf")
    assert st.state == "schalter" and st.attributes["hinweis"] == "Not-Aus herausziehen" and st.attributes["display_da"] is True
    # im Anlauf gelten die Eingaenge nicht (die Box meldet den Hauptschalter schon als an)
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "unavailable"
    s["anlauf"] = {"phase": "frei", "hinweis": "", "ha": True, "anzeige": True, "ohne_anzeige": False}
    coordinator.async_set_updated_data(s)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.schaltbox_anlauf").state == "frei"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"


async def test_box_anlauf_keine_flanke(hass: HomeAssistant, aioclient_mock) -> None:
    """Steht der Schalter nach dem Anlauf anders als vorher, sieht Home Assistant keine Flanke an/aus."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    name = "binary_sensor.schaltbox_hauptschalter"
    coordinator.async_set_updated_data(box_state(hauptschalter=True))
    await hass.async_block_till_done()
    assert hass.states.get(name).state == "on"
    folge: list[tuple[str, str]] = []

    def merken(ereignis) -> None:
        d = ereignis.data
        if d["entity_id"] == name and d["old_state"].state != d["new_state"].state:
            folge.append((d["old_state"].state, d["new_state"].state))

    hass.bus.async_listen("state_changed", merken)
    for phase, haupt in (("netz", True), ("schalter", True), ("schalter", False), ("frei", False)):
        s = box_state(hauptschalter=haupt)
        s["anlauf"] = {"phase": phase, "hinweis": "", "ha": True, "anzeige": True, "ohne_anzeige": False,
                       "arbeitsplatz": False, "sperre": False}
        coordinator.async_set_updated_data(s)
        await hass.async_block_till_done()
    assert folge == [("on", "unavailable"), ("unavailable", "off")]
    assert hass.states.get("sensor.schaltbox_anlauf").attributes["arbeitsplatz_an"] is False
    # das Funk-Update der Box steht am selben Sensor (fuer das runde Display)
    s["update"] = {"stand": "laeuft", "schritt": "", "code": 0}
    coordinator.async_set_updated_data(s)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.schaltbox_anlauf").attributes["update"] == "laeuft"


async def test_box_strom_nach_ausfall_gleich_wieder(hass: HomeAssistant, aioclient_mock) -> None:
    """Kommt die Box nach einem Ausfall zurueck, wird der Ereignisstrom sofort neu verbunden."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    wecken = coordinator._events_wecker()
    wecken.clear()
    await coordinator._async_update_data()          # alles in Ordnung: nichts anstossen
    assert not wecken.is_set()
    coordinator.last_update_success = False         # die letzte Abfrage war gescheitert
    await coordinator._async_update_data()
    assert wecken.is_set()
    wecken.clear()
    coordinator.events_verbunden = True             # der Strom steht schon: nichts zu tun
    await coordinator._async_update_data()
    assert not wecken.is_set()


# ---------------------------------------------------------------------------
# Schaltbox: zweiter Weg ueber das Display (2.40.0)
# ---------------------------------------------------------------------------

DISPLAY_URL = "http://192.168.1.114"


def _box_gekoppelt(haupt: bool = True, start: bool = False, druecke: int = 0, uptime: int = 300):
    """Zustand einer Box mit Sketch 1.11.0: Anlauf frei, Kopplung zum Display gemeldet."""
    s = box_state(hauptschalter=haupt, start=start)
    s.update({
        "version": "1.11.0", "uptime_s": uptime, "led_alle": True, "led_dauer": True,
        "anlauf": {"phase": "frei", "hinweis": "", "ha": True, "anzeige": True, "ohne_anzeige": False},
        "kopplung": {"an": True, "fassung": 2},
    })
    for e in s["eingaenge"]:
        e["zaehler"] = druecke if e["key"] == "start" else 0
    return s


def _koppel(hass, haupt=True, start=False, nothalt=False, druecke=0, lauf=300, frei=True, da=True, alter_ms=3, led=0, **mehr):
    """Eine Meldung, wie das Display sie ueber den Stand der Box schickt."""
    lage = int(haupt) | int(start) << 1 | int(nothalt) << 2 | (8 if frei else 0) | 16
    hass.bus.async_fire("ha_wecker_box_kopplung", {
        "da": da, "lage": lage, "led": led, "zaehler": {"start": druecke, "hauptschalter": 0, "nothalt": 0},
        "lauf_s": lauf, "alter_ms": alter_ms, "von": "192.168.1.114", "fassung": 2, **mehr,
    })


async def _box_mit_display(hass, aioclient_mock, **kw):
    entry = await _setup_box(hass, aioclient_mock, _box_gekoppelt(**kw))
    return entry, hass.data[DOMAIN][entry.entry_id]


async def test_box_kopplung_taster_kommt_ueber_das_display(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Druck und Loslassen kommen ueber das Display an, der Zaehler laeuft mit."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    st = hass.states.get("binary_sensor.schaltbox_verbindung_uber_das_display")
    assert st.state == "off" and st.attributes["weg"] == "wlan"
    _koppel(hass)                                       # Lebenszeichen: nichts aendert sich
    await hass.async_block_till_done()
    st = hass.states.get("binary_sensor.schaltbox_verbindung_uber_das_display")
    assert st.state == "on" and st.attributes["display"] == "192.168.1.114"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"

    _koppel(hass, start=True, druecke=1, lauf=301)
    await hass.async_block_till_done()
    st = hass.states.get("binary_sensor.schaltbox_starttaster")
    assert st.state == "on" and st.attributes["zaehler"] == 1
    _koppel(hass, start=False, druecke=1, lauf=301)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"
    # der Hauptschalter hat sich dabei nie bewegt
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"
    assert coordinator.eingang("start")["zaehler"] == 1 and coordinator.data["uptime_s"] == 301


async def test_box_kopplung_haelt_die_box_ohne_wlan(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """WLAN der Box weg: solange das Display sie liest, bleibt alles verfuegbar - danach nicht mehr."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    _koppel(hass)
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BOX_URL}/api/state", exc=TimeoutError())
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success and coordinator.weg == "display"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"
    # ein Druck in dieser Zeit kommt an
    _koppel(hass, start=True, druecke=1, lauf=302)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "on"
    assert hass.states.get("binary_sensor.schaltbox_verbindung_uber_das_display").attributes["weg"] == "display"
    # das Display meldet: die Box antwortet auch ihm nicht mehr - dann ist sie wirklich weg
    _koppel(hass, start=True, druecke=1, lauf=302, da=False)
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "unavailable"
    assert hass.states.get("binary_sensor.schaltbox_verbindung_uber_das_display").state == "off"
    # sie kommt ueber die Adern zurueck: sofort wieder da, ohne auf die Abfrage zu warten
    _koppel(hass, start=False, druecke=1, lauf=310)
    await hass.async_block_till_done()
    assert coordinator.last_update_success and coordinator.weg == "display"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"


async def test_box_kopplung_schweigt_das_display_ist_die_box_weg(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Ohne Lebenszeichen des Displays traegt die Kopplung nach zwoelf Sekunden nicht mehr."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    _koppel(hass)
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BOX_URL}/api/state", exc=TimeoutError())
    freezer.tick(8)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    freezer.tick(8)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success and coordinator.weg == "keiner"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "unavailable"


async def test_box_kopplung_alte_meldung_ueberholt_keine_neue(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Zwei Wege: kommt ueber das WLAN noch der Druck an, nachdem das Display schon das Loslassen gemeldet hat, bleibt es beim Loslassen."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    wechsel: list[str] = []
    hass.bus.async_listen("state_changed", lambda e: wechsel.append(e.data["new_state"].state)
                          if e.data["entity_id"] == "binary_sensor.schaltbox_starttaster" else None)
    _koppel(hass, start=True, druecke=1, lauf=301)
    _koppel(hass, start=False, druecke=1, lauf=301)
    await hass.async_block_till_done()
    assert wechsel == ["on", "off"]
    # verspaetet ueber den Ereignisstrom der Box: erst "gedrueckt", dann "losgelassen"
    coordinator.async_set_updated_data(_box_gekoppelt(start=True, druecke=1, uptime=301))
    coordinator.async_set_updated_data(_box_gekoppelt(start=False, druecke=1, uptime=301))
    await hass.async_block_till_done()
    assert wechsel == ["on", "off"]                     # kein zweiter Druck
    # und umgekehrt: das WLAN war schneller, das Display kommt nach
    coordinator.async_set_updated_data(_box_gekoppelt(start=True, druecke=2, uptime=302))
    coordinator.async_set_updated_data(_box_gekoppelt(start=False, druecke=2, uptime=302))
    _koppel(hass, start=True, druecke=2, lauf=302)
    _koppel(hass, start=False, druecke=2, lauf=302)
    await hass.async_block_till_done()
    assert wechsel == ["on", "off", "on", "off"]
    assert coordinator.eingang("start")["zaehler"] == 2


async def test_box_kopplung_neustart_der_box(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Nach einem Neustart fangen die Zaehler bei null an: der neue Stand gilt, auch wenn sein Rang kleiner ist."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock, druecke=7)
    _koppel(hass, druecke=7)
    await hass.async_block_till_done()

    def box_meldet(state):                      # was die Abfrage im WLAN ab jetzt bekommt
        aioclient_mock.clear_requests()
        aioclient_mock.get(f"{BOX_URL}/api/state", json=state)

    # im Anlauf: die Box meldet "nicht frei" - die Eingaenge gelten nicht
    anlauf = _box_gekoppelt(haupt=False, druecke=0, uptime=20)
    anlauf["anlauf"]["phase"] = "netz"
    box_meldet(anlauf)
    freezer.tick(60)
    _koppel(hass, haupt=False, druecke=0, lauf=20, frei=False)
    assert coordinator.eingang("start")["zaehler"] == 0 and coordinator.im_anlauf
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "unavailable"
    # freigegeben, der Hauptschalter steht jetzt auf Aus
    box_meldet(_box_gekoppelt(haupt=False, druecke=0, uptime=25))
    freezer.tick(5)
    _koppel(hass, haupt=False, druecke=0, lauf=25)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.schaltbox_anlauf").state == "frei"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "off"
    assert coordinator.eingang("start")["zaehler"] == 0
    # noch ein Neustart, den Home Assistant zuerst ueber das WLAN sieht (Hauptschalter inzwischen auf Ein)
    box_meldet(_box_gekoppelt(haupt=True, druecke=0, uptime=10))
    freezer.tick(60)
    coordinator.async_set_updated_data(_box_gekoppelt(haupt=True, druecke=0, uptime=10))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"


async def test_box_kopplung_zaehler_ueber_16_bit(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Ueber die Adern kommen nur 16 Bit des Zaehlers: er laeuft am bekannten Stand weiter."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock, druecke=65535)
    _koppel(hass, druecke=65535)
    _koppel(hass, start=True, druecke=0, lauf=301)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "on"
    assert coordinator.eingang("start")["zaehler"] == 65536


async def test_box_kopplung_unbrauchbare_meldungen(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Fremde Fassung, fehlende Felder, ueberholte Meldungen aus der Schlange: nichts davon aendert etwas."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    vorher = coordinator.data
    hass.bus.async_fire("ha_wecker_box_kopplung", {"fassung": 3, "da": True, "lage": 0, "zaehler": {}, "lauf_s": 1})
    hass.bus.async_fire("ha_wecker_box_kopplung", {"fassung": 2, "da": True, "lage": "x"})
    _koppel(hass, haupt=False, alter_ms=45000)          # lag 45 s im Display: ueberholt
    await hass.async_block_till_done()
    assert coordinator.data is vorher and not coordinator.kopplung_frisch
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"


async def test_box_kopplung_led_ueber_das_display(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Antwortet die Box im WLAN nicht, geht der LED-Befehl ueber das Display - und Home Assistant zeigt, was bestellt wurde."""
    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    _koppel(hass)
    await hass.async_block_till_done()
    aioclient_mock.post(f"{BOX_URL}/api/led/start", exc=TimeoutError())
    aioclient_mock.get(f"{DISPLAY_URL}/box/led", json={"ok": True})
    await _schalte(hass, "switch.schaltbox_start_led")
    letzter = aioclient_mock.mock_calls[-1]
    assert letzter[0].lower() == "get" and str(letzter[1]).startswith(f"{DISPLAY_URL}/box/led?")
    assert dict(letzter[1].query) == {"ziel": "start", "an": "1", "blinken": "0", "dauer": "0", "wechsel": "0"}
    assert hass.states.get("switch.schaltbox_start_led").state == "on"

    # steht schon fest, dass das WLAN der Box weg ist, wird sie gar nicht erst gefragt
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BOX_URL}/api/state", exc=TimeoutError())
    aioclient_mock.get(f"{DISPLAY_URL}/box/led", json={"ok": True})
    await coordinator.async_refresh()
    assert coordinator.weg == "display"
    await coordinator.async_led_alle(True)
    assert [c[0].lower() for c in aioclient_mock.mock_calls] == ["get", "get"]
    assert dict(aioclient_mock.mock_calls[-1][1].query)["ziel"] == "alle"
    assert dict(aioclient_mock.mock_calls[-1][1].query)["blinken"] == "1000"
    await hass.async_block_till_done()
    assert hass.states.get("switch.schaltbox_alle_leds_blinken").state == "on"

    # ein befristeter Befehl geht in der Box von selbst aus - hier auch
    await coordinator._post("/api/led/nothalt", {"an": 1, "blinken": 250, "dauer": 3000})
    await hass.async_block_till_done()
    assert hass.states.get("switch.schaltbox_not_aus_led").state == "on"
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    freezer.tick(4)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("switch.schaltbox_not_aus_led").state == "off"


async def test_box_kopplung_led_scheitert_ohne_beide_wege(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Weder Box noch Display nehmen den Befehl an: der Fehler bleibt ein Fehler."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    _, coordinator = await _box_mit_display(hass, aioclient_mock)
    _koppel(hass)
    await hass.async_block_till_done()
    aioclient_mock.post(f"{BOX_URL}/api/led/start", exc=TimeoutError())
    aioclient_mock.get(f"{DISPLAY_URL}/box/led", status=503, json={"ok": False})
    with pytest.raises(UpdateFailed):
        await coordinator.async_led("start", True)
    # ein Matrix-Befehl nimmt nie den Weg ueber das Display
    aioclient_mock.post(f"{BOX_URL}/api/matrix", exc=TimeoutError())
    with pytest.raises(UpdateFailed):
        await coordinator._post("/api/matrix", {"modus": "aus"})


async def test_box_start_ohne_wlan_mit_gemerktem_stand(hass: HomeAssistant, aioclient_mock, hass_storage) -> None:
    """Home Assistant startet, die Box antwortet im WLAN nicht: der gemerkte Stand reicht, das Display meldet sie.

    Am 15.12.2026 wartete der Eintrag in dieser Lage ("Einrichtung wird wiederholt") und die Box war trotz
    Kabel tot. Jetzt laedt er: erst alles "nicht verfuegbar", mit der ersten Meldung des Displays ist sie da.
    """
    from homeassistant.config_entries import ConfigEntryState

    entry = MockConfigEntry(
        domain=DOMAIN, title="Schaltbox", unique_id="1c:db:d4:5b:d2:d4", entry_id="boxmerk",
        data={"typ": "box", "name": "Schaltbox", "host": "192.168.1.61"},
    )
    entry.add_to_hass(hass)
    gemerkt = _box_gekoppelt(haupt=False, druecke=7, uptime=5000)
    hass_storage["ha_wecker.schaltbox_stand.boxmerk"] = {
        "version": 1, "minor_version": 1, "key": "ha_wecker.schaltbox_stand.boxmerk", "data": {"stand": gemerkt},
    }
    aioclient_mock.get(f"{BOX_URL}/api/state", exc=TimeoutError())
    with patch_box_events():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert not coordinator.last_update_success
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "unavailable"
    assert hass.states.get("sensor.schaltbox_anlauf").state == "unavailable"
    # das Display meldet die Box: Hauptschalter an, sie hat inzwischen neu gestartet (Zaehler 0, kurze Laufzeit)
    _koppel(hass, haupt=True, druecke=0, lauf=40)
    await hass.async_block_till_done()
    assert coordinator.last_update_success and coordinator.weg == "display"
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "on"
    assert hass.states.get("sensor.schaltbox_anlauf").state == "frei"
    assert coordinator.eingang("start")["zaehler"] == 0
    # ein Druck kommt an
    _koppel(hass, haupt=True, start=True, druecke=1, lauf=42)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "on"
    # ihr WLAN kommt zurueck: der Stand aus der Box gilt wieder
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BOX_URL}/api/state", json=_box_gekoppelt(haupt=True, start=False, druecke=1, uptime=60))
    with patch_box_events():
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert coordinator.weg == "wlan"
    assert hass.states.get("binary_sensor.schaltbox_starttaster").state == "off"


async def test_box_start_ohne_wlan_ohne_gemerkten_stand_wartet(hass: HomeAssistant, aioclient_mock) -> None:
    """Ohne gemerkten Stand bleibt es wie bisher: der Eintrag wartet auf die Box."""
    from homeassistant.config_entries import ConfigEntryState

    entry = MockConfigEntry(
        domain=DOMAIN, title="Schaltbox", unique_id="1c:db:d4:5b:d2:d4",
        data={"typ": "box", "name": "Schaltbox", "host": "192.168.1.61"},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(f"{BOX_URL}/api/state", exc=TimeoutError())
    with patch_box_events():
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_box_stand_wird_gemerkt(hass: HomeAssistant, aioclient_mock, hass_storage, freezer) -> None:
    """Der Stand aus dem WLAN liegt nach ein paar Sekunden im Speicher."""
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry, _ = await _box_mit_display(hass, aioclient_mock, haupt=True, druecke=3)
    freezer.tick(10)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    stand = hass_storage[f"ha_wecker.schaltbox_stand.{entry.entry_id}"]["data"]["stand"]
    assert stand["kopplung"]["fassung"] == 2 and stand["hauptschalter"] is True


async def test_box_ohne_kopplung_bleibt_wie_bisher(hass: HomeAssistant, aioclient_mock) -> None:
    """Aeltere Firmware: keine Entitaet fuer die Verbindung, und jeder Stand der Box gilt sofort."""
    entry = await _setup_box(hass, aioclient_mock)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert hass.states.get("binary_sensor.schaltbox_verbindung_uber_das_display") is None
    coordinator.async_set_updated_data(box_state(hauptschalter=True))
    coordinator.async_set_updated_data(box_state(hauptschalter=False))     # Zaehler faellt von 1 auf 0: gilt trotzdem
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.schaltbox_hauptschalter").state == "off"


# ---------------------------------------------------------------------------
# Zimmersteuerung an der Schaltbox (zimmer.py)
# ---------------------------------------------------------------------------

ZIMMER_CFG = {
    "licht": "light.haupt", "dimmer_geraet": "dimmer1", "bettlampe": "light.bett",
    "automatik": "switch.automatik", "arbeitslicht": "input_boolean.arbeitslicht",
    "pc": "switch.pc", "pc_status": "input_select.pc_status",
    "klingelt": "binary_sensor.klingelt", "timer": "binary_sensor.timer",
    "auto_drin": "binary_sensor.auto_drin", "fenster": "binary_sensor.fenster",
    "demo": "input_boolean.demo", "skript_an": "script.an", "skript_aus": "script.aus",
    "handy_stecker": "sensor.stecker", "handy_akku": "sensor.akku", "dimmwert": "input_text.dimmwert",
}


class _Uhr:
    """Die Uhr der Zimmersteuerung (time.monotonic) von Hand stellen."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


async def _zimmer(hass, aioclient_mock, monkeypatch, aktiv=True, licht=None, **kw):
    """Box mit Display und eingerichteter Zimmersteuerung. Gibt (zimmer, rufe, uhr) zurueck."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    from homeassistant.const import EVENT_CALL_SERVICE

    uhr = _Uhr()
    from custom_components.ha_wecker import zimmer as zimmer_modul

    monkeypatch.setattr(zimmer_modul, "_jetzt", uhr)
    # Die Tageszeit festlegen - sonst haengt der Test daran, wann er laeuft (18.12.2026: vormittags scheiterten
    # fuenf, weil es in der Zeitzone des Tests Nacht war). Wer Abend oder Nacht braucht, stellt es danach selbst.
    if getattr(zimmer_modul._stunde, "__name__", "") == "_stunde":
        monkeypatch.setattr(zimmer_modul, "_stunde", lambda: 12.0)
    monkeypatch.setattr(zimmer_modul.Zimmer, "nacht", property(lambda self: False))
    hass.states.async_set("light.haupt", "on" if licht else "off", {"brightness": round(licht * 2.55)} if licht else {})
    hass.states.async_set("light.bett", "off")
    hass.states.async_set("switch.automatik", "off")
    hass.states.async_set("switch.pc", "on")
    hass.states.async_set("input_select.pc_status", "angemeldet")
    for e in ("binary_sensor.klingelt", "binary_sensor.timer", "input_boolean.demo", "input_boolean.arbeitslicht",
              "binary_sensor.fenster", "script.aus", "script.an"):
        hass.states.async_set(e, "off")
    hass.states.async_set("binary_sensor.auto_drin", "on")
    for bereich, dienste in (("light", ("turn_on", "turn_off")), ("shelly", ("command",)),
                             ("script", ("turn_on", "turn_off")), ("govee_lokal", ("blinkmuster", "segmente_setzen"))):
        for d in dienste:
            async_mock_service(hass, bereich, d)
    rufe: list[tuple[str, dict]] = []
    hass.bus.async_listen(EVENT_CALL_SERVICE, lambda e: rufe.append(
        (f"{e.data['domain']}.{e.data['service']}", dict(e.data.get("service_data") or {}))))
    aioclient_mock.get(f"{BOX_URL}/api/state", json=_box_gekoppelt(**kw))
    for led in ("start", "nothalt", "alle"):
        aioclient_mock.post(f"{BOX_URL}/api/led/{led}", json={"ok": True})
    entry = MockConfigEntry(
        domain=DOMAIN, title="Schaltbox", unique_id="1c:db:d4:5b:d2:d4",
        data={"typ": "box", "name": "Schaltbox", "host": "192.168.1.61"}, options={"zimmer": ZIMMER_CFG},
    )
    entry.add_to_hass(hass)
    with patch_box_events():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    zimmer = hass.data[DOMAIN][entry.entry_id].zimmer
    zimmer.cfg["bett_dimm_s"] = 0                     # die Rampe der Bettlampe prueft ihr eigener Test
    if aktiv:
        await zimmer.async_aktiv(True)
        await hass.async_block_till_done()
    rufe.clear()
    return zimmer, rufe, uhr


async def _weiter(hass, sekunden: float) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=sekunden))
    await hass.async_block_till_done()


class _Schalter:
    """Hauptschalter und Not-Aus ueber das Display stellen - mit Zaehlern, wie die Box sie fuehrt
    (ohne steigenden Zaehler haelt die Integration eine Meldung fuer veraltet, siehe _ordnen)."""

    def __init__(self, hass, haupt=True) -> None:
        self.hass, self.haupt, self.nothalt, self.zh, self.zn, self.lauf = hass, haupt, False, 0, 0, 300

    async def __call__(self, haupt=None, nothalt=None, lauf=None) -> None:
        if haupt is not None and haupt != self.haupt:
            self.zh += 1 if haupt else 0
            self.haupt = haupt
        if nothalt is not None and nothalt != self.nothalt:
            self.zn += 1 if nothalt else 0
            self.nothalt = nothalt
        self.lauf = lauf if lauf is not None else self.lauf + 1
        _koppel(self.hass, haupt=self.haupt, nothalt=self.nothalt, lauf=self.lauf,
                zaehler={"start": 0, "hauptschalter": self.zh, "nothalt": self.zn})
        await self.hass.async_block_till_done()


def _nur(rufe, dienst):
    return [d for n, d in rufe if n == dienst]


async def _druck(hass, uhr, druecke: int, haupt=True, halten=False, lauf=301):
    """Ein kurzer Druck auf Start ueber das Display: gedrueckt, 0,1 s spaeter losgelassen."""
    _koppel(hass, haupt=haupt, start=True, druecke=druecke, lauf=lauf)
    await hass.async_block_till_done()
    if not halten:
        uhr.t += 0.1
        _koppel(hass, haupt=haupt, start=False, druecke=druecke, lauf=lauf)
        await hass.async_block_till_done()


async def test_zimmer_ohne_option_gibt_es_nicht(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await _setup_box(hass, aioclient_mock, _box_gekoppelt())
    assert hass.data[DOMAIN][entry.entry_id].zimmer is None
    assert hass.states.get("switch.schaltbox_zimmersteuerung") is None


async def test_zimmer_aus_tut_nichts(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Solange der Schalter aus ist, liest die Steuerung nur mit."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, aktiv=False)
    assert hass.states.get("switch.schaltbox_zimmersteuerung").state == "off"
    await _druck(hass, uhr, 1)
    await _weiter(hass, 1)
    assert not _nur(rufe, "light.turn_on") and not _led_befehle(aioclient_mock)


async def test_zimmer_kurz_schaltet_das_licht(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch)
    await _druck(hass, uhr, 1)
    assert not _nur(rufe, "light.turn_on")              # erst die Wartezeit auf einen zweiten Druck
    await _weiter(hass, 0.5)
    assert _nur(rufe, "light.turn_on") == [{"entity_id": "light.haupt", "transition": 1}]
    # die Start-LED blinkt, bis das Licht an ist - danach leuchtet sie
    assert "/api/led/start?an=1&nacht=0&farbe=gruen&effekt=fest&hell=100&blinken=300" in _led_befehle(aioclient_mock)
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    assert zimmer._led_soll()["start"] == (True, 0, False, "gruen", 60)  # noqa: SLF001
    rufe.clear()
    await _druck(hass, uhr, 2, lauf=302)
    await _weiter(hass, 0.5)
    assert _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt", "transition": 2}]
    assert zimmer.bett_taster is True


async def test_zimmer_garage_meldung_start_schliesst_nur_das_tor(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 17.12.2026: steht die Garagen-Meldung an, gibt Start nur einen Impuls ans Tor; nach der Frist
    heisst es "immer noch offen", der naechste Druck gibt wieder einen Impuls, Tor zu beendet alles."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    hass.states.async_set("binary_sensor.tor", "off")
    hass.states.async_set("input_text.wichtig", "")
    async_mock_service(hass, "cover", "close_cover")
    monkeypatch.setitem(ZIMMER_CFG, "garage", "binary_sensor.tor")
    monkeypatch.setitem(ZIMMER_CFG, "garage_tor", "cover.tor")
    monkeypatch.setitem(ZIMMER_CFG, "garage_meldung", "input_text.wichtig")
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch)
    # Tor offen, aber noch keine Meldung: der Taster schaltet wie immer das Licht
    await _druck(hass, uhr, 1)
    await _weiter(hass, 0.5)
    assert _nur(rufe, "light.turn_on") and not _nur(rufe, "cover.close_cover")
    rufe.clear()
    hass.states.async_set("input_text.wichtig", "Garage ist seit [°5min°] offen")
    uhr.t += 10
    await _druck(hass, uhr, 2, lauf=302)
    await _weiter(hass, 0.5)
    assert _nur(rufe, "cover.close_cover") == [{"entity_id": "cover.tor"}]
    assert not _nur(rufe, "light.turn_on") and not _nur(rufe, "light.turn_off")
    assert zimmer.garage_stand == "schliesst"
    # ein Druck gleich hinterher zaehlt nicht (Prellen), einer nach ein paar Sekunden schon
    uhr.t += 1
    await _druck(hass, uhr, 3, lauf=303)
    assert len(_nur(rufe, "cover.close_cover")) == 1
    await _weiter(hass, 61)
    assert zimmer.garage_stand == "noch_offen" and zimmer.attribute()["garage_stand"] == "noch_offen"
    hass.states.async_set("input_text.wichtig", "Garage ist immer noch offen")
    uhr.t += 61
    await _druck(hass, uhr, 4, lauf=304)
    assert len(_nur(rufe, "cover.close_cover")) == 2 and zimmer.garage_stand == "schliesst"
    hass.states.async_set("binary_sensor.tor", "on")
    await hass.async_block_till_done()
    assert zimmer.garage_stand == "" and not zimmer.garage_meldung
    await _weiter(hass, 61)
    assert zimmer.garage_stand == ""
    rufe.clear()
    uhr.t += 10
    await _druck(hass, uhr, 5, lauf=305)
    await _weiter(hass, 0.5)
    assert not _nur(rufe, "cover.close_cover") and (_nur(rufe, "light.turn_on") or _nur(rufe, "light.turn_off"))


async def test_zimmer_chill_knopf_pause_und_zurueck(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 17.12.2026: der Knopf am PC setzt die gemuetliche Stufe aus (Arbeitslicht an), ein zweiter Druck
    oder das Ende der Zeit holt sie zurueck."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    for d in ("turn_on", "turn_off"):
        async_mock_service(hass, "input_boolean", d)
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    assert not zimmer.chill and zimmer.chill_knopf() == "nichts"          # ohne Automatik gibt es keinen Chill
    hass.states.async_set("switch.automatik", "on")
    await hass.async_block_till_done()
    assert zimmer.chill and zimmer.attribute()["chill"] is True
    antwort = await hass.services.async_call(DOMAIN, "zimmer_chill_knopf", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert antwort == {"ergebnis": "pause"} and zimmer.chill_pause
    assert _nur(rufe, "input_boolean.turn_on") == [{"entity_id": "input_boolean.arbeitslicht"}]
    assert zimmer.attribute()["chill_pause_bis"] > 0
    # zweiter Druck: sofort zurueck
    rufe.clear()
    assert zimmer.chill_knopf() == "an" and not zimmer.chill_pause
    await hass.async_block_till_done()
    assert _nur(rufe, "input_boolean.turn_off") == [{"entity_id": "input_boolean.arbeitslicht"}]
    # und von selbst, wenn die Zeit um ist
    rufe.clear()
    assert zimmer.chill_knopf(30) == "pause"
    await _weiter(hass, 31)
    assert not zimmer.chill_pause and _nur(rufe, "input_boolean.turn_off")
    assert zimmer.attribute()["chill_pause_bis"] == 0


async def test_zimmer_musikmodus(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 27.12.2026: Musikmodus = Hauptlicht aus, die Bettlampe wird nicht mehr angefasst, die LEDs der Box
    wechseln bunt; beim Beenden kommt das Licht wie vorher zurueck."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    schalter = next(s.entity_id for s in hass.states.async_all("switch") if s.entity_id.endswith("_musikmodus"))
    assert hass.states.get(schalter).state == "off"
    rufe.clear()
    await hass.services.async_call("switch", "turn_on", {"entity_id": schalter}, blocking=True)
    await hass.async_block_till_done()
    assert zimmer.musik and hass.states.get(schalter).state == "on" and zimmer.attribute()["musik"] is True
    assert _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt"}]
    assert zimmer._led_soll() == {"alle": (True, 500, True, "bunt", 100, "bunt")}
    # die Bettlampe gehoert jetzt Max: weder das Hauptlicht noch eine Handbedienung loest etwas aus
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    rufe.clear()
    stand = zimmer.bett_stand
    hass.states.async_set("light.bett", "on", {"brightness": 200, "effect": "Musik: Rhythm"})
    await hass.async_block_till_done()
    hass.states.async_set("light.bett", "off")
    await hass.async_block_till_done()
    zimmer._neu(bett_neu=True)
    await hass.async_block_till_done()
    assert zimmer.bett_stand == stand
    assert not [r for r in rufe if r[1].get("entity_id") == "light.bett"]
    # beenden: das Licht war vorher an und kommt wieder
    rufe.clear()
    await hass.services.async_call("switch", "turn_off", {"entity_id": schalter}, blocking=True)
    await hass.async_block_till_done()
    assert not zimmer.musik and hass.states.get(schalter).state == "off"
    assert _nur(rufe, "light.turn_on")[0]["entity_id"] == "light.haupt"
    assert "alle" not in zimmer._led_soll()


async def test_zimmer_chill_knopf_bleibt_die_abendzeit_ueber(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 17.12.2026: ab der Abendzeit ist der Knopf immer da - auch wenn am PC das normale Licht gilt. Ein
    Druck startet auch dann die fuenf Minuten."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    from custom_components.ha_wecker import zimmer as zimmer_modul

    stunde = [12.0]
    monkeypatch.setattr(zimmer_modul, "_stunde", lambda: stunde[0])
    for d in ("turn_on", "turn_off"):
        async_mock_service(hass, "input_boolean", d)
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    hass.states.async_set("switch.automatik", "on")
    hass.states.async_set("input_boolean.arbeitslicht", "on")
    await hass.async_block_till_done()
    assert not zimmer.chill and zimmer.attribute()["chill_knopf"] is False
    assert zimmer.chill_knopf() == "nichts"
    stunde[0] = 22.0
    assert not zimmer.chill and not zimmer.abend and zimmer.attribute()["chill_knopf"] is True
    assert zimmer.chill_knopf() == "pause" and zimmer.chill_pause
    assert zimmer.attribute()["chill_knopf"] is True
    assert zimmer.chill_knopf() == "an" and zimmer.attribute()["chill_knopf"] is True


async def test_zimmer_hauptschalter_aus_am_abend(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 17.12.2026: am Abend bleibt nach "Hauptschalter aus" die Bettlampe als warmes Nachtlicht an, der PC
    faehrt erst nach zwei Minuten und ohne Standby herunter. Kurz = Bettlampe aus/an; brennt das Hauptlicht
    (Start lang), schaltet kurz beides aus. Solange das Nachtlicht an ist, leuchtet der Starttaster tuerkis."""
    from custom_components.ha_wecker import zimmer as zimmer_modul

    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    monkeypatch.setattr(zimmer_modul.Zimmer, "nacht", property(lambda self: True))
    await _koppel_haupt(hass, False, 310)
    assert zimmer.nacht_szene
    aus = [d for d in _nur(rufe, "script.turn_on") if d["entity_id"] == "script.aus"]
    assert aus and aus[-1]["variables"] == {"standby": False, "frist_s": 120}
    bett = _nur(rufe, "light.turn_on")[-1]
    assert bett["entity_id"] == "light.bett" and bett["brightness_pct"] == 5 and "effect" not in bett
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    assert zimmer._led_soll()["start"][3:] == ("tuerkis", -30)
    # kurz: Bettlampe aus, noch einmal: wieder an
    await _druck(hass, uhr, 1, haupt=False, lauf=320)
    await _weiter(hass, 1)
    assert not zimmer.nacht_szene and zimmer._led_soll()["start"][0] is False
    uhr.t += 5
    await _druck(hass, uhr, 2, haupt=False, lauf=330)
    await _weiter(hass, 2)
    assert zimmer.nacht_szene
    # das Hauptlicht brennt (nach Start lang): kurz schaltet beides aus
    hass.states.async_set("light.haupt", "on", {"brightness": 100})
    await hass.async_block_till_done()
    assert zimmer._led_soll()["start"][3] == "gruen"
    rufe.clear()
    uhr.t += 5
    await _druck(hass, uhr, 3, haupt=False, lauf=340)
    await _weiter(hass, 3)
    assert not zimmer.nacht_szene
    assert [d["entity_id"] for d in _nur(rufe, "light.turn_off")][:1] == ["light.haupt"]


async def test_zimmer_saeule_geht_vor_dem_wecker_an(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 17.12.2026: fuenf Minuten vor der Weckzeit geht die Dose der Signalsaeule an - einmal je Weckzeit."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    monkeypatch.setitem(ZIMMER_CFG, "wecker_zeit", "sensor.weckzeit")
    monkeypatch.setitem(ZIMMER_CFG, "wecker_an", ["switch.saeule"])
    async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set("switch.saeule", "off")
    hass.states.async_set("sensor.weckzeit", (dt_util.utcnow() + timedelta(minutes=20)).isoformat())
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch)
    zimmer._abend_minute()
    await hass.async_block_till_done()
    assert not _nur(rufe, "switch.turn_on")
    hass.states.async_set("sensor.weckzeit", (dt_util.utcnow() + timedelta(minutes=4, seconds=50)).isoformat())
    zimmer._abend_minute()
    zimmer._abend_minute()
    await hass.async_block_till_done()
    assert _nur(rufe, "switch.turn_on") == [{"entity_id": ["switch.saeule"]}]


async def test_zimmer_morgen_bettlampe_und_not_aus_wie_hauptschalter(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 18.12.2026: nach dem Wecker schaltet ein kurzer Druck Licht und Bettlampe zusammen aus; am Tag
    leuchtet die Bettlampe mit, auch wenn der Hauptschalter noch aus ist; der Not-Aus schaltet abends genauso
    aus wie der Hauptschalter (Nachtlicht, PC ohne Standby)."""
    from custom_components.ha_wecker import zimmer as zimmer_modul

    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    zimmer.nach_wecker = True
    zimmer._kurz()
    await hass.async_block_till_done()
    assert not zimmer.nach_wecker and [d["entity_id"] for d in _nur(rufe, "light.turn_off")][:1] == ["light.haupt"]
    # Hauptschalter aus, der Nachlauf ist vorbei, am Tag brennt das Licht: die Bettlampe leuchtet mit
    await _koppel_haupt(hass, False, 310)
    uhr.t += 300
    hass.states.async_set("light.haupt", "on", {"brightness": 100})
    await hass.async_block_till_done()
    assert zimmer._bett_modus() == "licht"
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    assert zimmer._bett_modus() == "aus"
    # abends: der Not-Aus schaltet aus wie der Hauptschalter
    await _koppel_haupt(hass, True, 320)
    monkeypatch.setattr(zimmer_modul.Zimmer, "nacht", property(lambda self: True))
    rufe.clear()
    _koppel(hass, haupt=True, nothalt=True, lauf=330, zaehler={"start": 0, "hauptschalter": 1, "nothalt": 1})
    await hass.async_block_till_done()
    aus = [d for d in _nur(rufe, "script.turn_on") if d["entity_id"] == "script.aus"]
    assert zimmer.sperre and zimmer.nacht_szene
    assert aus and aus[-1]["variables"] == {"standby": False, "frist_s": 120}


async def test_zimmer_abfahrt_segmente_werden_rot(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 18.12.2026: vor der Abfahrt leuchtet die Bettlampe wie sonst, ihre Segmente werden von unten nach
    oben hellrot - das letzte, wenn die Zeit erreicht ist."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=40)
    zimmer.cfg["abfahrt_zeit"] = "sensor.abfahrt"
    hass.states.async_set("light.bett", "on", {"segmente": 15})

    def in_minuten(m: float) -> None:
        hass.states.async_set("sensor.abfahrt", (dt_util.utcnow() + timedelta(minutes=m)).isoformat())

    in_minuten(90.5)                                 # die Haelfte der drei Stunden ist um: 7 von 15
    hass.states.async_set("binary_sensor.fenster", "on")
    await hass.async_block_till_done()
    an = [d for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    assert an[-1]["color_temp_kelvin"] == zimmer.cfg["licht_k"] and an[-1]["brightness_pct"] == 40 and "effect" not in an[-1]
    seg = _nur(rufe, "govee_lokal.segmente_setzen")
    assert seg[-1]["segmente"] == [1, 2, 3, 4, 5, 6, 7] and seg[-1]["rgb_color"] == [255, 40, 25]
    assert seg[-2]["segmente"] == list(range(8, 16)) and min(seg[-2]["rgb_color"]) > 120    # der Rest: weiss, nicht aus
    assert zimmer.bett_stand == "abfahrt:40:7"
    # zwoelf Minuten spaeter: das naechste - ohne das Licht neu zu stellen
    rufe.clear()
    in_minuten(78)
    zimmer._abend_minute()
    await hass.async_block_till_done()
    assert _nur(rufe, "govee_lokal.segmente_setzen")[-1]["segmente"] == list(range(1, 9))
    assert not [d for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    # eine Minute vor der Abfahrt fehlt noch das letzte, zur Abfahrtszeit sind es alle
    in_minuten(1)
    zimmer._abend_minute()
    await hass.async_block_till_done()
    assert len(_nur(rufe, "govee_lokal.segmente_setzen")[-1]["segmente"]) == 14
    in_minuten(-0.1)
    zimmer._abend_minute()
    await hass.async_block_till_done()
    assert len(_nur(rufe, "govee_lokal.segmente_setzen")[-1]["segmente"]) == 15
    # das Fenster ist vorbei: wieder die Lampe wie sonst
    hass.states.async_set("binary_sensor.fenster", "off")
    await hass.async_block_till_done()
    assert zimmer.bett_stand.split(":")[0] in ("licht", "lava")


async def _koppel_haupt(hass, haupt: bool, lauf: int) -> None:
    _koppel(hass, haupt=haupt, lauf=lauf, zaehler={"start": 0, "hauptschalter": 0, "nothalt": 0})
    await hass.async_block_till_done()


async def test_zimmer_doppeldruck_schaltet_die_automatik(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    await _druck(hass, uhr, 1)
    uhr.t += 0.1
    await _druck(hass, uhr, 2)
    await _weiter(hass, 1)
    assert len(_nur(rufe, "switch.toggle")) == 1
    assert not _nur(rufe, "light.turn_off")              # der Doppeldruck schaltet das Licht nicht
    # der zweite Druck kommt an, waehrend der erste fuer Home Assistant noch gehalten ist (nur der Zaehler steigt)
    rufe.clear()
    uhr.t += 5
    _koppel(hass, start=True, druecke=3, lauf=310)
    await hass.async_block_till_done()
    uhr.t += 0.2
    _koppel(hass, start=True, druecke=4, lauf=310)
    await hass.async_block_till_done()
    uhr.t += 0.1
    _koppel(hass, start=False, druecke=4, lauf=310)
    await hass.async_block_till_done()
    await _weiter(hass, 1)
    assert len(_nur(rufe, "switch.toggle")) == 1 and not _nur(rufe, "light.turn_off")


async def test_zimmer_dimmen_haelt_beim_loslassen(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Lang halten faehrt die Rampe, loslassen stellt genau den Wert - und die Zahl vom Display gilt."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=35)
    zimmer.hoch = True
    await _druck(hass, uhr, 1, halten=True)
    await _weiter(hass, 0.7)
    await asyncio.sleep(0.05)
    befehle = _nur(rufe, "shelly.command")
    assert befehle[0]["params"] == {"id": 0, "on": True, "brightness": 100, "transition_duration": round(65 / 9.9, 2)}
    uhr.t += 2.0                                           # zwei Sekunden gehalten: 35 + 19,8
    hass.states.async_set("input_text.dimmwert", "alt")
    _koppel(hass, start=False, druecke=1, lauf=303)
    await asyncio.sleep(0.05)
    hass.states.async_set("input_text.dimmwert", "12345:57")   # am Display standen 57
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    befehle = _nur(rufe, "shelly.command")
    assert [b["params"]["brightness"] for b in befehle[1:]] == [55, 57]
    assert befehle[1]["params"]["transition_duration"] == 0.5 and "on" not in befehle[1]["params"]
    assert zimmer.hoch is False                            # beim naechsten Mal geht es herunter


async def test_zimmer_dimmen_nimmt_die_bettlampe_mit(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=60)
    hass.states.async_set("light.bett", "on", {"brightness": 153})
    zimmer.bett_stand, zimmer.hoch = "lava:60", False
    zimmer.cfg["bett_takt_s"] = 0.01
    await _druck(hass, uhr, 1, halten=True)
    rufe.clear()
    await _weiter(hass, 0.7)
    await asyncio.sleep(0.05)
    uhr.t += 1.0
    await asyncio.sleep(0.05)
    uhr.t += 1.0
    await asyncio.sleep(0.05)
    unterwegs = [d["brightness_pct"] for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    assert 50 in unterwegs and 40 in unterwegs                       # sie laeuft mit, waehrend gehalten wird
    _koppel(hass, start=False, druecke=1, lauf=303)
    await asyncio.sleep(0.5)
    await hass.async_block_till_done()
    assert _nur(rufe, "shelly.command")[-1]["params"]["brightness"] == 40
    assert _nur(rufe, "light.turn_on")[-1] == {"entity_id": "light.bett", "brightness_pct": 40}
    assert zimmer.bett_stand == "lava:40"


async def test_zimmer_bettlampe_dimmt_hin_statt_zu_springen(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Brennt die Bettlampe schon, faehrt eine neue Helligkeit in Schritten hin (Max am 27.12.2026)."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=60)
    zimmer.cfg["bett_dimm_s"], zimmer.cfg["bett_takt_s"] = 0.2, 0.05
    hass.states.async_set("light.bett", "on", {"brightness": 153})          # 60 %
    rufe.clear()
    zimmer._bett_stellen("light.bett", 20, effect="Sky")
    await asyncio.sleep(0.4)
    await hass.async_block_till_done()
    weg = [d for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    werte = [d["brightness_pct"] for d in weg]
    assert werte == [50, 40, 30, 20]                                         # vier Schritte hinunter, keiner ueber 60
    assert weg[0].get("effect") == "Sky" and all("effect" not in d for d in weg[1:])
    # Kommt unterwegs etwas Neues, hoert die alte Rampe auf und die neue faehrt vom Stand der Lampe
    rufe.clear()
    hass.states.async_set("light.bett", "on", {"brightness": 51})           # 20 %
    zimmer._bett_stellen("light.bett", 80)
    await asyncio.sleep(0.07)
    hass.states.async_set("light.bett", "on", {"brightness": 89})           # 35 %
    zimmer._bett_stellen("light.bett", 5)
    await asyncio.sleep(0.4)
    await hass.async_block_till_done()
    werte = [d["brightness_pct"] for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    assert werte[-1] == 5 and 80 not in werte
    # War sie aus, geht sie gleich mit dem Zielwert an
    rufe.clear()
    hass.states.async_set("light.bett", "off")
    zimmer._bett_stellen("light.bett", 40)
    await hass.async_block_till_done()
    assert _nur(rufe, "light.turn_on") == [{"entity_id": "light.bett", "brightness_pct": 40}]


async def test_zimmer_demo_laesst_pc_und_schreibtisch(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Demo-Modus: die Box reagiert wie immer, nur die Skripte fuer PC und Schreibtisch laufen nicht."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("input_boolean.demo", "on")
    await hass.async_block_till_done()
    rufe.clear()
    schalter = _Schalter(hass)
    await schalter(haupt=False)
    assert not _nur(rufe, "script.turn_on") and not _nur(rufe, "script.turn_off")
    assert _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt"}]      # das Licht geht trotzdem aus
    rufe.clear()
    await schalter(haupt=True)
    assert not _nur(rufe, "script.turn_on") and {"entity_id": "light.haupt"} in _nur(rufe, "light.turn_on")
    await schalter(nothalt=True)
    assert zimmer.sperre and not _nur(rufe, "script.turn_on")
    assert zimmer._led_soll()["nothalt"] == (True, 500, False, "rot")  # noqa: SLF001


async def test_zimmer_wandtaster_alles_aus_und_zurueck(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Licht an, Druck am Wandtaster: Dosen und Bettlampe gehen mit aus; beim Wiedereinschalten kommen sie zurueck."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    monkeypatch.setitem(ZIMMER_CFG, "wandtaster", ["event.wand"])
    monkeypatch.setitem(ZIMMER_CFG, "wand_geraete", ["switch.tisch", "switch.saeule"])
    hass.states.async_set("switch.tisch", "on")
    hass.states.async_set("switch.saeule", "off")
    hass.states.async_set("event.wand", "unknown")
    for d in ("turn_on", "turn_off"):
        async_mock_service(hass, "switch", d)
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    # das Licht geht ohne Taster aus: nichts
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    assert zimmer.wand_weg is None
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    rufe.clear()
    # Druck, dann geht das Licht aus
    hass.states.async_set("event.wand", "2026-12-16T18:00:00.000+00:00", {"event_type": "single_push"})
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    assert zimmer.wand_weg == ["switch.tisch"]
    assert _nur(rufe, "switch.turn_off") == [{"entity_id": ["switch.tisch"]}]
    assert zimmer._bett_modus() == "aus"  # noqa: SLF001
    rufe.clear()
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    assert zimmer.wand_weg is None
    assert _nur(rufe, "switch.turn_on") == [{"entity_id": ["switch.tisch"]}]


async def test_zimmer_wandtaster_am_abend_gibt_erst_normales_licht(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """26.12.2026: am Abend war per Wandtaster alles aus. Der naechste Druck schaltet das Hauptlicht ein - es bleibt
    drei Minuten an (kein sofortiges Aus durch den Abendmodus), erst danach uebernimmt die Bettlampe."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    from custom_components.ha_wecker import zimmer as zimmer_modul

    monkeypatch.setattr(zimmer_modul, "_stunde", lambda: 22.0)
    monkeypatch.setitem(ZIMMER_CFG, "wandtaster", ["event.wand"])
    monkeypatch.setitem(ZIMMER_CFG, "wand_geraete", ["switch.tisch"])
    hass.states.async_set("switch.tisch", "on")
    hass.states.async_set("event.wand", "unknown")
    for d in ("turn_on", "turn_off"):
        async_mock_service(hass, "switch", d)
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("switch.automatik", "on")
    await hass.async_block_till_done()
    zimmer.abend = False
    zimmer.wand_weg = ["switch.tisch"]               # vorher: am Wandtaster alles aus
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    rufe.clear()
    hass.states.async_set("event.wand", "2026-12-26T21:00:00.000+00:00", {"event_type": "single_push"})
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    await _weiter(hass, 60)
    zimmer._abend_minute()  # noqa: SLF001
    await hass.async_block_till_done()
    assert zimmer.wand_weg is None and not zimmer.abend
    assert _nur(rufe, "light.turn_off") == [], "das Hauptlicht bleibt erst einmal an"
    await _weiter(hass, 200)
    assert zimmer.abend and _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt"}]


async def test_zimmer_abend(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Ab 21 Uhr in der gemuetlichen Stufe: Hauptlicht aus, Bettlampe Abendszene, Saeulen-Dose aus."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    from custom_components.ha_wecker import zimmer as zimmer_modul

    stunde = [20.5]
    monkeypatch.setattr(zimmer_modul, "_stunde", lambda: stunde[0])
    monkeypatch.setitem(ZIMMER_CFG, "wandtaster", ["event.wand"])
    monkeypatch.setitem(ZIMMER_CFG, "wand_geraete", ["switch.tisch", "switch.saeule"])
    monkeypatch.setitem(ZIMMER_CFG, "abend_aus", ["switch.saeule"])
    hass.states.async_set("switch.tisch", "on")
    hass.states.async_set("switch.saeule", "on")
    hass.states.async_set("event.wand", "unknown")
    for d in ("turn_on", "turn_off"):
        async_mock_service(hass, "switch", d)
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("switch.automatik", "on")
    await hass.async_block_till_done()
    rufe.clear()
    zimmer._abend_minute()  # noqa: SLF001
    assert not zimmer.abend
    stunde[0] = 21.0
    zimmer._abend_minute()  # noqa: SLF001
    await hass.async_block_till_done()
    assert zimmer.abend
    assert _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt"}]
    assert _nur(rufe, "switch.turn_off") == [{"entity_id": ["switch.saeule"]}]
    hass.states.async_set("light.haupt", "off")
    hass.states.async_set("switch.saeule", "off")
    await hass.async_block_till_done()
    assert zimmer._bett_modus() == "abend"  # noqa: SLF001
    led = zimmer._led_soll()  # noqa: SLF001
    assert led["start"][0] is True and led["nothalt"][0] is True and "verlauf" in led["nothalt"][3]
    assert {"entity_id": "light.bett", "brightness_pct": 70, "effect": "Dreamland"} in _nur(rufe, "light.turn_on")
    # am PC oder bei offener Druckertuer (Arbeitslicht): das normale Licht kommt, der Abendmodus ruht
    rufe.clear()
    hass.states.async_set("input_boolean.arbeitslicht", "on")
    await hass.async_block_till_done()
    assert not zimmer.abend and {"entity_id": "light.haupt", "transition": 1} in _nur(rufe, "light.turn_on")
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    await _weiter(hass, 2)
    assert not zimmer.abend and {"entity_id": "light.haupt"} not in _nur(rufe, "light.turn_off")
    # Arbeitslicht weg: wieder Abend, das Hauptlicht geht aus
    rufe.clear()
    hass.states.async_set("input_boolean.arbeitslicht", "off")
    await hass.async_block_till_done()
    assert zimmer.abend and _nur(rufe, "light.turn_off") == [{"entity_id": "light.haupt"}]
    hass.states.async_set("light.haupt", "off")
    await hass.async_block_till_done()
    # Start kurz: Abendlicht aus - und wieder an, ohne das Hauptlicht zu schalten
    rufe.clear()
    zimmer._kurz()  # noqa: SLF001
    await hass.async_block_till_done()
    assert not zimmer.abend and zimmer._bett_modus() != "abend"  # noqa: SLF001
    zimmer._kurz()  # noqa: SLF001
    await hass.async_block_till_done()
    assert zimmer.abend
    assert not [r for r in rufe if r[0] == "light.turn_on" and r[1].get("entity_id") == "light.haupt"]
    # Wandtaster im Abendmodus: das Licht geht kurz an - alles aus
    rufe.clear()
    hass.states.async_set("event.wand", "2026-12-16T21:10:00.000+00:00", {"event_type": "single_push"})
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    zimmer._abend_licht_an()  # noqa: SLF001
    await hass.async_block_till_done()
    assert not zimmer.abend and zimmer.wand_weg == ["switch.tisch"]
    assert _nur(rufe, "light.turn_off")[0] == {"entity_id": "light.haupt"}
    hass.states.async_set("light.haupt", "off")
    hass.states.async_set("switch.tisch", "off")
    await hass.async_block_till_done()
    assert zimmer._bett_modus() == "aus"  # noqa: SLF001
    # noch einmal: zurueck - erst normales Licht (seit 2.72.0), nach der Pause wieder Abend; die Saeule bleibt aus
    rufe.clear()
    uhr.vor(10) if hasattr(uhr, "vor") else None
    hass.states.async_set("event.wand", "2026-12-16T21:20:00.000+00:00", {"event_type": "single_push"})
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    assert zimmer.wand_weg is None and not zimmer.abend
    assert _nur(rufe, "switch.turn_on") == [{"entity_id": ["switch.tisch"]}]
    assert {"entity_id": "light.haupt"} not in _nur(rufe, "light.turn_off")
    await _weiter(hass, 200)
    assert zimmer.abend and {"entity_id": "light.haupt"} in _nur(rufe, "light.turn_off")


async def test_zimmer_hauptschalter_und_not_aus(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("switch.automatik", "on")
    await hass.async_block_till_done()
    rufe.clear()
    schalter = _Schalter(hass)
    await schalter(haupt=False)
    assert _nur(rufe, "script.turn_on") == [{"entity_id": "script.aus"}]
    assert _nur(rufe, "script.turn_off") == [{"entity_id": "script.an"}]
    assert _nur(rufe, "switch.turn_off") == [{"entity_id": "switch.automatik"}]
    rufe.clear()
    await schalter(haupt=True)
    assert _nur(rufe, "script.turn_on") == [{"entity_id": "script.an"}]
    # Not-Aus: alles aus und Sperre - der Hauptschalter schaltet nichts ein
    rufe.clear()
    await schalter(nothalt=True)
    assert zimmer.sperre and _nur(rufe, "script.turn_on") == [{"entity_id": "script.aus"}]
    assert hass.states.get("binary_sensor.schaltbox_not_aus_sperre").state == "on"
    assert zimmer._led_soll()["nothalt"] == (True, 500, False, "rot")  # noqa: SLF001
    rufe.clear()
    await schalter(nothalt=False)
    assert zimmer.sperre and not _nur(rufe, "script.turn_on")
    await schalter(haupt=False)
    assert not zimmer.sperre and not _nur(rufe, "script.turn_on")   # die Sperre endet, geschaltet wird nichts
    await schalter(haupt=True)
    assert _nur(rufe, "script.turn_on") == [{"entity_id": "script.an"}]


async def test_zimmer_not_aus_beim_klingeln_beendet_nur_den_wecker(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("binary_sensor.klingelt", "on")
    await hass.async_block_till_done()
    assert zimmer.wecker == "klingelt" and zimmer._led_soll() == {"alle": (True, 500, False, "bunt", 100, "rot")}  # noqa: SLF001
    assert re.sub(r"&(nacht|hell)=\d+", "", _led_befehle(aioclient_mock)[-1]) == "/api/led/alle?an=1&farbe=bunt&effekt=fest&sfarbe=rot&seffekt=fest&shell=100&blinken=500"
    rufe.clear()
    schalter = _Schalter(hass)
    await schalter(nothalt=True)
    assert zimmer.wecker == "loesen" and not zimmer.sperre
    assert not _nur(rufe, "script.turn_on")               # nichts geht aus
    assert zimmer._led_soll()["nothalt"] == (True, 150, False, "rot")  # noqa: SLF001
    hass.states.async_set("binary_sensor.klingelt", "off")
    await schalter(nothalt=False)
    assert zimmer.wecker == "aus" and zimmer.nach_wecker is True


async def test_zimmer_box_kommt_zurueck_ohne_zu_schalten(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Nach einem Neustart der Box wird ihre Stellung uebernommen - keine Flanke, kein Skript."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    _koppel(hass, haupt=False, lauf=5)                    # neu gestartet, Hauptschalter steht jetzt auf Aus
    await hass.async_block_till_done()
    assert not _nur(rufe, "script.turn_on") and zimmer.haupt is False


async def test_zimmer_bettlampe_folgt_der_lage(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=84)
    # Hauptlicht an, PC laeuft: Lavalampe, so hell wie das Hauptlicht
    assert zimmer.bett_stand == "lava:84"
    hass.states.async_set("light.bett", "on", {"brightness": 214})
    hass.states.async_set("light.haupt", "on", {"brightness": 128})
    await hass.async_block_till_done()
    assert _nur(rufe, "light.turn_on")[-1] == {"entity_id": "light.bett", "brightness_pct": 50}
    # mit Automatik haelt sie ihre eigene Stufe, auch wenn das Hauptlicht weit heruntergeht
    hass.states.async_set("switch.automatik", "on")
    hass.states.async_set("light.haupt", "on", {"brightness": 26})
    await hass.async_block_till_done()
    assert zimmer.bett_stand == "lava:50"
    # ... und sie laeuft auch nicht mit, wenn die Automatik das Hauptlicht hoeher stellt: ihre Stufe steht fest
    rufe.clear()
    hass.states.async_set("light.haupt", "on", {"brightness": 200})
    await hass.async_block_till_done()
    assert zimmer.bett_stand == "lava:50" and not _nur(rufe, "light.turn_on")
    hass.states.async_set("light.haupt", "on", {"brightness": 26})
    await hass.async_block_till_done()
    # am PC mit Automatik: sie leuchtet als Licht mit, weiss und so hell wie das Hauptlicht (in Fuenferschritten)
    hass.states.async_set("input_boolean.arbeitslicht", "on")
    await hass.async_block_till_done()
    assert _nur(rufe, "light.turn_on")[-1] == {"entity_id": "light.bett", "color_temp_kelvin": 4000, "brightness_pct": 10}
    assert zimmer.bett_stand == "licht:10" and not _nur(rufe, "light.turn_off")
    hass.states.async_set("light.bett", "off")
    hass.states.async_set("input_boolean.arbeitslicht", "off")
    await hass.async_block_till_done()
    assert _nur(rufe, "light.turn_on")[-1] == {"entity_id": "light.bett", "brightness_pct": 50, "effect": "ZDP Trio"}
    # von Hand ausgemacht: sie bleibt aus, auch wenn das Hauptlicht sich aendert
    hass.states.async_set("light.bett", "on", {"brightness": 128})
    await hass.async_block_till_done()
    hass.states.async_set("light.bett", "off")
    await hass.async_block_till_done()
    assert zimmer.bett_stand == "hand:lava"
    rufe.clear()
    hass.states.async_set("light.haupt", "on", {"brightness": 200})
    await hass.async_block_till_done()
    assert not [d for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.bett"]
    # von Hand wieder an: sie folgt wieder
    hass.states.async_set("light.bett", "on", {"brightness": 128})
    await hass.async_block_till_done()
    assert zimmer.bett_stand.startswith("lava:")


async def test_zimmer_hauptlicht_gleicht_die_bettlampe_aus(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=60)
    hass.states.async_set("light.bett", "on", {"brightness": 153})
    await hass.async_block_till_done()
    rufe.clear()
    hass.states.async_set("light.bett", "unavailable")
    await hass.async_block_till_done()
    await _weiter(hass, 6)
    assert _nur(rufe, "light.turn_on")[-1] == {"entity_id": "light.haupt", "brightness_pct": 72, "transition": 1}
    assert zimmer.ausgleich == 12
    hass.states.async_set("light.haupt", "on", {"brightness": 184})
    hass.states.async_set("light.bett", "on", {"brightness": 153})
    await hass.async_block_till_done()
    await _weiter(hass, 3)
    haupt = [d for d in _nur(rufe, "light.turn_on") if d["entity_id"] == "light.haupt"]
    assert haupt[-1]["brightness_pct"] == 60 and zimmer.ausgleich == 0


async def test_zimmer_merker_ueberstehen_neuladen(hass: HomeAssistant, aioclient_mock, monkeypatch, hass_storage) -> None:
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    await _Schalter(hass)(nothalt=True)
    assert zimmer.sperre
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with patch_box_events():
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    neu = hass.data[DOMAIN][entry.entry_id].zimmer
    assert neu is not zimmer and neu.aktiv and neu.sperre


async def test_zimmer_einstellen(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """LED-Regeln und Zeiten lassen sich im Betrieb verstellen, bleiben ueber ein Neuladen und werden geprueft."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    hass.states.async_set("switch.automatik", "on")
    await hass.async_block_till_done()
    await _weiter(hass, 2)
    assert zimmer._led_soll() == {"start": (True, 0, False, "gruen:atmen:4000"), "nothalt": (True, 0, False, "orange:verlauf:12000:violett")}  # noqa: SLF001
    antwort = await hass.services.async_call(
        DOMAIN, "zimmer_einstellen", {"werte": {"led_blau_automatik": "aus", "led_gruen_automatik": "blinkt", "lang_s": 0.8}},
        blocking=True, return_response=True,
    )
    assert antwort["einstellungen"]["led_blau_automatik"] == "aus" and antwort["einstellungen"]["lang_s"] == 0.8
    await hass.async_block_till_done()
    assert zimmer._led_soll() == {"start": (True, 1000, False, "gruen"), "nothalt": (False, 0, False, "orange")}  # noqa: SLF001
    assert [re.sub(r"&nacht=\d", "", x) for x in _led_befehle(aioclient_mock)[-2:]] == ["/api/led/start?an=1&farbe=gruen&effekt=fest&hell=100&blinken=1000", "/api/led/nothalt?an=0"]
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "zimmer_einstellen", {"werte": {"lang_s": 99}}, blocking=True)
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "zimmer_einstellen", {"werte": {"gibt_es_nicht": 1}}, blocking=True)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with patch_box_events():
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id].zimmer.cfg["led_blau_automatik"] == "aus"


async def test_zimmer_szene_vorschau(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Die Vorschau zeigt eine Szene, gilt nicht als Handbedienung und stellt danach das alte Bild wieder her."""
    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=50)
    await _weiter(hass, 2)
    stand = zimmer.bett_stand
    assert stand.startswith("lava:")
    rufe.clear()
    await hass.services.async_call(DOMAIN, "zimmer_einstellen", {"vorschau": "Natur · Fire", "vorschau_s": 5}, blocking=True)
    await hass.async_block_till_done()
    an = _nur(rufe, "light.turn_on")
    assert an and an[-1]["effect"] == "Natur · Fire"
    hass.states.async_set("light.bett", "on", {"brightness": 128, "effect": "Natur · Fire"})
    await hass.async_block_till_done()
    assert zimmer.bett_stand == stand
    rufe.clear()
    await _weiter(hass, 6)
    an = _nur(rufe, "light.turn_on")
    assert an and an[-1]["effect"] == zimmer.cfg["szene_lava"] and zimmer.bett_stand == stand
    # eine neue Szene fuer den laufenden Modus wird gleich gezeigt
    rufe.clear()
    await hass.services.async_call(DOMAIN, "zimmer_einstellen", {"werte": {"szene_lava": "Natur · Ocean"}}, blocking=True)
    await hass.async_block_till_done()
    assert _nur(rufe, "light.turn_on")[-1]["effect"] == "Natur · Ocean"


async def test_zimmer_abwesend(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    """Max am 30.12.2026: "ich bin nicht da" - nichts reagiert, LEDs weiss/rot, Wandtaster dreimal beendet es."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    from custom_components.ha_wecker.zimmer import abwesend

    zimmer, rufe, uhr = await _zimmer(hass, aioclient_mock, monkeypatch, licht=60)
    async_mock_service(hass, "input_select", "select_option")
    async_mock_service(hass, "switch", "turn_off")
    async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set("input_select.taster", "normal")
    hass.states.async_set("switch.automatik", "on")
    hass.states.async_set("light.bett", "on", {"brightness": 100})
    async_mock_service(hass, "homeassistant", "turn_off")
    hass.states.async_set("switch.saeule", "on")
    zimmer.cfg["wecker_an"] = ["switch.saeule"]
    hass.states.async_set("event.wand", "2026-12-30T10:00:00+00:00", {"event_type": "single_push"})
    zimmer.cfg["abwesend_taster"] = "input_select.taster"
    jetzt = dt_util.utcnow()
    hass.states.async_set("sun.sun", "above_horizon", {
        "next_setting": (jetzt + timedelta(hours=5)).isoformat(), "next_rising": (jetzt + timedelta(hours=20)).isoformat()})
    await hass.async_block_till_done()
    rufe.clear()
    schalter = next(s.entity_id for s in hass.states.async_all("switch") if s.entity_id.endswith("_abwesend"))

    zimmer.abwesend_setzen(True, "Test")              # (switch.turn_on ist hier eine Attrappe fuer die Automatik)
    await hass.async_block_till_done()
    assert zimmer.abwesend and abwesend(hass) and hass.states.get(schalter).state == "on"
    assert ("switch.turn_off", {"entity_id": "switch.automatik"}) in rufe
    assert ("input_select.select_option", {"entity_id": "input_select.taster", "option": "weiterleiten"}) in rufe
    assert ("light.turn_off", {"entity_id": "light.haupt"}) in rufe          # mitten am Tag: Hauptlicht aus
    assert ("light.turn_off", {"entity_id": "light.bett"}) in rufe           # Bettlampe und Saeule aus
    assert ("homeassistant.turn_off", {"entity_id": "switch.saeule"}) in rufe
    hass.states.async_set("light.bett", "off")
    hass.states.async_set("switch.saeule", "off")
    assert zimmer._led_soll() == {"alle": (True, 0, False, "weiss:saege:2000:rot", 100, "weiss:saege:2000:rot")}
    assert re.sub(r"&nacht=\d+", "", _led_befehle(aioclient_mock)[-1]) == (
        "/api/led/alle?an=1&farbe=weiss&effekt=saege&periode=2000&farbe2=rot&hell=100"
        "&sfarbe=weiss&seffekt=saege&shell=100&speriode=2000&sfarbe2=rot")
    hass.states.async_set("light.haupt", "off")
    hass.states.async_set("switch.automatik", "off")
    await hass.async_block_till_done()
    rufe.clear()

    # Wecker, Timer, Automatik: nichts
    hass.states.async_set("binary_sensor.klingelt", "on")
    hass.states.async_set("binary_sensor.timer", "on")
    await hass.async_block_till_done()
    assert zimmer.wecker == "aus" and zimmer._led_soll()["alle"][3].startswith("weiss:saege")
    assert not [r for r in rufe if r[0].startswith("light.")]
    hass.states.async_set("binary_sensor.klingelt", "off")
    hass.states.async_set("binary_sensor.timer", "off")
    hass.states.async_set("switch.automatik", "on")                          # jemand schaltet die Automatik ein
    await hass.async_block_till_done()
    assert ("switch.turn_off", {"entity_id": "switch.automatik"}) in rufe
    hass.states.async_set("switch.automatik", "off")
    await hass.async_block_till_done()
    rufe.clear()

    hass.states.async_set("light.bett", "on", {"brightness": 100})           # jemand schaltet die Bettlampe ein
    await hass.async_block_till_done()
    assert ("light.turn_off", {"entity_id": "light.bett"}) in rufe
    hass.states.async_set("light.bett", "off")
    await hass.async_block_till_done()
    rufe.clear()

    # eine Stunde vor Sonnenuntergang wird der Wandtaster normal, eine Stunde nach Sonnenaufgang abgekoppelt
    hass.states.async_set("sun.sun", "above_horizon", {
        "next_setting": (jetzt + timedelta(minutes=50)).isoformat(), "next_rising": (jetzt + timedelta(hours=16)).isoformat()})
    await hass.async_block_till_done()
    assert ("input_select.select_option", {"entity_id": "input_select.taster", "option": "normal"}) in rufe
    assert not [x for x in rufe if x[0].startswith("light.")]                # das Licht geht nicht von selbst an
    hass.states.async_set("light.haupt", "on")                               # Druck am Wandtaster
    await hass.async_block_till_done()
    rufe.clear()
    hass.states.async_set("sun.sun", "below_horizon", {})
    hass.states.async_set("sun.sun", "above_horizon", {
        "next_setting": (jetzt + timedelta(hours=8)).isoformat(), "next_rising": (jetzt + timedelta(hours=23, minutes=30)).isoformat()})
    await hass.async_block_till_done()
    assert not [r for r in rufe if r[0].startswith("light.")]                # erst 30 min nach Aufgang: bleibt an
    hass.states.async_set("sun.sun", "above_horizon", {
        "next_setting": (jetzt + timedelta(hours=7)).isoformat(), "next_rising": (jetzt + timedelta(hours=22, minutes=50)).isoformat()})
    await hass.async_block_till_done()
    assert ("light.turn_off", {"entity_id": "light.haupt"}) in rufe
    assert ("input_select.select_option", {"entity_id": "input_select.taster", "option": "weiterleiten"}) in rufe
    rufe.clear()

    # Wandtaster: ein und zwei Druecke tun nichts, drei binnen drei Sekunden beenden es
    zimmer.cfg["wandtaster"] = ["event.wand"]
    def druck(n, art="single_push"):
        alt = hass.states.get("event.wand")
        hass.states.async_set("event.wand", f"2026-12-30T11:00:{n:02d}+00:00", {"event_type": art})
        zimmer._wand_gemeldet(type("E", (), {"data": {"old_state": alt, "new_state": hass.states.get("event.wand")}})())
    druck(1); await hass.async_block_till_done()
    uhr.t += 1
    druck(2); await hass.async_block_till_done()
    assert zimmer.abwesend
    uhr.t += 10                                                              # zu spaet: zaehlt von vorn
    druck(3); await hass.async_block_till_done()
    assert zimmer.abwesend
    uhr.t += 1
    druck(4, "double_push"); await hass.async_block_till_done()
    assert not zimmer.abwesend and not abwesend(hass) and hass.states.get(schalter).state == "off"
    assert ("input_select.select_option", {"entity_id": "input_select.taster", "option": "normal"}) in rufe
    assert ("switch.turn_on", {"entity_id": "switch.automatik"}) in rufe      # war vorher an
    assert "alle" not in zimmer._led_soll()
