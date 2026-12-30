"""HA Wecker - Weckerliste der Android-App und Signalsaeule in Home Assistant.

Mehrere Geraetetypen in einer Integration:
- Wecker: die App meldet ihren Stand per Webhook (kein Dienst im Hintergrund,
          kein lokaler Server, nichts zum Abfragen). An ihm haengt der
          Weckablauf, der Hauptlicht und Saeule steuert - siehe ablauf.py.
- Saeule: Signalsaeule am Raspberry Pi Pico W (frueher Arduino UNO R4 WiFi) - Betriebsart Auto/Manuell/
          Ampel/Drucker, Status mit Ansage, einzelne Leuchten, Selbstdiagnose.
          In der Betriebsart "Ampel" zeichnet sie die Garagenampel nach
          (ampel.py), in "Drucker" zeigt sie, wie es dem 3D-Drucker geht
          (drucker.py).
- Garage: der Garagen-ESP des Peugeot 206 (Lichtschranke, rote Lampe, Funk zum
          Auto-ESP) - Ampel, Tor, Auto zu hoeren, verriegelt, Zuendung. Er
          meldet sich selbst an, siehe garage.py.
- Schaltbox: Hauptschalter, Starttaster, Not-Aus - siehe box.py.
- Kalender: die Kalender-App auf dem Handy, gelesen ueber das Add-on
          "Kalender-Bruecke" - zwei Kalender, Schicht, naechster Termin,
          Aufgaben; Schreiben geht als Auftrag an die App. Siehe kalender.py.

Bis November 2026 gab es eine dritte: die Relaisbox (ESP32). Sie ist draussen,
die Saeule hat ihre Aufgabe uebernommen.
"""
from __future__ import annotations

import copy
import logging
from datetime import datetime, timedelta
from typing import Any

from aiohttp.web import Request, Response, json_response

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_WEBHOOK_ID, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_TYP,
    DOMAIN,
    SIGNAL_UPDATE,
    SIGNAL_WECKER_ALLE,
    STORAGE_VERSION,
    TYP_BOX,
    TYP_GARAGE,
    TYP_KALENDER,
    TYP_SAEULE,
    TYP_WECKER,
)
from .ablauf import Weckablauf
from .ampel import Ampelmodus
from .drucker import Druckermodus
from .box import BoxCoordinator
from .zimmer import CONF_ZIMMER, Zimmer, zimmer_dienste
from .quittung import Quittierung, dienste_einrichten
from .garage import GarageCoordinator
from .kalender import KalenderCoordinator, kalender_dienste, schichtplan_fuer_app
from .saeule import SaeuleCoordinator
from .strom import Stromplan
from .weckbefehl import Weckbefehl, timer_klingelt_in, weckbefehl_dienste

_LOGGER = logging.getLogger(__name__)

# Ersatz-Wecken: so lange hat das Handy nach der Weckzeit Vorrang, und so lange klingelt es hoechstens von hier
ERSATZ_WARTEN_S = 30
ERSATZ_DAUER_S = 900

PLATFORMS_WECKER: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
]
PLATFORMS_SAEULE: list[Platform] = [
    Platform.SELECT,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
]
PLATFORMS_GARAGE: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
]


PLATFORMS_BOX: list[Platform] = [
    Platform.EVENT,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.TEXT,
]

PLATFORMS_KALENDER: list[Platform] = [
    Platform.CALENDAR,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]


def entry_typ(entry: ConfigEntry) -> str:
    """Geraetetyp eines Eintrags; alte Eintraege ohne Feld sind Wecker."""
    return entry.data.get(CONF_TYP, TYP_WECKER)


def platforms_fuer(entry: ConfigEntry) -> list[Platform]:
    typ = entry_typ(entry)
    if typ == TYP_SAEULE:
        return PLATFORMS_SAEULE
    if typ == TYP_GARAGE:
        return PLATFORMS_GARAGE
    if typ == TYP_BOX:
        return PLATFORMS_BOX
    if typ == TYP_KALENDER:
        return PLATFORMS_KALENDER
    return PLATFORMS_WECKER


