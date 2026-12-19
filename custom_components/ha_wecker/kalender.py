"""Kalender: die Kalender-App auf dem Handy, gelesen ueber das Add-on "Kalender-Bruecke".

Die Daten gehoeren der App (`de.max.kalender`), und nur sie schreibt. Das
Add-on haelt eine Kopie ihres Standes und eine Warteschlange; diese Datei liest
die Kopie und legt Wuensche als Auftraege in die Warteschlange. Die
Schnittstelle steht in `SPEZIFIKATION.md` des Add-ons (Fassung 1).

Daraus folgt alles, was hier ungewohnt aussieht:

- **Schreiben ist asynchron.** Ein in Home Assistant angelegter Termin steht
  erst im Kalender, wenn das Handy abgeglichen hat (sofort beim Oeffnen der
  App, sonst im Viertelstundentakt). Es wird nichts optimistisch eingefuegt:
  die App vergibt die Kennung und darf den Termin verschieben. Sichtbar wird
  die Wartezeit am Sensor "Wartende Auftraege".
- **Es wird nichts nachgerechnet.** Fahrzeiten, Anfahrt, Heimweg, Schichtplan -
  alles kommt fertig aus der App.
- **Ein Stand, ein Handy** - darum gibt es nur einen Kalender-Eintrag.

Zustaende: Add-on weg = alles nicht verfuegbar; noch nie abgeglichen =
unbekannt. **Meldet sich das Handy lange nicht, bleiben die Werte aus dem
letzten Stand stehen** (Max am 12.12.2026, 2.34.1) - anders als Abschnitt 7.6
der Spezifikation vorschlaegt. In der Arbeit ohne Netz waere sonst gerade
"arbeitet" ausgefallen, und der Plan reicht ohnehin sechzig Tage voraus. Wie
alt der Stand ist, sagen "Handy frisch" und "Letzter Abgleich".
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime, time as uhrzeit, timedelta
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import (
    CALLBACK_TYPE,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HOST,
    CONF_SCHLUESSEL,
    DOMAIN,
    KALENDER_LISTEN_S,
    KALENDER_NACHFASSEN_S,
    KALENDER_STATUS_S,
)
from .saeule import host_zu_url

_LOGGER = logging.getLogger(__name__)

ZEIT = aiohttp.ClientTimeout(total=8)

# Arten eines Eintrags (Abschnitt 4.3). Nur "termin" ist ein echter Termin;
# Anfahrt, Heimweg und Arbeitszeit erzeugt die App selbst.
ART_TERMIN = "termin"
ART_ANFAHRT = "block_anfahrt"
ART_HEIMWEG = "block_heimweg"
ART_ARBEIT = "info"         # der Eintrag der Arbeitszeit, an dem Anfahrt und Heimweg haengen
ARTEN_DER_APP = (ART_ANFAHRT, ART_HEIMWEG, ART_ARBEIT)
QUELLE_ARBEIT = "Arbeitszeit"   # so nennt die App die Quelle ihrer Arbeitszeit-Eintraege
QUELLE_SCHICHTPLAN = "Schichtplan"   # hier aus /schichten ergaenzt, siehe aus_dem_schichtplan

# Schichten (Abschnitt 4.4). "plan" gibt es nur hier: es nimmt einen von Hand
# gesetzten Eintrag zurueck (die Schnittstelle will dafuer null).
SCHICHTEN = ("frueh", "spaet", "nacht", "tag12", "nacht12", "frei")
SCHICHT_PLAN = "plan"
SCHICHT_FREI = "frei"
# So nennt die App jeden Tag, fuer den sie keinen eigenen Namen hat - auch freie
TITEL_OHNE_NAMEN = "Arbeit"
# Art eines Tages fuer die Schicht-Wecker der App (seit 2.68.0): die eingetragene
# Schicht, sonst "arbeit" (Arbeitstag nach Plan, ohne eingetragene Schicht) oder "frei".
TAGESART_ARBEIT = "arbeit"
TAGESARTEN = (*SCHICHTEN, TAGESART_ARBEIT)

DIENST_SCHICHT = "kalender_schicht_setzen"
DIENST_ARBEIT = "kalender_arbeit_melden"
DIENST_ARBEIT_ZURUECK = "kalender_arbeit_zuruecksetzen"
DIENST_AUFGABE = "kalender_aufgabe_erledigt"

# So weit vor dem Beginn und nach dem Ende einer Schicht gehoert eine gemeldete
# Zeit noch zu ihr (siehe tag_fuer).
SCHICHT_NAEHE_MS = 4 * 3600 * 1000


class BrueckeFehler(HomeAssistantError):
    """Die Kalender-Bruecke hat nicht oder nicht brauchbar geantwortet."""


class SchluesselFalsch(BrueckeFehler):
    """401 - der Schluessel fehlt oder stimmt nicht."""


async def bruecke_ruf(
    hass: HomeAssistant,
    host: str,
    schluessel: str,
    methode: str,
    pfad: str,
    *,
    params: dict[str, str] | None = None,
    koerper: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ein Aufruf am Add-on. Wirft BrueckeFehler oder die Fehler von aiohttp."""
    url = f"{host_zu_url(host)}{pfad}"
    kopf = {"Authorization": f"Bearer {schluessel}"} if schluessel else {}
    session = async_get_clientsession(hass)
    async with session.request(
        methode, url, params=params, json=koerper, headers=kopf, timeout=ZEIT
    ) as resp:
        if resp.status == 401:
            raise SchluesselFalsch("Schlüssel fehlt oder stimmt nicht")
        if resp.status != 200:
            raise BrueckeFehler(f"{methode} {pfad} lieferte {resp.status}")
        daten = await resp.json(content_type=None)
    if not isinstance(daten, dict):
        raise BrueckeFehler(f"{methode} {pfad}: keine brauchbare Antwort")
    return daten


