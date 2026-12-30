"""Schaltbox: eine Box mit Hauptschalter, Starttaster und Not-Aus.

Darin sitzt seit dem 5.12.2026 ein Raspberry Pi Pico W (vorher ein ESP32-S3);
die Firmware baut fuer beide und nennt ihre Hardware in /api/state ("board").

Drei Eingaenge (alle Schliesser nach GND) und zwei Leuchten (die LEDs im
Starttaster und im Not-Aus). Die Box meldet unter /api/state, was an ihr
steht, schiebt jede Aenderung sofort ueber einen Ereignisstrom und nimmt
Befehle fuer die beiden LEDs. Aufbau wie beim Garagen-ESP (garage.py), von dem
der Coordinator erbt; die Firmware liegt in firmware/schaltbox.

Die Box entscheidet nichts ueber andere Geraete, und Eingaenge und LEDs sind
getrennt (Firmware 1.2.0): kein Eingang schaltet von selbst eine LED.

Wie Saeule und Garage meldet sie sich selbst in Home Assistant an (Schritt
"box" im Konfigurationsablauf) und zieht ihre Adresse nach.

Seit 2.40.0 gibt es einen zweiten Weg: Box und rundes Display sind mit zwei
Adern verbunden (R4-Sketch ab 1.11.0, Rundanzeige ab 2.21.0). Das Display liest
den Stand der Box alle 50 ms und schickt jede Aenderung als Ereignis
`ha_wecker_box_kopplung`; LED-Befehle gehen ueber `/box/led` am Display
zurueck. Faellt das WLAN der Box aus, bleiben Taster und LEDs so in Betrieb.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

import aiohttp

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.components.event import EventEntity
from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.components.select import SelectEntity
from homeassistant.components.text import TextEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    BLINK_TAKT_MAX_MS,
    BLINK_TAKT_STANDARD_MS,
    BOX_ABFRAGE_S,
    DOMAIN,
)
from .garage import ZEIT, GarageCoordinator
from .quittung import EREIGNIS_ARTEN
from . import matrix as mx
from .saeule import host_zu_url

_LOGGER = logging.getLogger(__name__)

BOX_TAKT_MIN_MS = 100

# --- Zweiter Weg ueber das Display (Kopplung) ---------------------------
EREIGNIS_KOPPLUNG = "ha_wecker_box_kopplung"
# Das Display schickt alle 5 s ein Lebenszeichen; bleibt es so lange aus, gilt der Weg als weg
KOPPLUNG_FRISCH_S = 12.0
# Solange (und kurz danach) kommen Meldungen auf zwei Wegen: dann nie einen aelteren Stand ueber einen neueren legen
KOPPLUNG_ORDNEN_S = 60.0
# So oft wird der letzte Stand der Box gemerkt (fuer einen Start von Home Assistant ohne ihr WLAN)
BOX_MERKEN_S = 900.0
# Bit in "lage" je Eingang, Bit in "led" je LED (wie im Sketch der Box)
KOPPLUNG_BITS = {"hauptschalter": 0, "start": 1, "nothalt": 2}
KOPPLUNG_LED_BITS = {"start": 0, "nothalt": 1}
KOPPLUNG_FREI = 8
ZEIT_DISPLAY = aiohttp.ClientTimeout(total=3)


def _phase(daten: dict[str, Any]) -> str | None:
    a = daten.get("anlauf")
    return a.get("phase") if isinstance(a, dict) else None


def _rang(eingang: dict[str, Any]) -> int:
    """Reihenfolge der Meldungen eines Eingangs: der Zaehler steigt beim Schliessen, danach kommt das Oeffnen."""
    return 2 * int(eingang["zaehler"]) + (0 if eingang.get("an") else 1)


async def box_abfragen(hass: HomeAssistant, host: str) -> dict[str, Any]:
    """Einmaliger Abruf von /api/state, fuer Config-Flow und Coordinator."""
    url = f"{host_zu_url(host)}/api/state"
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=ZEIT) as resp:
        if resp.status != 200:
            raise UpdateFailed(f"{url} lieferte {resp.status}")
        data = await resp.json(content_type=None)
    if not isinstance(data, dict) or data.get("typ") != "box":
        raise UpdateFailed(f"{url}: keine Schaltbox")
    return data


# "alle" ist kein eigener Ausgang, sondern der Befehl fuer alle LEDs zusammen
KEY_ALLE = "alle"

# Die Farben der RGB-LED im Not-Aus, wie die Box sie kennt (schaltbox-r4.ino, FARBEN) - fuer den Weg ueber das Kabel
# des Displays, der keine Namen traegt (Display ab 2.30.0, Box ab 1.17.0).
KABEL_FARBEN = {
    "rot": "ff0000", "orange": "ff4600", "gelb": "ffaa00", "gruen": "00ff00", "tuerkis": "00ff6e", "cyan": "00ffff",
    "blau": "0000ff", "violett": "8200ff", "pink": "ff008c", "magenta": "ff00ff", "weiss": "ffffff", "warmweiss": "ff962d",
}
KABEL_EFFEKTE = {"fest": 0, "atmen": 1, "verlauf": 2, "regenbogen": 3, "bunt": 4, "saege": 5}


def _farbe_fuers_kabel(params: dict[str, Any], vor: str = "") -> dict[str, Any]:
    """farbe/farbe2/effekt/hell/periode eines LED-Befehls als Zahlen fuer /box/led am Display; leer = keine Farbe.

    vor = "s": die Angaben fuer den Starttaster in einem Befehl an "alle" (sfarbe ... -> srgb ...)."""
    farbe = str(params.get(vor + "farbe") or "")
    if not farbe:
        return {}
    effekt = KABEL_EFFEKTE.get(farbe, KABEL_EFFEKTE.get(str(params.get(vor + "effekt") or "fest"), 0))
    rgb = KABEL_FARBEN.get(farbe, farbe if len(farbe) == 6 else "000000")
    zwei = str(params.get(vor + "farbe2") or "")
    return {vor + "rgb": rgb, vor + "rgb2": KABEL_FARBEN.get(zwei, zwei if len(zwei) == 6 else "000000"), vor + "effekt": effekt,
            vor + "hell": int(params.get(vor + "hell") or 100), vor + "periode": int(params.get(vor + "periode") or 0)}


class BoxCoordinator(GarageCoordinator):
    """Fragt die Schaltbox ab und schaltet ihre LEDs."""

    TYP = "box"
    BEZEICHNUNG = "Schaltbox"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        DataUpdateCoordinator.__init__(
            self,
            hass,
            _LOGGER,
            name=f"{DOMAIN} Schaltbox",
            update_interval=timedelta(seconds=BOX_ABFRAGE_S),
        )
        self.entry = entry
        self._events_task = None
        self.events_verbunden = False
        # Blinktakt je LED (Schluessel -> Periode in ms), eine Einstellung aus HA
        self.blink_takt: dict[str, int] = {}
        # Meldungen zum Quittieren (quittung.py); __init__.py haengt sie ein
        self.quittung: Any = None
        # Zweiter Weg ueber das Display: letzte Meldung, wann sie galt, von welcher Adresse sie kam
        self.kopplung: dict[str, Any] | None = None
        self.kopplung_von = ""
        self._kopplung_da = False
        self._kopplung_um = float("-inf")
        self._kopplung_ab: Any = None
        self._box_weg = False               # die Box antwortet im WLAN nicht, der Stand kommt ueber das Display
        self._box_start: float | None = None  # wann die Box gestartet ist (eigene Uhr), um Neustarts zu erkennen
        self._led_fristen: dict[str, Any] = {}
        # Letzter Stand der Box, gemerkt fuer einen Start von Home Assistant ohne ihr WLAN (2.43.0)
        self._speicher: Store = Store(hass, 1, f"{DOMAIN}.schaltbox_stand.{entry.entry_id}")
        self._gemerkt_um = float("-inf")
        self._erst_ueber_display = False    # der Stand ist nur gemerkt: die erste Meldung des Displays gilt ganz

    # --- Gemerkter Stand ------------------------------------------------
    # Am 15.12.2026 startete Home Assistant neu, waehrend die Box im WLAN nicht antwortete (ueber die Adern
    # lief sie): der Eintrag wartete ("Einrichtung wird wiederholt"), und die Box war trotz Kabel tot - es
    # gab keinen Stand, in den sich die Meldungen des Displays einsetzen liessen. Darum wird der letzte Stand
    # aus dem WLAN gemerkt. Antwortet die Box beim Einrichten nicht, startet der Eintrag mit ihm: alles "nicht
    # verfuegbar", im Anlauf - bis das Display sie meldet (dann gilt, was ueber die Adern kommt) oder ihr WLAN
    # zurueck ist.

    @callback
    def _merken(self) -> None:
        if time.monotonic() - self._gemerkt_um < BOX_MERKEN_S:
            return
        self._gemerkt_um = time.monotonic()
        self._speicher.async_delay_save(lambda: {"stand": self.data}, 5)

    async def async_aus_gemerktem_stand(self) -> bool:
        """Die Box antwortet beim Einrichten nicht: mit dem gemerkten Stand anfangen (nur mit Kopplung)."""
        alt = await self._speicher.async_load()
        stand = alt.get("stand") if isinstance(alt, dict) else None
        if not isinstance(stand, dict) or not stand.get("eingaenge"):
            return False
        k = stand.get("kopplung")
        if not (isinstance(k, dict) and k.get("fassung") == 2):
            return False                    # ohne den Weg ueber das Display kaeme nie etwas an
        a = stand.get("anlauf")
        # Wie die Schalter jetzt stehen, weiss niemand: im Anlauf, also "nicht verfuegbar", bis es jemand sagt
        self.data = {**stand, "anlauf": {**(a if isinstance(a, dict) else {}), "phase": "start", "hinweis": ""}}
        self.last_update_success = False
        self._erst_ueber_display = True
        self._gemerkt_um = time.monotonic()
        return True

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            daten = await box_abfragen(self.hass, self.host)
        except (aiohttp.ClientError, TimeoutError, ValueError, UpdateFailed) as err:
            if self.data is not None and self.kopplung_frisch:
                # Das WLAN der Box ist weg, aber das Display liest sie ueber die Adern: der Stand gilt weiter
                if not self._box_weg:
                    _LOGGER.info("Schaltbox %s im WLAN nicht erreichbar - der Stand kommt ueber das Display", self.host)
                self._box_weg = True
                return self.data
            self._box_weg = False
            if isinstance(err, UpdateFailed):
                raise
            raise UpdateFailed(f"Schaltbox {self.host} nicht erreichbar: {err}") from err
        if not self.last_update_success or self._box_weg:
            # die Box war weg und ist wieder da (eingeschaltet, Funkloch vorbei): gleich
            # wieder mithoeren - sonst gehen die ersten Tastendruecke verloren oder kommen
            # als ein Sprung des Zaehlers an (11.12.2026: Automatik schaltete um)
            self.events_anstossen()
        if self._box_weg:
            _LOGGER.info("Schaltbox %s ist im WLAN wieder erreichbar", self.host)
        self._box_weg = False
        self._erst_ueber_display = False
        self._merken()
        return self._ordnen(daten, self._neustart_pruefen(daten))

    @callback
    def async_set_updated_data(self, data: dict[str, Any]) -> None:
        """Ereignisstrom und Antworten der Box: wie bisher, nur nie aelter als der Stand ueber das Display."""
        super().async_set_updated_data(self._ordnen(data, self._neustart_pruefen(data)))

    # --- Zweiter Weg: ueber das Display --------------------------------

    @property
    def kopplung_frisch(self) -> bool:
        """Liest das Display die Box gerade ueber die Adern?"""
        return self._kopplung_da and time.monotonic() - self._kopplung_um < KOPPLUNG_FRISCH_S

    @property
    def kann_kopplung(self) -> bool:
        """Meldet die Firmware die Kopplung zum Display? (R4 ab 1.11.0)"""
        k = (self.data or {}).get("kopplung")
        return isinstance(k, dict) and k.get("fassung") == 2

    @property
    def weg(self) -> str:
        """Auf welchem Weg der Stand gerade kommt: wlan, display oder keiner."""
        if not self.last_update_success:
            return "keiner"
        return "display" if self._box_weg else "wlan"

    def _neustart_pruefen(self, daten: dict[str, Any], alter_s: float = 0.0) -> bool:
        """Hat die Box neu gestartet? Aus ihrer Laufzeit gerechnet, nicht aus den Zaehlern."""
        try:
            lauf = float(daten.get("uptime_s") or 0)
        except (TypeError, ValueError):
            lauf = 0.0
        start = time.monotonic() - alter_s - lauf
        if self._box_start is None:
            self._box_start = start
            return False
        if start > self._box_start + 20:
            self._box_start = start
            return True
        self._box_start = min(self._box_start, start)
        return False

    def _ordnen(self, neu: dict[str, Any], neustart: bool) -> dict[str, Any]:
        """Kommen Meldungen auf zwei Wegen, kann eine aeltere nach einer neueren eintreffen.

        Dann bliebe ein laengst losgelassener Taster "gedrueckt" stehen oder ein Druck zaehlte doppelt.
        Je Eingang gilt darum der Stand mit dem hoeheren Rang (Zaehler, dann an/aus). Ohne Kopplung,
        nach einem Neustart der Box und im Anlauf gilt wie bisher einfach das Neueste.
        """
        alt = self.data
        if (
            alt is None or neustart or not isinstance(neu, dict)
            or time.monotonic() - self._kopplung_um > KOPPLUNG_ORDNEN_S
            or _phase(neu) != _phase(alt) or _phase(neu) not in (None, "frei")
        ):
            return neu
        alte = {e.get("key"): e for e in alt.get("eingaenge") or [] if isinstance(e, dict)}
        liste: list[Any] = []
        behalten = False
        for e in neu.get("eingaenge") or []:
            v = alte.get(e.get("key")) if isinstance(e, dict) else None
            if (
                v is not None and isinstance(e.get("zaehler"), int) and isinstance(v.get("zaehler"), int)
                and _rang(e) < _rang(v)
            ):
                liste.append(v)
                behalten = True
            else:
                liste.append(e)
        if not behalten:
            return neu
        neu = {**neu, "eingaenge": liste}
        for e in liste:
            if isinstance(neu.get(e.get("key")), bool):
                neu[e["key"]] = bool(e.get("an"))
        return neu

    @callback
    def async_start_kopplung(self) -> None:
        if self._kopplung_ab is None:
            self._kopplung_ab = self.hass.bus.async_listen(EREIGNIS_KOPPLUNG, self._kopplung_ereignis)

    @callback
    def async_stop_kopplung(self) -> None:
        ab, self._kopplung_ab = self._kopplung_ab, None
        if ab is not None:
            ab()
        for frist in self._led_fristen.values():
            frist()
        self._led_fristen.clear()

    @callback
    def _kopplung_ereignis(self, event: Any) -> None:
        """Das Display meldet den Stand der Box (jede Aenderung sofort, sonst alle 5 s)."""
        d = event.data
        if not isinstance(d, dict) or d.get("fassung") != 2:
            return
        try:
            lage = int(d["lage"])
            lauf = int(d["lauf_s"])
            led = int(d.get("led") or 0)
            alter = max(0.0, float(d.get("alter_ms") or 0) / 1000)
            zaehler = {str(k): int(v) for k, v in dict(d["zaehler"]).items()}
        except (KeyError, TypeError, ValueError):
            return
        war_frisch = self.kopplung_frisch
        if not d.get("da"):
            # die Box antwortet dem Display nicht mehr
            self.kopplung = dict(d)
            self._kopplung_da = False
            if war_frisch:
                if self._box_weg:
                    self.hass.async_create_task(self.async_request_refresh())
                else:
                    self.async_update_listeners()
            return
        if alter > KOPPLUNG_FRISCH_S:
            return                          # lag im Display in der Schlange (Home Assistant war weg): ueberholt
        self.kopplung = dict(d)
        self._kopplung_da = True
        self._kopplung_um = time.monotonic() - alter
        if d.get("von"):
            self.kopplung_von = str(d["von"])
        alt = self.data
        if alt is None:
            return
        neustart = self._neustart_pruefen({"uptime_s": lauf}, alter)
        if self._erst_ueber_display:
            # bisher galt nur der gemerkte Stand: Zaehler und Schalter ohne Vergleich uebernehmen
            self._erst_ueber_display = False
            neustart = True
        neu = self._ordnen(self._aus_kopplung(alt, lage, zaehler, led, neustart), neustart)
        if neu != alt or not self.last_update_success:
            # Bewusst nicht async_set_updated_data: das stellte bei jedem Lebenszeichen die Abfrage der
            # Box zurueck, und die soll weiterlaufen (an ihr haengt, ob das WLAN der Box wieder da ist).
            self.data = {**neu, "uptime_s": lauf} if neu != alt else alt
            if not self.last_update_success:
                self._box_weg = True            # die Abfrage war gescheitert: der Stand kommt jetzt ueber das Display
            self.last_update_success = True
            self.async_update_listeners()
        elif not war_frisch:
            self.async_update_listeners()

    def _aus_kopplung(
        self, alt: dict[str, Any], lage: int, zaehler: dict[str, int], led: int, neustart: bool
    ) -> dict[str, Any]:
        """Den Stand aus einer Meldung des Displays in das Bild der Box einsetzen."""
        neu = dict(alt)
        frei = bool(lage & KOPPLUNG_FREI)
        a = alt.get("anlauf")
        if isinstance(a, dict) and a.get("phase") and frei != (a.get("phase") == "frei"):
            neu["anlauf"] = {**a, "phase": "frei" if frei else "start", "hinweis": ""}
        eingaenge: list[Any] = []
        for e in alt.get("eingaenge") or []:
            key = e.get("key") if isinstance(e, dict) else None
            if key not in KOPPLUNG_BITS or key not in zaehler:
                eingaenge.append(e)
                continue
            an = bool(lage >> KOPPLUNG_BITS[key] & 1)
            z16 = zaehler[key] & 0xFFFF
            z_alt = e.get("zaehler")
            if neustart or not isinstance(z_alt, int):
                z = z16
            else:
                # ueber die Adern kommen nur 16 Bit: am bekannten Zaehler fortsetzen (vor oder zurueck)
                vor = (z16 - z_alt) & 0xFFFF
                z = z_alt + vor if vor < 0x8000 else z_alt - ((z_alt - z16) & 0xFFFF)
            if an != bool(e.get("an")) or z != z_alt:
                e = {**e, "an": an, "zaehler": z}
                if isinstance(neu.get(key), bool):
                    neu[key] = an
            eingaenge.append(e)
        neu["eingaenge"] = eingaenge
        leds: list[Any] = []
        for l in alt.get("leds") or []:
            bit = KOPPLUNG_LED_BITS.get(l.get("key")) if isinstance(l, dict) else None
            if bit is not None and bool(l.get("live")) != bool(led >> bit & 1):
                l = {**l, "live": bool(led >> bit & 1)}
            leds.append(l)
        neu["leds"] = leds
        return neu

    async def _post(self, pfad: str, params: dict[str, Any]) -> None:  # noqa: D401
        """LED-Befehle nehmen den Weg ueber das Display, wenn das WLAN der Box weg ist."""
        if not pfad.startswith("/api/led/"):
            await super()._post(pfad, params)
            return
        if self._box_weg and self.kopplung_frisch and await self._led_ueber_display(pfad, params):
            return
        try:
            await super()._post(pfad, params)
        except UpdateFailed:
            if not (self.kopplung_frisch and await self._led_ueber_display(pfad, params)):
                raise

    async def async_neustart(self) -> None:
        """Die ganze Box neu starten: Display und Arduino (Max am 16.12.2026).

        Das Display zeigt „WIRD NEU GESTARTET“, sagt es der Box ueber die Adern und startet dann selbst neu. Die Box
        bekommt den Befehl zusaetzlich ueber ihr WLAN. In ihrem Anlauf sperrt sie alles, bis die Schalter passen.
        """
        display = False
        if self.kopplung_von:
            session = async_get_clientsession(self.hass)
            try:
                async with session.get(f"{host_zu_url(self.kopplung_von)}/neustart", timeout=ZEIT_DISPLAY) as resp:
                    display = resp.status == 200
            except (aiohttp.ClientError, TimeoutError):
                display = False
        try:
            await super().async_neustart()
        except Exception:  # noqa: BLE001
            if not display:
                raise

    async def _led_ueber_display(self, pfad: str, params: dict[str, Any]) -> bool:
        key = pfad.rsplit("/", 1)[-1]
        if not self.kopplung_von or (key != KEY_ALLE and key not in KOPPLUNG_LED_BITS):
            return False
        an = str(params.get("an", "0")) not in ("0", "false", "False", "")
        takt = int(params.get("blinken") or 0) if an else 0
        dauer = int(params.get("dauer") or 0) if an else 0
        frage = {"ziel": key, "an": 1 if an else 0, "blinken": takt, "dauer": dauer,
                 "wechsel": 1 if str(params.get("wechsel", "0")) not in ("0", "false", "False", "") else 0}
        frage.update(_farbe_fuers_kabel(params))
        frage.update(_farbe_fuers_kabel(params, "s"))
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                f"{host_zu_url(self.kopplung_von)}/box/led",
                params={k: str(v) for k, v in frage.items()}, timeout=ZEIT_DISPLAY,
            ) as resp:
                if resp.status != 200:
                    return False
        except (aiohttp.ClientError, TimeoutError):
            return False
        # Die Box hat den Befehl angenommen (das Display wartet auf ihre Bestaetigung). Ihr eigener
        # Stand kommt erst wieder mit dem WLAN - bis dahin gilt, was bestellt wurde.
        self._led_eintragen(key, an, takt if takt > 1 else 0)
        if an and dauer > 0:
            alt = self._led_fristen.pop(key, None)
            if alt is not None:
                alt()

            @callback
            def _frist_um(_jetzt: Any, key: str = key) -> None:
                self._led_fristen.pop(key, None)
                if self._box_weg:
                    self._led_eintragen(key, False, 0)

            self._led_fristen[key] = async_call_later(self.hass, dauer / 1000 + 0.3, _frist_um)
        return True

    @callback
    def _led_eintragen(self, key: str, an: bool, takt: int) -> None:
        if self.data is None:
            return
        leds = [
            {**l, "an": an, "live": an, "takt_ms": takt}
            if isinstance(l, dict) and (key == KEY_ALLE or l.get("key") == key) else l
            for l in self.data.get("leds") or []
        ]
        self.data = {**self.data, "leds": leds}
        self.async_update_listeners()

    # --- Lesen --------------------------------------------------------

    def eingaenge(self) -> list[dict[str, Any]]:
        return [e for e in (self.data or {}).get("eingaenge") or [] if isinstance(e, dict) and e.get("key")]

    def eingang(self, key: str) -> dict[str, Any] | None:
        for e in self.eingaenge():
            if e.get("key") == key:
                return e
        return None

    @property
    def im_anlauf(self) -> bool:
        """Die Box faehrt gerade hoch und hat noch nicht freigegeben (R4-Firmware ab 1.9.0)."""
        a = (self.data or {}).get("anlauf")
        return isinstance(a, dict) and bool(a.get("phase")) and a.get("phase") != "frei"

    def leds(self) -> list[dict[str, Any]]:
        return [l for l in (self.data or {}).get("leds") or [] if isinstance(l, dict) and l.get("key")]

    def led(self, key: str) -> dict[str, Any] | None:
        for l in self.leds():
            if l.get("key") == key:
                return l
        return None

    def takt_fuer(self, key: str) -> int:
        takt = int(self.blink_takt.get(key) or BLINK_TAKT_STANDARD_MS)
        return max(BOX_TAKT_MIN_MS, min(BLINK_TAKT_MAX_MS, takt))

    def blinkt(self, key: str) -> bool:
        l = self.led(key) or {}
        return bool(l.get("an")) and int(l.get("takt_ms") or 0) > 1

    @property
    def kann_alle(self) -> bool:
        """Kann die Firmware beide LEDs in einem Zug stellen? (R4 ab 1.5.4)"""
        return bool((self.data or {}).get("led_alle"))

    def alle_blinken(self) -> bool:
        """Blinken gerade alle LEDs, und zwar im selben Takt?"""
        leds = self.leds()
        takte = {int(l.get("takt_ms") or 0) for l in leds}
        return bool(leds) and all(l.get("an") for l in leds) and len(takte) == 1 and takte.pop() > 1

    @property
    def kann_matrix(self) -> bool:
        """Laesst sich die LED-Matrix der Box bestellen? (R4 ab 1.7.0)"""
        return isinstance((self.data or {}).get("matrix"), dict)

    def matrix(self) -> dict[str, Any]:
        m = (self.data or {}).get("matrix")
        return m if isinstance(m, dict) else {}

    # --- Befehle ------------------------------------------------------

    async def async_matrix(
        self, wahl: str | None = None, text: str | None = None, punkte: str | None = None,
        dauer_s: float = 0, tempo_ms: int | None = None,
    ) -> None:
        """Die Matrix bestellen: eine Option der Auswahl, einen Text oder ein eigenes Bild (24 Hex-Zeichen)."""
        if not self.kann_matrix:
            raise HomeAssistantError("Die Matrix braucht Firmware 1.7.0 auf der Schaltbox")
        params: dict[str, Any] = {}
        if text is not None:
            params["text"] = mx.umschreiben(text)
        elif punkte is not None:
            params["punkte"] = punkte
        elif wahl in mx.BILD_HEX:
            params["punkte"] = mx.BILD_HEX[wahl]
        elif wahl == mx.MODUS_TEXT:
            if not self.matrix().get("text"):
                raise HomeAssistantError("Es ist noch kein Text eingetragen")
            params["modus"] = mx.MODUS_TEXT
        elif wahl in (mx.MODUS_AUS, mx.MODUS_EINGAENGE):
            params["modus"] = wahl
        else:
            raise HomeAssistantError(f"Unbekanntes Bild für die Matrix: {wahl}")
        if dauer_s and dauer_s > 0:
            params["dauer"] = int(dauer_s * 1000)
        if tempo_ms:
            params["tempo"] = max(mx.TEMPO_MIN_MS, min(mx.TEMPO_MAX_MS, int(tempo_ms)))
        await self._post("/api/matrix", params)

    async def async_led_alle(self, an: bool) -> None:
        """Alle LEDs zusammen blinken lassen oder ausschalten - ein Befehl.

        Zwei einzelne Befehle laegen um die Laufzeit einer Anfrage auseinander;
        in der Box bekommen beide denselben Nullpunkt und laufen im
        Gleichschritt (Max, 7.12.2026: ein Knopf, beide blinken gleichzeitig).
        """
        params: dict[str, Any] = {"an": 1 if an else 0}
        if an:
            params["blinken"] = self.takt_fuer(KEY_ALLE)
        await self._post(f"/api/led/{KEY_ALLE}", params)

    async def async_led(self, key: str, an: bool, blinken: bool = False) -> None:
        """Eine LED an, aus oder im Takt. Getaktet wird in der Box."""
        params: dict[str, Any] = {"an": 1 if an else 0}
        if an and blinken:
            params["blinken"] = self.takt_fuer(key)
        await self._post(f"/api/led/{key}", params)


# ---------------------------------------------------------------------------
# Entitaeten
# ---------------------------------------------------------------------------


class BoxEntity(CoordinatorEntity[BoxCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: BoxCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.mac}_{key}"
        daten = coordinator.data or {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.mac)},
            name=coordinator.entry.title or "Schaltbox",
            manufacturer="Maximilian Starnberg",
            # die Firmware nennt ihre Hardware ab 1.4.1 ("board"); aeltere schweigen
            model=f"Schaltbox ({daten['board']})" if daten.get("board") else "Schaltbox",
            sw_version=str(daten.get("version", "")),
            configuration_url=coordinator.url or None,
        )


# Wie ein Eingang in Home Assistant aussieht: (Name, Klasse, Symbol an, Symbol aus)
EINGANG_BILD: dict[str, tuple[str, BinarySensorDeviceClass | None, str, str]] = {
    "hauptschalter": ("Hauptschalter", BinarySensorDeviceClass.POWER, "mdi:power-plug", "mdi:power-plug-off"),
    "start": ("Starttaster", None, "mdi:play-circle", "mdi:play-circle-outline"),
    "nothalt": ("Not-Aus", BinarySensorDeviceClass.SAFETY, "mdi:alert-octagon", "mdi:octagon-outline"),
}
LED_NAME: dict[str, str] = {"start": "Start-LED", "nothalt": "Not-Aus-LED", KEY_ALLE: "Alle LEDs"}


class BoxEingang(BoxEntity, BinarySensorEntity):
    """Ein Eingang der Box: an = Kontakt geschlossen."""

    def __init__(self, coordinator: BoxCoordinator, key: str) -> None:
        super().__init__(coordinator, f"eingang_{key}")
        self.key = key
        e = coordinator.eingang(key) or {}
        name, klasse, self._icon_an, self._icon_aus = EINGANG_BILD.get(
            key, (str(e.get("name") or key), None, "mdi:electric-switch-closed", "mdi:electric-switch")
        )
        self._attr_name = name
        self._attr_device_class = klasse

    @property
    def available(self) -> bool:
        # Im Anlauf der Box gelten ihre Eingaenge nicht: sie stehen als "nicht verfuegbar" da.
        # Bei der Freigabe uebernimmt Home Assistant die Stellung so - ohne Flanke an/aus,
        # also ohne dass eine Automation deswegen etwas schaltet.
        return (
            super().available
            and self.coordinator.eingang(self.key) is not None
            and not self.coordinator.im_anlauf
        )

    @property
    def is_on(self) -> bool | None:
        e = self.coordinator.eingang(self.key)
        return bool(e.get("an")) if e else None

    @property
    def icon(self) -> str:
        return self._icon_an if self.is_on else self._icon_aus

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self.coordinator.eingang(self.key) or {}
        return {"gpio": e.get("gpio"), "pegel": e.get("pegel"), "zaehler": e.get("zaehler")}


class BoxEreignisstrom(BoxEntity, BinarySensorEntity):
    _attr_name = "Ereignisstrom"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "ereignisstrom")

    @property
    def is_on(self) -> bool:
        return self.coordinator.events_verbunden


class BoxKopplung(BoxEntity, BinarySensorEntity):
    """Liest das Display die Box ueber die zwei Adern? Dazu, auf welchem Weg der Stand gerade kommt."""

    _attr_name = "Verbindung über das Display"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "kopplung")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.kopplung_frisch

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"weg": self.coordinator.weg, "display": self.coordinator.kopplung_von or None}


class BoxLed(BoxEntity, SwitchEntity):
    """Eine LED der Box: Dauerlicht an oder aus."""

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: BoxCoordinator, key: str) -> None:
        super().__init__(coordinator, f"led_{key}")
        self.key = key
        self._attr_name = LED_NAME.get(key, f"LED {key}")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.led(self.key) is not None

    @property
    def is_on(self) -> bool | None:
        l = self.coordinator.led(self.key)
        return bool(l.get("an")) if l else None

    @property
    def icon(self) -> str:
        return "mdi:led-on" if self.is_on else "mdi:led-off"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        l = self.coordinator.led(self.key) or {}
        return {"gpio": l.get("gpio"), "leuchtet_jetzt": bool(l.get("live")), "takt_ms": l.get("takt_ms")}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._stellen(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._stellen(False)

    async def _stellen(self, an: bool) -> None:
        try:
            await self.coordinator.async_led(self.key, an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class BoxLedBlinkt(BoxEntity, SwitchEntity):
    """Dieselbe LED im Takt der Zahl "Blinktakt". Aus heisst aus."""

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: BoxCoordinator, key: str) -> None:
        super().__init__(coordinator, f"led_{key}_blinkt")
        self.key = key
        self._attr_name = f"{LED_NAME.get(key, f'LED {key}')} blinkt"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.led(self.key) is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.blinkt(self.key)

    @property
    def icon(self) -> str:
        return "mdi:led-on" if self.is_on else "mdi:led-outline"

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            await self.coordinator.async_led(self.key, True, blinken=True)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self.coordinator.async_led(self.key, False)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class BoxAlleBlinken(BoxEntity, SwitchEntity):
    """Ein Schalter fuer alle LEDs zusammen: im Gleichschritt blinken, oder aus."""

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_name = "Alle LEDs blinken"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "led_alle_blinkt")

    @property
    def is_on(self) -> bool:
        return self.coordinator.alle_blinken()

    @property
    def icon(self) -> str:
        return "mdi:alarm-light" if self.is_on else "mdi:alarm-light-outline"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._stellen(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._stellen(False)

    async def _stellen(self, an: bool) -> None:
        try:
            await self.coordinator.async_led_alle(an)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class BoxBlinktakt(BoxEntity, RestoreNumber):
    """Die Blinkperiode einer LED in Millisekunden (halb an, halb aus)."""

    _attr_native_min_value = BOX_TAKT_MIN_MS
    _attr_native_max_value = BLINK_TAKT_MAX_MS
    _attr_native_step = 100
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:metronome"

    def __init__(self, coordinator: BoxCoordinator, key: str) -> None:
        super().__init__(coordinator, f"led_{key}_blinktakt")
        self.key = key
        self._attr_name = f"{LED_NAME.get(key, f'LED {key}')} Blinktakt"

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        alt = await self.async_get_last_number_data()
        if alt is not None and alt.native_value is not None:
            self.coordinator.blink_takt[self.key] = int(alt.native_value)

    @property
    def native_value(self) -> float:
        return float(self.coordinator.blink_takt.get(self.key) or BLINK_TAKT_STANDARD_MS)

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.blink_takt[self.key] = int(value)
        self.async_write_ha_state()
        if self.key == KEY_ALLE:
            if self.coordinator.last_update_success and self.coordinator.alle_blinken():
                try:
                    await self.coordinator.async_led_alle(True)
                except Exception as err:  # noqa: BLE001
                    raise HomeAssistantError(str(err)) from err
            return
        if self.coordinator.last_update_success and self.coordinator.blinkt(self.key):
            try:
                await self.coordinator.async_led(self.key, True, blinken=True)
            except Exception as err:  # noqa: BLE001
                raise HomeAssistantError(str(err)) from err


class BoxZahl(BoxEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoxCoordinator, key: str, name: str, klasse, einheit) -> None:
        super().__init__(coordinator, key)
        self._feld = key
        self._attr_name = name
        self._attr_device_class = klasse
        self._attr_native_unit_of_measurement = einheit
        self._attr_state_class = (
            SensorStateClass.TOTAL_INCREASING if key == "uptime_s" else SensorStateClass.MEASUREMENT
        )

    @property
    def native_value(self) -> int | float | None:
        wert = (self.coordinator.data or {}).get(self._feld)
        return wert if isinstance(wert, (int, float)) else None


class BoxText(BoxEntity, SensorEntity):
    """Ein Textwert aus /api/state: Hardware, Firmware, Grund des letzten Starts."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoxCoordinator, feld: str, name: str, icon: str) -> None:
        super().__init__(coordinator, feld)
        self._feld = feld
        self._attr_name = name
        self._attr_icon = icon

    @property
    def native_value(self) -> str | None:
        wert = (self.coordinator.data or {}).get(self._feld)
        return str(wert) if wert not in (None, "") else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._feld != "board":
            return {}
        # Die Belegung gehoert zur Hardware: je Board andere Pins
        d = self.coordinator.data or {}
        pins = {str(e.get("name")): e.get("gpio") for e in d.get("eingaenge") or []}
        pins.update({str(l.get("name")): l.get("gpio") for l in d.get("leds") or []})
        return {"pins": pins, "ip": d.get("ip"), "mac": d.get("mac"), "starts": d.get("starts")}


class BoxAnlauf(BoxEntity, SensorEntity):
    """Wo die Box nach dem Einschalten steht (R4-Firmware 1.9.0): start, netz, schalter, frei.

    Der Anlauf laeuft ganz in der Box: bis "frei" nimmt sie keinen Tastendruck an und
    vergleicht ihre Schalter mit dem, was in Home Assistant gerade gilt (Arbeitsplatz
    an oder aus, Not-Aus-Sperre). Ihre Eingaenge sind so lange nicht verfuegbar. Hier
    steht nur, was sie darueber sagt - das runde Display liest es und zeigt den Hinweis
    ("Hauptschalter auf Aus stellen"). Aeltere Firmware meldet nichts: dann bleibt
    der Sensor ohne Wert.
    """

    _attr_name = "Anlauf"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "anlauf")

    def _stand(self) -> dict[str, Any]:
        a = (self.coordinator.data or {}).get("anlauf")
        return a if isinstance(a, dict) else {}

    @property
    def native_value(self) -> str | None:
        return self._stand().get("phase") or None

    @property
    def icon(self) -> str:
        return "mdi:lock-open-check-outline" if self.native_value == "frei" else "mdi:progress-clock"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        a = self._stand()
        return {
            "hinweis": a.get("hinweis") or "",
            "home_assistant_da": a.get("ha"),
            "display_da": a.get("anzeige"),
            "ohne_display_freigegeben": a.get("ohne_anzeige"),
            "arbeitsplatz_an": a.get("arbeitsplatz"),
            # Funk-Update der Box: bereit, laeuft, fehler - das Display zeigt bei "laeuft" den Update-Bildschirm
            "update": ((self.coordinator.data or {}).get("update") or {}).get("stand"),
            "not_aus_sperre": a.get("sperre"),
        }


