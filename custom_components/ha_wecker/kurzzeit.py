"""Stoppuhr und Timer der Wecker-App (seit App 2.14, Integration 2.39.0).

Die App schickt im gewohnten Webhook-Rumpf zwei Bloecke, `timer` und
`stoppuhr` - nur wenn sich etwas aendert (Start, Pause, Runde, abgelaufen,
gestoppt), nie im Takt. Darin stehen Zeitpunkte nach der Uhr des Handys;
Restzeit, Nachlauf und die laufende Zeit der Stoppuhr rechnet Home Assistant
selbst daraus. `device_ts` (Uhr des Handys beim Senden) und der Augenblick des
Empfangs gleichen die beiden Uhren ab.

**Ein abgelaufener Timer ist kein Weckruf.** Die App meldet ihn nie als
`ringing`; Weckablauf, Morgenphase und Signalsaeule bleiben still (Max am
15.12.2026: "erstmal noch nicht irgendein Alarm an der Signalsaeule"). Wer
spaeter etwas daran haengen will, nimmt `binary_sensor … Timer abgelaufen` in
einer eigenen Automation - nicht `ringing`.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import SIGNAL_UPDATE
from .entity import WeckerEntity

# Zustaende, wie Home Assistant sie zeigt. Die App sagt beim Timer "neu",
# "laeuft", "pause", "fertig" - "fertig" heisst: er klingelt gerade.
BEREIT = "bereit"
LAEUFT = "laeuft"
ANGEHALTEN = "angehalten"
ABGELAUFEN = "abgelaufen"
TIMER_ZUSTAND = {"neu": BEREIT, "laeuft": LAEUFT, "pause": ANGEHALTEN, "fertig": ABGELAUFEN}
TIMER_ZUSTAENDE = [BEREIT, LAEUFT, ANGEHALTEN, ABGELAUFEN]
STOPPUHR_ZUSTAENDE = [BEREIT, LAEUFT, ANGEHALTEN]

# Was zuletzt passiert ist. "abgebrochen" = lief noch und wurde zurueckgesetzt,
# "gestoppt" = klingelte und wurde abgeschaltet.
TIMER_EREIGNISSE = [
    "gestartet", "nochmal", "angehalten", "fortgesetzt", "abgelaufen",
    "gestoppt", "abgebrochen", "vom_wecker_abgeloest", "verpasst",
]
STOPPUHR_EREIGNISSE = ["gestartet", "angehalten", "fortgesetzt", "runde", "zurueckgesetzt"]

# So viele Runden stehen hoechstens im Attribut (die letzten). Mehr sprengt die
# 16 kB, bis zu denen Home Assistant Attribute aufzeichnet.
RUNDEN_MAX = 60
# Laeuft die Stoppuhr laenger als das, zaehlt die Anzeige nur noch alle zehn
# Sekunden weiter: eine vergessene Stoppuhr schriebe sonst jede Sekunde einen
# Eintrag in die Aufzeichnung, tagelang.
LANGSAM_AB_S = 3600
LANGSAM_TAKT_S = 10
# Laenger zaehlt der Nachlauf nicht von selbst weiter. Die App hoert nach zehn
# Minuten von allein auf zu klingeln; kommt die Meldung dazu nicht an, soll
# hier nichts ewig laufen.
NACHLAUF_MAX_S = 1800


# --- Rechnen ----------------------------------------------------------


def _zahl(wert: Any) -> float | None:
    if isinstance(wert, bool) or not isinstance(wert, (int, float)):
        return None
    return float(wert)


def block(data: Any, name: str) -> dict[str, Any] | None:
    """Der Block `timer` oder `stoppuhr` aus dem Rumpf; None bei aelteren Apps."""
    wert = (data.payload or {}).get(name)
    return wert if isinstance(wert, dict) else None


def versatz_ms(data: Any) -> float:
    """Um so viel geht die Uhr von Home Assistant der des Handys vor.

    Gemessen im Augenblick des Empfangs; die Laufzeit der Meldung steckt mit
    drin (Bruchteile einer Sekunde).
    """
    geraet = _zahl((data.payload or {}).get("device_ts"))
    if geraet is None or data.last_seen is None:
        return 0.0
    return data.last_seen.timestamp() * 1000 - geraet


def zeitpunkt(data: Any, ms: Any) -> datetime | None:
    """Zeitpunkt des Handys (ms) als Zeitpunkt nach der Uhr von Home Assistant."""
    wert = _zahl(ms)
    if wert is None or wert <= 0:
        return None
    return dt_util.utc_from_timestamp((wert + versatz_ms(data)) / 1000).replace(microsecond=0)


def genau_ts(data: Any, ms: Any) -> float | None:
    """Zeitpunkt des Handys (ms) nach der Uhr von Home Assistant - als Sekunden seit 1970, auf die Millisekunde.

    Fuer Anzeigen, die selbst zaehlen (Rundanzeige seit 2.23.0): die Sensoren
    hier gehen im Sekundentakt ab dem Empfang und liegen darum bis zu einer
    Sekunde hinter dem Handy; aus dem Endzeitpunkt rechnet eine Anzeige genau.
    """
    wert = _zahl(ms)
    if wert is None or wert <= 0:
        return None
    return round((wert + versatz_ms(data)) / 1000, 3)


def _jetzt_ms() -> float:
    return dt_util.utcnow().timestamp() * 1000


def text_kurz(sekunden: float | None) -> str | None:
    """Sekunden als "04:30" oder "1:04:30"."""
    if sekunden is None:
        return None
    s = int(max(0, sekunden))
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60:02d}:{s % 60:02d}"


def text_genau(ms: float | None) -> str | None:
    """Millisekunden als "00:53,78" - so zeigt die Stoppuhr der App die Zeit."""
    if ms is None:
        return None
    hundertstel = int(max(0, ms)) // 10
    s = hundertstel // 100
    kopf = f"{s // 3600}:{s % 3600 // 60:02d}" if s >= 3600 else f"{s // 60:02d}"
    return f"{kopf}:{s % 60:02d},{hundertstel % 100:02d}"


def _iso(wann: datetime | None) -> str | None:
    return dt_util.as_local(wann).isoformat() if wann else None


def timer_zustand(t: dict[str, Any]) -> str | None:
    return TIMER_ZUSTAND.get(str(t.get("zustand")))


def timer_rest_s(data: Any, t: dict[str, Any]) -> int | None:
    """Restzeit in Sekunden, aufgerundet wie auf dem Handy; 0, wenn nichts laeuft."""
    zustand = timer_zustand(t)
    if zustand == LAEUFT:
        ende = _zahl(t.get("ende_ts"))
        if ende is None:
            return None
        return max(0, math.ceil((ende + versatz_ms(data) - _jetzt_ms()) / 1000))
    if zustand == ANGEHALTEN:
        rest = _zahl(t.get("rest_ms"))
        return None if rest is None else max(0, math.ceil(rest / 1000))
    return 0 if zustand else None


def timer_nachlauf_s(data: Any, t: dict[str, Any]) -> int | None:
    """Sekunden seit dem Ablauf.

    Solange er klingelt, zaehlt das hoch; danach bleibt stehen, wie lange es
    geklingelt hat, bis zum naechsten Start.
    """
    zustand = timer_zustand(t)
    if zustand is None:
        return None
    if zustand == ABGELAUFEN:
        ab = _zahl(t.get("abgelaufen_ts")) or _zahl(t.get("ende_ts"))
        if ab is None:
            return None
        return int(min(NACHLAUF_MAX_S, max(0.0, (_jetzt_ms() - ab - versatz_ms(data)) / 1000)))
    return int(max(0.0, (_zahl(t.get("nachlauf_ms")) or 0.0) / 1000))


def timer_zurueckgesetzt(t: dict[str, Any]) -> bool:
    """Wurde der Timer zurueckgesetzt, bevor er abgelaufen ist?"""
    return timer_zustand(t) == BEREIT and t.get("ereignis") == "abgebrochen"


def stoppuhr_zustand(s: dict[str, Any]) -> str | None:
    zustand = str(s.get("zustand"))
    return zustand if zustand in STOPPUHR_ZUSTAENDE else None


def stoppuhr_ms(data: Any, s: dict[str, Any]) -> float | None:
    """Gelaufene Zeit der Stoppuhr in Millisekunden."""
    if stoppuhr_zustand(s) is None:
        return None
    summe = _zahl(s.get("summe_ms")) or 0.0
    seit = _zahl(s.get("seit_ts"))
    if stoppuhr_zustand(s) == LAEUFT and seit is not None:
        summe += max(0.0, _jetzt_ms() - seit - versatz_ms(data))
    return summe


def runden(data: Any, s: dict[str, Any]) -> list[dict[str, Any]]:
    liste = []
    for nr, r in enumerate(s.get("runden") or [], start=1):
        if not isinstance(r, dict):
            continue
        zeit, gesamt = _zahl(r.get("zeit_ms")), _zahl(r.get("gesamt_ms"))
        if zeit is None or gesamt is None:
            continue
        liste.append(
            {
                "nr": int(_zahl(r.get("nr")) or nr),
                "zeit": text_genau(zeit),
                "zeit_s": round(zeit / 1000, 2),
                "gesamt": text_genau(gesamt),
                "gesamt_s": round(gesamt / 1000, 2),
                "um": _iso(zeitpunkt(data, r.get("ts"))),
            }
        )
    return liste


# --- Entitaeten -------------------------------------------------------


class KurzzeitEntity(WeckerEntity):
    """Entitaet, die an einem der beiden Bloecke haengt und - wenn noetig - mitzaehlt."""

    BLOCK = "timer"

    def __init__(self, data: Any, key: str, name: str, icon: str | None) -> None:
        super().__init__(data, key)
        self._attr_name = name
        self._attr_translation_key = key
        if icon:
            self._attr_icon = icon
        self._takt_aus: CALLBACK_TYPE | None = None
        self._takt_s = 0

    @property
    def b(self) -> dict[str, Any]:
        return block(self._data, self.BLOCK) or {}

    @property
    def available(self) -> bool:
        # Apps vor 2.14 schicken die Bloecke nicht
        return block(self._data, self.BLOCK) is not None

    def takt_s(self) -> int:
        """Alle wie viele Sekunden sich der Wert von selbst aendert; 0 = gar nicht."""
        return 0

    async def async_added_to_hass(self) -> None:
        # Nicht die Basis rufen: dieselbe Meldung soll erst den Takt richten.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_UPDATE.format(self._data.entry.entry_id), self._gemeldet
            )
        )
        self.async_on_remove(self._takt_weg)
        self._takt_richten()

    @callback
    def _gemeldet(self) -> None:
        self._takt_richten()
        self.async_write_ha_state()

    @callback
    def _takt_weg(self) -> None:
        if self._takt_aus:
            self._takt_aus()
        self._takt_aus = None
        self._takt_s = 0

    @callback
    def _takt_richten(self) -> None:
        soll = self.takt_s() if self.available else 0
        if soll == self._takt_s:
            return
        self._takt_weg()
        if soll:
            self._takt_s = soll
            self._takt_aus = async_track_time_interval(
                self.hass, self._tick, timedelta(seconds=soll)
            )

    @callback
    def _tick(self, _jetzt: datetime) -> None:
        self.async_write_ha_state()
        # Nach dem Schreiben: ist die Restzeit bei 0 angekommen, hoert der Takt auf.
        self._takt_richten()


class TimerEntity(KurzzeitEntity):
    BLOCK = "timer"

    @property
    def zustand(self) -> str | None:
        return timer_zustand(self.b)


class StoppuhrEntity(KurzzeitEntity):
    BLOCK = "stoppuhr"

    @property
    def zustand(self) -> str | None:
        return stoppuhr_zustand(self.b)

    def _lauf_takt(self) -> int:
        if self.zustand != LAEUFT:
            return 0
        ms = stoppuhr_ms(self._data, self.b) or 0
        return LANGSAM_TAKT_S if ms / 1000 >= LANGSAM_AB_S else 1


# ---- Timer


class TimerSensor(TimerEntity, SensorEntity):
    """Bereit, laeuft, angehalten oder abgelaufen - mit allem Wissenswerten als Attribut."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = TIMER_ZUSTAENDE

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer", "Timer", "mdi:timer-outline")

    @property
    def native_value(self) -> str | None:
        return self.zustand

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        t, d = self.b, self._data
        dauer = _zahl(t.get("dauer_s"))
        return {
            "dauer": text_kurz(dauer) if dauer else None,
            "dauer_s": int(dauer) if dauer else None,
            "endet_um": _iso(zeitpunkt(d, t.get("ende_ts"))) if self.zustand == LAEUFT else None,
            # auf die Millisekunde, fuer Anzeigen, die selbst zaehlen (siehe genau_ts)
            "ende_ts": genau_ts(d, t.get("ende_ts")) if self.zustand == LAEUFT else None,
            "rest_ms": int(_zahl(t.get("rest_ms")) or 0) if self.zustand == ANGEHALTEN else None,
            "abgelaufen_ts": (
                genau_ts(d, t.get("abgelaufen_ts")) or genau_ts(d, t.get("ende_ts"))
            ) if self.zustand == ABGELAUFEN else None,
            "gestartet_um": _iso(zeitpunkt(d, t.get("gestartet_ts"))),
            "angehalten_um": _iso(zeitpunkt(d, t.get("angehalten_ts"))),
            "fortgesetzt_um": _iso(zeitpunkt(d, t.get("fortgesetzt_ts"))),
            "abgelaufen_um": _iso(zeitpunkt(d, t.get("abgelaufen_ts"))),
            "gestoppt_um": _iso(zeitpunkt(d, t.get("gestoppt_ts"))),
            "zurueckgesetzt": timer_zurueckgesetzt(t),
            "letztes_ereignis": t.get("ereignis"),
            "letztes_ereignis_um": _iso(zeitpunkt(d, t.get("ereignis_ts"))),
            "zuletzt": [text_kurz(_zahl(s)) for s in (t.get("zuletzt_s") or []) if _zahl(s)],
        }