async def bruecke_pruefen(hass: HomeAssistant, host: str, schluessel: str) -> dict[str, Any]:
    """Antwortet unter der Adresse die Kalender-Bruecke, und passt der Schluessel?"""
    daten = await bruecke_ruf(hass, host, schluessel, "GET", "/status")
    if "api" not in daten or "stand" not in daten:
        raise BrueckeFehler("unter dieser Adresse antwortet keine Kalender-Brücke")
    return daten


def zeitpunkt(eintrag: dict[str, Any] | None, feld: str) -> datetime | None:
    """`beginn`/`ende` eines Termins oder Schichttags als Zeitpunkt (UTC).

    Jeder Zeitpunkt kommt doppelt (Abschnitt 4.1): Millisekunden und ISO mit
    dem Versatz des Handys. Die Millisekunden gehen vor, sie sind eindeutig.
    """
    if not eintrag:
        return None
    ms = eintrag.get(feld)
    if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0:
        return dt_util.utc_from_timestamp(ms / 1000)
    text = eintrag.get(f"{feld}_iso")
    if isinstance(text, str):
        wert = dt_util.parse_datetime(text)
        if wert is not None:
            return dt_util.as_utc(wert)
    return None


def ganztags_tage(termin: dict[str, Any]) -> tuple[date, date] | None:
    """Erster Tag eines ganztaegigen Eintrags und der Tag **nach** dem letzten.

    Die App schickt zwei Sorten (am 12.12.2026 am echten Stand gesehen): ihre
    eigenen (Feiertage) laufen von Mitternacht bis 23:59:59.999 **Ortszeit**,
    die aus dem Android-Kalender uebernommenen (Geburtstage) von Mitternacht
    bis 23:59:59.999 **UTC** - so legt Android ganztaegige Termine ab. In
    Ortszeit gelesen fing ein Geburtstag um ein Uhr an und reichte in den
    naechsten Tag. Darum: beginnt der Eintrag um Mitternacht UTC, zaehlen die
    Tage in UTC, sonst in Ortszeit. Endet er genau um Mitternacht, ist das
    schon der Tag danach; sonst kommt einer dazu.
    """
    beginn, ende = zeitpunkt(termin, "beginn"), zeitpunkt(termin, "ende")
    if beginn is None or ende is None:
        return None
    zone = UTC if beginn.astimezone(UTC).time() == uhrzeit(0) else dt_util.get_default_time_zone()
    lokal = ende.astimezone(zone)
    start = beginn.astimezone(zone).date()
    schluss = lokal.date() if lokal.time() == uhrzeit(0) else lokal.date() + timedelta(days=1)
    return start, max(schluss, start + timedelta(days=1))


def tagesart(tag: dict[str, Any]) -> str:
    """Wonach ein Schicht-Wecker fragt: welche Art Tag ist das?

    Die eingetragene Schicht gilt. Tage ohne Eintrag (der gewoehnliche Plan)
    sind "arbeit" oder "frei" - ein Feiertag ohne Dienst also "frei".
    """
    schicht = tag.get("schicht")
    if schicht in SCHICHTEN:
        return schicht
    return TAGESART_ARBEIT if tag.get("arbeitstag") else SCHICHT_FREI


def wecktage_aus(arten: dict[str, str]) -> dict[str, str]:
    """An welchem Tag klingelt der Wecker welcher Schicht? Tag -> Art.

    Immer am Tag NACH der Schicht. Max am 19.12.2026, erst zur Nachtschicht
    ("Sonntag auf Montag - am Montag soll der Wecker klingeln, bei dem ich
    Nacht eingestellt habe"), dann fuer alle: "Nicht nur die Nachtschicht, bei
    jeder Schicht. Das ist ja das, wo ich dann aufstehen soll am naechsten
    Tag." Der Wecker einer Schicht sagt also, wann er nach ihr aufsteht:
    gestern Spaet -> heute der Spaet-Wecker, gestern frei -> der Frei-Wecker.
    Auch der Tag nach dem letzten Tag des Plans steht damit noch drin.
    """
    aus: dict[str, str] = {}
    for tag, art in arten.items():
        try:
            datum = date.fromisoformat(tag)
        except ValueError:
            continue
        aus[(datum + timedelta(days=1)).isoformat()] = art
    return dict(sorted(aus.items()))


def wecktage(hass: HomeAssistant) -> dict[str, str] | None:
    """{"2026-12-21": "nacht12", ...} aus dem Kalender; None, wenn es keinen Schichtplan gibt."""
    for obj in hass.data.get(DOMAIN, {}).values():
        if isinstance(obj, KalenderCoordinator) and (tage := obj.wecktage):
            return tage
    return None


