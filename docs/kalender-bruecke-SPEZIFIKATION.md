# Kalender-Brücke — Spezifikation

Vollständige Beschreibung des Add-ons `kalender_bruecke` für Home Assistant.
Gedacht als Vorlage für die Anbindung an eine bestehende Custom Integration.

**Fassung der Schnittstelle: 1** · **Add-on 1.0.1** (`api: 1` in jeder Status-Antwort)

---

## 1. Rollen und Verantwortung

Drei Teile, drei klar getrennte Aufgaben:

| Teil | Aufgabe | Schreibt Daten? |
|---|---|---|
| **Handy-App** (`de.max.kalender`) | Hält alle Daten, rechnet alles aus | **Ja, ausschließlich** |
| **Add-on** (dieses Dokument) | Hält eine Kopie und eine Auftrags-Warteschlange | Nein |
| **Integration** | Zeigt an, nimmt Wünsche entgegen | Nein, erzeugt nur Aufträge |

Die App rechnet Fahrzeiten, baut Anfahrt und Heimweg, verwaltet den Schichtplan, kürzt
die Arbeitszeit bei Terminkollisionen und verteilt Aufgaben in die freien Lücken des
Tages. Nichts davon wird im Add-on nachgebaut.

### 1.1 Datenfluss

```
Handy-App                      Add-on                        Integration
    │                             │                               │
    │  POST /sync                 │                               │
    │  (kompletter Stand)         │                               │
    ├────────────────────────────▶│                               │
    │                             │  Kopie ersetzen               │
    │◀────────────────────────────┤                               │
    │  Antwort: offene Aufträge   │                               │
    │                             │                               │
    │  Aufträge ausführen         │       GET /status, /termine   │
    │                             │◀──────────────────────────────┤
    │  POST /sync                 │──────────────────────────────▶│
    │  (neuer Stand + Quittungen) │                               │
    ├────────────────────────────▶│       POST /termine u. a.     │
    │                             │◀──────────────────────────────┤
    │                             │  Auftrag in Warteschlange     │
```

### 1.2 Die eine Regel

**Nur die App schreibt.** Die Kopie im Add-on ist immer das Ergebnis, nie die Ursache.

Der Grund: Zwei Seiten, die dieselben Daten ändern dürfen, brauchen Regeln dafür, wer bei
einem Konflikt gewinnt. Solche Regeln sind die Quelle der Fehler, bei denen gelöschte
Einträge wieder auftauchen. Mit dieser Festlegung gibt es die Frage nicht.

**Folge für die Integration:** Jeder Schreibvorgang ist asynchron. `POST /termine`
antwortet mit `202`-artiger Semantik (technisch `200` mit `"wartet": true`) und **nicht**
mit dem angelegten Termin. Der Termin existiert erst, wenn die App ihn angelegt und ihren
neuen Stand geschickt hat.

### 1.3 Wartezeiten

| Auslöser | Verzögerung |
|---|---|
| App wird geöffnet | sofort |
| Änderung in der App | sofort |
| Hintergrund-Takt | 15 Minuten (einstellbar: 15/30/60/180) |

15 Minuten ist die Untergrenze, die Android für wiederkehrende Hintergrundarbeit zulässt.
Ist das Handy ohne Netz, verschiebt WorkManager den Lauf; die Warteschlange bleibt
bestehen.

---

## 2. Installation und Betrieb

### 2.1 Ablage

Der Ordner `kalender_bruecke` gehört nach `/addons/kalender_bruecke` auf dem
Home-Assistant-Rechner. Danach **Einstellungen → Add-ons → Add-on-Store → ⋮ → Nach
Updates suchen**; das Add-on erscheint unter „Lokale Add-ons".

Enthaltene Dateien:

| Datei | Inhalt |
|---|---|
| `config.yaml` | Add-on-Manifest, Optionen, Port |
| `Dockerfile` | Basisbild + Python 3 + `py3-aiohttp` aus dem Paketverwalter. `BUILD_FROM` hat eine Vorgabe, weil der Supervisor sie seit 2026.12 nicht mehr mitgibt. |
| `run.sh` | Startskript, liest die Optionen über bashio |
| `bruecke.py` | der gesamte Dienst |

### 2.2 Optionen

```yaml
schluessel: "ein-langes-zufaelliges-wort"   # Pflicht in der Praxis
aufbewahrung_tage: 30                        # 1–365
```