class BoxMeldungen(BoxEntity, SensorEntity):
    """Wie viele Meldungen noch am Starttaster quittiert werden wollen."""

    _attr_name = "Offene Meldungen"
    _attr_icon = "mdi:bell-alert-outline"
    _attr_native_unit_of_measurement = "Meldungen"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "meldungen_offen")

    @property
    def available(self) -> bool:
        return True          # die Meldungen liegen in Home Assistant, nicht in der Box

    @property
    def native_value(self) -> int:
        return self.coordinator.quittung.anzahl if self.coordinator.quittung else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.coordinator.quittung.attribute() if self.coordinator.quittung else {}


class BoxMeldungOffen(BoxEntity, BinarySensorEntity):
    """An, solange etwas zu quittieren ist - zum Warten in Automationen."""

    _attr_name = "Meldung offen"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "meldung_offen")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.quittung and self.coordinator.quittung.anzahl)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        q = self.coordinator.quittung
        return {"offen": q.anzahl, "naechste": q.attribute()["naechste"]} if q else {}


class BoxQuittierung(BoxEntity, EventEntity):
    """Was an der Box gemeldet und quittiert wird - als Ausloeser fuer Automationen."""

    _attr_name = "Quittierung"
    _attr_icon = "mdi:gesture-tap-button"
    _attr_event_types = EREIGNIS_ARTEN

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "quittierung")

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.coordinator.quittung is not None:
            self.async_on_remove(self.coordinator.quittung.zuhoeren(self._ereignis))

    @callback
    def _ereignis(self, art: str, daten: dict[str, Any]) -> None:
        self._trigger_event(art, {k: v for k, v in daten.items() if k not in ("ereignis", "entry_id")})
        self.async_write_ha_state()