def schichtplan_fuer_app(hass: HomeAssistant) -> dict[str, Any] | None:
    """Der Schichtplan, wie ihn die Wecker-App mit jeder Antwort bekommt (ab gestern).

    Die App plant ihre Schicht-Wecker selbst und muss auch ohne Netz klingeln -
    darum bekommt sie den ganzen Plan und nicht nur den naechsten Termin. Sie
    bekommt ihn fertig gerechnet (wecktage_aus): an welchem Tag der Wecker
    welcher Schicht klingelt. Die Regel steht damit nur an einer Stelle.
    """
    tage = wecktage(hass)
    if not tage:
        return None
    ab = (dt_util.now().date() - timedelta(days=1)).isoformat()
    return {"tage": {tag: art for tag, art in tage.items() if tag >= ab}}


def frei_bloecke(schichten: list[dict[str, Any]]) -> list[tuple[date, date]]:
    """Die als frei eingetragenen Tage, aufeinanderfolgende zusammengefasst.

    Je Block der erste Tag und der Tag nach dem letzten. Gemeint sind nur
    Tage, an denen im Schichtplan ausdruecklich "frei" steht - nicht jedes
    Wochenende.
    """
    tage: list[date] = []
    for eintrag in schichten:
        if eintrag.get("schicht") != SCHICHT_FREI:
            continue
        try:
            tage.append(date.fromisoformat(str(eintrag.get("tag"))))
        except ValueError:
            continue
    bloecke: list[tuple[date, date]] = []
    for tag in sorted(set(tage)):
        if bloecke and bloecke[-1][1] == tag:
            bloecke[-1] = (bloecke[-1][0], tag + timedelta(days=1))
        else:
            bloecke.append((tag, tag + timedelta(days=1)))
    return bloecke


def _ms(wert: datetime | None) -> int | None:
    return None if wert is None else int(wert.timestamp() * 1000)


class KalenderCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Liest die Kopie im Add-on und legt Auftraege in dessen Warteschlange.

    Ein Takt fuer alles: `/status` jede Minute, die Listen (Termine mit
    Blockierungen, Schichten, Aufgaben) alle fuenf Minuten - und sofort, wenn
    das Handy einen neuen Stand geschickt hat (`stand` hat sich geaendert)
    oder hier etwas bestellt wurde. Das sind lokale Aufrufe.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} Kalender",
            update_interval=timedelta(seconds=KALENDER_STATUS_S),
        )
        self.entry = entry
        self._listen: dict[str, list[dict[str, Any]]] = {
            "termine": [], "schichten": [], "aufgaben": [],
        }
        self._listen_zeit: float | None = None      # monotone Uhr
        self._listen_stand: int | None = None
        self._listen_neu = True
        self._nachfassen: CALLBACK_TYPE | None = None
        self._gescheitert_gemeldet = 0
        self._nie_gemeldet = False

    # --- Adresse ------------------------------------------------------

    @property
    def host(self) -> str:
        return self.entry.options.get(CONF_HOST, self.entry.data.get(CONF_HOST, ""))

    @property
    def schluessel(self) -> str:
        return self.entry.options.get(CONF_SCHLUESSEL, self.entry.data.get(CONF_SCHLUESSEL, ""))

    async def _ruf(self, methode: str, pfad: str, **kw: Any) -> dict[str, Any]:
        return await bruecke_ruf(self.hass, self.host, self.schluessel, methode, pfad, **kw)

    # --- Lesen --------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            status = await self._ruf("GET", "/status")
            stand = int(status.get("stand") or 0)
            faellig = (
                self._listen_neu
                or self._listen_zeit is None
                or stand != self._listen_stand
                or time.monotonic() - self._listen_zeit >= KALENDER_LISTEN_S
            )
            if faellig:
                termine = await self._ruf("GET", "/termine", params={"blockierungen": "1"})
                schichten = await self._ruf("GET", "/schichten")
                aufgaben = await self._ruf("GET", "/aufgaben")
                self._listen = {
                    "termine": _liste(termine.get("termine")),
                    "schichten": _liste(schichten.get("tage")),
                    "aufgaben": _liste(aufgaben.get("aufgaben")),
                }
                self._listen_zeit = time.monotonic()
                self._listen_stand = stand
                self._listen_neu = False
        except SchluesselFalsch as err:
            raise UpdateFailed(
                f"Kalender-Brücke {self.host}: {err} (in den Optionen des Kalenders eintragen)"
            ) from err
        except (BrueckeFehler, aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Kalender-Brücke {self.host} nicht erreichbar: {err}") from err

        self._auffaelliges_melden(status, stand)
        return {"status": status, **self._listen}

    def _auffaelliges_melden(self, status: dict[str, Any], stand: int) -> None:
        """Zwei Dinge gehoeren ins Protokoll - je einmal, nicht jede Minute."""
        if stand == 0 and not self._nie_gemeldet:
            _LOGGER.info(
                "Kalender: das Handy hat noch nie abgeglichen - in der Kalender-App "
                "die Adresse der Brücke und den Schlüssel eintragen"
            )
        self._nie_gemeldet = stand == 0
        gescheitert = int(status.get("gescheiterte_auftraege") or 0)
        if gescheitert > self._gescheitert_gemeldet:
            _LOGGER.warning(
                "Kalender: %s Auftrag/Aufträge hat die App nach zehn Zustellungen nicht "
                "ausgeführt - Einzelheiten unter /warteschlange der Kalender-Brücke",
                gescheitert,
            )
        self._gescheitert_gemeldet = gescheitert

    # --- Stand ----------------------------------------------------------

    @property
    def status(self) -> dict[str, Any]:
        return (self.data or {}).get("status") or {}

    @property
    def nie(self) -> bool:
        """Das Handy hat noch nie abgeglichen - es gibt nichts anzuzeigen."""
        return not self.status.get("stand")

    @property
    def frisch(self) -> bool:
        """Der letzte Stand ist juenger als zwei Stunden (rechnet das Add-on)."""
        return bool(self.status.get("frisch"))

    def termine(self, mit_bloecken: bool) -> list[dict[str, Any]]:
        alle = (self.data or {}).get("termine") or []
        if mit_bloecken:
            return alle
        return [t for t in alle if t.get("art") == ART_TERMIN]

    def zur_arbeit(self, termin: dict[str, Any]) -> bool:
        """Gehoert ein Eintrag in den Kalender "Arbeit" - oder in "Persoenlich"?

        Arbeit ist, was aus dem Schichtplan kommt: die Arbeitszeit selbst und
        die Feiertage (Art `info`) sowie Anfahrt und Heimweg, die an einer
        Arbeitszeit haengen. Alles andere ist persoenlich - Termine, geblockte
        Zeit und die Fahrten zu Terminen. Fehlt der Eintrag, an dem eine Fahrt
        haengt (er liegt ausserhalb des abgefragten Zeitraums), entscheidet
        die Quelle "Arbeitszeit".
        """
        art = termin.get("art")
        if art == ART_ARBEIT:
            return True
        if art in (ART_ANFAHRT, ART_HEIMWEG):
            ziel = self.termin(termin.get("gehoert_zu"))
            if ziel is not None:
                return ziel.get("art") == ART_ARBEIT
            return termin.get("quelle") == QUELLE_ARBEIT
        return False

    def termine_fuer(self, arbeit: bool, liste: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Die Eintraege des einen oder des anderen Kalenders, aus dem Stand oder aus einer abgefragten Liste."""
        quelle = self.termine(True) if liste is None else liste
        return [t for t in quelle if self.zur_arbeit(t) == arbeit]

    def aus_dem_schichtplan(self) -> list[dict[str, Any]]:
        """Dienste und Feiertage aus `/schichten`, fuer die die App keinen eigenen Eintrag geschickt hat.

        Verlassen kann man sich nur auf den Schichtplan: am 14.12.2026 schickte
        die App ihre Arbeitszeit-Eintraege (Art `info`, mit Anfahrt und
        Heimweg) nur noch fuer vergangene Tage, alle kommenden Dienste und die
        Feiertage fehlten - der Kalender "Arbeit" zeigte nur "Frei". Darum
        wird hier ergaenzt, was im Plan steht und in den Eintraegen fehlt.
        Was die App selbst schickt, geht vor (nur dort haengen die Fahrten
        dran); ein Dienst gilt als vorhanden, wenn sich ein Arbeitszeit-Eintrag
        mit ihm ueberschneidet. Die Form ist die eines Termins der App, die
        Kennung `schicht-<tag>` bzw. `feiertag-<tag>`.
        """
        vorhanden = [t for t in self.termine(True) if t.get("art") == ART_ARBEIT]
        zeiten = [
            (b, e) for t in vorhanden if not t.get("ganztags")
            if (b := _ms(zeitpunkt(t, "beginn"))) is not None and (e := _ms(zeitpunkt(t, "ende"))) is not None
        ]
        feiertage = {tage[0] for t in vorhanden if t.get("ganztags") and (tage := ganztags_tage(t)) is not None}
        ergebnis: list[dict[str, Any]] = []
        for tag in self.schichten:
            kennung = str(tag.get("tag") or "")
            beginn, ende = _ms(zeitpunkt(tag, "beginn")), _ms(zeitpunkt(tag, "ende"))
            if tag.get("arbeitstag") and beginn is not None and ende is not None:
                if not any(b < ende and e > beginn for b, e in zeiten):
                    ergebnis.append({
                        "id": f"schicht-{kennung}", "titel": str(tag.get("titel") or "Arbeit"),
                        "beginn": beginn, "ende": ende, "ganztags": False,
                        "art": ART_ARBEIT, "quelle": QUELLE_SCHICHTPLAN,
                    })
            if tag.get("feiertag"):
                try:
                    datum = date.fromisoformat(kennung)
                except ValueError:
                    continue
                if datum not in feiertage:
                    ergebnis.append({
                        "id": f"feiertag-{kennung}", "titel": f"Feiertag: {tag['feiertag']}",
                        "beginn": _ms(dt_util.start_of_local_day(datum)),
                        "ende": _ms(dt_util.start_of_local_day(datum + timedelta(days=1))),
                        "ganztags": True, "art": ART_ARBEIT, "quelle": QUELLE_SCHICHTPLAN,
                    })
        return ergebnis

    def termin(self, kennung: int) -> dict[str, Any] | None:
        return next((t for t in self.termine(True) if t.get("id") == kennung), None)

    def arbeitsfahrt(self, art: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Die naechste Fahrt zur Arbeit (oder von dort heim), die noch nicht vorbei ist - mit ihrer Schicht.

        Gemeint sind nur die Fahrten, die an einem Eintrag der Arbeitszeit
        haengen (`gehoert_zu`), nicht die Anfahrt zum Zahnarzt. Gesucht wird
        nach der Uhr, nicht nach dem "heutigen Tag": waehrend der Nachtschicht
        ist der Heimweg der von heute frueh, nicht der von morgen.
        """
        alle = self.termine(True)                       # nach Beginn sortiert
        nach_id = {t.get("id"): t for t in alle}
        jetzt = dt_util.utcnow()
        for fahrt in alle:
            if fahrt.get("art") != art:
                continue
            schicht = nach_id.get(fahrt.get("gehoert_zu"))
            if schicht is None or schicht.get("art") != ART_ARBEIT:
                continue
            ende = zeitpunkt(fahrt, "ende")
            if ende is not None and ende > jetzt:
                return fahrt, schicht
        return None

    @property
    def schichten(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("schichten") or []

    @property
    def tagesarten(self) -> dict[str, str]:
        """Tag -> Art (siehe tagesart) fuer alle Tage des Schichtplans."""
        return {
            str(t["tag"]): tagesart(t)
            for t in self.schichten
            if isinstance(t, dict) and t.get("tag")
        }

    @property
    def wecktage(self) -> dict[str, str]:
        """Tag -> Art, deren Schicht-Wecker dort klingelt, siehe wecktage_aus."""
        return wecktage_aus(self.tagesarten)

    @property
    def frei(self) -> list[tuple[date, date]]:
        """Die freien Tage des Schichtplans als Bloecke, siehe frei_bloecke."""
        return frei_bloecke(self.schichten)

    @property
    def aufgaben(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("aufgaben") or []

    @property
    def schicht_heute(self) -> dict[str, Any] | None:
        heute = self.status.get("arbeit")
        return heute if isinstance(heute, dict) else None

    @property
    def schicht_aktuell(self) -> dict[str, Any] | None:
        """Die Schicht, die gerade laeuft - sonst der heutige Tag.

        `status.arbeit` ist der Kalendertag. Nach Mitternacht in der
        Nachtschicht ist das schon der naechste: Dienstende zeigte dann den
        Abend darauf oder, vor einem freien Tag, gar nichts, waehrend die
        Schicht noch bis sechs lief (Max am 12.12.2026: laufende Schicht).
        """
        jetzt = dt_util.utcnow()
        for tag in self._arbeitstage():
            beginn, ende = zeitpunkt(tag, "beginn"), zeitpunkt(tag, "ende")
            if beginn and ende and beginn <= jetzt < ende:
                return tag
        return self.schicht_heute

    def _arbeitstage(self) -> list[dict[str, Any]]:
        tage = [t for t in self.schichten if t.get("arbeitstag")]
        heute = self.schicht_heute
        if heute and heute.get("arbeitstag") and heute not in tage:
            tage.append(heute)
        return tage

    @property
    def arbeitet(self) -> bool | None:
        """Laeuft gerade eine Schicht? None, solange kein Schichtplan da ist.

        Gesucht wird im ganzen Plan, nicht nur im heutigen Tag: eine
        Nachtschicht von gestern laeuft morgens um drei noch, steht aber am
        Tag davor (`ende` liegt am Folgetag).
        """
        if not self.schichten and self.schicht_heute is None:
            return None
        jetzt = dt_util.utcnow()
        for tag in self._arbeitstage():
            beginn, ende = zeitpunkt(tag, "beginn"), zeitpunkt(tag, "ende")
            if beginn and ende and beginn <= jetzt < ende:
                return True
        return False

    def tag_fuer(self, wann: datetime) -> str:
        """Der Schichttag (yyyy-MM-dd), zu dem eine gemeldete Zeit gehoert.

        Meist das Datum der Zeit selbst. Bei einer Nachtschicht aber nicht:
        ihr Ende um sechs gehoert zum Tag davor. Darum zuerst die Schicht, in
        der die Zeit liegt oder die ihr am naechsten ist (hoechstens vier
        Stunden daneben), sonst das Datum.
        """
        ziel = _ms(dt_util.as_local(wann)) or 0     # ohne Zone = Ortszeit
        bester: tuple[int, str] | None = None
        for tag in self._arbeitstage():
            beginn, ende = _ms(zeitpunkt(tag, "beginn")), _ms(zeitpunkt(tag, "ende"))
            if beginn is None or ende is None or not tag.get("tag"):
                continue
            abstand = 0 if beginn <= ziel <= ende else min(abs(ziel - beginn), abs(ziel - ende))
            if abstand <= SCHICHT_NAEHE_MS and (bester is None or abstand < bester[0]):
                bester = (abstand, str(tag["tag"]))
        return bester[1] if bester else dt_util.as_local(wann).date().isoformat()

    # --- Auftraege ----------------------------------------------------

    async def async_lesen(self, pfad: str, params: dict[str, str]) -> dict[str, Any]:
        """Ein Abruf ausser der Reihe (die Kalenderansicht blaettert)."""
        try:
            return await self._ruf("GET", pfad, params=params)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise BrueckeFehler(f"Kalender-Brücke nicht erreichbar: {err}") from err

    async def async_auftrag(
        self, methode: str, pfad: str, koerper: dict[str, Any] | None = None
    ) -> str:
        """Einen Wunsch in die Warteschlange legen. Antwort ist nur die Auftragsnummer.

        Danach gleich und noch einmal nach einer Minute nachsehen
        (Abschnitt 7.3): ist die App gerade offen, ist der Auftrag nach einer
        Sekunde durch, sonst beim naechsten Abgleich.
        """
        try:
            antwort = await self._ruf(methode, pfad, koerper=koerper)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise BrueckeFehler(f"Kalender-Brücke nicht erreichbar: {err}") from err
        self._listen_neu = True
        await self.async_refresh()
        self._nachfassen_planen()
        return str(antwort.get("auftrag_id") or "")

    def _nachfassen_planen(self) -> None:
        self.nachfassen_abbrechen()

        @callback
        def _jetzt(_now: datetime) -> None:
            self._nachfassen = None
            self._listen_neu = True
            self.hass.async_create_task(self.async_refresh())

        self._nachfassen = async_call_later(self.hass, KALENDER_NACHFASSEN_S, _jetzt)

    @callback
    def nachfassen_abbrechen(self) -> None:
        if self._nachfassen is not None:
            self._nachfassen()
            self._nachfassen = None

    # --- Geraet ---------------------------------------------------------

    @property
    def geraet(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.entry.entry_id)},
            name=self.entry.title or "Kalender",
            manufacturer="Maximilian Starnberg",
            model="Kalender-App über die Kalender-Brücke",
            sw_version=str(self.status.get("app") or ""),
        )


def _liste(wert: Any) -> list[dict[str, Any]]:
    return [e for e in wert if isinstance(e, dict)] if isinstance(wert, list) else []


# --- Entitaeten -----------------------------------------------------------


class KalenderEntity(CoordinatorEntity[KalenderCoordinator]):
    """Basis aller Entitaeten des Kalenders.

    Die Entitaets-IDs stehen fest (`sensor.kalender_naechster_termin` usw.,
    wie in der Spezifikation) und haengen nicht am Namen des Eintrags - an
    ihnen haengen spaeter Dashboard und Automationen.
    """

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: KalenderCoordinator, plattform: str, key: str, name: str,
        icon: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"
        self._attr_name = name
        if icon:
            self._attr_icon = icon
        self.entity_id = f"{plattform}.kalender_{key}"
        self._attr_device_info = coordinator.geraet


class NaechsterTerminSensor(KalenderEntity, SensorEntity):
    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "naechster_termin", "Nächster Termin", "mdi:calendar-clock")

    @property
    def _termin(self) -> dict[str, Any] | None:
        termin = self.coordinator.status.get("naechster")
        return termin if isinstance(termin, dict) else None

    @property
    def native_value(self) -> str | None:
        termin = self._termin
        return None if termin is None else str(termin.get("titel") or "Termin")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        termin = self._termin
        if termin is None:
            return {}
        fahrzeit = termin.get("fahrzeit")
        laeuft = self.coordinator.status.get("laeuft")
        return {
            "id": termin.get("id"),
            "beginn": termin.get("beginn_iso"),
            "ende": termin.get("ende_iso"),
            "ganztags": bool(termin.get("ganztags")),
            "adresse": termin.get("adresse") or None,
            # -1 heisst "nicht berechnet"
            "fahrzeit": fahrzeit if isinstance(fahrzeit, int) and fahrzeit >= 0 else None,
            "privat": bool(termin.get("privat")),
            "laeuft": isinstance(laeuft, dict) and laeuft.get("id") == termin.get("id"),
        }


class ZeitSensor(KalenderEntity, SensorEntity):
    """Ein Zeitpunkt aus dem Status: Beginn des naechsten Termins, Dienstbeginn, Dienstende."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: KalenderCoordinator, key: str, name: str, icon: str,
        quelle: str, feld: str,
    ) -> None:
        super().__init__(coordinator, "sensor", key, name, icon)
        self._quelle = quelle
        self._feld = feld

    @property
    def native_value(self) -> datetime | None:
        eintrag = (
            self.coordinator.schicht_aktuell
            if self._quelle == "arbeit"
            else self.coordinator.status.get(self._quelle)
        )
        if not isinstance(eintrag, dict):
            return None
        # Ein freier Tag traegt keine Zeiten (Abschnitt 4.4)
        if self._quelle == "arbeit" and not eintrag.get("arbeitstag"):
            return None
        # Ganztaegig: der Tag beginnt um Mitternacht hier, nicht in UTC
        if eintrag.get("ganztags") and (tage := ganztags_tage(eintrag)) is not None:
            return dt_util.start_of_local_day(tage[0 if self._feld == "beginn" else 1])
        return zeitpunkt(eintrag, self._feld)


class FahrtSensor(KalenderEntity, SensorEntity):
    """Wann losfahren, wann zu Hause - die beiden Zeiten, die Dienstbeginn und -ende nicht sind.

    "Dienstbeginn" ist der Zeitpunkt, zu dem man dort sein muss. Losfahren
    muss man frueher: am Beginn der Anfahrt, die die App vor die Arbeitszeit
    baut. Entsprechend ist man nicht zum Dienstende zu Hause, sondern am Ende
    des Heimwegs (Max am 12.12.2026: "das sind zwei getrennte Stiefel").
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: KalenderCoordinator, key: str, name: str, icon: str,
        art: str, feld: str,
    ) -> None:
        super().__init__(coordinator, "sensor", key, name, icon)
        self._art = art
        self._feld = feld

    @property
    def native_value(self) -> datetime | None:
        gefunden = self.coordinator.arbeitsfahrt(self._art)
        return None if gefunden is None else zeitpunkt(gefunden[0], self._feld)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        gefunden = self.coordinator.arbeitsfahrt(self._art)
        if gefunden is None:
            return {}
        fahrt, schicht = gefunden
        beginn, ende = zeitpunkt(fahrt, "beginn"), zeitpunkt(fahrt, "ende")
        return {
            "schicht": schicht.get("titel"),
            "losfahren": fahrt.get("beginn_iso"),
            "ankunft": fahrt.get("ende_iso"),
            "fahrzeit": round((ende - beginn).total_seconds() / 60) if beginn and ende else None,
            "ziel": fahrt.get("adresse") or None,
            "unterwegs": bool(beginn and beginn <= dt_util.utcnow()),
        }