class TimerRestSensor(TimerEntity, SensorEntity):
    """Wie lange noch - zaehlt im Sekundentakt herunter, solange der Timer laeuft."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer_restzeit", "Timer Restzeit", "mdi:timer-sand")

    def takt_s(self) -> int:
        return 1 if self.zustand == LAEUFT and (self.native_value or 0) > 0 else 0

    @property
    def native_value(self) -> int | None:
        return timer_rest_s(self._data, self.b)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rest = self.native_value
        dauer = _zahl(self.b.get("dauer_s"))
        anteil = None
        if rest is not None and dauer and self.zustand in (LAEUFT, ANGEHALTEN):
            anteil = round(min(100.0, 100 * rest / dauer), 1)
        return {"text": text_kurz(rest), "prozent_uebrig": anteil}


class TimerDauerSensor(TimerEntity, SensorEntity):
    """Die Zeit, auf die der Timer gestellt wurde."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer_dauer", "Timer Dauer", "mdi:timer-cog-outline")

    @property
    def native_value(self) -> int | None:
        dauer = _zahl(self.b.get("dauer_s"))
        return int(dauer) if dauer else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"text": text_kurz(self.native_value)}


class TimerNachlaufSensor(TimerEntity, SensorEntity):
    """Sekunden seit dem Ablauf; nach dem Stoppen bleibt stehen, wie lange er klingelte."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer_nachlauf", "Timer Nachlauf", "mdi:timer-alert-outline")

    def takt_s(self) -> int:
        klingelt = self.zustand == ABGELAUFEN and (self.native_value or 0) < NACHLAUF_MAX_S
        return 1 if klingelt else 0

    @property
    def native_value(self) -> int | None:
        return timer_nachlauf_s(self._data, self.b)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"text": text_kurz(self.native_value)}


class TimerZeitpunkt(TimerEntity, SensorEntity):
    """Ein Zeitpunkt des Timers: gestartet, Ende, gestoppt."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, data: Any, key: str, name: str, icon: str, feld: str, nur: str | None = None) -> None:
        super().__init__(data, key, name, icon)
        self._feld = feld
        self._nur = nur

    @property
    def native_value(self) -> datetime | None:
        if self._nur and self.zustand != self._nur:
            return None
        return zeitpunkt(self._data, self.b.get(self._feld))