class BoxMatrix(BoxEntity, SelectEntity):
    """Was die LED-Matrix der Box zeigt. Von selbst zeigt sie nichts (Firmware 1.7.0)."""

    _attr_name = "Matrix"
    _attr_translation_key = "schaltbox_matrix"
    _attr_options = mx.OPTIONEN

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "matrix")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.kann_matrix

    @property
    def current_option(self) -> str | None:
        return mx.auswahl(self.coordinator.matrix())

    @property
    def icon(self) -> str:
        return "mdi:dots-grid" if self.current_option != mx.MODUS_AUS else "mdi:grid-off"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        m = self.coordinator.matrix()
        return {"text": m.get("text"), "punkte": m.get("punkte"), "tempo_ms": m.get("tempo"),
                "befristet": m.get("befristet")}

    async def async_select_option(self, option: str) -> None:
        try:
            await self.coordinator.async_matrix(wahl=option)
        except HomeAssistantError:
            raise
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class BoxMatrixText(BoxEntity, TextEntity):
    """Der Text der Matrix: eintragen zeigt ihn sofort (lange Texte laufen durch), leeren macht sie dunkel."""

    _attr_name = "Matrix-Text"
    _attr_icon = "mdi:format-text-variant"
    _attr_native_min = 0
    _attr_native_max = mx.TEXT_MAX

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "matrix_text")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.kann_matrix

    @property
    def native_value(self) -> str | None:
        return str(self.coordinator.matrix().get("text") or "")

    async def async_set_value(self, value: str) -> None:
        try:
            await self.coordinator.async_matrix(text=value)
        except HomeAssistantError:
            raise
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