class SchichtSensor(KalenderEntity, SensorEntity):
    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "schicht", "Schicht", "mdi:briefcase-clock")

    @property
    def native_value(self) -> str | None:
        heute = self.coordinator.schicht_aktuell
        if heute is None:
            return None
        titel = str(heute.get("titel") or "")
        # Die App nennt auch freie Tage "Arbeit" (12.12.2026 gesehen, die
        # Spezifikation verspricht "Frei" und "Feiertag"). Ein Sensor, der an
        # einem freien Tag "Arbeit" sagt, waere eine Falle fuer Automationen.
        if not heute.get("arbeitstag") and titel in ("", TITEL_OHNE_NAMEN):
            return "Feiertag" if heute.get("feiertag") else "Frei"
        return titel

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        heute = self.coordinator.schicht_aktuell
        if heute is None:
            return {}
        return {
            "tag": heute.get("tag"),
            "schicht": heute.get("schicht"),
            "arbeitstag": bool(heute.get("arbeitstag")),
            "feiertag": heute.get("feiertag"),
            "gemeldet": bool(heute.get("gemeldet")),
        }


class AufgabenSensor(KalenderEntity, SensorEntity):
    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "aufgaben_offen", "Offene Aufgaben", "mdi:format-list-checks")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.nie:
            return None
        return int(self.coordinator.status.get("aufgaben_offen") or 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "aufgaben": [
                {k: a.get(k) for k in ("id", "titel", "dauer", "erledigt")}
                for a in self.coordinator.aufgaben
            ]
        }