class EreignisSensor(KurzzeitEntity, SensorEntity):
    """Was zuletzt passiert ist, mit dem Zeitpunkt als Attribut."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, data: Any, blockname: str, key: str, name: str, icon: str, moeglich: list[str]) -> None:
        self.BLOCK = blockname
        super().__init__(data, key, name, icon)
        self._attr_options = moeglich

    @property
    def native_value(self) -> str | None:
        wert = self.b.get("ereignis")
        return wert if wert in self._attr_options else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"um": _iso(zeitpunkt(self._data, self.b.get("ereignis_ts")))}


class TimerAbgelaufenBinarySensor(TimerEntity, BinarySensorEntity):
    """An, solange der abgelaufene Timer klingelt. Kein Weckruf - siehe Kopf der Datei."""

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer_abgelaufen", "Timer abgelaufen", "mdi:timer-alert")

    @property
    def is_on(self) -> bool | None:
        return None if self.zustand is None else self.zustand == ABGELAUFEN

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        t = self.b
        return {
            "abgelaufen_um": _iso(zeitpunkt(self._data, t.get("abgelaufen_ts"))),
            "dauer": text_kurz(_zahl(t.get("dauer_s"))),
        }


class TimerLaeuftBinarySensor(TimerEntity, BinarySensorEntity):
    """An, solange der Timer herunterzaehlt (nicht: angehalten, abgelaufen)."""

    def __init__(self, data: Any) -> None:
        super().__init__(data, "timer_laeuft", "Timer läuft", "mdi:timer-play-outline")

    @property
    def is_on(self) -> bool | None:
        return None if self.zustand is None else self.zustand == LAEUFT


# ---- Stoppuhr


class StoppuhrSensor(StoppuhrEntity, SensorEntity):
    """Bereit, laeuft oder angehalten - mit Zeitpunkten und Runden als Attribut."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STOPPUHR_ZUSTAENDE

    def __init__(self, data: Any) -> None:
        super().__init__(data, "stoppuhr", "Stoppuhr", "mdi:timer")

    @property
    def native_value(self) -> str | None:
        return self.zustand

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s, d = self.b, self._data
        alle = runden(d, s)
        return {
            "gestartet_um": _iso(zeitpunkt(d, s.get("gestartet_ts"))),
            "angehalten_um": _iso(zeitpunkt(d, s.get("angehalten_ts"))),
            "fortgesetzt_um": _iso(zeitpunkt(d, s.get("fortgesetzt_ts"))),
            "zurueckgesetzt_um": _iso(zeitpunkt(d, s.get("zurueckgesetzt_ts"))),
            "letztes_ereignis": s.get("ereignis"),
            "letztes_ereignis_um": _iso(zeitpunkt(d, s.get("ereignis_ts"))),
            "runden_anzahl": len(alle),
        }