class WeckerData:
    """Haelt den zuletzt gemeldeten Stand und verteilt Aktualisierungen."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.payload: dict[str, Any] | None = None
        self.ablauf: Any = None            # Weckablauf, siehe ablauf.py
        self.strom: Any = None             # Stromplan der Saeule, siehe strom.py
        self.befehl = Weckbefehl(hass, self)  # beenden/schlummern, siehe weckbefehl.py
        self.last_seen: datetime | None = None
        self._store: Store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._ersatz_ab: Any = None        # Zeitgeber: die naechste Weckzeit pruefen
        self._ersatz_ende: Any = None      # Zeitgeber: das Ersatz-Klingeln hoert von selbst auf

    # --- Konfiguration ------------------------------------------------

    @property
    def webhook_id(self) -> str:
        return self.entry.data[CONF_WEBHOOK_ID]

    @property
    def webhook_url(self) -> str:
        try:
            return webhook.async_generate_url(self.hass, self.webhook_id)
        except Exception:  # noqa: BLE001 - nur Anzeige
            return f"/api/webhook/{self.webhook_id}"

    # --- Zustand ------------------------------------------------------

    async def async_restore(self) -> None:
        """Letzten Stand nach einem Neustart wieder laden."""
        stored = await self._store.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("payload"), dict):
            self.payload = stored["payload"]
            self.last_seen = dt_util.parse_datetime(stored.get("last_seen") or "")
            if self.payload.get("ringing_ersatz"):
                # Home Assistant startete mitten im Ersatz-Klingeln neu: das ist vorbei
                self.payload.pop("ringing_ersatz", None)
                self.payload["ringing"] = False

    @callback
    def async_set_payload(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.last_seen = dt_util.utcnow()
        if self._ersatz_ende:                        # das Handy ist wieder da: es hat das Wort
            self._ersatz_ende()
            self._ersatz_ende = None
        self._verteilen()
        self.ersatz_planen()

    @callback
    def _verteilen(self) -> None:
        self._store.async_delay_save(self._data_to_save, 5)
        async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(self.entry.entry_id))
        async_dispatcher_send(self.hass, SIGNAL_WECKER_ALLE)

    # --- Ersatz-Wecken ------------------------------------------------
    # Max am 19.12.2026: "wenn das Handy mal leer ist oder so, moechte ich, dass er trotzdem klingelt."
    # Das Klingeln meldet sonst nur das Handy. Home Assistant kennt die Weckzeiten aber selbst: meldet sich das
    # Handy zur Weckzeit nicht (ERSATZ_WARTEN_S), gilt der Wecker hier als klingelnd - mit allem, was daran
    # haengt (Weckablauf, Licht, Saeule, Schaltbox). Beenden und Schlummern wirken dann hier statt im Handy.

    def _ersatz_termin(self) -> tuple[datetime, Any] | None:
        """(Zeitpunkt, Wecker-Nummer) des naechsten Weckrufs aus dem gespeicherten Stand."""
        from .ablauf import _termin_lesen, _termin_rechnen
        from .kalender import wecktage

        jetzt = dt_util.utcnow()
        arten = wecktage(self.hass)
        bester: tuple[datetime, Any] | None = None
        for a in ((self.payload or {}).get("alarms") or []):
            if not isinstance(a, dict) or not a.get("enabled"):
                continue
            if a.get("snoozed"):
                kandidat = _termin_lesen(a.get("snoozed_until"))
            else:
                kandidat = _termin_rechnen(a, jetzt, arten) or _termin_lesen(a.get("next_trigger"))
            if kandidat and kandidat > jetzt and (bester is None or kandidat < bester[0]):
                bester = (kandidat, a.get("id"))
        return bester

    @callback
    def ersatz_planen(self) -> None:
        if self._ersatz_ab:
            self._ersatz_ab()
            self._ersatz_ab = None
        termin = self._ersatz_termin()
        if termin is None:
            return
        zeit, nummer = termin

        @callback
        def _pruefen(_jetzt: datetime) -> None:
            self._ersatz_ab = None
            self._ersatz_klingeln(zeit, nummer)

        self._ersatz_ab = async_track_point_in_utc_time(self.hass, _pruefen, zeit + timedelta(seconds=ERSATZ_WARTEN_S))

    def _zuhause(self) -> bool:
        """Ist Max zu Hause? Gefragt wird das Auto in der Garage ("auto_drin" der Zimmersteuerung) - das Handy
        taugt dafuer nicht, es ist ja gerade stumm. Weiss es niemand, gilt: zu Hause (lieber einmal zu viel)."""
        for obj in self.hass.data.get(DOMAIN, {}).values():
            zimmer = getattr(obj, "zimmer", None)
            if zimmer is not None and getattr(zimmer, "abwesend", False):
                return False                         # als abwesend gemeldet (Schalter an der Zimmersteuerung)
            eid = zimmer.cfg.get("auto_drin") if zimmer is not None else None
            st = self.hass.states.get(eid) if eid else None
            if st is not None and st.state == "off":
                return False
        return True

    @callback
    def _ersatz_klingeln(self, zeit: datetime, nummer: Any) -> None:
        p = self.payload or {}
        if not self._zuhause():
            # Max am 19.12.2026: nur wenn er zu Hause ist - sonst klingelt es im leeren Zimmer
            if self.ablauf is not None:
                self.ablauf.notiz_extern("Ersatz-Wecken", "das Handy meldet sich nicht, das Auto ist aber weg - es bleibt still", "ok")
            self.ersatz_planen()
            return
        # Das Handy hat sich zur Weckzeit gemeldet (es klingelt dort, oder es wurde schon beendet): nichts tun
        if p.get("ringing") or (self.last_seen is not None and self.last_seen >= zeit - timedelta(seconds=5)):
            self.ersatz_planen()
            return
        p = copy.deepcopy(p)
        name = ""
        for a in (p.get("alarms") or []):
            if isinstance(a, dict) and a.get("id") == nummer:
                a["ringing"], a["snoozed"], a["snoozed_until"] = True, False, None
                name = str(a.get("name") or a.get("time") or "")
                if not a.get("days_mask") and not a.get("schichten"):
                    a["enabled"] = False             # einmaliger Wecker: er hat geklingelt
        p.update(ringing=True, ringing_id=nummer, ringing_ersatz=True, snoozed=False)
        self.payload = p
        if self.ablauf is not None:
            self.ablauf.notiz("Ersatz-Wecken", f"das Handy meldet sich nicht - Home Assistant weckt selbst ({name})", "ok")
        _LOGGER.warning("Wecker %s: das Handy meldet sich nicht, Home Assistant weckt selbst", name)
        self._verteilen()

        @callback
        def _genug(_jetzt: datetime) -> None:
            self._ersatz_ende = None
            self.ersatz_beenden()

        self._ersatz_ende = async_call_later(self.hass, ERSATZ_DAUER_S, _genug)

    @callback
    def ersatz_beenden(self, schlummern: bool = False) -> bool:
        """Das Ersatz-Klingeln beenden (oder vertagen). False = es klingelte gar nicht von hier."""
        if not (self.payload or {}).get("ringing_ersatz"):
            return False
        if self._ersatz_ende:
            self._ersatz_ende()
            self._ersatz_ende = None
        p = copy.deepcopy(self.payload)
        nummer = p.get("ringing_id")
        p.pop("ringing_ersatz", None)
        p.update(ringing=False, ringing_id=None, snoozed=schlummern)
        for a in (p.get("alarms") or []):
            if isinstance(a, dict) and a.get("id") == nummer:
                a["ringing"] = False
                if schlummern:
                    try:
                        minuten = max(1, int(a.get("snooze_minutes") or 10))
                    except (TypeError, ValueError):
                        minuten = 10
                    a["snoozed"], a["enabled"] = True, True
                    a["snoozed_until"] = (dt_util.now() + timedelta(minutes=minuten)).isoformat()
        self.payload = p
        self._verteilen()
        self.ersatz_planen()
        return True

    @callback
    def ersatz_stop(self) -> None:
        for ab in (self._ersatz_ab, self._ersatz_ende):
            if ab:
                ab()
        self._ersatz_ab = self._ersatz_ende = None

    async def async_flush(self) -> None:
        """Ausstehende Speicherung sofort schreiben (vor Unload/Reload)."""
        if self.payload is not None:
            await self._store.async_save(self._data_to_save())

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "payload": self.payload,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
        }



async def _setup_wecker(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = WeckerData(hass, entry)
    await data.async_restore()
    hass.data[DOMAIN][entry.entry_id] = data

    async def _handle_webhook(
        hass: HomeAssistant, webhook_id: str, request: Request
    ) -> Response:
        try:
            payload = await request.json()
        except ValueError:
            return Response(status=400, text="kein gueltiges JSON")
        if not isinstance(payload, dict):
            return Response(status=400, text="JSON-Objekt erwartet")
        # Solange es klingelt, fragt die App hier nach einem Befehl
        # (weckbefehl.py). Die Frage traegt den gewohnten Rumpf: ging die
        # Meldung "klingelt" verloren, holt die erste Frage sie nach.
        frage = payload.pop("befehl_frage", None)
        if frage is not None:
            if (payload.get("ringing") and not data.befehl.klingelt) or (
                timer_klingelt_in(payload) and not data.befehl.timer_klingelt
            ):
                data.async_set_payload(payload)
            warten = frage.get("warten", 0) if isinstance(frage, dict) else 0
            try:
                warten = float(warten)
            except (TypeError, ValueError):
                warten = 0
            timer = timer_klingelt_in(payload) and not payload.get("ringing")
            return json_response({"befehl": await data.befehl.abholen(warten, timer)})
        data.async_set_payload(payload)
        # Auch der klingelnde Timer fragt nach (seit App 2.16) - seine Frage bleibt offen
        if not payload.get("ringing") and not timer_klingelt_in(payload):
            data.befehl.verwerfen()
        # Die Antwort traegt den Schichtplan (seit 2.68.0): daraus plant die App
        # ihre Schicht-Wecker. Ohne Kalender bleibt es beim schlichten "ok".
        plan = schichtplan_fuer_app(hass)
        if plan is not None:
            return json_response({"ok": True, "schichtplan": plan})
        return Response(status=200, text="ok")

    webhook.async_register(
        hass,
        DOMAIN,
        "HA Wecker",
        data.webhook_id,
        _handle_webhook,
        allowed_methods=["POST"],
        local_only=False,
    )

    # Der Weckablauf haengt am Wecker, nicht an einem Leuchtmittel: hier liegen
    # die Weckzeiten. Die Geraete, die er steuert, stehen in anderen Eintraegen.
    weckbefehl_dienste(hass)
    data.ablauf = Weckablauf(hass, entry)
    # Die Steckdose der Saeule haengt am selben Weckplan. Sie schreibt ins
    # Protokoll des Weckablaufs, damit alles an einer Stelle nachzulesen ist.
    data.strom = Stromplan(hass, entry, data.ablauf.notiz_extern, data.ablauf.melden)
    data.ablauf.strom = data.strom
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_WECKER)
    data.ablauf.async_start()
    entry.async_on_unload(data.ablauf.async_stop)
    data.ersatz_planen()
    entry.async_on_unload(data.ersatz_stop)
    data.strom.async_start()
    entry.async_on_unload(data.strom.async_stop)


async def _setup_saeule(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = SaeuleCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id] = coordinator
    # Die Betriebsart "Ampel" braucht die Garage aus einem anderen Eintrag.
    # Sie faengt immer aus - absichtlich, siehe ampel.py.
    coordinator.ampel = Ampelmodus(hass, coordinator)
    entry.async_on_unload(coordinator.ampel.async_stop)
    # Die Betriebsart "Drucker" liest die Bambu-Lab-Integration (drucker.py).
    # Sie faengt ebenfalls aus, horcht aber von Anfang an: der Drucker-Sensor
    # soll auch gelten, wenn die Saeule auf Auto steht.
    coordinator.drucker = Druckermodus(hass, coordinator)
    entry.async_on_unload(coordinator.drucker.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_SAEULE)
    # Jede Aenderung kommt sofort ueber den Ereignisstrom
    coordinator.async_start_events()
    # Erst jetzt auf den Drucker hoeren: die Entitaeten stehen.
    coordinator.drucker.async_beobachten()


async def _setup_garage(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = GarageCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_GARAGE)
    coordinator.async_start_events()
    # Eine Saeule in der Betriebsart "Ampel" haengt an diesem Coordinator. Wird
    # der Garagen-Eintrag neu geladen, ist er ein neues Objekt - ohne diesen
    # Anruf horchte die Saeule ins Leere und bliebe auf dem letzten Bild
    # stehen (siehe ampel.py).
    for obj in hass.data[DOMAIN].values():
        if isinstance(obj, SaeuleCoordinator) and obj.ampel is not None:
            obj.ampel.async_garage_neu()


async def _setup_box(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = BoxCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        # Die Box antwortet im WLAN nicht. Liest das Display sie ueber die Adern, reicht der gemerkte
        # Stand zum Anfangen (box.py, "Gemerkter Stand") - sonst wartet der Eintrag wie bisher.
        if not await coordinator.async_aus_gemerktem_stand():
            raise
        _LOGGER.info("Schaltbox %s antwortet im WLAN nicht - Start mit dem gemerkten Stand, das Display meldet sie", coordinator.host)
    hass.data[DOMAIN][entry.entry_id] = coordinator
    # Meldungen, die am Starttaster quittiert werden (quittung.py) - und die
    # Aktionen dazu, einmal fuer alle Boxen.
    coordinator.quittung = Quittierung(hass, coordinator)
    await coordinator.quittung.async_start()
    dienste_einrichten(hass)
    # Zimmersteuerung (zimmer.py): Taster, Licht, Bettlampe und LEDs - nur, wenn in den Optionen eingerichtet
    coordinator.zimmer = None
    if isinstance(entry.options.get(CONF_ZIMMER), dict) and entry.options[CONF_ZIMMER]:
        coordinator.zimmer = Zimmer(hass, coordinator, entry.options[CONF_ZIMMER])
        await coordinator.zimmer.async_start()
        zimmer_dienste(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_BOX)
    coordinator.async_start_events()
    # zweiter Weg: das Display meldet den Stand der Box ueber die Adern (box.py)
    coordinator.async_start_kopplung()
    entry.async_on_unload(coordinator.async_stop_kopplung)


async def _setup_kalender(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # Laeuft das Add-on nicht, scheitert der erste Abruf und Home Assistant
    # versucht es von selbst wieder ("Einrichtung wird wiederholt").
    coordinator = KalenderCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id] = coordinator
    entry.async_on_unload(coordinator.nachfassen_abbrechen)

    # Schicht-Wecker haengen am Schichtplan: aendert er sich, muessen Weckablauf
    # und Stromplan neu rechnen - wie nach einer Meldung der App.
    gemerkt = {"arten": None}

    @callback
    def _plan_pruefen() -> None:
        arten = coordinator.wecktage
        if arten != gemerkt["arten"]:
            gemerkt["arten"] = arten
            async_dispatcher_send(hass, SIGNAL_WECKER_ALLE)

    entry.async_on_unload(coordinator.async_add_listener(_plan_pruefen))
    _plan_pruefen()
    # Bis 2.36 hiessen die Kalender "Termine" und "Vollstaendig"; seit 2.37.0 gibt es "Arbeit" und
    # "Persoenlich". Die alten Eintraege blieben sonst als tote Entitaeten stehen.
    registry = er.async_get(hass)
    for alt in ("termine", "vollstaendig"):
        if kennung := registry.async_get_entity_id("calendar", DOMAIN, f"{entry.entry_id}_{alt}"):
            registry.async_remove(kennung)
    kalender_dienste(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_KALENDER)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Eintrag einrichten."""
    hass.data.setdefault(DOMAIN, {})
    typ = entry_typ(entry)
    if typ == TYP_SAEULE:
        await _setup_saeule(hass, entry)
    elif typ == TYP_GARAGE:
        await _setup_garage(hass, entry)
    elif typ == TYP_BOX:
        await _setup_box(hass, entry)
    elif typ == TYP_KALENDER:
        await _setup_kalender(hass, entry)
    else:
        await _setup_wecker(hass, entry)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Eintrag wieder abbauen."""
    obj = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if isinstance(obj, (SaeuleCoordinator, GarageCoordinator)):
        await obj.async_stop_events()
    if getattr(obj, "quittung", None) is not None:
        await obj.quittung.async_stop()
    if getattr(obj, "zimmer", None) is not None:
        await obj.zimmer.async_stop()
    if isinstance(obj, WeckerData):
        webhook.async_unregister(hass, obj.webhook_id)
        obj.befehl.verwerfen()             # eine offene Frage der App entlassen
        # Sonst geht ein Push verloren, der kurz vor einem Neuladen ankam
        # (die verzoegerte Speicherung wartet 5 Sekunden).
        await obj.async_flush()

    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms_fuer(entry))
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded
