"""Sperre der Schaltbox nach einem Ausfall (2.30.0, Max, 11.12.2026).

War die Box weg - nicht erreichbar, neu gestartet, oder Home Assistant selbst
lief nicht -, dann weiss niemand, was in der Zwischenzeit an ihr verstellt
wurde. Ohne Sperre saehe Home Assistant beim Wiederkommen zum Beispiel einen
gedrueckten Not-Aus und fuehre den Rechner herunter, obwohl in diesem
Augenblick niemand etwas gedrueckt hat.

Deshalb drei Zustaende:

    frei      alles, was die Box meldet, gilt sofort.
    abgleich  die Box ist gerade wiedergekommen. Drei Sekunden lang wird
              nichts angenommen, kein Schalter und kein Tastendruck; Home
              Assistant sieht weiter den Stand von vor dem Ausfall.
    gesperrt  nach dem Abgleich steht an der Box etwas anders als vor dem
              Ausfall. Das wird NICHT uebernommen. Die Box hat keine Funktion,
              bis ihre Schalter wieder so stehen wie vorher (eine Sekunde
              lang); erst dann gilt sie wieder.

"Vorher" ist der letzte Stand, den Home Assistant im Zustand frei gesehen hat.
Er liegt im Speicher von Home Assistant und uebersteht dessen Neustart. Taster
(der Starttaster) gelten dabei immer als losgelassen.

Solange nicht frei ist, bleibt auch der Zaehler der Eingaenge stehen, und beim
Freigeben schliesst er ohne Sprung an: ein Druck waehrend der Sperre wird nicht
nachtraeglich als Tastendruck gewertet.

Ein kurzer Aussetzer ist kein Ausfall: weder ein gerissener Ereignisstrom noch
eine einzelne gescheiterte Abfrage. Die Box haengt an schwachem WLAN, einzelne
Abfragen scheitern dort oft - als Ausfall zaehlt erst, wenn zwei Abfragen
hintereinander scheitern und dazwischen auch kein Ereignis kam (rund 30 s
weg), oder wenn die Box neu gestartet hat (ihre Laufzeit faengt von vorn an).

Die Sperre fragt die Box nie zusaetzlich ab und aendert den Abfragetakt nicht:
am 11.12.2026 hat genau das die Box nach dem Umstecken ueberlastet - jede
gescheiterte Abfrage loeste einen neuen Abgleich aus, der wieder fragte, und
die Box war minutenlang nicht zu bedienen.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

FREI = "frei"
ABGLEICH = "abgleich"
GESPERRT = "gesperrt"

ABGLEICH_S = 3.0        # so lange nimmt die Box nach dem Wiederkommen nichts an
FREIGABE_S = 1.0        # so lange muessen die Schalter wieder stimmen
AUSFALL_AB = 2          # so viele Abfragen hintereinander muessen scheitern, bevor die Box als weg gilt

# Taster rasten nicht ein: ihr Stand von vorher ist immer "losgelassen"
TASTER = frozenset({"start"})

# Was zu tun ist, je Eingang und Soll-Stellung
HINWEIS: dict[tuple[str, bool], str] = {
    ("hauptschalter", True): "Hauptschalter auf Ein stellen",
    ("hauptschalter", False): "Hauptschalter auf Aus stellen",
    ("nothalt", True): "Not-Aus drücken",
    ("nothalt", False): "Not-Aus herausziehen",
    ("start", False): "Starttaster loslassen",
}


def _eingaenge(daten: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in daten.get("eingaenge") or [] if isinstance(e, dict) and e.get("key")]


class Sperre:
    """Filtert, was die Box meldet, bevor Home Assistant es sieht."""

    def __init__(
        self,
        hass: HomeAssistant,
        kennung: str,
        zeigen: Callable[[dict[str, Any]], None],
    ) -> None:
        self.hass = hass
        self._zeigen = zeigen                # gibt einen gefilterten Stand an die Entitaeten
        self._store: Store = Store(hass, 1, f"{DOMAIN}.schaltbox_sperre.{kennung}")
        self.zustand = FREI
        self.grund = ""
        self._vertraut: dict[str, bool] | None = None    # Stand von vorher, None = noch nie einer gesehen
        self._erste = True
        self._fehlversuche = 0               # gescheiterte Abfragen in Folge, ohne Meldung dazwischen
        self._uptime: float | None = None
        self._roh: dict[str, Any] = {}
        self._echt: dict[str, bool] = {}
        self._namen: dict[str, str] = {}
        self._zaehler_echt: dict[str, int] = {}
        self._zaehler_basis_echt: dict[str, int] = {}
        self._zaehler_basis_gezeigt: dict[str, int] = {}
        self._zaehler_gezeigt: dict[str, int] = {}
        self._abgleich_ab: CALLBACK_TYPE | None = None
        self._freigabe_ab: CALLBACK_TYPE | None = None

    # --- Gedaechtnis ----------------------------------------------------

    async def async_laden(self) -> None:
        daten = await self._store.async_load()
        v = (daten or {}).get("vertraut")
        if isinstance(v, dict) and v:
            self._vertraut = {str(k): bool(w) for k, w in v.items()}

    def _merken(self) -> None:
        self._store.async_delay_save(lambda: {"vertraut": dict(self._vertraut or {})}, 1)

    @callback
    def stop(self) -> None:
        for ab in (self._abgleich_ab, self._freigabe_ab):
            if ab is not None:
                ab()
        self._abgleich_ab = self._freigabe_ab = None

    # --- Lesen ----------------------------------------------------------

    def _soll(self, key: str) -> bool:
        if key in TASTER:
            return False
        return bool((self._vertraut or {}).get(key, self._echt.get(key, False)))

    def abweichung(self) -> list[dict[str, Any]]:
        """Was an der Box anders steht als vor dem Ausfall."""
        liste = []
        for key, ist in self._echt.items():
            soll = self._soll(key)
            if ist != soll:
                name = self._namen.get(key, key)
                liste.append({
                    "key": key, "name": name, "soll": soll, "ist": ist,
                    "hinweis": HINWEIS.get((key, soll), f"{name} {'ein' if soll else 'aus'}schalten"),
                })
        return liste

    def hinweis(self) -> str:
        if self.zustand == FREI:
            return ""
        return ", ".join(a["hinweis"] for a in self.abweichung())

    # --- Eingang: jede Meldung der Box laeuft hier durch -------------------

    @callback
    def ausfall(self) -> None:
        """Eine Abfrage ist gescheitert. Als weg gilt die Box erst nach AUSFALL_AB in Folge."""
        self._fehlversuche += 1

    @callback
    def filtern(self, roh: dict[str, Any]) -> dict[str, Any]:
        """Nimmt eine Meldung der Box und gibt zurueck, was Home Assistant davon sehen soll."""
        neustart = self._uebernehmen(roh)
        if self._erste:
            self._erste = False
            if self._vertraut is None:
                # noch nie einen Stand gesehen: es gibt nichts zu vergleichen
                self._vertraut = self._stand()
                self._merken()
                self._zaehler_anschliessen()
            else:
                self._zaehler_anschliessen()
                self._abgleich_beginnen("Home Assistant neu gestartet")
        elif neustart:
            self._abgleich_beginnen("Box neu gestartet")
        elif self._fehlversuche >= AUSFALL_AB:
            self._abgleich_beginnen("Box war nicht erreichbar")
        self._fehlversuche = 0
        if self.zustand == FREI:
            stand = self._stand()
            if stand != self._vertraut:
                self._vertraut = stand
                self._merken()
        elif self.zustand == GESPERRT:
            self._freigabe_pruefen()
        return self._gezeigt()

    def _uebernehmen(self, roh: dict[str, Any]) -> bool:
        """Merkt sich den echten Stand. Rueckgabe: die Box hat seit der letzten Meldung neu gestartet."""
        self._roh = roh
        self._echt = {e["key"]: bool(e.get("an")) for e in _eingaenge(roh)}
        self._namen = {e["key"]: str(e.get("name") or e["key"]) for e in _eingaenge(roh)}
        self._zaehler_echt = {e["key"]: int(e.get("zaehler") or 0) for e in _eingaenge(roh)}
        neustart = False
        up = roh.get("uptime_s")
        if isinstance(up, (int, float)) and not isinstance(up, bool):
            neustart = self._uptime is not None and up + 2 < self._uptime
            self._uptime = float(up)
        return neustart

    def _stand(self) -> dict[str, bool]:
        return {k: (False if k in TASTER else v) for k, v in self._echt.items()}

    # --- Zaehler ----------------------------------------------------------

    def _zaehler_anschliessen(self) -> None:
        """Ab jetzt zaehlt der gezeigte Zaehler von seinem Stand aus mit dem echten weiter."""
        for key, echt in self._zaehler_echt.items():
            self._zaehler_basis_gezeigt[key] = self._zaehler_gezeigt.get(key, echt)
            self._zaehler_basis_echt[key] = echt

    def _zaehler(self, key: str) -> int:
        echt = self._zaehler_echt.get(key, 0)
        if self.zustand == FREI:
            if key not in self._zaehler_basis_echt or echt < self._zaehler_basis_echt[key]:
                self._zaehler_basis_gezeigt[key] = self._zaehler_gezeigt.get(key, echt)
                self._zaehler_basis_echt[key] = echt
            self._zaehler_gezeigt[key] = self._zaehler_basis_gezeigt[key] + echt - self._zaehler_basis_echt[key]
        return self._zaehler_gezeigt.get(key, echt)

    # --- Ausgang: was Home Assistant sieht ---------------------------------

    def _gezeigt(self) -> dict[str, Any]:
        daten = dict(self._roh)
        frei = self.zustand == FREI
        eingaenge = []
        for e in _eingaenge(self._roh):
            key = e["key"]
            an = self._echt[key] if frei else self._soll(key)
            eingaenge.append({**e, "an": an, "zaehler": self._zaehler(key), "echt": self._echt[key]})
            if isinstance(daten.get(key), bool):
                daten[key] = an
        daten["eingaenge"] = eingaenge
        daten["sperre"] = {
            "zustand": self.zustand,
            "grund": self.grund,
            "abweichung": [] if frei else self.abweichung(),
            "hinweis": self.hinweis(),
        }
        return daten

    # --- Ablauf -----------------------------------------------------------

    def _abgleich_beginnen(self, grund: str) -> None:
        self.stop()
        self.zustand = ABGLEICH
        self.grund = grund
        self._abgleich_ab = async_call_later(self.hass, ABGLEICH_S, self._abgleich_ende)
        _LOGGER.info("Schaltbox: %s - gleiche ab, nehme so lange nichts an", grund)

    @callback
    def _abgleich_ende(self, _jetzt: Any = None) -> None:
        """Die drei Sekunden sind um: verglichen wird mit dem, was die Box zuletzt gemeldet hat."""
        self._abgleich_ab = None
        if self.zustand != ABGLEICH:
            return
        anders = self.abweichung()
        if anders:
            self.zustand = GESPERRT
            _LOGGER.warning(
                "Schaltbox gesperrt (%s): %s. Bis dahin hat die Box keine Funktion.",
                self.grund, ", ".join(a["hinweis"] for a in anders),
            )
        else:
            self._freigeben()
        self._zeigen(self._gezeigt())

    def _freigabe_pruefen(self) -> None:
        if self.abweichung():
            if self._freigabe_ab is not None:
                self._freigabe_ab()
                self._freigabe_ab = None
        elif self._freigabe_ab is None:
            self._freigabe_ab = async_call_later(self.hass, FREIGABE_S, self._freigabe_ende)

    @callback
    def _freigabe_ende(self, _jetzt: Any = None) -> None:
        self._freigabe_ab = None
        if self.zustand != GESPERRT or self.abweichung():
            return
        self._freigeben()
        self._zeigen(self._gezeigt())

    def _freigeben(self) -> None:
        self.zustand = FREI
        self.grund = ""
        self._vertraut = self._stand()
        self._merken()
        self._zaehler_anschliessen()
        _LOGGER.info("Schaltbox: Schalter stimmen, Box gilt wieder")
