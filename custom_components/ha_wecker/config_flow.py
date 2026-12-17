"""Einrichtung der HA-Wecker-Integration ueber die Oberflaeche.

Erster Schritt ist ein Menue: Wecker (Android-App), Signalsaeule
(Raspberry Pi Pico W, frueher Arduino UNO R4 WiFi) oder Garage (ESP32 an der Lichtschranke). Eine Relaisbox
gab es bis November 2026 daneben; die Weckerlampe haengt seitdem am Wecker,
siehe ablauf.py.

Den Schritt "garage" durchlaeuft normalerweise kein Mensch: der Garagen-ESP
startet ihn selbst ueber die REST-Schnittstelle (POST
/api/config/config_entries/flow mit handler ha_wecker, dann next_step_id
garage, dann name und host). Darum muss er mit genau diesen Feldern stabil
bleiben; ein Wechsel der IP laeuft ueber denselben Weg und aktualisiert nur
die Adresse (updates=... beim abort).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import persistent_notification, webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME, CONF_WEBHOOK_ID
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .ablauf import ablauf_lesen
from .const import (
    CONF_ABLAUF,
    CONF_HAUPTLICHT,
    CONF_HOST,
    CONF_SCHLUESSEL,
    CONF_STROM,
    CONF_STROMPLAN,
    CONF_TASTER_EVENT,
    CONF_TASTER_MODUS,
    CONF_TYP,
    DOMAIN,
    KALENDER_ADRESSE,
    KALENDER_KENNUNG,
    TYP_BOX,
    TYP_GARAGE,
    TYP_KALENDER,
    TYP_SAEULE,
    TYP_WECKER,
)
from .box import box_abfragen
from .zimmer import CONF_ZIMMER
from .garage import garage_abfragen
from .kalender import SchluesselFalsch, bruecke_pruefen
from .strom import stromplan_lesen
from .saeule import host_zu_url, saeule_abfragen

DEFAULT_NAME_WECKER = "HA Wecker"
DEFAULT_NAME_SAEULE = "Signalsäule"
DEFAULT_NAME_GARAGE = "Garage"
DEFAULT_NAME_BOX = "Schaltbox"
DEFAULT_NAME_KALENDER = "Kalender"

# Der Schluessel der Kalender-Bruecke: verdeckt eingeben
SCHLUESSEL_FELD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


async def _bruecke_fehler(hass, host: str, schluessel: str) -> dict[str, str]:
    """Adresse und Schluessel der Kalender-Bruecke pruefen; leer = alles gut."""
    if not host:
        return {CONF_HOST: "host_fehlt"}
    try:
        await bruecke_pruefen(hass, host, schluessel)
    except SchluesselFalsch:
        return {CONF_SCHLUESSEL: "schluessel_falsch"}
    except Exception:  # noqa: BLE001 - jede Art von Nichterreichbarkeit
        return {CONF_HOST: "keine_bruecke"}
    return {}




_LOGGER = logging.getLogger(__name__)

class HaWeckerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Menue -> Wecker oder Signalsaeule."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str = ""
        self._gefunden: dict[str, Any] | None = None

    def _wartenden_wecken(self, mac: str) -> None:
        """Das Geraet meldet sich - wartet sein Eintrag noch auf es, jetzt laden.

        War die Saeule beim Start von Home Assistant ohne Strom, steht ihr
        Eintrag auf "Einrichtung wird wiederholt" und versucht es nur alle
        80 s. Morgens zaehlt jede Sekunde: sie bekommt Strom, meldet sich hier
        an - und genau das ist der Moment, den Eintrag zu laden, nicht erst
        beim naechsten Wiederholungstakt (1.12.2026: der Hinweis um 04:59 und
        der Alarm um 05:00 gingen ins Leere, "nicht eingerichtet").
        """
        eintrag = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
        if eintrag is not None and eintrag.state is ConfigEntryState.SETUP_RETRY:
            self.hass.config_entries.async_schedule_reload(eintrag.entry_id)

    def _adresse_nachziehen(self, mac: str, host: str) -> None:
        """Meldet sich ein Geraet selbst, gilt seine Adresse - auch vor einer von Hand.

        Die Adresse aus dem Optionsdialog geht vor der des Eintrags
        (`coordinator.host`). Stand dort noch eine alte, lief die
        Selbstanmeldung ins Leere: "Adresse steht", und abgefragt wurde weiter
        die alte (6.12.2026, Saeule nach dem Umzug auf den Pico).
        """
        eintrag = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
        if eintrag is None or CONF_HOST not in eintrag.options:
            return
        if host_zu_url(str(eintrag.options[CONF_HOST])) == host_zu_url(host):
            return
        self.hass.config_entries.async_update_entry(
            eintrag, options={k: v for k, v in eintrag.options.items() if k != CONF_HOST}
        )

    def _board_umgewidmet(self, mac: str, typ: str) -> ConfigFlowResult | None:
        """Ein bekanntes Board meldet sich als etwas anderes - nichts aendern, ablehnen.

        Bis 2.41.0 gab Home Assistant dann den alten Eintrag frei und haengte
        den Eintrag der anderen Art auf dieses Board um (gedacht fuer den Pico,
        der am 6.12.2026 von der Schaltbox zur Saeule wurde). Am 15.12.2026
        lief durch einen Fehlgriff anderthalb Minuten das Saeulen-Programm auf
        der Schaltbox: der Saeulen-Eintrag zeigte danach auf die Box, die
        Kennungen beider Geraete waren verdreht und die Entitaeten der Box
        doppelt. Max: "dann muss die Integration so schlau sein, dass die das
        nicht automatisch umaendert."

        Darum: gehoert die MAC zu einem Eintrag anderer Art, bleibt alles, wie
        es ist. Die Anmeldung wird abgelehnt (`anderes_geraet`), es gibt eine
        Meldung in Home Assistant. Soll ein Board wirklich die Aufgabe
        wechseln, loescht man den alten Eintrag von Hand - dann meldet es sich
        als neues Geraet an.
        """
        eintrag = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
        kennung = f"{DOMAIN}_anderes_geraet_{mac.replace(':', '')}"
        if eintrag is None:
            return None
        if eintrag.data.get(CONF_TYP, TYP_WECKER) == typ:
            # das richtige Programm ist (wieder) drauf: eine alte Meldung wegnehmen
            persistent_notification.async_dismiss(self.hass, kennung)
            return None
        gemeldet: set[tuple[str, str]] = self.hass.data.setdefault(f"{DOMAIN}_anderes_geraet", set())
        if (mac, typ) not in gemeldet:
            gemeldet.add((mac, typ))
            _LOGGER.warning(
                "Das Board %s ist als \"%s\" eingerichtet und meldet sich jetzt als %s - nichts geaendert, Anmeldung abgelehnt",
                mac, eintrag.title, typ,
            )
        persistent_notification.async_create(
            self.hass,
            f"Das Gerät **{eintrag.title}** ({mac}) meldet sich gerade als „{typ}“ an - darauf läuft offenbar "
            "ein anderes Programm. Home Assistant hat **nichts geändert**. Kommt das richtige Programm zurück, "
            "läuft alles weiter wie vorher. Soll das Board wirklich eine andere Aufgabe bekommen, den Eintrag "
            f"„{eintrag.title}“ zuerst löschen.",
            title="HA Wecker: anderes Programm auf einem Gerät",
            notification_id=kennung,
        )
        return self.async_abort(reason="anderes_geraet")

    def _kennung_freimachen(self, mac: str, typ: str) -> None:
        """Entitaeten und Geraete anderer Art loslassen, die noch an dieser MAC haengen.

        Die Kennung einer Entitaet ist `MAC_schluessel`, und mehrere Arten
        benutzen dieselben Schluessel (`rssi`). Wechselt ein Board die Aufgabe,
        stiessen die Kennungen des neuen Geraets auf die des alten - am
        6.12.2026 scheiterte daran die Anmeldung der Schaltbox auf dem R4, der
        vorher die Saeule war (Fehler 500, "Unique id ... already in use"), und
        beide Geraete haetten sich in der Registry ein Geraet geteilt. Das
        alte bekommt darum `ehemals-` davor; uebernimmt es spaeter ein neues
        Board seiner Art, wird das wieder ersetzt (`_ersatz_uebernehmen`).
        """
        arten = {
            e.entry_id: e.data.get(CONF_TYP, TYP_WECKER)
            for e in self.hass.config_entries.async_entries(DOMAIN)
        }
        anfang = mac.lower() + "_"
        entitaeten = er.async_get(self.hass)
        for e in list(entitaeten.entities.values()):
            if e.platform != DOMAIN or arten.get(e.config_entry_id, typ) == typ:
                continue
            if e.unique_id.lower().startswith(anfang):
                entitaeten.async_update_entity(e.entity_id, new_unique_id=f"ehemals-{e.unique_id}")
        geraete = dr.async_get(self.hass)
        for g in list(geraete.devices.values()):
            if not any(arten.get(c, typ) != typ for c in g.config_entries):
                continue
            neu = {
                (d, f"ehemals-{k}") if d == DOMAIN and k.lower() == mac.lower() else (d, k)
                for d, k in g.identifiers
            }
            if neu != g.identifiers:
                geraete.async_update_device(g.id, new_identifiers=neu)

    async def _ersatz_uebernehmen(
        self, typ: str, mac: str, mac_roh: str, host: str, abfragen: Any
    ) -> ConfigFlowResult | None:
        """Neue Hardware fuer ein vorhandenes Geraet: den Eintrag uebernehmen.

        Die MAC ist die Kennung. Wird das Board getauscht (Saeule vom Arduino
        auf den Pico W, 6.12.2026; die Schaltbox einen Tag vorher), kaeme
        sonst ein zweites Geraet mit neuen Namen - Dashboard, Automationen,
        Verlauf und die Einstellungen des Eintrags zeigten ins Leere, und das
        alte stuende fuer immer als "nicht verfuegbar" daneben.

        Ein Ersatz ist es nur, wenn es genau einen Eintrag dieser Art gibt und
        dessen Geraet unter seiner Adresse nicht mehr antwortet (oder dort
        jetzt das neue sitzt). Lebt das alte noch, ist das hier ein zweites
        Geraet und wird ganz normal angelegt.
        """
        alte = [e for e in self._async_current_entries() if e.data.get(CONF_TYP) == typ]
        if len(alte) != 1:
            return None
        alt = alte[0]
        if not alt.unique_id or alt.unique_id == mac:
            return None
        alt_host = str(alt.data.get(CONF_HOST) or "")
        if alt_host and alt_host != host:
            try:
                # kurz fragen: das neue Geraet wartet waehrenddessen auf unsere Antwort
                async with asyncio.timeout(3):
                    lebt = await abfragen(self.hass, alt_host)
            except Exception:  # noqa: BLE001 - nicht erreichbar heisst: es ist weg
                lebt = None
            if lebt is not None and str(lebt.get("mac") or "").lower() != mac:
                return None
        _LOGGER.warning(
            "%s: neue Hardware %s ersetzt %s - Eintrag \"%s\" wird uebernommen (Adresse %s)",
            typ, mac, alt.unique_id, alt.title, host,
        )
        entitaeten = er.async_get(self.hass)
        for e in er.async_entries_for_config_entry(entitaeten, alt.entry_id):
            praefix, _, rest = e.unique_id.partition("_")
            if ":" in praefix and rest:          # nur was an der MAC haengt
                entitaeten.async_update_entity(e.entity_id, new_unique_id=f"{mac_roh}_{rest}")
        geraete = dr.async_get(self.hass)
        for g in dr.async_entries_for_config_entry(geraete, alt.entry_id):
            neu = {(d, mac_roh) if d == DOMAIN and ":" in k else (d, k) for d, k in g.identifiers}
            if neu != g.identifiers:
                geraete.async_update_device(g.id, new_identifiers=neu)
        # Auch eine von Hand eingetragene Adresse (Optionen) gehoert zum alten
        # Board - sie ginge sonst vor und der Eintrag fragte weiter ins Leere.
        self.hass.config_entries.async_update_entry(
            alt, unique_id=mac, data={**alt.data, CONF_HOST: host},
            options={k: v for k, v in alt.options.items() if k != CONF_HOST},
        )
        self.hass.config_entries.async_schedule_reload(alt.entry_id)
        # Die Firmware liest "already_configured" als "Adresse steht"
        return self.async_abort(reason="already_configured")

    # --- Menue -----------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["wecker", "saeule", "garage", "box", "kalender"])

    # --- Wecker (Android-App) -------------------------------------------

    async def async_step_wecker(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            name = (user_input.get(CONF_NAME) or DEFAULT_NAME_WECKER).strip() or DEFAULT_NAME_WECKER
            webhook_id = webhook.async_generate_id()
            return self.async_create_entry(
                title=name,
                data={CONF_TYP: TYP_WECKER, CONF_NAME: name, CONF_WEBHOOK_ID: webhook_id},
            )

        schema = vol.Schema({vol.Optional(CONF_NAME, default=DEFAULT_NAME_WECKER): str})
        return self.async_show_form(step_id="wecker", data_schema=schema)

    # --- Signalsaeule (Pico W, frueher Arduino UNO R4 WiFi) ------------------------------

    async def async_step_saeule(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            daten = None
            if host:
                try:
                    daten = await saeule_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001 - jede Art von Nichterreichbarkeit
                    daten = None
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            elif daten is None:
                errors[CONF_HOST] = "keine_saeule"
            else:
                mac = str(daten.get("mac") or host).lower()
                fremd = self._board_umgewidmet(mac, TYP_SAEULE)
                if fremd is not None:
                    return fremd
                self._kennung_freimachen(mac, TYP_SAEULE)
                await self.async_set_unique_id(mac)
                self._adresse_nachziehen(mac, host)     # vor dem Wecken: es laedt sofort
                self._wartenden_wecken(mac)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                ersatz = await self._ersatz_uebernehmen(
                    TYP_SAEULE, mac, str(daten.get("mac") or mac), host, saeule_abfragen
                )
                if ersatz is not None:
                    return ersatz
                name = (user_input.get(CONF_NAME) or DEFAULT_NAME_SAEULE).strip() or DEFAULT_NAME_SAEULE
                return self.async_create_entry(
                    title=name,
                    data={CONF_TYP: TYP_SAEULE, CONF_NAME: name, CONF_HOST: host},
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_NAME, default=DEFAULT_NAME_SAEULE): str,
                vol.Required(CONF_HOST, default="signalsaeule.local"): str,
            }
        )
        return self.async_show_form(step_id="saeule", data_schema=schema, errors=errors)

    # --- Garage (ESP32 an der Lichtschranke) ------------------------------

    async def async_step_garage(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            daten = None
            if host:
                try:
                    daten = await garage_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001
                    daten = None
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            elif daten is None:
                errors[CONF_HOST] = "keine_garage"
            else:
                mac = str(daten.get("mac") or host).lower()
                fremd = self._board_umgewidmet(mac, TYP_GARAGE)
                if fremd is not None:
                    return fremd
                self._kennung_freimachen(mac, TYP_GARAGE)
                await self.async_set_unique_id(mac)
                # Meldet sich der ESP mit neuer IP noch einmal, wird nur die Adresse nachgezogen
                self._adresse_nachziehen(mac, host)     # vor dem Wecken: es laedt sofort
                self._wartenden_wecken(mac)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                ersatz = await self._ersatz_uebernehmen(
                    TYP_GARAGE, mac, str(daten.get("mac") or mac), host, garage_abfragen
                )
                if ersatz is not None:
                    return ersatz
                name = (user_input.get(CONF_NAME) or DEFAULT_NAME_GARAGE).strip() or DEFAULT_NAME_GARAGE
                return self.async_create_entry(
                    title=name,
                    data={CONF_TYP: TYP_GARAGE, CONF_NAME: name, CONF_HOST: host},
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_NAME, default=DEFAULT_NAME_GARAGE): str,
                vol.Required(CONF_HOST, default="van206-ls.local"): str,
            }
        )
        return self.async_show_form(step_id="garage", data_schema=schema, errors=errors)

    # --- Schaltbox (Pico W oder ESP32: Hauptschalter, Starttaster, Not-Aus)
    #
    # Wie bei der Garage ruft die Box diesen Schritt selbst ueber REST auf
    # (next_step_id "box", dann name und host). Feldnamen nicht aendern, ohne
    # die Firmware mitzuziehen.

    async def async_step_box(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            daten = None
            if host:
                try:
                    daten = await box_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001
                    daten = None
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            elif daten is None:
                errors[CONF_HOST] = "keine_box"
            else:
                mac = str(daten.get("mac") or host).lower()
                fremd = self._board_umgewidmet(mac, TYP_BOX)
                if fremd is not None:
                    return fremd
                self._kennung_freimachen(mac, TYP_BOX)
                await self.async_set_unique_id(mac)
                self._adresse_nachziehen(mac, host)     # vor dem Wecken: es laedt sofort
                self._wartenden_wecken(mac)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                ersatz = await self._ersatz_uebernehmen(
                    TYP_BOX, mac, str(daten.get("mac") or mac), host, box_abfragen
                )
                if ersatz is not None:
                    return ersatz
                name = (user_input.get(CONF_NAME) or DEFAULT_NAME_BOX).strip() or DEFAULT_NAME_BOX
                return self.async_create_entry(
                    title=name,
                    data={CONF_TYP: TYP_BOX, CONF_NAME: name, CONF_HOST: host},
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_NAME, default=DEFAULT_NAME_BOX): str,
                vol.Required(CONF_HOST, default="schaltbox.local"): str,
            }
        )
        return self.async_show_form(step_id="box", data_schema=schema, errors=errors)

    # --- Kalender (Add-on Kalender-Bruecke) -------------------------------

    async def async_step_kalender(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse des Add-ons und der Schluessel, den auch die App benutzt.

        Das Add-on muss dafuer laufen - es wird gleich gefragt. Es gibt nur
        einen Kalender: die Bruecke haelt einen Stand von einem Handy.
        """
        errors: dict[str, str] = {}
        host = KALENDER_ADRESSE

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            schluessel = (user_input.get(CONF_SCHLUESSEL) or "").strip()
            errors = await _bruecke_fehler(self.hass, host, schluessel)
            if not errors:
                await self.async_set_unique_id(KALENDER_KENNUNG)
                self._abort_if_unique_id_configured()
                name = (user_input.get(CONF_NAME) or DEFAULT_NAME_KALENDER).strip() or DEFAULT_NAME_KALENDER
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_TYP: TYP_KALENDER,
                        CONF_NAME: name,
                        CONF_HOST: host,
                        CONF_SCHLUESSEL: schluessel,
                    },
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_NAME, default=DEFAULT_NAME_KALENDER): str,
                vol.Required(CONF_HOST, default=host or KALENDER_ADRESSE): str,
                vol.Optional(CONF_SCHLUESSEL): SCHLUESSEL_FELD,
            }
        )
        return self.async_show_form(step_id="kalender", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        typ = config_entry.data.get(CONF_TYP, TYP_WECKER)
        if typ == TYP_KALENDER:
            return KalenderOptionsFlow(config_entry)
        if typ == TYP_BOX:
            return BoxOptionsFlow(config_entry)
        if typ == TYP_SAEULE:
            return SaeuleOptionsFlow(config_entry)
        if typ == TYP_GARAGE:
            return GarageOptionsFlow(config_entry)
        return WeckerOptionsFlow(config_entry)


class WeckerOptionsFlow(OptionsFlow):
    """Webhook-Adresse, Hauptlicht, Ablaufdatei und Stromplan der Saeule."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        # Bewusst eigenes Attribut: self.config_entry wird in neueren
        # HA-Versionen vom Rahmen gesetzt, selbst zuweisen ist veraltet.
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opt = self._entry.options

        if user_input is not None:
            roh = (user_input.get(CONF_ABLAUF) or "").strip()
            roh_strom = (user_input.get(CONF_STROMPLAN) or "").strip()
            _, fehler = ablauf_lesen(roh)
            _, fehler_strom = stromplan_lesen(roh_strom)
            if fehler:
                errors[CONF_ABLAUF] = "ablauf_fehler"
            if fehler_strom:
                errors[CONF_STROMPLAN] = "stromplan_fehler"
            if not errors:
                daten = dict(opt)
                daten[CONF_ABLAUF] = roh
                daten[CONF_STROMPLAN] = roh_strom
                # Leere Auswahl heisst: nicht mehr gesetzt, also wirklich loeschen
                for feld, domaene in (
                    (CONF_HAUPTLICHT, "light"),
                    (CONF_STROM, "switch"),
                    (CONF_TASTER_MODUS, "input_select"),
                    (CONF_TASTER_EVENT, "event"),
                ):
                    wert = user_input.get(feld)
                    if wert:
                        daten[feld] = str(wert)
                    else:
                        daten.pop(feld, None)
                return self.async_create_entry(title="", data=daten)

        webhook_url = f"/api/webhook/{self._entry.data.get(CONF_WEBHOOK_ID, '')}"
        try:
            webhook_url = webhook.async_generate_url(
                self.hass, self._entry.data[CONF_WEBHOOK_ID]
            )
        except Exception:  # noqa: BLE001 - nur Anzeige
            pass

        # Bewusst NICHT mit dem Standardablauf vorausfuellen: wer das Feld
        # einmal so speichert, friert den damaligen Stand ein und bekommt
        # spaetere Verbesserungen nie. Leer heisst "nimm den aktuellen
        # Standard"; wer einen eigenen Ablauf hat, sieht hier seinen.
        vorgabe = opt.get(CONF_ABLAUF) or ""
        felder: dict[Any, Any] = {}
        felder[vol.Optional(CONF_HAUPTLICHT, description={"suggested_value": opt.get(CONF_HAUPTLICHT)})] = (
            selector.EntitySelector(selector.EntitySelectorConfig(domain="light"))
        )
        felder[vol.Optional(CONF_ABLAUF, description={"suggested_value": vorgabe})] = (
            selector.TextSelector(selector.TextSelectorConfig(multiline=True))
        )
        felder[vol.Optional(CONF_STROM, description={"suggested_value": opt.get(CONF_STROM)})] = (
            selector.EntitySelector(selector.EntitySelectorConfig(domain="switch"))
        )
        felder[
            vol.Optional(
                CONF_STROMPLAN,
                description={"suggested_value": opt.get(CONF_STROMPLAN) or ""},
            )
        ] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
        # Der Taster am Hauptlicht: der input_select sagt dem Skript auf dem
        # Dimmer, ob er das Licht schalten darf; die event-Entitaet meldet
        # seine Druecke (siehe morgen.py). Beides darf leer bleiben.
        felder[
            vol.Optional(CONF_TASTER_MODUS, description={"suggested_value": opt.get(CONF_TASTER_MODUS)})
        ] = selector.EntitySelector(selector.EntitySelectorConfig(domain="input_select"))
        felder[
            vol.Optional(CONF_TASTER_EVENT, description={"suggested_value": opt.get(CONF_TASTER_EVENT)})
        ] = selector.EntitySelector(selector.EntitySelectorConfig(domain="event"))
        _, fehler = ablauf_lesen(opt.get(CONF_ABLAUF))
        _, fehler_strom = stromplan_lesen(opt.get(CONF_STROMPLAN))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(felder),
            errors=errors,
            description_placeholders={
                "webhook_url": webhook_url,
                "fehler": fehler or "-",
                "fehler_strom": fehler_strom or "-",
            },
        )


class SaeuleOptionsFlow(OptionsFlow):
    """Adresse der Signalsaeule. Alles Weitere steht auf ihrem eigenen Dashboard."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        # Eigener Schritt-Name, damit der Text nicht mit dem des Weckers kollidiert
        return await self.async_step_saeule(user_input)

    async def async_step_saeule(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opt = self._entry.options
        current = opt.get(CONF_HOST, self._entry.data.get(CONF_HOST, ""))

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            else:
                try:
                    await saeule_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001
                    errors[CONF_HOST] = "keine_saeule"
                else:
                    return self.async_create_entry(title="", data={CONF_HOST: host})

        return self.async_show_form(
            step_id="saeule",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=current): str}),
            errors=errors,
            description_placeholders={"url": host_zu_url(current)},
        )