| Option | Typ | Bedeutung |
|---|---|---|
| `schluessel` | `str` | Gemeinsames Geheimnis für App **und** Integration. Leer = keine Anmeldung nötig (nur für Tests). |
| `aufbewahrung_tage` | `int(1,365)` | Nach so vielen Tagen werden erledigte und gescheiterte Aufträge gelöscht. |

### 2.3 Netz und Ablage

| Eigenschaft | Wert |
|---|---|
| Port | `8130/tcp`, nach außen durchgereicht |
| Datenbank | `/config/kalender_bruecke.sqlite` (SQLite, überlebt Neustart und Update) |
| Ingress | nein — die App muss den Port direkt erreichen |
| Start | `services`, `boot: auto` |
| Architekturen | `aarch64`, `amd64` |

### 2.4 Datenbankschema

```sql
CREATE TABLE stand (
    schluessel TEXT PRIMARY KEY,   -- derzeit nur 'aktuell'
    inhalt     TEXT NOT NULL,      -- JSON, der komplette Stand der App
    zeit       INTEGER NOT NULL    -- Empfangszeit, ms seit 1970
);

CREATE TABLE auftraege (
    auftrag_id  TEXT PRIMARY KEY,  -- uuid4 hex
    inhalt      TEXT NOT NULL,     -- JSON des Auftrags, enthält auftrag_id
    erstellt    INTEGER NOT NULL,  -- ms seit 1970
    erledigt    INTEGER,           -- ms, NULL solange offen
    versuche    INTEGER NOT NULL DEFAULT 0,
    gescheitert INTEGER            -- ms, gesetzt nach MAX_VERSUCHE
);
```

---

## 3. Anmeldung

Jeder Endpunkt außer `/` und `/gesundheit` verlangt den Schlüssel:

```
Authorization: Bearer <schluessel>
```

Ersatzweise als Abfrageparameter `?schluessel=<schluessel>`. Ist `schluessel` in den
Optionen leer, entfällt die Prüfung.

**Fehlender oder falscher Schlüssel:**

```http
HTTP/1.1 401 Unauthorized
Content-Type: application/json

{"fehler": "Schlüssel fehlt oder stimmt nicht"}
```

Die Verbindung ist **unverschlüsselt**. Für den Weg innerhalb des Heimnetzes
unproblematisch; soll die App von außen abgleichen, gehört ein TLS-Proxy davor.

---

## 4. Datentypen

### 4.1 Zeitangaben

Jeder Zeitpunkt wird in zwei Formen **ausgegeben**:

| Feld | Typ | Beispiel |
|---|---|---|
| `beginn` | `int` | `1765550400000` — Millisekunden seit 1970, UTC-basiert |
| `beginn_iso` | `str` | `"2026-12-12T16:00:00+01:00"` — ISO 8601 mit Zeitzone des Handys |

**Eingelesen** wird beides, zusätzlich ein reines Datum:

- `1765550400000` oder `"1765550400000"`
- `"2026-12-12T16:00:00+01:00"`, `"...Z"`, oder ohne Zeitzone (dann Ortszeit des Add-ons)
- `"2026-12-12"` → Mitternacht Ortszeit

Nicht deutbare Werte werden zu `null` und das Feld damit ignoriert.

### 4.2 Termin

```json
{
  "id": 42,
  "titel": "Zahnarzt",
  "beginn": 1765550400000,
  "ende": 1765554000000,
  "beginn_iso": "2026-12-12T16:00:00+01:00",
  "ende_iso": "2026-12-12T17:00:00+01:00",
  "ganztags": false,
  "adresse": "Hauptstr. 3, 82515 Wolfratshausen",
  "telefon": "",
  "notiz": "Versichertenkarte",
  "privat": false,
  "art": "termin",
  "quelle": "Kalender",
  "erinnerung": 15,
  "fahrzeit": 22,
  "gehoert_zu": null,
  "farbe_hex": "#3B82F6"
}
```

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | `int` | Kennung in der App. Stabil, dient als `uid`. |
| `titel` | `str` | Bei `privat: true` immer `"Privater Termin"` |
| `beginn`, `ende` | `int` | siehe 4.1 |
| `ganztags` | `bool` | Bei `true` gehören in Home Assistant `date` statt `datetime` |
| `adresse` | `str` | Leerstring, wenn keine |
| `telefon` | `str` | Leerstring, wenn keine |
| `notiz` | `str` | Bei `privat: true` immer leer |
| `privat` | `bool` | Titel und Notiz sind dann unterdrückt |
| `art` | `str` | siehe 4.3 |
| `quelle` | `str` | `"Kalender"` oder Name des Quellkalenders bei importierten |
| `erinnerung` | `int` | Minuten vorher; `-1` = keine |
| `fahrzeit` | `int` | Minuten; `-1` = nicht berechnet |
| `gehoert_zu` | `int\|null` | Bei einer Fahrt die `id` des Termins, zu dem sie gehört |
| `farbe_hex` | `str` | `#RRGGBB`, Endfarbe des Verlaufs |