class SchichtplanSensor(KalenderEntity, SensorEntity):
    """Der ganze Plan als Liste in den Attributen - nicht ein Sensor je Tag."""

    # Rund siebzig Tage: zu gross fuer die Datenbank, und dort auch ohne Wert.
    _unrecorded_attributes = frozenset({"tage"})

    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "schichtplan", "Schichtplan", "mdi:calendar-month")

    @property
    def native_value(self) -> int | None:
        return None if self.coordinator.nie else len(self.coordinator.schichten)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "tage": [
                {
                    "tag": t.get("tag"),
                    "schicht": t.get("schicht"),
                    "titel": t.get("titel"),
                    "arbeitstag": bool(t.get("arbeitstag")),
                    "feiertag": t.get("feiertag"),
                    "beginn": t.get("beginn_iso"),
                    "ende": t.get("ende_iso"),
                    "gemeldet": bool(t.get("gemeldet")),
                }
                for t in self.coordinator.schichten
            ]
        }


class AuftraegeSensor(KalenderEntity, SensorEntity):
    """Was in Home Assistant bestellt und vom Handy noch nicht ausgefuehrt ist. 0 = alles durch."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "wartende_auftraege", "Wartende Aufträge", "mdi:tray-full")

    @property
    def native_value(self) -> int:
        return int(self.coordinator.status.get("offene_auftraege") or 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"gescheitert": int(self.coordinator.status.get("gescheiterte_auftraege") or 0)}


class AbgleichSensor(KalenderEntity, SensorEntity):
    """Wann das Handy zuletzt seinen Stand geschickt hat."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "sensor", "letzter_abgleich", "Letzter Abgleich", "mdi:cellphone-arrow-down")

    @property
    def native_value(self) -> datetime | None:
        return zeitpunkt(self.coordinator.status, "stand")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "app": self.coordinator.status.get("app"),
            "api": self.coordinator.status.get("api"),
        }