class GarageOptionsFlow(OptionsFlow):
    """Adresse des Garagen-ESP. Normalerweise haelt er sie selbst aktuell."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_garage(user_input)

    async def async_step_garage(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opt = self._entry.options
        current = opt.get(CONF_HOST, self._entry.data.get(CONF_HOST, ""))

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            else:
                try:
                    await garage_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001
                    errors[CONF_HOST] = "keine_garage"
                else:
                    return self.async_create_entry(title="", data={CONF_HOST: host})

        return self.async_show_form(
            step_id="garage",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=current): str}),
            errors=errors,
            description_placeholders={"url": host_zu_url(current)},
        )



class BoxOptionsFlow(OptionsFlow):
    """Adresse der Schaltbox. Normalerweise haelt sie sie selbst aktuell."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_box(user_input)

    async def async_step_box(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opt = self._entry.options
        current = opt.get(CONF_HOST, self._entry.data.get(CONF_HOST, ""))

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            if not host:
                errors[CONF_HOST] = "host_fehlt"
            else:
                try:
                    # Bleibt die Adresse, muss die Box nicht antworten (17.12.2026: sie war ohne WLAN nur ueber
                    # das Kabel des Displays da - die Zimmer-Optionen liessen sich nicht speichern)
                    if host != current:
                        await box_abfragen(self.hass, host)
                except Exception:  # noqa: BLE001
                    errors[CONF_HOST] = "keine_box"
                else:
                    # die uebrigen Optionen bleiben (frueher ersetzte dieser Dialog alle)
                    neu = {**opt, CONF_HOST: host}
                    zimmer = user_input.get(CONF_ZIMMER)
                    if isinstance(zimmer, dict) and zimmer:
                        neu[CONF_ZIMMER] = zimmer
                    else:
                        neu.pop(CONF_ZIMMER, None)
                    return self.async_create_entry(title="", data=neu)

        return self.async_show_form(
            step_id="box",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default=current): str,
                vol.Optional(CONF_ZIMMER, description={"suggested_value": opt.get(CONF_ZIMMER) or {}}): selector.ObjectSelector(),
            }),
            errors=errors,
            description_placeholders={"url": host_zu_url(current)},
        )


class KalenderOptionsFlow(OptionsFlow):
    """Adresse der Kalender-Bruecke und ihr Schluessel."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_kalender(user_input)

    async def async_step_kalender(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opt = self._entry.options
        host = opt.get(CONF_HOST, self._entry.data.get(CONF_HOST, KALENDER_ADRESSE))
        schluessel = opt.get(CONF_SCHLUESSEL, self._entry.data.get(CONF_SCHLUESSEL, ""))

        if user_input is not None:
            host = (user_input.get(CONF_HOST) or "").strip()
            schluessel = (user_input.get(CONF_SCHLUESSEL) or "").strip()
            errors = await _bruecke_fehler(self.hass, host, schluessel)
            if not errors:
                return self.async_create_entry(
                    title="", data={CONF_HOST: host, CONF_SCHLUESSEL: schluessel}
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=host): str,
                vol.Optional(CONF_SCHLUESSEL, description={"suggested_value": schluessel}): SCHLUESSEL_FELD,
            }
        )
        return self.async_show_form(
            step_id="kalender",
            data_schema=schema,
            errors=errors,
            description_placeholders={"url": host_zu_url(host)},
        )