class BoxNeustart(BoxEntity, ButtonEntity):
    _attr_name = "Neustart"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "neustart")

    async def async_press(self) -> None:
        try:
            await self.coordinator.async_neustart()
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(str(err)) from err


# Zimmersteuerung (zimmer.py): ein Schalter, die Sperre, ein Sensor fuer den Stand, zwei Einstellungen

class _ZimmerEntity(BoxEntity):
    @property
    def available(self) -> bool:
        return True                         # gilt auch, wenn die Box gerade nicht antwortet

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.zimmer.hoeren(self.async_write_ha_state))


class ZimmerSchalter(_ZimmerEntity, SwitchEntity):
    """An: die Integration steuert Taster, Licht, Bettlampe und LEDs. Aus: sie liest nur mit."""

    _attr_name = "Zimmersteuerung"
    _attr_icon = "mdi:home-lightbulb-outline"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "zimmersteuerung")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.zimmer.aktiv)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.zimmer.async_aktiv(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.zimmer.async_aktiv(False)


class ZimmerMusik(_ZimmerEntity, SwitchEntity):
    """Musikmodus: Hauptlicht aus, die Bettlampe bleibt unberuehrt, die LEDs der Box wechseln bunt."""

    _attr_name = "Musikmodus"
    _attr_icon = "mdi:music"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "zimmer_musik")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.zimmer.musik)

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            self.coordinator.zimmer.musik_setzen(True)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.zimmer.musik_setzen(False)