class ArbeitetBinarySensor(KalenderEntity, BinarySensorEntity):
    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "binary_sensor", "arbeitet", "Arbeitet", "mdi:briefcase")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.arbeitet


class FrischBinarySensor(KalenderEntity, BinarySensorEntity):
    """Hat sich das Handy in den letzten zwei Stunden gemeldet?"""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: KalenderCoordinator) -> None:
        super().__init__(coordinator, "binary_sensor", "handy_frisch", "Handy frisch")

    @property
    def is_on(self) -> bool:
        return self.coordinator.frisch


def entitaeten(coordinator: KalenderCoordinator, plattform: str) -> list[KalenderEntity]:
    """Sensoren und Binaersensoren; die beiden Kalender stehen in calendar.py."""
    if plattform == "sensor":
        return [
            NaechsterTerminSensor(coordinator),
            ZeitSensor(coordinator, "naechster_beginn", "Nächster Beginn", "mdi:calendar-start", "naechster", "beginn"),
            SchichtSensor(coordinator),
            ZeitSensor(coordinator, "dienstbeginn", "Dienstbeginn", "mdi:clock-start", "arbeit", "beginn"),
            ZeitSensor(coordinator, "dienstende", "Dienstende", "mdi:clock-end", "arbeit", "ende"),
            FahrtSensor(coordinator, "abfahrt", "Abfahrt", "mdi:car-clock", ART_ANFAHRT, "beginn"),
            FahrtSensor(coordinator, "heimkehr", "Heimkehr", "mdi:home-clock", ART_HEIMWEG, "ende"),
            AufgabenSensor(coordinator),
            SchichtplanSensor(coordinator),
            AuftraegeSensor(coordinator),
            AbgleichSensor(coordinator),
        ]
    if plattform == "binary_sensor":
        return [ArbeitetBinarySensor(coordinator), FrischBinarySensor(coordinator)]
    return []


