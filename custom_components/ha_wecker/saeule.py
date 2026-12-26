"""Verbindung zur Signalsaeule (Raspberry Pi Pico W, bis 5.12.2026 Arduino UNO R4 WiFi).

Die Saeule meldet unter /api/state eine Liste "relais" (vier Stufen und die
Blitz-Warnleuchte), nimmt Befehle als POST entgegen und haelt auf einem
eigenen Port eine Verbindung offen, ueber die sie jede Aenderung sofort
schickt. Die Abfrage alle paar Sekunden ist nur die Rueckfallebene.

Bis November 2026 stand hier eine Relaisbox (ESP32) daneben und dieser
Coordinator erbte von ihrem. Die Box gibt es nicht mehr; was von ihr gebraucht
wurde - Abfrage, Ereignisstrom, POST - steht jetzt hier.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    BLINK_TAKT_MAX_MS,
    BLINK_TAKT_MIN_MS,
    BLINK_TAKT_STANDARD_MS,
    CONF_HOST,
    DOMAIN,
    FARBE_HINWEIS,
    MODUS_AUTO,
    MODUS_MANUELL,
    ROLLE_NOTHALT,
    ROLLE_STUFE,
    ROLLE_TON,
    ROLLE_WARN,
    SAEULE_ABFRAGE_S,
    STATUS_STANDARD,
)

_LOGGER = logging.getLogger(__name__)

ZEIT = aiohttp.ClientTimeout(total=8)
# Ereignisstrom: keine Gesamtdauer, aber die Saeule schickt alle 15 s ein
# Lebenszeichen - bleibt das 60 s aus, gilt die Verbindung als tot.
ZEIT_EVENTS = aiohttp.ClientTimeout(total=None, sock_connect=8, sock_read=60)
EVENTS_PORT_STANDARD = 8081


def host_zu_url(host: str) -> str:
    host = (host or "").strip().rstrip("/")
    if host and "://" not in host:
        host = "http://" + host
    return host


async def saeule_abfragen(hass: HomeAssistant, host: str) -> dict[str, Any]:
    """Einmaliger Abruf von /api/state, fuer Config-Flow und Coordinator."""
    url = f"{host_zu_url(host)}/api/state"
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=ZEIT) as resp:
        if resp.status != 200:
            raise UpdateFailed(f"{url} lieferte {resp.status}")
        data = await resp.json(content_type=None)
    if not isinstance(data, dict) or data.get("typ") != "saeule":
        raise UpdateFailed(f"{url}: keine Signalsaeule")
    return data


class SaeuleCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fragt die Signalsaeule ab und schickt ihre Befehle."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} Signalsaeule",
            update_interval=timedelta(seconds=SAEULE_ABFRAGE_S),
        )
        self.entry = entry
        self._events_task: asyncio.Task | None = None
        self.events_verbunden = False
        self.test_aktiv = False      # Schalter "Testmodus"
        # Die Betriebsarten, die es nur in Home Assistant gibt: "Ampel"
        # (ampel.py, braucht die Garage) und "Drucker" (drucker.py, liest die
        # Bambu-Integration). Beide stehen nicht hier, weil saeule.py weder
        # die Garage noch einen Drucker kennen soll; __init__.py haengt sie
        # ein. Am Geraet steht die Saeule dabei auf "manuell".
        self.ampel: Any = None
        self.drucker: Any = None
        # Blinktakt je Ausgang (Nummer -> Periode in ms). Eine Einstellung
        # aus Home Assistant, die Zahl-Entitaeten halten sie ueber Neustarts.
        self.blink_takt: dict[int, int] = {}
        # Schalter "Hinweis halten": die Hinweisleuchte brennt dauerhaft, als
        # Zugabe ueber jedem Bild, das von hier aus gestellt wird - die
        # Betriebsart laeuft darunter weiter (siehe async_hinweis_halten).
        self.hinweis_halten = False
        self._bild_gewollt: dict[str, tuple[int, int]] | None = None

    # --- Betriebsarten aus Home Assistant -----------------------------

    @property
    def betriebsarten(self) -> list[Any]:
        """Die Betriebsarten, die es nur hier gibt - ohne die leeren."""
        return [m for m in (self.ampel, self.drucker) if m is not None]

    @property
    def betriebsart_aktiv(self) -> Any | None:
        """Die Betriebsart, die gerade das Bild schreibt; None bei Auto/Manuell."""
        for modus in self.betriebsarten:
            if modus.aktiv:
                return modus
        return None

    @callback
    def betriebsart_verlassen(self) -> None:
        """Jede Betriebsart aus Home Assistant beenden.

        Wer von Hand einen Status, eine Stufe oder "Alles aus" waehlt, will
        selbst stellen - dann darf keine Betriebsart ihr Bild darueber
        schreiben (siehe ampel.py, drucker.py).
        """
        for modus in self.betriebsarten:
            modus.verlassen()

    # --- Adresse ------------------------------------------------------

    @property
    def host(self) -> str:
        return self.entry.options.get(CONF_HOST, self.entry.data.get(CONF_HOST, ""))

    @property
    def url(self) -> str:
        return host_zu_url(self.host)

    @property
    def mac(self) -> str:
        return (self.data or {}).get("mac") or self.entry.unique_id or self.entry.entry_id

    # --- Lesen --------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await saeule_abfragen(self.hass, self.host)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Signalsaeule {self.host} nicht erreichbar: {err}") from err

    def relais(self, nr: int) -> dict[str, Any] | None:
        for r in (self.data or {}).get("relais", []) or []:
            if r.get("nr") == nr:
                return r
        return None

    @property
    def modus(self) -> str:
        return str((self.data or {}).get("modus") or MODUS_AUTO)

    @property
    def auto(self) -> bool:
        return self.modus == MODUS_AUTO

    @property
    def status(self) -> str:
        return str((self.data or {}).get("status") or STATUS_STANDARD)

    @property
    def status_liste(self) -> list[dict[str, str]]:
        liste = (self.data or {}).get("status_liste") or []
        return [s for s in liste if isinstance(s, dict) and s.get("id")]

    def status_namen(self) -> list[str]:
        return [str(s.get("name") or s["id"]) for s in self.status_liste]

    def status_name(self, kennung: str) -> str | None:
        for s in self.status_liste:
            if s.get("id") == kennung:
                return str(s.get("name") or kennung)
        return None

    def status_id(self, name: str) -> str | None:
        for s in self.status_liste:
            if str(s.get("name") or s["id"]) == name:
                return str(s["id"])
        return None

    @property
    def diagnose(self) -> dict[str, Any]:
        d = (self.data or {}).get("diagnose")
        return d if isinstance(d, dict) else {}

    def leuchten(self, rolle: str | None = None) -> list[dict[str, Any]]:
        """Die Ausgaenge der Saeule, bei Bedarf nur die einer Rolle.

        Ohne Angabe alle. Ein Ausgang ohne gemeldete Rolle gilt als Stufe -
        sonst fielen bei einer aelteren Firmware alle Schalter weg.
        """
        aus = []
        for r in (self.data or {}).get("relais", []) or []:
            if not isinstance(r, dict):
                continue
            if rolle is None or str(r.get("rolle") or ROLLE_STUFE) == rolle:
                aus.append(r)
        return aus

    def nummer_fuer(self, rolle: str) -> int | None:
        """Nummer des Ausgangs mit dieser Rolle; None, wenn es ihn nicht gibt.

        Die Nummern sind in der Firmware stabil (1-4 Stufen, 5 Warnleuchte,
        6 Ton), aber hier nicht hartkodiert: eine Saeule ohne Tongeber meldet
        Nr. 6 einfach nicht, und dann soll der Schritt sauber ausfallen statt
        ins Leere zu schalten.
        """
        for r in self.leuchten(rolle):
            nr = r.get("nr")
            if isinstance(nr, int):
                return nr
        return None

    def nummer_farbe(self, farbe: str) -> int | None:
        """Nummer des Ausgangs mit dieser Farbe; None, wenn es ihn nicht gibt.

        Die Farbe meldet die Saeule selbst (ab Firmware 1.3.0). Die Ampel der
        Garage braucht genau das: "rot" und "gruen", nicht Nummer drei und
        Nummer eins. Eine aeltere Firmware meldet keine Farbe - dann findet
        sich keine, und wer danach fragt, bekommt sauber nichts.
        """
        for r in self.leuchten():
            if str(r.get("farbe") or "") == farbe:
                nr = r.get("nr")
                if isinstance(nr, int):
                    return nr
        return None

    def stufen_farben(self) -> list[str]:
        """Die Farben, die die Saeule als Stufen meldet - fuer die Diagnose."""
        return [str(r.get("farbe") or "") for r in self.leuchten(ROLLE_STUFE)]

    # --- Befehle ------------------------------------------------------

    async def async_modus(self, auto: bool) -> None:
        self._bild_gewollt = None
        await self._post("/api/modus", {"modus": MODUS_AUTO if auto else MODUS_MANUELL})

    async def async_status(self, kennung: str) -> None:
        """Status setzen. Die Saeule stellt dabei selbst auf Auto um."""
        self._bild_gewollt = None
        await self._post("/api/status", {"status": kennung})

    async def async_test(self, an: bool) -> None:
        self.test_aktiv = an
        await self._post("/api/test", {"an": 1 if an else 0})

    async def async_diagnose(self) -> None:
        await self._post("/api/diagnose", {})

    async def async_alles_aus(self) -> None:
        self._bild_gewollt = None
        await self._post("/api/alarm/stop", {})

    async def async_piep(self, muster: str | None = None) -> None:
        """Quittungston auf dem Tongeber.

        Die Saeule gibt die Folge selbst, nicht Home Assistant mit mehreren
        Schaltbefehlen und Pausen dazwischen: so stimmen die Zeiten wirklich,
        auch wenn das Netz gerade langsam ist. Ohne Angabe gilt das Muster,
        das in der Firmware steht - das ist Absicht, denn gehoert wird es am
        Geraet und nicht hier. `muster` nimmt Dauern in Millisekunden,
        abwechselnd Ton und Pause ("400,500,800"). Der Dauerton des Schalters
        bleibt unberuehrt.
        """
        await self._post("/api/piep", {"muster": muster} if muster else {})

    async def async_stufen_stellen(
        self, farben: set[str] | dict[str, tuple[int, int]]
    ) -> None:
        """Das ganze Stufenbild gleichzeitig setzen (Betriebsart manuell).

        Genau diese Farben an, die anderen aus - in einem Ruf, damit ein
        Phasenwechsel wirklich gleichzeitig geschieht. Stufe fuer Stufe ueber
        vier Anfragen sieht man: entweder steht die Saeule 570 ms dunkel oder
        es brennen kurz drei Farben zugleich, beides am Geraet gemessen. Fuer
        eine Ampel ist beides nichts. Braucht Firmware 1.9.0.

        Eine Menge von Farben heisst "dauerhaft an". Ein Verzeichnis
        `{farbe: (periode_ms, versatz_ms)}` gibt dazu einen Takt: die Lampe
        blinkt mit dieser Periode, und der Versatz verschiebt sie darin.
        Getaktet wird in der Saeule, nicht hier - ein Takt ueber HTTP waere
        ein Zufallstakt. Zwei Lampen mit halbem Versatz blinken im Wechsel,
        drei mit je einem Drittel laufen als Welle (Firmware 1.15.0).
        """
        bild = dict(farben) if isinstance(farben, dict) else {f: (0, 0) for f in farben}
        # Gemerkt wird das Bild ohne die Zugabe - sonst bliebe die
        # Hinweisleuchte nach "Hinweis halten aus" fuer immer stehen.
        self._bild_gewollt = dict(bild)
        if self.hinweis_halten:
            bild[FARBE_HINWEIS] = (0, 0)
        def wert(t: tuple[int, ...]) -> str:
            p, v, an = (*t, 0, 0, 0)[:3]             # der dritte Wert ist die Brenndauer je Periode (Firmware 1.30.0)
            if not p:
                return "1"
            return f"{p}:{v}:{an}" if an else (f"{p}:{v}" if v else str(p))

        werte = {farbe: wert(tuple(t)) for farbe, t in sorted(bild.items())}
        await self._post("/api/stufen", werte)

    def _bild_am_geraet(self) -> dict[str, tuple[int, int]]:
        """Das Stufenbild, wie es die Saeule gerade meldet."""
        bild: dict[str, tuple[int, int]] = {}
        for stufe in self.leuchten(ROLLE_STUFE):
            farbe = str(stufe.get("farbe") or "")
            if farbe and stufe.get("an"):
                bild[farbe] = (int(stufe.get("takt_ms") or 0), int(stufe.get("versatz_ms") or 0))
        return bild

    async def async_hinweis_halten(self, an: bool) -> None:
        """Die Hinweisleuchte dauerhaft dazuschalten, ohne das Bild zu stoeren.

        Fuer Meldungen von aussen (Max, 5.12.2026: Garage steht offen), waehrend
        die Saeule weiter ihren Dienst tut: die Betriebsart endet **nicht**, und
        jedes Bild, das danach gestellt wird, bekommt die Hinweisleuchte als
        Dauerlicht dazu - auch wenn das Bild sie blinken oder aus haben will.
        Beim Ausschalten steht wieder das Bild, das zuletzt gewollt war.

        Grenze: steht die Saeule auf Auto, zeichnet sie ihren Status selbst.
        Ein Stufenbefehl wuerde sie auf Manuell stellen - darum wird dort nur
        gemerkt und nichts geschickt; die Zugabe kommt mit dem naechsten Bild
        aus Home Assistant.
        """
        self.hinweis_halten = an
        if self.auto or not self.last_update_success:
            return
        bild = self._bild_gewollt
        if bild is None:
            # nach einem Neustart oder Schalten von Hand: vom Geraet lesen
            bild = self._bild_am_geraet()
            if not an:
                bild.pop(FARBE_HINWEIS, None)
        await self.async_stufen_stellen(bild)

    # --- Ereignisstrom -----------------------------------------------

    @property
    def events_url(self) -> str:
        port = (self.data or {}).get("events_port") or EVENTS_PORT_STANDARD
        schema, _, rest = self.url.partition("://")
        erster = rest.split("/", 1)[0]
        hostteil = erster.rsplit(":", 1)[0] if ":" in erster else erster
        return f"{schema}://{hostteil}:{port}/api/events"

    def async_start_events(self) -> None:
        if self._events_task is None or self._events_task.done():
            self._events_task = self.entry.async_create_background_task(
                self.hass, self._events_loop(), f"{DOMAIN}_events_{self.entry.entry_id}"
            )

    async def async_stop_events(self) -> None:
        task, self._events_task = self._events_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _events_loop(self) -> None:
        session = async_get_clientsession(self.hass)
        pause = 3
        while True:
            try:
                async with session.get(self.events_url, timeout=ZEIT_EVENTS) as resp:
                    if resp.status != 200:
                        raise UpdateFailed(f"Ereignisstrom antwortete {resp.status}")
                    self.events_verbunden = True
                    pause = 3
                    _LOGGER.debug("Ereignisstrom %s verbunden", self.events_url)
                    async for raw in resp.content:
                        line = raw.decode("utf-8", "replace").strip()
                        if not line.startswith("data:"):
                            continue  # Lebenszeichen, retry:, Leerzeile
                        try:
                            data = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if isinstance(data, dict) and "relais" in data:
                            self.async_set_updated_data(data)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - immer wieder neu versuchen
                _LOGGER.debug("Ereignisstrom %s: %s", self.events_url, err)
            self.events_verbunden = False
            await asyncio.sleep(pause)
            pause = min(pause * 2, 60)

    # --- Befehle ------------------------------------------------------

    async def _post(self, pfad: str, params: dict[str, Any]) -> None:
        url = f"{self.url}{pfad}"
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                url, params={k: str(v) for k, v in params.items()}, timeout=ZEIT
            ) as resp:
                if resp.status != 200:
                    text = (await resp.text())[:120]
                    raise UpdateFailed(f"Signalsaeule antwortete {resp.status}: {text}")
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Signalsaeule {self.host} nicht erreichbar: {err}") from err
        if isinstance(data, dict) and "relais" in data:
            # Antwort ist der neue Zustand - direkt uebernehmen, ohne Abfrage
            self.async_set_updated_data(data)

    async def async_schalten(self, nr: int, an: bool) -> None:
        self._bild_gewollt = None       # von Hand gestellt: das Geraet weiss es besser
        await self._post(f"/api/relais/{nr}", {"an": 1 if an else 0})

    async def async_rolle_schalten(self, rolle: str, an: bool) -> None:
        """Den Ausgang dieser Rolle schalten (Warnleuchte, Tongeber)."""
        nr = self.nummer_fuer(rolle)
        if nr is None:
            raise UpdateFailed(f"Die Saeule hat keinen Ausgang \"{rolle}\"")
        await self.async_schalten(nr, an)

    @property
    def ton_an(self) -> bool:
        return bool((self.data or {}).get(ROLLE_TON))

    # --- Blinken von Hand ---------------------------------------------

    def takt_fuer(self, nr: int) -> int:
        """Der eingestellte Blinktakt dieses Ausgangs in ms."""
        takt = int(self.blink_takt.get(nr) or BLINK_TAKT_STANDARD_MS)
        return max(BLINK_TAKT_MIN_MS, min(BLINK_TAKT_MAX_MS, takt))

    def blinkt(self, nr: int) -> bool:
        """Blinkt dieser Ausgang gerade im Takt?"""
        r = self.relais(nr) or {}
        return bool(r.get("an")) and int(r.get("takt_ms") or 0) > 1

    def ton_takt_moeglich(self) -> bool:
        """Kann die Firmware den Ton im Takt? (ab 1.25.0 meldet sie `takt_ms`)"""
        return any("takt_ms" in r for r in self.leuchten(ROLLE_TON))

    @property
    def nothalt(self) -> bool | None:
        """Ist der Not-Halt-Taster gedrueckt? None, wenn die Firmware keinen kennt."""
        wert = (self.data or {}).get("nothalt")
        return None if wert is None else bool(wert)

    async def async_blinken(self, nr: int, an: bool) -> None:
        """Einen Ausgang im Takt blinken lassen oder das Blinken beenden.

        Fuer die Stufen wird das **ganze Bild in einem Zug** gesetzt
        (`/api/stufen`): die anderen Lampen behalten, was sie haben - an, aus
        oder ihren eigenen Takt. So blinken Rot und Gruen nebeneinander, jede
        in ihrem Takt. Steht die Saeule auf Auto, wird ihr Bild uebernommen
        (wie beim Schalten einer einzelnen Stufe in der Firmware). Aus heisst
        aus: wer das Blinken beendet, will die Lampe nicht stehen sehen.

        Der Ton hat seinen eigenen Befehl und braucht Firmware 1.25.0.
        """
        r = self.relais(nr)
        if r is None:
            raise UpdateFailed(f"Die Saeule hat keinen Ausgang {nr}")
        rolle = str(r.get("rolle") or ROLLE_STUFE)
        if rolle in (ROLLE_TON, ROLLE_NOTHALT):
            # Ton und die LED im Not-Halt-Taster haben ihren eigenen Befehl
            # und haengen an keinem Bild - die Betriebsart bleibt, wie sie ist.
            if an and "takt_ms" not in r:
                raise UpdateFailed(
                    "Der Ton im Takt braucht Firmware 1.25.0 auf der Saeule"
                    if rolle == ROLLE_TON
                    else "Die LED im Takt braucht Firmware 1.26.0 auf der Saeule"
                )
            params: dict[str, Any] = {"an": 1 if an else 0}
            if an:
                params["blinken"] = self.takt_fuer(nr)
            await self._post(f"/api/relais/{nr}", params)
            return
        if rolle != ROLLE_STUFE:
            raise UpdateFailed("Die Warnleuchte blitzt selbst und hat keinen Takt")
        bild: dict[str, tuple[int, int]] = {}
        for stufe in self.leuchten(ROLLE_STUFE):
            farbe = str(stufe.get("farbe") or "")
            if not farbe:
                raise UpdateFailed("Blinken braucht Firmware 1.15.0 (die Saeule meldet keine Farben)")
            if stufe.get("nr") == nr:
                if an:
                    bild[farbe] = (self.takt_fuer(nr), 0)
                continue
            if farbe == FARBE_HINWEIS and self.hinweis_halten:
                continue                # nur die Zugabe, gehoert nicht ins Bild
            if stufe.get("an"):
                bild[farbe] = (int(stufe.get("takt_ms") or 0), int(stufe.get("versatz_ms") or 0))
        await self.async_stufen_stellen(bild)