### 4.3 Werte von `art`

| Wert | Bedeutung | Erzeugt von |
|---|---|---|
| `termin` | echter Termin | Nutzer |
| `block_anfahrt` | Fahrt zum Termin | App, automatisch |
| `block_heimweg` | Fahrt zurück | App, automatisch |
| `block` | selbst geblockte Zeit | Nutzer |
| `info` | Arbeitszeit-Eintrag | App, aus dem Schichtplan |

Ohne `blockierungen=1` liefert `/termine` nur `art == "termin"`.

**Wichtig:** Anfahrt, Termin und Heimweg sind **drei getrennte Einträge**. Ein Kalender in
Home Assistant kann sie nicht verschachteln. Empfehlung in Abschnitt 7.2.

### 4.4 Schichttag

```json
{
  "tag": "2026-12-14",
  "schicht": "frueh",
  "titel": "Frühdienst",
  "arbeitstag": true,
  "feiertag": null,
  "beginn": 1765688400000,
  "ende": 1765717200000,
  "beginn_iso": "2026-12-14T05:40:00+01:00",
  "ende_iso": "2026-12-14T14:00:00+01:00",
  "gemeldet": false
}
```

| Feld | Typ | Bedeutung |
|---|---|---|
| `tag` | `str` | `yyyy-MM-dd` |
| `schicht` | `str\|null` | `frueh`, `spaet`, `nacht`, `tag12`, `nacht12`, `frei`, oder `null` wenn nichts eingetragen |
| `titel` | `str` | Anzeigename, etwa `"Frühdienst"`, `"Frei"`, `"Feiertag"` |
| `arbeitstag` | `bool` | Ob an dem Tag gearbeitet wird |
| `feiertag` | `str\|null` | Name des Feiertags (Deutschland/Bayern) |
| `beginn`, `ende` | `int` | **nur wenn `arbeitstag`** |
| `gemeldet` | `bool` | `true` = tatsächliche Zeiten statt Plan |

`beginn` enthält den **Vorlauf** bereits eingerechnet. Beispiel: Frühdienst ab 6:00 bei 20
Minuten Vorlauf ergibt `05:40`, weil man dann dort sein muss.

#### Schichtmodell

| Tag | Schichten |
|---|---|
| Montag–Samstag | Früh 6–14, Spät 14–22, Nacht 22–6 (Folgetag) |
| Sonntag | Tag 12 h 6–18, Nacht 12 h 18–6 (Montag) |

Nacht- und Zwölf-Stunden-Nachtschichten laufen über Mitternacht: `ende` liegt dann am
Folgetag, `ende > beginn` gilt trotzdem immer.

### 4.5 Aufgabe

```json
{ "id": 9, "titel": "Wohnzimmer in Ordnung bringen", "dauer": 120, "erledigt": false }
```

`dauer` in Minuten. Aufgaben haben bewusst **keine feste Uhrzeit** — die App rechnet
ihre Lage aus den freien Lücken des Tages jedes Mal neu aus.

---

## 5. Endpunkte für die Integration (lesend)

### 5.1 `GET /status`

Alles für Sensoren in einem Aufruf.

```json
{
  "api": 1,
  "stand": 1765551000000,
  "alter_ms": 240000,
  "frisch": true,
  "app": "2026.12.12",
  "naechster": { "…Termin…" },
  "laeuft": null,
  "arbeit": { "…Schichttag von heute…" },
  "offene_auftraege": 0,
  "gescheiterte_auftraege": 0,
  "aufgaben_offen": 2
}
```