class ZimmerAbwesend(_ZimmerEntity, SwitchEntity):
    """Max ist nicht da: Box, Wecker und Wandtaster tun nichts, bis der Wandtaster dreimal gedrueckt wird."""

    _attr_name = "Abwesend"
    _attr_icon = "mdi:home-export-outline"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "zimmer_abwesend")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.zimmer.abwesend)

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            self.coordinator.zimmer.abwesend_setzen(True, "Schalter")
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.zimmer.abwesend_setzen(False, "Schalter")


class ZimmerSperre(_ZimmerEntity, BinarySensorEntity):
    """Nach einem Not-Aus: der Hauptschalter schaltet nichts ein, bis die Schalter wieder richtig stehen."""

    _attr_name = "Not-Aus-Sperre"
    _attr_icon = "mdi:alert-octagon"

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "zimmer_sperre")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.zimmer.sperre)


class ZimmerStand(_ZimmerEntity, SensorEntity):
    """Was die Bettlampe gerade zeigt - und als Attribute alle Merker und das Protokoll."""

    _attr_name = "Zimmersteuerung Stand"
    _attr_icon = "mdi:lamp"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BoxCoordinator) -> None:
        super().__init__(coordinator, "zimmer_stand")

    @property
    def native_value(self) -> str:
        return self.coordinator.zimmer.bett_stand or "unbekannt"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.coordinator.zimmer.attribute()