# --- Aktionen -------------------------------------------------------------


def zeit_text(wert: date | datetime) -> str:
    """Datum oder Zeitpunkt so, wie die Bruecke es liest (Abschnitt 4.1)."""
    if isinstance(wert, datetime):
        return dt_util.as_local(wert).isoformat(timespec="seconds")
    return wert.isoformat()


def _kalender_finden(hass: HomeAssistant) -> KalenderCoordinator:
    for obj in hass.data.get(DOMAIN, {}).values():
        if isinstance(obj, KalenderCoordinator):
            return obj
    raise HomeAssistantError("Der Kalender ist nicht eingerichtet oder gerade nicht geladen")


SCHEMA_SCHICHT = vol.Schema(
    {
        vol.Optional("tag"): cv.date,
        vol.Required("schicht"): vol.In([*SCHICHTEN, SCHICHT_PLAN]),
    }
)
SCHEMA_ARBEIT = vol.Schema(
    {
        vol.Optional("tag"): cv.date,
        vol.Optional("beginn"): cv.datetime,
        vol.Optional("ende"): cv.datetime,
    }
)
SCHEMA_ARBEIT_ZURUECK = vol.Schema({vol.Optional("tag"): cv.date})
SCHEMA_AUFGABE = vol.Schema({vol.Required("id"): vol.Coerce(int)})


def kalender_dienste(hass: HomeAssistant) -> None:
    """Die Aktionen des Kalenders anmelden - einmal."""
    if hass.services.has_service(DOMAIN, DIENST_SCHICHT):
        return

    def antwort(call: ServiceCall, auftrag: str) -> ServiceResponse:
        return {"auftrag_id": auftrag, "wartet": True} if call.return_response else None

    def heute() -> str:
        return dt_util.now().date().isoformat()

    async def schicht(call: ServiceCall) -> ServiceResponse:
        kalender = _kalender_finden(hass)
        tag = call.data["tag"].isoformat() if "tag" in call.data else heute()
        wert = call.data["schicht"]
        auftrag = await kalender.async_auftrag(
            "PUT", f"/schichten/{tag}", {"schicht": None if wert == SCHICHT_PLAN else wert}
        )
        return antwort(call, auftrag)

    async def arbeit(call: ServiceCall) -> ServiceResponse:
        kalender = _kalender_finden(hass)
        zeiten = {k: call.data[k] for k in ("beginn", "ende") if k in call.data}
        if not zeiten:
            raise HomeAssistantError("Beginn oder Ende angeben - sonst gibt es nichts zu melden")
        if "tag" in call.data:
            tag = call.data["tag"].isoformat()
        else:
            tag = kalender.tag_fuer(next(iter(zeiten.values())))
        auftrag = await kalender.async_auftrag(
            "POST", f"/arbeit/{tag}", {k: zeit_text(v) for k, v in zeiten.items()}
        )
        return antwort(call, auftrag)

    async def arbeit_zurueck(call: ServiceCall) -> ServiceResponse:
        kalender = _kalender_finden(hass)
        tag = call.data["tag"].isoformat() if "tag" in call.data else heute()
        auftrag = await kalender.async_auftrag("POST", f"/arbeit/{tag}", {"zuruecksetzen": True})
        return antwort(call, auftrag)

    async def aufgabe(call: ServiceCall) -> ServiceResponse:
        kalender = _kalender_finden(hass)
        auftrag = await kalender.async_auftrag("POST", f"/aufgaben/{call.data['id']}/erledigt")
        return antwort(call, auftrag)

    moeglich = SupportsResponse.OPTIONAL
    hass.services.async_register(DOMAIN, DIENST_SCHICHT, schicht, SCHEMA_SCHICHT, supports_response=moeglich)
    hass.services.async_register(DOMAIN, DIENST_ARBEIT, arbeit, SCHEMA_ARBEIT, supports_response=moeglich)
    hass.services.async_register(DOMAIN, DIENST_ARBEIT_ZURUECK, arbeit_zurueck, SCHEMA_ARBEIT_ZURUECK, supports_response=moeglich)
    hass.services.async_register(DOMAIN, DIENST_AUFGABE, aufgabe, SCHEMA_AUFGABE, supports_response=moeglich)