| Feld | Typ | Bedeutung |
|---|---|---|
| `api` | `int` | Fassung der Schnittstelle |
| `stand` | `int` | Wann der letzte Stand vom Handy kam; `0` = noch nie |
| `alter_ms` | `int\|null` | Alter dieses Standes |
| `frisch` | `bool` | `alter_ms < 2 h`. Grundlage für `unavailable` |
| `app` | `str\|null` | Versionsname der App |
| `naechster` | Termin\|`null` | Nächster Termin mit `ende > jetzt`, nur `art == "termin"` |
| `laeuft` | Termin\|`null` | Termin, der gerade läuft |
| `arbeit` | Schichttag\|`null` | Der heutige Tag, `null` wenn nicht im Stand |
| `offene_auftraege` | `int` | Noch nicht ausgeführt |
| `gescheiterte_auftraege` | `int` | Nach 10 Zustellungen aufgegeben |
| `aufgaben_offen` | `int` | Heutige, nicht erledigte Aufgaben |

Dieser Aufruf zählt **keine** Zustellversuche mit.

### 5.2 `GET /termine`

| Parameter | Typ | Standard |
|---|---|---|
| `von` | Zeit (4.1) | kein Filter |
| `bis` | Zeit (4.1) | kein Filter |
| `blockierungen` | `1` | aus |

Gefiltert wird auf Überlappung: `ende > von` und `beginn < bis`. Mehrtägige Termine
erscheinen also auch, wenn sie nur hineinragen.

```json
{ "termine": [ { "…" } ] }
```

Sortiert nach `beginn`. Das Fenster ist durch den letzten Stand der App begrenzt
(7 Tage zurück bis 60 Tage voraus); außerhalb liefert der Aufruf eine leere Liste.

### 5.3 `GET /schichten`

```json
{ "tage": [ { "…Schichttag…" } ] }
```

Alle Tage des übertragenen Fensters, aufsteigend. Keine Parameter.

### 5.4 `GET /aufgaben`

```json
{ "aufgaben": [ { "…Aufgabe…" } ] }
```

Nur der heutige Tag.

### 5.5 `GET /warteschlange`

```json
{
  "offen": [ { "art": "termin_anlegen", "auftrag_id": "…", "…" } ],
  "gescheitert": [ { "…", "versuche": 10, "gescheitert": 1765551000000 } ]
}
```

Zum Nachsehen und zur Fehlersuche. Zählt **keine** Zustellversuche mit.

### 5.6 `GET /gesundheit`

Ohne Anmeldung.

```json
{ "ok": true, "api": 1, "letzter_stand": 1765551000000 }
```

### 5.7 `GET /`

Ohne Anmeldung, `text/plain`, für den Blick im Browser.

---

## 6. Endpunkte für die Integration (schreibend)

Alle erzeugen einen Auftrag und antworten sofort:

```json
{ "auftrag_id": "a1b2c3…", "wartet": true }
```

Die `auftrag_id` taucht in `/warteschlange` auf und verschwindet, sobald die App quittiert
hat. Es gibt **keine** Rückmeldung über Erfolg oder Misserfolg einzelner Aufträge außer
der Tatsache, dass sie verschwinden oder in `gescheitert` landen.

### 6.1 `POST /termine`

Nimmt beide Namensschemata — die deutschen der App und die von Home Assistant:

| App | Home Assistant | Pflicht |
|---|---|---|
| `titel` | `summary` | nein, Vorgabe `"Termin"` |
| `beginn` | `dtstart` | ja |
| `ende` | `dtend` | ja |
| `adresse` | `location` | nein |
| `notiz` | `description` | nein |
| `ganztags` | — | nein, Vorgabe `false` |

```http
POST /termine
{ "summary": "Impfpass", "dtstart": "2026-12-20T15:00:00+01:00",
  "dtend": "2026-12-20T16:00:00+01:00", "location": "Hauptstr. 3" }
```

**Keine Anfahrt mitschicken.** Die `adresse` genügt — die App baut Anfahrt und Heimweg
selbst und rechnet die Fahrzeit. Von Hand angelegte Fahrten stünden doppelt da.

### 6.2 `PATCH /termine/{id}`

`{id}` ist die `id` aus 4.2. Nur die zu ändernden Felder schicken; erlaubt sind `titel`,
`beginn`, `ende`, `adresse`, `notiz`.

### 6.3 `DELETE /termine/{id}`

Ohne Körper. Die zugehörigen Fahrten löscht die App mit.

### 6.4 `PUT /schichten/{yyyy-mm-dd}`

```json
{ "schicht": "spaet" }
```

`{"schicht": null}` nimmt den Eintrag zurück; dann gilt für den Tag wieder der normale
Plan. Zulässige Werte siehe 4.4.

### 6.5 `POST /arbeit/{yyyy-mm-dd}`

