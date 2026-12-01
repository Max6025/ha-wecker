"""Betriebsart "Ampel": die Signalsaeule als deutsche Verkehrsampel.

Ein dritter Platz im Schalter "Betriebsart" neben Auto und Manuell. Steht er
auf Ampel, zeigt die Saeule, wie der Stellplatz in der Garage steht (siehe
garage.py):

    Auto steht in der Garage   -> rot
    Garage frei                -> gruen
    Kein Strom an der Lichtschranke
                               -> gelb und die Hinweisleuchte oben
    ESP antwortet nicht        -> rot und die Hinweisleuchte oben

Die Stoerungen blinken nicht. Blinken kann nur die Saeule selbst, und das
stand bis zum 18.11.2026 in ihrer Firmware - zusammen mit einem Fehler, der
sie haengen liess. Beides ist heraus; die Hinweisleuchte oben unterscheidet
eine Stoerung von den beiden ruhigen Bildern, die Farbe unter ihr sagt,
welche es ist. Das Blinken kann auf Zuruf zurueck.

**Nicht** an der Ampel des ESP (`ampel` in /api/state): die gehoert zur Lampe
in der Garage und ist zum Einparken gedacht. Sie geht aus, sobald das Tor zu
ist und das Auto nicht mehr per Funk zu hoeren ist - dann steht der 206 immer
noch drin, aber es muss ihn in der Garage niemand mehr anleuchten. Eine
Statusanzeige im Zimmer will das Gegenteil: sie soll gerade dann sagen, dass
der Platz belegt ist. Darum urteilt diese Betriebsart selbst, aus `auto_drin`
und `strom`.

Die beiden Stoerungen sind auseinanderzuhalten, weil sie Verschiedenes
heissen. Fehlt der Lichtschranke der Strom, lebt der ESP und sagt, dass ihm
die 24 V fehlen - eine gestoerte Ampel also, und die blinkt gelb. Antwortet er
gar nicht, fehlen ihm selbst die 5 V: dann steht nicht einmal mehr fest, dass
die Garage ueberhaupt ueberwacht wird, und die Saeule blinkt rot. Ohne
Hinweisleuchte, im ruhigen Takt der gelben - nicht im schnellen. Weiss der ESP
nichts ueber den Platz, blinkt es ebenfalls gelb: lieber eine Stoerung zeigen
als faelschlich gruen. Ein Bild fuer "nichts leuchtet" gibt es nicht - eine
Statusanzeige, die dunkel ist, sagt nichts.

**Geschaltet wird wie an einer deutschen Ampel** (Wechsellichtzeichen nach
StVO, Zeiten nach RiLSA fuer 50 km/h):

    gruen -> GELB (3 s) -> rot
    rot   -> ROT UND GELB zusammen (1 s) -> gruen

Rot und Gelb zugleich ist das, was eine deutsche Ampel von den meisten
anderen unterscheidet, und ohne diese Zwischenphasen springt die Saeule
unvermittelt um. Zu einer Stoerung und aus einer Stoerung heraus wird nicht
ueberblendet: die soll sofort zu sehen sein.

Beim Einschalten fahert die Saeule einmal vor, wie eine Ampel bei der
Inbetriebnahme: gelb blinkt eine Sekunde, dann einmal die volle Folge durch -
gruen, gelb, rot, rot+gelb, gruen - und danach steht, was wirklich gilt (auch
dorthin ueber die richtige Zwischenphase). Ist gerade eine Stoerung, entfaellt
das: dann soll man sie sofort sehen und nicht erst nach zehn Sekunden Theater.

Still bleibt das in jedem Fall: kein Ton, keine Blitz-Warnleuchte. Der
Tongeber kommt nur einmal beim Umschalten auf diese Betriebsart.

Diese Betriebsart gibt es nur in Home Assistant, nicht in der Saeule: sie
kennt die Garage nicht. Am Geraet steht sie dabei auf "manuell", und das Bild
wird in einem Zug gesetzt (`/api/stufen`) - nicht ueber den Status, denn
dessen Choreografie waere hier ein Stolperer. Das Blinken macht die Saeule
selbst, denn ein Takt aus dem Netz waere ein Zufallstakt.

Vier Dinge beenden die Betriebsart:

- ein anderer Platz im Schalter (Auto oder Manuell),
- ein Status oder eine Stufe von Hand (wer selbst stellt, will selbst stellen
  - dieselbe Regel gilt in der Firmware fuer Auto und Manuell). Warnleuchte
  und Tongeber nicht, die gehoeren zu keinem Bild,
- der Knopf "Alles aus",
- **die Saeule selbst, wenn sie vom Netz geht.** Abends um 21 Uhr nimmt ihr
  der Stromplan den Strom (siehe strom.py), morgens um 4:55 bekommt sie ihn
  zurueck und kommt still hoch. Wuerde der Ampelmodus das ueberdauern, stuende
  sie um Viertel vor fuenf auf Rot, lange bevor der Wecker klingelt - genau
  das, was der stille Start verhindern soll. Darum endet er, sobald die Saeule
  nicht mehr antwortet. Ein Neustart von Home Assistant beendet ihn ohnehin:
  gemerkt wird er bewusst nicht.

Der Weckruf hat Vorrang. Fasst der Weckablauf die Saeule an, ruht der
Ampelmodus bis zum Ende des Laufs und zieht danach das Ampelbild nach.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import (
    SAEULE_WEG_MAX_S,
    AMPEL_GELB_MS,
    AMPEL_ROT_GELB_MS,
    AMPEL_STEHT_MS,
    DOMAIN,
    FARBE_GRUEN,
    FARBE_HINWEIS,
    FARBE_ORANGE,
    FARBE_ROT,
)

_LOGGER = logging.getLogger(__name__)

# Die Lage am Stellplatz - das, was die Saeule zeigen soll. Nicht zu
# verwechseln mit der Ampel des ESP, die zur Lampe in der Garage gehoert.
LAGE_BESETZT = "besetzt"
LAGE_FREI = "frei"
LAGE_KEIN_STROM = "kein_strom"
LAGE_KEIN_ESP = "kein_esp"
# Bei diesen Lagen wird weder ueberblendet noch vorgefahren
LAGE_STOERUNG = (LAGE_KEIN_STROM, LAGE_KEIN_ESP)

# Die Bilder einer Ampel, als Menge der Farben, die brennen. Nach Farbe, nicht
# nach Relaisnummer - die Saeule meldet sie selbst (ab Firmware 1.3.0).
BILD_ROT = frozenset({FARBE_ROT})
BILD_GELB = frozenset({FARBE_ORANGE})
BILD_ROT_GELB = frozenset({FARBE_ROT, FARBE_ORANGE})
BILD_GRUEN = frozenset({FARBE_GRUEN})

AMPEL_BILD: dict[str, frozenset[str]] = {
    LAGE_BESETZT: BILD_ROT,
    LAGE_FREI: BILD_GRUEN,
    # Die beiden Stoerungen: die Hinweisleuchte oben unterscheidet sie von den
    # ruhigen Bildern, die Farbe unter ihr sagt, welche es ist. Gelb, wenn der
    # ESP lebt und nur der Lichtschranke die 24 V fehlen; rot, wenn er selbst
    # nicht antwortet und niemand mehr weiss, wie der Platz steht.
    LAGE_KEIN_STROM: frozenset({FARBE_ORANGE, FARBE_HINWEIS}),
    LAGE_KEIN_ESP: frozenset({FARBE_ROT, FARBE_HINWEIS}),
}

LAGE_TEXT: dict[str, str] = {
    LAGE_BESETZT: "Auto steht in der Garage",
    LAGE_FREI: "Garage frei",
    LAGE_KEIN_STROM: "kein Strom an der Lichtschranke",
    LAGE_KEIN_ESP: "Garage nicht zu erreichen",
}

# Ein Schritt ist (Bild, wie lange es steht in ms).
Schritt = tuple[frozenset[str], int]

# Die Eroeffnung: einmal die Folge durch, wie eine Ampel bei der
# Inbetriebnahme - gelb, dann rot, ueber rot+gelb nach gruen. Was danach
# wirklich gilt, haengt der Ampelmodus mit der richtigen Zwischenphase an;
# steht das Auto drin, kommt also noch gelb und rot. Zusammen rund neun
# Sekunden - lang genug, um es zu sehen, kurz genug, um nicht zu nerven.
AMPEL_START: tuple[Schritt, ...] = (
    (BILD_GELB, AMPEL_STEHT_MS),       # Inbetriebnahme
    (BILD_ROT, AMPEL_STEHT_MS),
    (BILD_ROT_GELB, AMPEL_ROT_GELB_MS),
    (BILD_GRUEN, AMPEL_STEHT_MS),
)


def uebergang(von: frozenset[str] | None, nach: frozenset[str]) -> tuple[Schritt, ...]:
    """Die Zwischenphasen zwischen zwei Ampelbildern, deutsch.

    Gruen auf Rot geht ueber Gelb, Rot auf Gruen ueber Rot und Gelb zusammen.
    Alles andere - der erste Lauf, ein Blinkbild, zurueck aus einer Stoerung -
    kommt ohne Ueberblendung: da gibt es keine Phase, die dazu passt, und eine
    Stoerung soll ohnehin sofort zu sehen sein.
    """
    if von == BILD_GRUEN and nach == BILD_ROT:
        return ((BILD_GELB, AMPEL_GELB_MS),)
    if von == BILD_ROT and nach == BILD_GRUEN:
        return ((BILD_ROT_GELB, AMPEL_ROT_GELB_MS),)
    return ()


class Ampelmodus:
    """Haelt die Betriebsart "Ampel" fuer eine Signalsaeule."""

    def __init__(self, hass: HomeAssistant, coordinator: Any) -> None:
        self.hass = hass
        self.saeule = coordinator
        self.aktiv = False
        self.pausiert = False          # der Weckablauf hat die Saeule
        self.fehler: str | None = None
        self._bild: frozenset[str] | None = None   # was zuletzt gestellt wurde
        self._folge: asyncio.Task | None = None    # laufende Phasenfolge
        self._ab_garage: Any = None           # Abmelder des Garagen-Listeners
        self._gehoert: Any = None             # an welchem Coordinator er haengt
        self._ab_saeule: Any = None           # Abmelder des Saeulen-Listeners
        self._weg_timer: Any = None           # laeuft, solange die Saeule stumm ist

    @callback
    def melden(self) -> None:
        """Die Entitaeten der Saeule auffrischen.

        Die Betriebsart steht am Schalter mit allem, was hier passiert - Lage,
        Fehler, laufende Folge. Weil das auch ausserhalb eines Dienstrufs
        passiert (Wort aus der Garage, Ende einer Folge), muss es von hier
        gemeldet werden, sonst bleibt der Schalter auf dem alten Stand.
        """
        self.saeule.async_update_listeners()

    # --- Die Garage ---------------------------------------------------

    def garage(self) -> Any | None:
        """Der Garagen-ESP aus einem anderen Eintrag derselben Integration."""
        from .garage import GarageCoordinator

        for obj in self.hass.data.get(DOMAIN, {}).values():
            if isinstance(obj, GarageCoordinator):
                return obj
        return None

    @property
    def ampel(self) -> str | None:
        """Der Ampelwert des ESP - nur zur Anzeige, nicht fuer das Bild."""
        g = self.garage()
        if g is None or not g.last_update_success or not g.data:
            return None
        return g.ampel

    @property
    def lage(self) -> str:
        """Wie der Stellplatz steht - das, was die Saeule zeigen soll.

        Aus `auto_drin` und `strom`, nicht aus der Ampel des ESP: die gehoert
        zur Lampe in der Garage und geht aus, sobald niemand mehr einparkt.
        Weiss der ESP nichts ueber den Platz, ist das eine Stoerung und keine
        freie Garage - lieber gelb blinken als faelschlich gruen.
        """
        g = self.garage()
        if g is None or not g.last_update_success or not g.data:
            return LAGE_KEIN_ESP
        if not g.ja("strom"):
            return LAGE_KEIN_STROM
        drin = g.ja("auto_drin")
        if drin is None:
            return LAGE_KEIN_STROM
        return LAGE_BESETZT if drin else LAGE_FREI

    # --- Ein und aus --------------------------------------------------

    async def async_an(self, leise: bool = False) -> None:
        """Betriebsart einschalten: Quittungston, dann vorfahren.

        `leise` laesst den Ton weg - der Weckablauf stellt die Ampel morgens
        von selbst, und das ist keine Bedienung, die man hoeren muss.
        """
        if self.garage() is None:
            raise UpdateFailed(
                "Die Betriebsart \"Ampel\" braucht den Garagen-ESP - "
                "er ist in Home Assistant nicht eingerichtet"
            )
        self.aktiv = True
        self.pausiert = False
        self._bild = None
        self._horchen()
        self._saeule_beobachten()
        # Der Ton kommt vor dem Bild: das Umschalten soll man hoeren, auch
        # wenn gerade nichts Neues zu sehen ist.
        if not leise:
            try:
                await self.saeule.async_piep()
            except Exception as err:  # noqa: BLE001 - ein stummer Piep ist kein Grund
                _LOGGER.debug("Quittungston ging nicht: %s", err)
        try:
            # Kann die Saeule ueberhaupt, was gebraucht wird? Sonst gar nicht
            # erst vorfahren - sie wuerde die Folge stumm abarbeiten und am
            # Ende dunkel dastehen.
            self._bild_fuer(self.lage)
        except UpdateFailed as err:
            self.fehler = str(err)
            _LOGGER.warning("Betriebsart Ampel: %s", err)
            self.melden()
            return
        if self.lage in LAGE_STOERUNG:
            # Eine Stoerung soll sofort zu sehen sein, nicht erst nach zehn
            # Sekunden Theater.
            await self.async_nachziehen()
            return
        self._folge_starten(AMPEL_START)

    @callback
    def verlassen(self) -> None:
        """Betriebsart beenden, ohne etwas zu schalten.

        Die Saeule bleibt stehen, wie sie gerade steht - wer von Hand einen
        Status oder eine Leuchte waehlt, hat damit schon gesagt, was er sehen
        will. Ein Bild darueberzuschreiben waere ein Stolperer.
        """
        self.aktiv = False
        self.pausiert = False
        self.fehler = None
        self._bild = None
        self._folge_abbrechen()
        self._nicht_mehr_horchen()
        self._saeule_loslassen()

    # --- Die Saeule geht abends vom Netz ------------------------------

    @callback
    def _saeule_beobachten(self) -> None:
        if self._ab_saeule is None:
            self._ab_saeule = self.saeule.async_add_listener(self._saeule_gemeldet)

    @callback
    def _saeule_loslassen(self) -> None:
        ab, self._ab_saeule = self._ab_saeule, None
        if ab is not None:
            ab()
        if self._weg_timer is not None:
            self._weg_timer()
            self._weg_timer = None

    @callback
    def _saeule_gemeldet(self) -> None:
        """Bleibt die Saeule laenger stumm, endet die Betriebsart.

        Sonst stuende sie morgens um 4:55 mit dem alten Bild da, sobald die
        Steckdose angeht - die Betriebsart wuerde einfach weiterschreiben.
        **Aber nicht beim ersten Aussetzer:** der Funk der Saeule ist schwach,
        15 s ohne Antwort kommen mehrmals am Tag vor (1.12.2026: 07:27 und
        11:09), und jedes Mal stand sie danach auf "Manuell" mit eingefrorenem
        Bild. Jetzt endet die Betriebsart erst nach `SAEULE_WEG_MAX_S`; kommt
        die Saeule vorher zurueck, wird das Bild neu gestellt (sie kann in der
        Zwischenzeit neu gestartet sein).

        Der Coordinator ruft seine Zuhoerer nur beim Wechsel, nicht bei jedem
        weiteren Fehlversuch - darum laeuft die Frist ueber einen eigenen
        Zeitgeber.
        """
        if not self.aktiv:
            return
        if self.saeule.last_update_success:
            if self._weg_timer is not None:
                self._weg_timer()
                self._weg_timer = None
                self._bild = None           # was dort steht, wissen wir nicht mehr
                if not self.pausiert and not self.schaltet:
                    self.hass.async_create_task(self.async_nachziehen())
            return
        if self._weg_timer is None:
            self._weg_timer = async_call_later(
                self.hass, SAEULE_WEG_MAX_S, self._saeule_bleibt_weg
            )

    @callback
    def _saeule_bleibt_weg(self, _jetzt: Any) -> None:
        self._weg_timer = None
        if self.aktiv and not self.saeule.last_update_success:
            _LOGGER.debug("Betriebsart Ampel endet: die Saeule antwortet nicht mehr")
            self.verlassen()
            self.melden()

    # --- Der Weckruf hat Vorrang --------------------------------------

    @callback
    def pausieren(self) -> None:
        """Der Weckablauf fasst die Saeule an - bis zu seinem Ende still sein."""
        if self.aktiv:
            self.pausiert = True
            self._folge_abbrechen()

    async def async_weiter(self) -> None:
        """Der Weckablauf ist durch - das Ampelbild nachziehen."""
        if not self.aktiv or not self.pausiert:
            return
        self.pausiert = False
        self._bild = None           # der Ablauf hat die Saeule umgestellt
        await self.async_nachziehen()

    # --- Phasenfolgen -------------------------------------------------

    @property
    def schaltet(self) -> bool:
        """Laeuft gerade eine Folge (Eroeffnung oder Zwischenphase)?"""
        return self._folge is not None and not self._folge.done()

    @callback
    def _folge_starten(self, schritte: tuple[Schritt, ...]) -> None:
        """Eine Folge nebenher abfahren und danach das echte Bild stellen.

        Nebenher, weil ein Dienstruf in Home Assistant nicht sekundenlang
        haengen darf. Solange sie laeuft, schreibt der Ampelmodus kein Bild -
        sonst funkte ein Wort aus der Garage mitten hinein.
        """
        self._folge_abbrechen()
        self._folge = self.hass.async_create_task(self._folge_fahren(schritte))

    async def _folge_fahren(self, schritte: tuple[Schritt, ...]) -> None:
        try:
            for bild, dauer_ms in schritte:
                if not self.aktiv or self.pausiert:
                    return
                if self.lage in LAGE_STOERUNG:
                    break           # eine Stoerung dazwischen bricht ab
                await self.saeule.async_stufen_stellen(bild)
                self._bild = bild
                await asyncio.sleep(dauer_ms / 1000)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            self.fehler = str(err)
            _LOGGER.warning("Betriebsart Ampel, Phasenfolge: %s", err)
        finally:
            self._folge = None
            if self.aktiv and not self.pausiert:
                await self.async_nachziehen()
            self.melden()

    @callback
    def _folge_abbrechen(self) -> None:
        task, self._folge = self._folge, None
        if task is not None and not task.done():
            task.cancel()

    # --- Das Bild stellen ---------------------------------------------

    def _bild_fuer(self, lage: str) -> tuple[frozenset[str], str]:
        """(Die Farben, die brennen sollen; was das Bild bedeutet)."""
        bild = AMPEL_BILD.get(lage, frozenset())
        for farbe in bild:
            if self.saeule.nummer_farbe(farbe) is None:
                raise UpdateFailed(
                    f"Die Saeule meldet keine Leuchte \"{farbe}\" - "
                    "braucht Firmware 1.3.0 oder neuer"
                )
        return bild, LAGE_TEXT.get(lage, lage)

    async def async_nachziehen(self) -> None:
        """Das Ampelbild stellen, wenn es sich geaendert hat.

        Liegt zwischen dem alten und dem neuen Bild eine Zwischenphase (Gelb
        oder Rot+Gelb), wird die zuerst gefahren - und zwar in einer Folge
        nebenher, die am Ende hier wieder hereinkommt.
        """
        if not self.aktiv or self.pausiert or self.schaltet:
            return
        try:
            ziel, warum = self._bild_fuer(self.lage)
        except UpdateFailed as err:
            self.fehler = str(err)
            _LOGGER.warning("Betriebsart Ampel: %s", err)
            self.melden()
            return
        if ziel == self._bild:
            return

        zwischen = uebergang(self._bild, ziel)
        if zwischen:
            _LOGGER.debug("Betriebsart Ampel: %s, ueber die Zwischenphase", warum)
            self._folge_starten((*zwischen, (ziel, 0)))
            return

        try:
            await self.saeule.async_stufen_stellen(ziel)
        except Exception as err:  # noqa: BLE001
            self.fehler = str(err)
            _LOGGER.warning("Betriebsart Ampel: %s", err)
            self.melden()
            return
        self._bild = ziel
        self.fehler = None
        self.melden()
        _LOGGER.debug("Betriebsart Ampel: %s -> %s", warum, ziel or "aus")

    # --- Auf die Garage hoeren ----------------------------------------

    @callback
    def _horchen(self) -> None:
        if self._ab_garage is not None:
            return
        g = self.garage()
        if g is None:
            return
        self._gehoert = g
        self._ab_garage = g.async_add_listener(self._garage_gemeldet)

    @callback
    def async_garage_neu(self) -> None:
        """Die Garage wurde (neu) eingerichtet - den Listener nachziehen.

        Wird der Garagen-Eintrag neu geladen, ist sein Coordinator ein neues
        Objekt: der alte Listener haengt an einem, das niemand mehr fragt, und
        die Saeule bliebe auf dem letzten Bild stehen. Darum ruft das
        Garagen-Setup diese Stelle (siehe __init__.py).
        """
        if not self.aktiv:
            return
        if self.garage() is self._gehoert and self._ab_garage is not None:
            return
        self._nicht_mehr_horchen()
        self._horchen()
        self._bild = None           # was dort steht, wissen wir nicht mehr
        self.hass.async_create_task(self.async_nachziehen())

    @callback
    def _nicht_mehr_horchen(self) -> None:
        ab, self._ab_garage = self._ab_garage, None
        self._gehoert = None
        if ab is not None:
            ab()

    @callback
    def _garage_gemeldet(self) -> None:
        if self.aktiv and not self.pausiert and not self.schaltet:
            self.hass.async_create_task(self.async_nachziehen())

    @callback
    def async_stop(self) -> None:
        self._folge_abbrechen()
        self._nicht_mehr_horchen()
        self._saeule_loslassen()

    # --- Anzeige ------------------------------------------------------

    def attribute(self) -> dict[str, Any]:
        return {
            "lage": self.lage,                 # was die Saeule zeigt
            "lage_text": LAGE_TEXT.get(self.lage, self.lage),
            "ampel": self.ampel,               # was der ESP seiner Lampe sagt
            "ampel_pausiert": self.pausiert,
            "ampel_schaltet": self.schaltet,
            "ampel_fehler": self.fehler,
            "garage": "verbunden" if self.garage() else "nicht eingerichtet",
        }