class ZimmerZahl(_ZimmerEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.SLIDER
    _attr_icon = "mdi:lamp"

    def __init__(self, coordinator: BoxCoordinator, feld: str, name: str) -> None:
        super().__init__(coordinator, f"zimmer_{feld}")
        self.feld = feld
        self._attr_name = name

    @property
    def native_value(self) -> float:
        return float(getattr(self.coordinator.zimmer, self.feld))

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.zimmer.wert_setzen(self.feld, value)


def _zimmer_entitaeten(coordinator: BoxCoordinator, plattform: str) -> list[Any]:
    if getattr(coordinator, "zimmer", None) is None:
        return []
    return {
        "switch": [ZimmerSchalter(coordinator), ZimmerMusik(coordinator), ZimmerAbwesend(coordinator)],
        "binary_sensor": [ZimmerSperre(coordinator)],
        "sensor": [ZimmerStand(coordinator)],
        "number": [ZimmerZahl(coordinator, "anteil", "Bettlampe Anteil am Raumlicht"),
                   ZimmerZahl(coordinator, "auto_hell", "Bettlampe Helligkeit bei Automatik")],
    }.get(plattform, [])


def entitaeten(coordinator: BoxCoordinator, plattform: str) -> list[Any]:
    """Die Entitaeten der Box je Plattform - die Plattformdateien rufen nur das."""
    return _box_entitaeten(coordinator, plattform) + _zimmer_entitaeten(coordinator, plattform)


def _box_entitaeten(coordinator: BoxCoordinator, plattform: str) -> list[Any]:
    if plattform == "binary_sensor":
        return [
            *[BoxEingang(coordinator, e["key"]) for e in coordinator.eingaenge()],
            BoxEreignisstrom(coordinator),
            *([BoxKopplung(coordinator)] if coordinator.kann_kopplung else []),
            BoxMeldungOffen(coordinator),
        ]
    if plattform == "event":
        return [BoxQuittierung(coordinator)]
    if plattform == "switch":
        liste: list[Any] = []
        for l in coordinator.leds():
            liste += [BoxLed(coordinator, l["key"]), BoxLedBlinkt(coordinator, l["key"])]
        if coordinator.kann_alle:
            liste.append(BoxAlleBlinken(coordinator))
        return liste
    if plattform == "number":
        zahlen = [BoxBlinktakt(coordinator, l["key"]) for l in coordinator.leds()]
        if coordinator.kann_alle:
            zahlen.append(BoxBlinktakt(coordinator, KEY_ALLE))
        return zahlen
    if plattform == "sensor":
        return [
            BoxZahl(coordinator, "rssi", "WLAN-Signal", SensorDeviceClass.SIGNAL_STRENGTH,
                    SIGNAL_STRENGTH_DECIBELS_MILLIWATT),
            BoxZahl(coordinator, "uptime_s", "Laufzeit", SensorDeviceClass.DURATION, UnitOfTime.SECONDS),
            BoxText(coordinator, "board", "Hardware", "mdi:chip"),
            BoxText(coordinator, "version", "Firmware", "mdi:tag-outline"),
            BoxText(coordinator, "start_grund", "Letzter Start", "mdi:restart"),
            BoxAnlauf(coordinator),
            BoxMeldungen(coordinator),
        ]
    if plattform == "select":
        return [BoxMatrix(coordinator)] if coordinator.kann_matrix else []
    if plattform == "text":
        return [BoxMatrixText(coordinator)] if coordinator.kann_matrix else []
    if plattform == "button":
        return [BoxNeustart(coordinator)]
    return []