Tatsächliche Zeiten melden. Gedacht für Geofence am Werkstor, NFC-Tag oder Schalter.
Gemeldete Zeiten gehen dem Plan vor.

```json
{ "beginn": "2026-12-12T05:52:00+01:00" }
```

Nur `beginn` oder nur `ende` ist erlaubt; der jeweils andere Wert bleibt stehen.
`{"zuruecksetzen": true}` wirft die gemeldeten Zeiten weg.

### 6.6 `POST /aufgaben/{id}/erledigt`

Ohne Körper.

---

## 7. Hinweise zur Integration

### 7.1 Coordinators

| Coordinator | Endpunkt | Takt |
|---|---|---|
| Status | `/status` | 60 s |
| Termine | `/termine` | 300 s |

Beides sind lokale Aufrufe und kosten nichts. `async_get_events` der Kalender-Entität
fragt mit eigenem `von`/`bis` direkt ab, wenn der Nutzer in der Kalenderansicht blättert.

### 7.2 Kalender-Entitäten

Zwei Stück, weil man beides braucht, aber nicht gleichzeitig:

| Entität | Quelle |
|---|---|
| `calendar.kalender_termine` | `/termine` |
| `calendar.kalender_vollstaendig` | `/termine?blockierungen=1` |

Abbildung auf `CalendarEvent`:

| CalendarEvent | Quelle |
|---|---|
| `summary` | `titel` |
| `start`, `end` | `beginn_iso`, `ende_iso` — bei `ganztags` als `date` |
| `location` | `adresse` |
| `description` | `notiz` |
| `uid` | `str(id)` |

Für das Schreiben `CalendarEntityFeature.CREATE_EVENT | DELETE_EVENT | UPDATE_EVENT`
setzen.

### 7.3 Die Wartezeit sichtbar machen

Das ist der Punkt, an dem eine naive Integration unbrauchbar wirkt: Nach
`async_create_event` ist der Termin noch nicht da, und der Nutzer sieht nichts passieren.

Empfehlung, beides:

1. Nach jedem Schreibvorgang den Termine-Coordinator sofort und noch einmal nach etwa
   60 Sekunden auffrischen.
2. `sensor.kalender_wartende_auftraege` aus `offene_auftraege` anlegen. Steht er auf `0`,
   ist alles durch.

Optimistisches Einfügen in die lokale Liste ist möglich, aber heikel: Die App vergibt die
`id`, und sie kann einen Termin verschieben, wenn er mit der Arbeitszeit kollidiert. Ein
optimistischer Eintrag wäre dann falsch. Besser ehrlich warten.

### 7.4 Vorgeschlagene Entitäten

| Entität | Quelle | Anmerkung |
|---|---|---|
| `sensor.kalender_naechster_termin` | `naechster.titel` | Attribute: Beginn, Adresse, Fahrzeit |
| `sensor.kalender_naechster_beginn` | `naechster.beginn_iso` | `device_class: timestamp` |
| `sensor.kalender_schicht` | `arbeit.titel` | |
| `sensor.kalender_dienstbeginn` | `arbeit.beginn_iso` | `timestamp`, Vorlauf enthalten |
| `sensor.kalender_dienstende` | `arbeit.ende_iso` | `timestamp` |
| `binary_sensor.kalender_arbeitet` | `beginn <= jetzt < ende` | |
| `sensor.kalender_aufgaben_offen` | `aufgaben_offen` | |
| `sensor.kalender_wartende_auftraege` | `offene_auftraege` | |
| `binary_sensor.kalender_handy_frisch` | `frisch` | `device_class: connectivity` |
| `sensor.kalender_schichtplan` | `/schichten` | Liste in den Attributen, nicht 28 Entitäten |

### 7.5 Vorgeschlagene Dienste

| Dienst | Abbildung |
|---|---|
| `schicht_setzen(tag, schicht)` | `PUT /schichten/{tag}` |
| `arbeit_melden(tag, beginn, ende)` | `POST /arbeit/{tag}` |
| `arbeit_zuruecksetzen(tag)` | `POST /arbeit/{tag}` mit `zuruecksetzen` |
| `aufgabe_erledigt(id)` | `POST /aufgaben/{id}/erledigt` |

### 7.6 Zustände und Fehler