class StoppuhrZeitSensor(StoppuhrEntity, SensorEntity):
    """Die Zeit der Stoppuhr; zaehlt im Sekundentakt mit, solange sie laeuft."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, data: Any) -> None:
        super().__init__(data, "stoppuhr_zeit", "Stoppuhr Zeit", "mdi:timer-outline")

    def takt_s(self) -> int:
        return self._lauf_takt()

    @property
    def native_value(self) -> float | None:
        ms = stoppuhr_ms(self._data, self.b)
        if ms is None:
            return None
        # Im Lauf ganze Sekunden, im Stand auf die Hundertstel genau wie am Handy
        return int(ms // 1000) if self.zustand == LAEUFT else round(ms / 1000, 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ms = stoppuhr_ms(self._data, self.b)
        if ms is None:
            return {"text": None}
        return {"text": text_kurz(ms / 1000) if self.zustand == LAEUFT else text_genau(ms)}


class StoppuhrRundenSensor(StoppuhrEntity, SensorEntity):
    """Anzahl der Runden; die Runden selbst stehen als Liste im Attribut."""

    _attr_native_unit_of_measurement = "Runden"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any) -> None:
        super().__init__(data, "stoppuhr_runden", "Stoppuhr Runden", "mdi:flag-checkered")

    @property
    def native_value(self) -> int | None:
        return None if self.zustand is None else len(runden(self._data, self.b))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        alle = runden(self._data, self.b)
        letzte = alle[-1] if alle else None
        return {
            "runden": alle[-RUNDEN_MAX:],
            "letzte_runde": letzte["zeit"] if letzte else None,
            "letzte_runde_s": letzte["zeit_s"] if letzte else None,
            "letzte_runde_um": letzte["um"] if letzte else None,
        }


class StoppuhrRundeSensor(StoppuhrEntity, SensorEntity):
    """Die laufende Runde: Zeit seit der letzten Rundenmarke."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, data: Any) -> None:
        super().__init__(data, "stoppuhr_runde", "Stoppuhr laufende Runde", "mdi:flag-outline")

    def takt_s(self) -> int:
        return self._lauf_takt()

    def _ms(self) -> float | None:
        ms = stoppuhr_ms(self._data, self.b)
        if ms is None:
            return None
        alle = runden(self._data, self.b)
        return max(0.0, ms - (alle[-1]["gesamt_s"] * 1000 if alle else 0.0))

    @property
    def native_value(self) -> float | None:
        ms = self._ms()
        if ms is None:
            return None
        return int(ms // 1000) if self.zustand == LAEUFT else round(ms / 1000, 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ms = self._ms()
        if ms is None:
            return {"text": None}
        return {
            "text": text_kurz(ms / 1000) if self.zustand == LAEUFT else text_genau(ms),
            "nr": len(runden(self._data, self.b)) + 1,
        }


class StoppuhrZeitpunkt(StoppuhrEntity, SensorEntity):
    """Ein Zeitpunkt der Stoppuhr: gestartet, angehalten, fortgesetzt."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, data: Any, key: str, name: str, icon: str, feld: str) -> None:
        super().__init__(data, key, name, icon)
        self._feld = feld

    @property
    def native_value(self) -> datetime | None:
        return zeitpunkt(self._data, self.b.get(self._feld))


class StoppuhrLaeuftBinarySensor(StoppuhrEntity, BinarySensorEntity):
    """An, solange die Stoppuhr laeuft."""

    def __init__(self, data: Any) -> None:
        super().__init__(data, "stoppuhr_laeuft", "Stoppuhr läuft", "mdi:timer-play")

    @property
    def is_on(self) -> bool | None:
        return None if self.zustand is None else self.zustand == LAEUFT


def entitaeten(data: Any, plattform: str) -> list[Any]:
    """Alle Entitaeten von Stoppuhr und Timer fuer eine Plattform."""
    if plattform == "binary_sensor":
        return [
            TimerLaeuftBinarySensor(data),
            TimerAbgelaufenBinarySensor(data),
            StoppuhrLaeuftBinarySensor(data),
        ]
    return [
        TimerSensor(data),
        TimerRestSensor(data),
        TimerDauerSensor(data),
        TimerNachlaufSensor(data),
        TimerZeitpunkt(data, "timer_ende", "Timer Ende", "mdi:timer-check-outline", "ende_ts", nur=LAEUFT),
        TimerZeitpunkt(data, "timer_gestartet", "Timer gestartet", "mdi:timer-play-outline", "gestartet_ts"),
        TimerZeitpunkt(data, "timer_gestoppt", "Timer gestoppt", "mdi:timer-stop-outline", "gestoppt_ts"),
        EreignisSensor(data, "timer", "timer_ereignis", "Timer letztes Ereignis", "mdi:timer-edit-outline", TIMER_EREIGNISSE),
        StoppuhrSensor(data),
        StoppuhrZeitSensor(data),
        StoppuhrRundenSensor(data),
        StoppuhrRundeSensor(data),
        StoppuhrZeitpunkt(data, "stoppuhr_gestartet", "Stoppuhr gestartet", "mdi:timer-play-outline", "gestartet_ts"),
        StoppuhrZeitpunkt(data, "stoppuhr_angehalten", "Stoppuhr angehalten", "mdi:timer-pause-outline", "angehalten_ts"),
        StoppuhrZeitpunkt(data, "stoppuhr_fortgesetzt", "Stoppuhr fortgesetzt", "mdi:timer-play-outline", "fortgesetzt_ts"),
        EreignisSensor(data, "stoppuhr", "stoppuhr_ereignis", "Stoppuhr letztes Ereignis", "mdi:timer-edit-outline", STOPPUHR_EREIGNISSE),
    ]