| Lage | Erkennbar an | Verhalten |
|---|---|---|
| Add-on läuft nicht | Verbindungsfehler | Entitäten `unavailable` |
| Noch nie abgeglichen | `stand == 0` | Entitäten `unknown`, Hinweis im Log |
| Handy lange offline | `frisch == false` | Entitäten `unavailable`, weiter abfragen |
| Auftrag hängt | `offene_auftraege > 0` über Minuten | normal, solange das Handy schläft |
| Auftrag gescheitert | `gescheiterte_auftraege > 0` | Log-Warnung; Details über `/warteschlange` |

---

## 8. Fehlerantworten

| Code | Bedingung | Körper |
|---|---|---|
| `400` | Körper ist kein gültiges JSON oder kein Objekt | `{"fehler": "Körper ist kein gültiges JSON"}` |
| `400` | `{id}` ist keine Zahl | `{"fehler": "Ungültige Kennung"}` |
| `401` | Schlüssel fehlt oder stimmt nicht | `{"fehler": "Schlüssel fehlt oder stimmt nicht"}` |
| `404` | Pfad unbekannt | aiohttp-Standard |
| `405` | Methode am Pfad nicht erlaubt | aiohttp-Standard |

Ein unbekannter Termin bei `PATCH`/`DELETE` ergibt **keinen** Fehler: Der Auftrag wird
angelegt. Die App führt ihn nicht aus, quittiert ihn nicht, und nach zehn Zustellungen
gilt er als gescheitert.

---

## 9. Lebenslauf eines Auftrags

```
erzeugt ──▶ offen ──┬──▶ erledigt ──▶ (nach aufbewahrung_tage gelöscht)
                    │     (App hat quittiert)
                    │
                    └──▶ gescheitert ──▶ (nach aufbewahrung_tage gelöscht)
                          (10 Zustellungen ohne Quittung)
```

- `versuche` zählt bei **jeder** Auslieferung über `/sync` hoch, auch wenn das Handy
  danach abstürzt.
- `/warteschlange` und `/status` zählen **nicht** mit.
- Die Reihenfolge ist `erstellt` aufsteigend; die App arbeitet sie in dieser Reihenfolge ab.
- Aufträge sind **nicht** idempotent: Zweimal `termin_anlegen` ergibt zwei Termine. Die
  Quittung verhindert das im Normalfall.

---

## 10. Der Abgleich der App — `POST /sync`

Für die Integration nicht relevant, aber zum Verständnis des Ganzen.

**Anfrage** (von der App):

```json
{
  "stand": 1765551000000,
  "stand_iso": "2026-12-12T16:10:00+01:00",
  "app": "2026.12.12",
  "von": 1764946800000,
  "bis": 1770736800000,
  "termine": [ … ],
  "schichten": [ … ],
  "aufgaben": [ … ],
  "vorlauf": 20,
  "naechster_id": 42,
  "erledigt": ["a1b2c3…", "d4e5f6…"]
}
```

**Antwort:**

```json
{
  "ok": true,
  "empfangen": 1765551000123,
  "auftraege": [ { "auftrag_id": "…", "art": "termin_anlegen", "…" } ]
}
```

Ablauf im Add-on:

1. `erledigt` abarbeiten: diese Aufträge als erledigt markieren.
2. Den Stand **vollständig ersetzen** — kein Zusammenführen, kein Vergleichen.
3. Alte Aufträge aufräumen.
4. Offene Aufträge zurückgeben und deren `versuche` hochzählen.

Die App führt die Aufträge aus und schickt danach **sofort einen zweiten `/sync`** mit dem
neuen Stand und den Quittungen. Ein Auftrag ist also typischerweise innerhalb einer
Sekunde nach seiner Zustellung erledigt — die Wartezeit entsteht davor, beim Warten auf
den nächsten Abgleich.

---

## 11. Grenzen

- Das übertragene Fenster ist **7 Tage zurück bis 60 Tage voraus**. Davor und danach hat
  das Add-on nichts. Wer weiter blättert, sieht eine leere Kalenderansicht, keinen Fehler.
- Aufgaben kommen nur für **heute**.
- Es gibt **einen** Stand, nicht mehrere Geräte. Zwei Handys, die beide abgleichen, würden
  sich gegenseitig überschreiben.
- Wiederkehrende Termine werden als **einzelne** Einträge übertragen; eine Serie als
  solche kennt die Schnittstelle nicht. `RRULE` aus Home Assistant wird ignoriert.
- Keine Verschlüsselung, keine Nutzerverwaltung — ein Schlüssel für alle.
- Zeitzone ist die des Handys; `*_iso` trägt den passenden Versatz.
