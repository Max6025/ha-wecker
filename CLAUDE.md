# HA Wecker – Hinweise fuer die Arbeit am Repo

Drei Teile, eine Integration: `custom_components/ha_wecker` (Home Assistant),
`app/` (Android-Wecker-App), `firmware/signalsaeule/` (Arduino UNO R4 WiFi an
einer Rittal-Signalsaeule). Die Relaisbox (ESP32-S3) ist am 14.11.2026 ganz
entfernt worden - Integration, Firmware, Blueprint und Tests. Seit 2.5.0
(17.11.2026) haengt als drittes Geraet die **Garage** dran: der Garagen-ESP des
Peugeot 206 (`garage.py`); seine Firmware liegt nicht hier, sondern im Repo
`van206` unter `firmware/ls` (Max6025/van206).
Die README beschreibt alles fuer Nutzer; hier stehen nur die Fallstricke.

## Regeln

- **Oberflaeche der App ist das Mockup.** `app/app/src/main/assets/ui/` (style.css,
  bilder.js 1:1 aus dem Artefakt „Hora Wecker", app.js/app.html/ring.html mit
  Bruecke `window.Android`). Keine XML-Layouts mehr anlegen; Aenderungen am
  Aussehen passieren dort. Safe-Area kommt von Android als `--sat/--sab/...`.
  Textauswahl ist absichtlich aus (sonst dreht ein langes Druecken das Zeitrad).
  Vorschau am Rechner: `python3 -m http.server 8765` im ui-Ordner.
- **Auftakt beim Oeffnen:** `assets/ui/intro.css` + Block `#intro` in app.html
  (Logo MAX6025 geometrisch nachgebaut, Zeichen einzeln als Pfade). Laeuft erst
  nach dem ersten gezeichneten Bild los (Klasse `.los` per doppeltem
  requestAnimationFrame) und raeumt sich selbst weg. Kein `<use>` fuer die
  Pfade: Chrome zeichnete die Linienzuege von 2 und 5 dann gefuellt. Hauptseite
  hat `StartTheme` (schwarz, System-Startbild ohne Symbol). Im Emulator bleibt
  der Kaltstart 5 s schwarz (Software-Grafik); zum Ansehen die Seite im warmen
  Prozess neu aufbauen lassen: `adb shell cmd uimode night yes|no`.
- **Kein MQTT, kein Hintergrunddienst in der App.** Die App meldet sich per
  Webhook, wenn sich etwas aendert, sonst nichts. Einen lokalen Server gab es
  bis 1.4; er ist bewusst entfernt und kommt nicht zurueck.
- **Geheimnisse bleiben draussen.** Die WLAN-Zugangsdaten der Saeule stehen in
  `firmware/signalsaeule/signalsaeule/arduino_secrets.h` und sind in
  `.gitignore`. Webhook-IDs einer echten HA-Instanz nie in Beispiele schreiben,
  Platzhalter `DEINE_WEBHOOK_ID` verwenden.
- **Signalsaeule-Pins:** MOSFET-Module, aktiv **HIGH**. D2 = H5 Blitz-Warnleuchte
  (1-Kanal-Modul K1), D3-D6 = H1 gruen, H2 orange, H3 rot, H4 Hinweis
  (K2 IN1-IN4), D7 = Tongeber (1-Kanal-Relais K3, seit 16.11.2026), wie im
  Stromlaufplan SIG-R4-E. Die Nummern 1-4 (Stufen), 5 (Warnleuchte) und 6
  (Ton) in `/api/state` nie umsortieren, die HA-Entitaeten haengen daran -
  eine geaenderte Verdrahtung nur ueber den Pin in `LEUCHTEN` richten.
  Stromlaufplan: `SIG-R4-E`. Die Klemmenbelegung an der Saeule steht in der
  README (Abschnitt 6) und im Kopf des Sketches.
- **Saeule: ein Ausgang hat eine Rolle**, nicht ein `bool warn`. `R_STUFE`
  folgt dem Status, `R_WARN` ist die Blitzleuchte, `R_TON` der Tongeber; die
  Kennung steht als `rolle` in `/api/state` und die Integration filtert
  danach (`coordinator.leuchten(ROLLE_TON)`). Ein Ausgang ohne gemeldete
  Rolle gilt als Stufe, damit eine aeltere Firmware nicht alle Schalter
  verliert.
- **Saeule: der Tongeber bleibt still, wo er nur kann.** Kein Status, kein
  Testmodus (`testStellen` setzt ihn ausdruecklich aus) und kein Startablauf
  nehmen ihn mit, und er liegt **nicht** im Flash-Gedaechtnis: nach einem
  Stromausfall ist er aus. Die Saeule bekommt um 4:45 Strom - ein gemerkter
  Ton wuerde beim Booten das halbe Haus wecken. In `sollAn()` steht er
  deshalb **vor** `if (testAn) return true;`.
- **Die Nummer eines Ausgangs nicht hartkodieren.** `async_rolle_schalten`
  sucht sie ueber `nummer_fuer(rolle)`; fehlt der Ausgang (aeltere Firmware
  ohne Tongeber), gibt es einen Fehler im Protokoll statt eines Schaltbefehls
  an eine geratene Nummer. Vorher stand im Ablauf `async_schalten(5, ...)`.
  Dasselbe gilt fuer die Farbe: die Saeule meldet seit 1.3.0 bei jedem
  Ausgang `farbe` (`gruen`, `orange`, `rot`, `hinweis`, `warn`, `ton`), und
  `nummer_farbe("rot")` fragt danach. Wer eine bestimmte Farbe braucht - die
  Garagenampel tut das -, fragt nach der Farbe, nie nach Nummer drei.
- **Der kurze Hinweiston kommt aus der Saeule, nicht aus Home Assistant.**
  `POST /api/piep` (1.3.0) gibt die Folge selbst, nicht zwei Schaltbefehle
  mit einer Pause dazwischen: so ist der Ton wirklich kurz, auch wenn das Netz
  gerade langsam ist. Die Folge laeuft im Zeitgeber, nicht in `loop()` - die
  steht beim Ausliefern einer Seite ueber eine Sekunde, und dann waere aus dem
  Piep ein Ton geworden. `piepAn` teilt sich den Ausgang mit `tonAn`
  (`setzen(IDX_TON, tonAn || piepAn)`), steht aber **nicht** im JSON: ein
  Piep ist kein Zustand. Der stille Start und `/api/alarm/stop` raeumen eine
  laufende Folge ab.
- **Die Laenge eines Tons nicht raten, sondern einstellbar machen.** Am
  17.11. ging das dreimal schief: 70 ms waren nicht zu hoeren, 200 ms „viel
  viel zu kurz", ein geratener Rhythmus war der falsche - jedes Mal ein
  Flash-Zyklus und eine Rueckfrage. Seit 1.5.0 nimmt `/api/piep` darum ein
  freies `muster=400,500,800`: Dauern in ms, abwechselnd Ton und Pause, die
  erste Zahl ist ein Ton. Damit laesst sich jeder Rhythmus am laufenden Geraet
  vorspielen, und erst der bestaetigte wird als `PIEP_MUSTER` eingebaut. Die
  Integration ruft `/api/piep` **ohne** Angabe - gehoert wird der Ton am
  Geraet, also steht das Muster dort und nicht in Python.
- **Kommt nie ein Beenden, raeumt das Sicherheitsnetz auf.** `_fertig()`
  erkennt am noch leeren `beendet_um`, dass der Weckruf-Teil ohne Beenden
  ausgelaufen ist, und ruft `_aufraeumen()` (Ton aus, Saeule auf Ruhe, Licht
  aus). Ohne das piepte der Tongeber die vollen `ABLAUF_MAX_S`.
- **Saeule: die Ausgaenge stellt der Zeitgeber, nicht `loop()`.** Ein GPT
  laeuft mit 100 Hz und ruft `lampenStellen()` aus der Unterbrechung. Grund:
  jede Socket-Operation geht beim R4 WiFi ueber den ESP32-S3, eine Anfrage
  haelt `loop()` ~200 ms auf, eine ganze Seite ueber eine Sekunde - das war
  das Ruckeln. In der Unterbrechung nie Strings, Matrix oder Netz anfassen;
  `alarmWarnPflegen()` und `matrixSpiegeln()` bleiben in der Schleife.
  `takt_max_us` in `/api/state` misst das nach (Soll 10 000).
- **Saeule: Antworten in einem Stueck schreiben.** Jedes einzelne `print` auf
  einen WiFiClient ist eine eigene Uebertragung an den ESP32-S3. Kopf und
  Rumpf werden darum erst zusammengebaut und mit einem `write` geschickt, die
  Seite in Happen von 1460 Byte.
- **Saeule: das Bild eines Status ist eine Maske, keine einzelne Lampe.**
  `ruheMaske()` sagt, was in der Ruhephase steht (Blinker: alle vier,
  Kreuzwechsel: orange+Hinweis), `sollMaske()` was Home Assistant als "an"
  sieht. Der Abbau raeumt nur, was nicht in `ruheMaske` steht - beim Blinker
  also nichts. Steht beim Wechsel schon die ganze Saeule (`ruheMaske` des
  alten Status ist 0b1111), faellt der Aufbau weg und es wird nur kurz
  gehalten (`mitAufbau`), sonst sieht es aus wie ein Stolperer.
- **Saeule: Stufe 4 ("Hinweis") ist orange**, nicht klar - im Dashboard
  entsprechend gezeichnet.
- **Saeule: der Blinktakt zaehlt ab dem Einrasten**, nicht ab `millis()` null
  (`blinkAb`, in `statusSetzen` gesetzt). Sonst ist der erste Impuls
  angeschnitten und beim Alarm faellt Rot im Einrastmoment aus, statt aus der
  Ruhephase weiterzuleuchten. Gleiches gilt fuer den Testmodus (`testSeit`).
- **Saeule: die Phasen der Ansage haengen allein an der Zeit.** Frueher endete
  die Ruhephase erst, wenn die Schleife `wechselAktiv` loeschte - bei einer
  blockierten Schleife stand die Moduslampe sekundenlang zu lange still.
  `eingerastet()` rechnet das aus `statusSeit` aus.
- **Saeule: Animationen nie behaupten, immer messen.** `POST /api/spur?an=1`,
  Vorgang ausloesen, `GET /api/spur` - jede Pegelaenderung mit Zeitstempel im
  10-ms-Takt. Eine HTTP-Abfrage dauert laenger als ein Blinkimpuls, mit
  Pollen laesst sich gar nichts pruefen.
- **Saeule: `an` und `live` sind zwei Dinge.** `an` ist der logische Zustand
  (bleibt stehen, waehrend die Leuchte blinkt), `live` der Pegel im Augenblick.
  HA nimmt `an`, das Dashboard `live`. Der Ereignisstrom pusht nur bei
  Aenderung der logischen Lage - sonst flattert HA im Sekundentakt.
- **Saeule: Typen vor die erste Funktion.** `arduino-cli` setzt seine erzeugten
  Prototypen vor die erste Funktionsdefinition im .ino. Stehen `enum Status`,
  `struct Leuchte` & Co. weiter unten, bricht der Build mit "'Status' was not
  declared in this scope" ab. Darum stehen alle Typen ganz oben.
- **Saeule: die Warnleuchte gehoert im Alarm dem Alarm.** Sie geht erst an,
  wenn `wechselAktiv` abgelaufen ist (Ansage *und* Ruhephase durch), also
  genau wenn Rot und Hinweis im Wechsel blinken - nicht waehrend der Ansage.
  `warnVomAlarm` merkt sich das, `warnVorAlarm` den Stand davor; beim
  Verlassen wird der wiederhergestellt. Von Hand schalten setzt
  `warnVomAlarm = false` und nimmt sie dem Alarm ab. Ins Gedaechtnis kommt
  immer der Handstand, nie der vom Alarm erzwungene.
- **Saeule: keine USB-Erkennung, nicht nochmal versuchen.** Am 14.11. auf dem
  Geraet gemessen: `R_USB_FS0->INTSTS0` liest aus dem Sketch 0 (also auch
  `VBSTS` und `DVSQ`), selbst nachdem man `USBMC_b.VDCEN = 1` setzt - der Core
  laesst das hinter `VUSB_LDO_ENABLE` aus, aber das allein ist nicht der Grund.
  `(bool)Serial` (`tud_cdc_connected()`) bleibt dauerhaft true, auch ohne
  offenen Port. Darum gibt es in `/api/state` kein `usb` mehr.
- **Eine unbekannte Uhrzeit darf nicht dauerhaft still bedeuten.** Der
  schwerste Fehler nach dem Serverstart: `zeitHolen()` lief **einmal**,
  direkt nach `wlanVerbinden()`. Liefert `WiFi.getTime()` da noch nichts -
  der Koprozessor holt seine NTP-Zeit erst Sekunden nach dem Verbinden -,
  bleibt `zeitStunde` auf -1, `nachtruhe()` sagt still, und die Phase ist
  durch: die Saeule stand am 20.11.2026 um halb sechs am Abend auf
  "manuell", stockdunkel, mit `"nachtruhe": true` im JSON. Max hat es
  gemerkt, nicht die Technik. Seit 1.14.0 drei Dinge: `zeitHolen()` wird
  sechsmal mit 1,5 s Abstand versucht; **jede Antwort von Home Assistant
  liefert die Zeit im `Date:`-Kopf** (`zeitAusDate()` in `haSchritt`, zweite
  Quelle im eigenen Netz, unabhaengig von NTP); und `nachholenPruefen()`
  holt die Vorfuehrung nach, sobald die Zeit doch kommt - aber nur solange
  `unberuehrt` gilt (jeder POST loescht es) und es dann wirklich nicht
  Nachtruhe ist. Nie wieder einen Dauerzustand an einen einzigen Versuch
  haengen, eine Zeit zu bekommen.
- **Der stille Start gilt nur zwischen 3 und 7 Uhr** (1.13.0, Max am
  18.11.2026). Ausserhalb fuehrt die Saeule beim Einschalten normal vor und
  steht danach auf **Auto** - das ist der Zustand, in dem Weckablauf und
  Betriebsart sie erwarten. Die Uhrzeit kommt per NTP (`WiFi.getTime()`,
  MEZ/MESZ selbst gerechnet). Ohne Zeit gilt **still**: lieber einmal zu oft
  dunkel als einmal um Viertel vor fuenf hell. Darum entscheidet die Phase
  `PH_WLAN` erst nach `wlanVerbinden()` und `zeitHolen()`, ob `PH_VORFUEHREN`
  kommt - vorher bleibt alles aus.
- **Saeule: stiller Start, und darum kein Gedaechtnis mehr.** Seit 1.2.0
  kommt die Saeule dunkel hoch: keine Startanimation, keine Matrix, Betriebsart
  manuell, alle Ausgaenge aus. Grund ist die Steckdose, die um 4:45 angeht -
  bis der Vorlauf kommt, darf in einem Schlafzimmer nichts leuchten. Damit war
  das Flash-Gedaechtnis (`Preferences`, Status/Modus/Warnleuchte) nicht nur
  nutzlos, es beschrieb den Daten-Flash umsonst; es ist ganz raus, samt
  `geaendert`/`merkenBald`. `START_ANIMATION = true` dreht die Animation
  zurueck. Dass die Saeule auf Befehl wieder aufwacht, ist am Geraet geprueft:
  `POST /api/status?status=hinweis` stellt auf Auto und leuchtet.
- **Der Tongeber steht nicht im Standardablauf.** Max will ihn als eigenen
  Knopf, nicht am Weckruf (16.11.2026). Die Moeglichkeit bleibt
  (`"ton": true` in einem Schritt), und dann raeumt der Ablauf ihn beim
  Schlummern und im Sicherheitsnetz auch wieder ab - aber nur, wenn er ihn
  selbst angestellt hat (`_ton_von_uns`). Sonst schaltete ein Weckruf den von
  Hand gedrueckten Knopf aus.
- **Die Betriebsart „Ampel" gibt es nur in Home Assistant** (`ampel.py`, seit
  17.11.2026). Die Saeule kennt die Garage nicht; am Geraet steht sie dabei
  auf `manuell` und die Stufen werden einzeln gestellt - ein stehendes Bild,
  keine Choreografie. Nicht ueber den Status gehen: `stoerung` waere rot,
  liesse aber die Hinweisleuchte mitblinken, und eine Ampel soll ruhig sein.
  Vier Dinge beenden sie: ein anderer Platz im Schalter, ein Status oder eine
  **Stufe** von Hand (Warnleuchte und Tongeber nicht - die gehoeren zu keinem
  Bild), der Knopf „Alles aus" und jeder Neustart. „Alles aus" gehoert dazu,
  weil sonst das naechste Wort aus der Garage die Saeule gleich wieder
  anschaltete und der Knopf wirkungslos waere.
- **Der Ampelmodus endet, sobald die Saeule nicht mehr antwortet** - und wird
  nicht gemerkt (kein `RestoreEntity`, kein Store). Beides zielt auf dasselbe:
  die Saeule geht abends um 21 Uhr vom Netz und kommt um 4:55 still wieder
  hoch. Wuerde der Ampelmodus das ueberdauern, schriebe er sein Bild einfach
  weiter und sie stuende auf Rot, lange bevor der Wecker klingelt - genau das,
  was der stille Start verhindern soll. Darum haengt `_saeule_gemeldet` am
  Saeulen-Coordinator und beendet die Betriebsart bei
  `not last_update_success`. Lieber einmal zu oft aus: ein Griff an den
  Schalter stellt sie wieder an, ein rotes Zimmer um Viertel vor fuenf nicht.
- **Der Weckruf hat Vorrang vor der Ampel.** `_saeule()` ruft
  `ampel.pausieren()`, sobald ein Schritt die Saeule anfasst; `_fertig()` und
  `async_abbrechen()` geben sie mit `_ampel_weiter()` wieder frei, und dann
  zieht sie ihr Bild nach (`_bild = None`, weil der Ablauf die Saeule
  umgestellt hat). Nicht an `laeuft` haengen: das ist auch wahr, waehrend nur
  der Vorlauf steht, und dann waere die Ampel den ganzen Tag stumm.
- **Die Saeule meldet sich selbst in Home Assistant an** (1.12.0, wie der
  Garagen-ESP). Drei Fallen, alle am Geraet gemessen: drei einzelne
  Verbindungen hintereinander scheitern beim dritten Mal (Socket wird nicht
  schnell genug frei) - also keep-alive ueber eine Verbindung; `connected()`
  meldet schon „zu", waehrend Daten unterwegs sind - also am Stueck lesen und
  danach an `\r\n\r\n` trennen; und der Einrichtungsablauf fragt die Saeule ab,
  waehrend sie auf seine Antwort wartet - also die Wartezeit mit
  `httpBedienen()` fuellen (`warten()`), sonst laeuft genau diese Anfrage auf.
  `anmeldungLaeuft` schuetzt dabei vor Rekursion.
- **Die Server MUESSEN starten, sobald das WLAN steht - egal wann.** Der
  schwerste Fehler dieses Projekts: `wlanVerbinden()` startete `server` und
  `sseServer` nur, wenn die Verbindung in seinen zehn Wartesekunden zustande
  kam, und kehrte bei bestehender Verbindung oben gleich um. Kam die
  Verbindung kurz nach dem Warten von selbst, lief die Saeule mit IP, aber
  ohne Server - stumm, bis zum Stromausfall. Am 18.11. lief der Weckruf
  deshalb ohne Saeule. Seit 1.8.0 zieht `serverSicherstellen()` das aus der
  Schleife nach. Nie wieder einen Serverstart an den Erfolg eines einzelnen
  Verbindungsversuchs haengen.
- **Nie Speicher anfordern, waehrend die Unterbrechungen gesperrt sind.**
  `/api/stufen` rief `argWert()` viermal innerhalb von `noInterrupts()` - und
  jeder Aufruf baut drei Arduino-`String`s auf dem Heap. Der 100-Hz-Zeitgeber
  faellt dabei aus, und malloc mit gesperrten Unterbrechungen kann haengen.
  Seit 1.9.0 liest der Endpunkt alle Werte erst in ein `bool[STUFEN]` und
  sperrt dann nur fuer vier Zuweisungen. So gehoert es ueberall gemacht.
- **Das Blinken je Stufe ist am 18.11. heraus** (Max: die Saeule startete
  zeitweise nicht mehr, erst muss das sitzen). Die Betriebsart „Ampel" zeigt
  Stoerungen seither ohne Blinken - Farbe plus Hinweisleuchte. Auf Zuruf kann
  es zurueck; es war nicht die Fehlerursache.
- **Das Stufenbild gleichzeitig setzen, nicht Stufe fuer Stufe.** Mit vier
  einzelnen `/api/relais`-Anfragen steht die Saeule entweder 570 ms dunkel
  (erst aus, dann an) oder es brennen kurz drei Farben (erst an, dann aus) -
  beides am Geraet gemessen. Fuer eine Ampel ist beides nichts, darum
  `/api/stufen`.
- **Beim Startverhalten nichts behaupten, was nicht gemessen ist.**
  `scratchpad/starttest.sh` faehrt acht Neustarts und prueft jedes Mal
  Erreichbarkeit, Fassung und ob sie still hochkam. Nach jeder
  Firmware-Aenderung neu fahren - der Nachweis gilt nur fuer die Fassung, mit
  der er gefahren wurde.
- **Die Ampel schaltet deutsch: gruen -> gelb -> rot, rot -> rot+gelb ->
  gruen.** Nicht nur bei der Eroeffnung, sondern bei jedem Wechsel
  (`uebergang()`); Rot und Gelb zugleich ist das Kennzeichen der deutschen
  Ampel. Zeiten nach RiLSA fuer 50 km/h: Gelb 3 s, Rot-Gelb 1 s. Zu einer
  Stoerung und aus einer heraus wird nicht ueberblendet - es gibt keine Phase,
  die dazu passt, und eine Stoerung soll sofort zu sehen sein.
- **Phasenfolgen laufen nebenher, nicht im Dienstruf.** Sekundenlang einen
  `select.select_option` haengen zu lassen geht nicht, darum eine Task
  (`_folge_fahren`). Waehrend sie laeuft (`schaltet`) schreibt der Ampelmodus
  kein Bild - sonst funkte ein Wort aus der Garage mitten hinein; am Ende
  zieht die Folge selbst nach. Der Weckablauf bricht sie ab (`pausieren`).
  Im Test die Zeiten verkuerzen (Fixture `schnelle_phasen`), sonst dauert
  jeder Ampeltest ueber zehn Sekunden.
- **Was der Ampelmodus aendert, muss er selbst melden.** `melden()` ruft
  `async_update_listeners()` am Saeulen-Coordinator. Ohne das stand der
  Schalter auf dem Stand vom Augenblick des Dienstrufs - ein Fehler, der
  danach auffiel (die Eroeffnung und jedes Wort aus der Garage passieren
  ausserhalb eines Dienstrufs).
- **Das Blinken macht die Saeule, nicht Home Assistant.** Seit 1.6.0 nimmt
  `POST /api/relais/<nr>?an=1&blinken=1000` eine Periode in ms (halb an, halb
  aus) - nur fuer die Stufen und nur in „manuell", denn „auto" hat seine
  eigenen Bilder. Gebraucht wird es fuer die gestoerte Garagenampel: gelb
  blinkt mit einem Hertz wie an einer Kreuzung, die Hinweisleuchte sehr
  schnell dazu. Ueber HTTP im Sekundentakt zu schalten waere ein Zufallstakt.
  `blinkenLoeschen()` raeumt es beim Wechsel auf Auto, bei einem Status, bei
  „Alles aus" und beim stillen Start ab.
- **Die Ampel bleibt still.** Kein Ton und keine Warnleuchte im Bild, auch
  nicht bei der Stoerung (Max, 17.11.2026). Der Tongeber kommt genau einmal
  beim Umschalten auf die Betriebsart.
- **Die Betriebsart „Ampel" folgt dem Stellplatz, nicht der Lampe des ESP.**
  Das Feld `ampel` in dessen `/api/state` gehoert zur Lampe in der Garage und
  geht auf `aus`, sobald das Tor zu ist und das Auto nicht mehr zu hoeren ist -
  dann steht der 206 immer noch drin. Am 17.11. blieb die Saeule darum dunkel,
  obwohl das Auto drinstand und die Lichtschranke durchtrennt war. Die
  Betriebsart urteilt jetzt selbst, aus `auto_drin` und `strom`
  (`Ampelmodus.lage`); `ampel` steht nur noch als Attribut daneben. Weiss der
  ESP nichts ueber den Platz, blinkt es gelb - nie faelschlich gruen. Und es
  gibt kein Bild fuer „nichts leuchtet": eine dunkle Statusanzeige sagt nichts.
- **Die zwei Stoerungen der Ampel nicht zusammenwerfen.** `kein_strom` heisst:
  der ESP lebt und `strom` ist falsch, der Lichtschranke fehlen die 24 V - gelb blinkt
  mit einem Hertz, Hinweisleuchte sehr schnell dazu. Antwortet er gar nicht,
  fehlen ihm selbst die 5 V, und dann steht nicht einmal fest, dass die Garage
  ueberwacht wird: rot blinkt, allein, im Takt der gelben und ohne
  Hinweisleuchte (Max, 17.11.2026). Erst waren beide Faelle gleich gebaut,
  das war falsch.
- **Blinken und Ampelbilder gelten nur im Ampelmodus.** Ausserhalb bleibt die
  Saeule, wie sie war: `LeuchteSwitch` gibt kein `blinken` mit, und in „auto"
  wirkt es ohnehin nicht.
- **Nach einem Reload der Garage muss der Listener nachgezogen werden.** Der
  Ampelmodus haengt mit `async_add_listener` am Garagen-Coordinator; wird der
  Eintrag neu geladen, ist der ein neues Objekt, und die Saeule bliebe auf dem
  letzten Bild stehen. Darum ruft `_setup_garage` am Ende
  `ampel.async_garage_neu()` bei jeder Saeule. Am 17.11. beim Pruefen am Geraet
  aufgefallen.
- **Der Ampelmodus schreibt nur bei Aenderung.** `_bild` haelt, was zuletzt
  gestellt wurde; meldet die Garage denselben Wert noch einmal (sie schiebt
  jede Kleinigkeit ueber den Ereignisstrom), geht kein Befehl ans Geraet.
- **Eine geaenderte Weckzeit muss den Vorlauf nachziehen.** Stand der Vorlauf
  schon, blieb `laeuft` gesetzt und `_wecker_geaendert` plante nicht neu: am
  16.11. stellte Max abends 05:00 auf 04:50 um, der Stromplan zog mit (die
  Dose ging um 04:45 an), der Ablauf nicht. Um 04:50 klingelte es, die alten
  Timer auf 04:59 wurden abgeraeumt, und Hinweis und die 5 % Licht fielen
  ganz aus. Jetzt wird neu geplant, sobald `naechster != nullpunkt` - aber
  nur solange nichts klingelt und kein Nachlauf laeuft.
- **Weckablauf haengt am Wecker, nicht an einem Leuchtmittel** (`ablauf.py`).
  Vorher stand er in `lampe.py` und wurde nur in `_setup_relais` angelegt: ohne
  Relaisbox lief gar nichts, und die Hauptlicht-Option steckte in deren
  Optionsdialog. Der Ablauf greift ueber `hass.data[DOMAIN]` auf Geraete aus
  anderen Eintraegen zu (die Saeule), das ist Absicht.
- **Ein Schritt haengt am Weckruf, am Beenden oder am Schlummern** (`ab`:
  "weckruf", "ende", "schlummern"). Die Teile werden getrennt geplant; ein
  neuer Lauf raeumt die Timer des alten ab. Der Nachlauf faengt genau dann an,
  wenn die App "ringing" auf false setzt - nicht nach Uhrzeit. Der Probelauf
  simuliert das Beenden nach 30 s, sonst liefe die zweite Haelfte nie an.
- **Schlummern ist ein eigener Teil des Ablaufs**, kein hartkodiertes
  Aufraeumen (bis 2.3.0 war es `_schlummern()`). Im Standardablauf: Saeule auf
  Ruhe, Licht auf 5 %, und nach 1140 s (19 min) Licht aus - Max' Vorgabe vom
  16.11., nachdem "ganz aus" eine Stunde vorher noch richtig schien. Mit zwei
  Minuten Schlummerzeit klingelt es vorher wieder, dann raeumt der
  Weckruf-Teil die Schlummer-Timer ab. `AB_SPAETER` fasst "ende" und
  "schlummern" zusammen: beide waehlen den Block ueber den alten Nullpunkt
  und enden mit ihrem letzten Schritt, statt auf `ABLAUF_MAX_S` zu warten.
  `_letzte_art` haelt fest, welcher Teil lief - sonst meldete `_fertig()`
  nach jedem Schlummern faelschlich das Sicherheitsnetz.
- **Das Ablauffeld im Optionsdialog nie mit dem Standardablauf
  vorausfuellen.** Genau das war am 14.11. die Ursache, warum der Nachlauf bei
  Max nicht lief: er hatte den Dialog geoeffnet und gespeichert, damit lag der
  damalige Standard fest in den Optionen und spaetere Verbesserungen kamen nie
  an. Leeres Feld heisst "nimm den aktuellen Standard".
- **Beim Schlummern aufraeumen.** Die Schritte des Weckrufs sind durch, der
  Nachlauf gilt noch nicht - ohne `_schlummern()` bliebe die Saeule im Alarm
  und das Licht an, bis es wieder klingelt.
- **Jeder Lauf braucht ein Ende.** Nach dem letzten Schritt setzt `_fertig()`
  `laeuft` und `probelauf` zurueck und plant gleich den naechsten Vorlauf.
  Ohne das blieb `laeuft` stehen: kein Vorlauf mehr, und waehrend `probelauf`
  stand, wurden echte Weckrufe stillschweigend ignoriert. `_fertig()` raeumt
  bewusst keine Timer ab - werden mehrere Zeitpunkte gleichzeitig faellig, ist
  die Reihenfolge nicht garantiert und der letzte Schritt fiele aus.
  Kommt nie ein Beenden (App stumm), greift `ABLAUF_MAX_S`.
- **Die naechste Weckzeit wird selbst gerechnet**, aus `hour`, `minute`,
  `days_mask` und `skip_next` der App-Nutzlast (`_termin_rechnen`).
  `next_trigger` ist nur Rueckfallebene: die App meldet sich nur bei
  Aenderungen, der Zeitstempel kann von gestern sein - daran scheiterte der
  Vorlauf.
- **Jeder Schritt kommt ins Protokoll**, auch der gescheiterte. Vorher wurden
  Fehler beim Lichtbefehl gefangen und nur geloggt; von aussen sah es aus, als
  passiere nichts. Das Protokoll haengt als Attribut am Schalter.
- **Kein festes Zeitfenster mehr.** Frueher entschied `_hauptlicht_erlaubt()`
  nach einem Fenster (Vorgabe 3-10 Uhr), ob das Hauptlicht ueberhaupt
  mitspielt; ausserhalb wurden die Lichtschritte gar nicht erst eingeplant.
  Jetzt bestimmen die Zeitbloecke der Ablaufdatei, welcher Ablauf gilt.
- **Kann eine Leuchte kein `transition`**, wird der Dienst ohne wiederholt,
  statt den Schritt verfallen zu lassen.
- **Der Strom der Saeule ist kein Ablaufschritt** (`strom.py`). Die Steckdose
  soll fuenf Minuten vor dem Weckruf an und erst abends wieder aus - ein
  Schritt im Weckablauf ginge nicht, dessen Lauf endet nach `ABLAUF_MAX_S`.
  Eigene Einheit, eigene Timer, aber dieselbe Weckzeit
  (`ablauf.naechste_weckzeit`) und dasselbe Protokoll.
- **Nie nachtraeglich ausschalten.** War Home Assistant um 21 Uhr aus, bleibt
  die Steckdose an. Eine zu lange angeschaltete Dose kostet nichts, eine zur
  falschen Zeit ausgeschaltete nimmt der Saeule mitten im Betrieb den Strom.
  Einschalten wird dagegen nachgeholt - aber nur einmal je An-Phase
  (`_phase_gesehen`), sonst dreht jede Meldung der App eine von Hand
  ausgeschaltete Dose wieder an.
- **`hass.async_create_task` startet die Aufgabe sofort** und laesst sie bis
  zum ersten echten Warten durchlaufen. Als `strom._schalten` am Ende neu
  plante, lief das synchron in die Planung zurueck - einmal im Kreis je
  Schaltvorgang, bis der Stapel voll war. Planen darf nur der Timer-Rueckruf.
- **Der Stromplan muss selbst melden.** Weckablauf und Stromplan haengen am
  selben Signal (`SIGNAL_WECKER_ALLE`), der Ablauf ist zuerst angemeldet und
  schreibt den Schalterzustand - ohne eigenes `_melden()` stehen die
  Zeitpunkte im Attribut `strom` noch auf dem Stand von vorher.
- **Dienstaufrufe auf `switch` im Test nicht mit `async_mock_service` fangen.**
  Die Integration richtet die Plattform `switch` selbst ein, deren echter
  Dienst ueberschreibt den Mock und die Aufrufe landen nirgends. Stattdessen
  `EVENT_CALL_SERVICE` am Bus mitschneiden (`_schaltrufe` in den Tests).
- **Weckruf:** In `RingActivity` nie `requestDismissKeyguard` (bei PIN-Sperre
  liegt sonst die PIN-Eingabe ueber der Weckruf-Seite). Im Empfaenger nur PARTIAL_WAKE_LOCK. Schaltet man den Bildschirm
  vorher selbst ein, zeigt Android (ohne Sperre) statt der Weckruf-Seite nur den
  Hinweis oben. Bei eingeschaltetem, entsperrtem Handy kommt die Seite nur ueber
  den direkten startActivity aus `RingService`, und den laesst Android nur mit
  SYSTEM_ALERT_WINDOW („Ueber anderen Apps anzeigen", Zeile `overlay`) durch;
  ohne diese Freigabe bleibt es beim Hinweis oben (`RingState.seiteOffen`
  stoppt die Wiederholungen). Vorwarnung: Kanal `hawecker_prewarn_v3` mit IMPORTANCE_LOW (nie Ton;
  Live-Benachrichtigungen verlangen laut Google-Doku nur "nicht IMPORTANCE_MIN";
  mit DEFAULT klingelte Samsung trotz setSound(null)), wird sofort gezeigt, wenn der Weckruf
  naeher ist als die Vorwarnzeit. Den Live-Balken oben macht `VorwarnService`
  (Vordergrunddienst specialUse, nur in den Minuten vor dem Weckruf, Takt 20 s)
  mit `NotificationCompat.ProgressStyle` wie in der Kalender-App - braucht
  compileSdk 36, androidx.core 1.17 und AGP >= 8.9.1 (siehe Verlauf.kt).
- **Garage: der Schritt `garage` im Config-Flow ist eine Schnittstelle, kein
  Formular.** Der Garagen-ESP ruft ihn selbst ueber REST auf (`POST
  /api/config/config_entries/flow` mit `handler: ha_wecker`, dann
  `next_step_id: garage`, dann `name` und `host`). Feldnamen, Schrittname und
  das `updates={CONF_HOST: host}` beim Abbruch `already_configured` (so zieht
  eine neue IP nach) duerfen sich nicht aendern, ohne die Firmware
  mitzuziehen. Der Test `test_garage_config_flow_wie_der_esp` geht genau
  diesen Weg.
- **Die Betriebsart „Drucker" urteilt selbst** (`drucker.py`, seit
  20.11.2026). Sie reicht nichts von Bambu weiter: aus `print_status` (elf
  Werte) und `stage` (ueber achtzig) werden vierzehn Lagen, und eine Pause wird
  nach ihrem Grund auf drei davon verteilt - Material fehlt ist `eingriff`,
  Maschine ist `fehler`, von Hand ist `pause`. HMS-Meldungen machen bewusst
  **kein** Bild (darunter kommen Bagatellen, und eine Saeule, die davon rot
  wird, ist nach einer Woche Tapete), nur `print_error` und ein abgebrochener
  Lauf. Max' Vorgabe: „die eingebauten meldungen wie störung etc nicht
  einfach anzeigen was eigenes bauen."
- **Drucker: die Entitaeten ueber den `translation_key` finden**, nie ueber
  Entitaets-IDs. Die IDs folgen der Sprache von Home Assistant und dem Namen
  des Geraets (`sensor.og_zimmer_max_bambulab_drucker_druckstatus`); der
  Schluessel (`print_status`) ist stabil. Gelesen wird die Registry
  (`platform == "bambu_lab"`), und `async_track_state_change_event` horcht -
  kein Abfragetakt.
- **Drucker: die Restzeit kommt in Stunden.** `remaining_time` hat
  `unit_of_measurement: h` (0,42 = 25 Minuten). Wer die Zahl ungelesen nimmt,
  haelt jeden Druck fuer fast fertig - darum `minuten()` mit der Einheit.
  Dasselbe gilt fuer alles andere, was eine Einheit traegt.
- **Drucker: `finish` ist kein Ereignis, sondern ein Dauerzustand.** Der
  Drucker steht nach dem letzten Layer stundenlang darauf. Darum merkt sich
  `_gedaechtnis_pflegen()` drei Dinge, die das Geraet nicht sagt: wann
  `finish` anfing (nach `DRUCKER_FERTIG_MAX_S` ist es gut), ob die
  Gehaeusetuer seither **aufgegangen** ist (das quittiert das Abholen - nur
  die Oeffnung, nicht der offene Zustand), und wann zuletzt wirklich ein
  Druck lief (sonst waere jeder ausgeschaltete Drucker eine Stoerung statt
  `ruht`).
- **Drucker: der Sensor ist der Zweck, die Betriebsart die Zugabe.** Darum
  horcht `Druckermodus` ab dem Einrichten (`async_beobachten()` in
  `_setup_saeule`) und `verlassen()` raeumt die Wache **nicht** ab - nur
  `async_stop`. Sonst stuende `sensor.<saeule>_drucker` still, solange die
  Saeule auf Auto steht.
- **Drucker: kein Ton, sondern Licht** (Max, 20.11.2026: „Kein Ton, sondern
  Signalbeleuchtung"). Jeder Arbeitsschritt hat sein eigenes Bild; der einzige
  Ton ist die Quittung beim Umschalten auf die Betriebsart, weil das eine
  Bedienung ist. Keine Blitz-Warnleuchte, die gehoert dem Alarm.
- **Drucker: die Bildsprache ist eine Grammatik, keine Liste.** Max will nicht
  vierzehn Bilder lernen, sondern hinsehen und es wissen. Darum sechs Regeln:
  Licht wandert nach oben = er fahert hoch (heizt), nach unten = er kuehlt ab,
  gruen = Druck laeuft (hektisch = gleich fertig), orange = Nebenarbeit,
  weiss oben = du bist gefragt (blinkend = jetzt), rot = Problem. Wer eine
  Lage dazunimmt, baut ihr Bild **aus diesen Regeln** und faellt nicht in eine
  eigene Bedeutung - und `test_drucker_jedes_bild_ist_eindeutig` haelt fest,
  dass keine zwei Bilder gleich aussehen.
- **Drucker: der Arbeitsschritt kommt aus `stage`, nach Wortanfang**
  (`_arbeitsschritt`), nicht aus einer Liste: ueber achtzig Werte, und Bambu
  nimmt laufend welche dazu. Rangfolge der Gruppen: kuehlen, Material,
  vermessen, heizen, dann der Rest als `ruestet`. Der **Nachlauf geht vor dem
  Endspurt** - sonst wird aus dem Zumachen am Ende wieder `ruestet` oder
  `endspurt` (am 20.11.2026 am laufenden Druck gesehen).
- **Eine fehlende Uhrzeit darf nie „dauerhaft still" heissen - und schon gar
  nicht „dauerhaft dunkel".** Ohne WLAN gibt es keine Zeit, und ohne Zeit galt
  Nachtruhe: keine Leuchte, keine Matrix, Betriebsart manuell. Die Saeule war
  damit von einem Geraet ohne Strom nicht zu unterscheiden, fuer immer (am
  21.11.2026 vier Stunden lang, Max: „arduino am strom startet nicht wlan
  nicht verbunden nix geht"). Seit 1.16.0 gibt es stattdessen zwei Stufen
  (`ohneNetzPruefen`): Matrix-Punkt nach 20 s, gruenes Grundbild nach 90 s,
  und `nachholenPruefen` nimmt beides zurueck, wenn die Zeit doch kommt und
  es wirklich Nacht ist. Wer hier etwas aendert: ein Signalgeraet, das nichts
  anzeigt, ist schlimmer als eines, das das Falsche anzeigt.
- **Der Zeitgeber wacht ueber die Hauptschleife** (`taktISR`, seit 1.19.0):
  ruehrt sie sich 90 s nicht, `NVIC_SystemReset()`. Grund: am 21.11.2026
  stand die Saeule solo am Netzteil, Ping ging, beide Ports abgelehnt - der
  Koprozessor hielt das WLAN, der Hauptprozessor stand, und ohne Kabel war
  nichts zu machen. Wer blockierende Aufrufe dazunimmt (WLAN, Scan,
  Anmeldung), muss unter dieser Frist bleiben - sonst startet sich das Geraet
  im Betrieb selbst neu.
- **Den Grund des Starts nicht wegwerfen.** `startGrundLesen()` liest
  RSTSR0/1/2 **und loescht die Flags**; ohne das Loeschen erbt sie der
  naechste Start und jede Diagnose ist falsch. "Unterspannung" heisst
  Netzteil, "Software" heisst Wachhund oder Upload.
- **Verbunden ist nicht erreichbar.** Zwei Mal hat die Saeule mit IP im Netz
  gestanden und auf nichts geantwortet (18.11.2026) - darum der
  Stille-Wachhund (`stillePruefen`): bleibt es drei Minuten ohne HTTP-Anfrage
  und ohne offenen Ereignisstrom, wird die Verbindung neu gemacht, hoechstens
  alle fuenf Minuten. Wer hier etwas anfasst: HA fragt alle 15 s ab, die
  Stille ist also ein verlaessliches Zeichen.
- **Der Server startet, sobald die Verbindung steht - ohne jede Bedingung.**
  Am 21.11.2026 habe ich in 1.18.0 `adresseDa()` davor gehaengt, weil die
  Logzeile "Server laeuft, IP 0.0.0.0" haesslich war. Folge: kam die Adresse
  nicht, lief **nie** ein Server, und die Saeule stand von 16:27 bis 17:09
  stumm im Netz (Ping ja, Port 80 und 8081 abgelehnt) - sie musste vom Strom.
  Der Server lauscht im Koprozessor ohnehin auf allen Adressen. Die Adresse
  braucht nur die Selbstanmeldung (dort steht `adresseDa()` richtig), und eine
  Verbindung, die 30 s ohne Adresse bleibt, wird neu gemacht
  (`adressePruefen`). **Nie wieder eine Betriebsfunktion von einer Bedingung
  abhaengig machen, die nur die Kosmetik verbessert.**
- **Anmeldefehler in den ersten 90 s nach dem Verbinden** sind kein Befund,
  sondern zu frueh: still neu versuchen, den guten Stand nicht
  ueberschreiben.
- **JSON nie zusammenkopieren.** `sendeJson` hat Kopf und Rumpf zu einem
  String verbunden - 3,8 kB wurden 7,6 kB, bei 2,6 kB Luft zwischen Stapel
  und Haufen. Nacheinander schreiben; der Ereignisstrom baut sein JSON nur,
  wenn ein Klient dranhaengt; unter 1200 Byte frei startet die Saeule sauber
  neu (`ramPruefen`). Nach dem Umbau sind 6,5 statt 2,6 kB frei. Wer ein Feld
  ins `stateJson` setzt, sieht vorher auf `ram_frei`.
- **Eigene Messungen nicht fuer Geraetefehler halten.** Am 21.11.2026 lief
  `werkzeug/starttest.sh` im Hintergrund und hat acht Mal `/api/neustart`
  geschickt; die "Neustarts im Minutentakt" waren das, nicht die Saeule - und
  der Start-Grund "Software" kam von diesen Aufrufen. Vor jeder Deutung
  nachsehen, was gerade selbst laeuft (`pgrep`, `/tmp/starttest.log`).
- **Der WLAN-Koprozessor des R4 muss hart neu gestartet werden.** Nach drei
  Fehlversuchen `WiFi.end()` und von vorn (`serverLaeuft` dabei zuruecksetzen,
  sonst laufen die Server nach dem Verbinden nicht wieder an). Ohne das
  scheitert er auch dann weiter, wenn das Netz zurueck ist. Nachweisen laesst
  sich das nur mit absichtlich falscher SSID in `arduino_secrets.h` - danach
  die echte Datei zurueck, sie steht nicht im Repo.
- **Blinken gehoert ins Geraet, nicht nach Home Assistant.** Seit Firmware
  1.15.0 nimmt `/api/stufen` je Lampe `periode` und `periode:versatz` in ms,
  getaktet vom Zeitgeber alle 10 ms. Ein Takt ueber HTTP waere ein
  Zufallstakt (dieselbe Begruendung wie bei der Ampel). Eine Lampe von Hand zu
  schalten loescht ihren Takt (`manuellTaktAus()`), damit ein gestelltes Bild
  nie heimlich weiterblinkt. Und die Werte werden weiter **erst gelesen und
  dann** unter der Interrupt-Sperre gesetzt - siehe den Haenger vom
  18.11.2026.
- **Drucker: die offene Tuer im Druck ist eine eigene Lage** (`tuer`, Max am
  20.11.2026). Bild: gruen steht (der Druck laeuft), rot blinkt hektisch dazu
  (etwas steht offen), und sie geht in der Rangfolge vor allem anderen im
  Lauf, denn sie verlangt etwas. Nur bei
  `running`: steht der Drucker, sagt eine offene Tuer nichts. Beim fertigen
  Druck hat dieselbe Tuer die **umgekehrte** Bedeutung (sie quittiert das
  Abholen, siehe `_gedaechtnis_pflegen`) - die beiden Faelle nicht
  zusammenwerfen.
- **Die beiden Betriebsarten aus Home Assistant schliessen sich aus.**
  `coordinator.betriebsarten` / `betriebsart_verlassen()` fassen sie
  zusammen; Schalter, Stufe von Hand, Status und „Alles aus" gehen ueber
  diese eine Stelle, nicht ueber `coordinator.ampel`. Wer eine dritte
  dazubaut, haengt sie dort ein und sonst nirgends.
- **Garage: Werte vom Auto sind dreiwertig.** `auto_verriegelt`, `auto_zuendung`,
  `auto_rueckwaerts` sind `null`, solange der Auto-ESP nicht zu hoeren ist, und
  die Entitaeten dann `unavailable` - nicht "aus". Ein verriegeltes Auto, das
  gerade ausser Reichweite ist, wuerde sonst als entriegelt angezeigt.

- **Werktags endet der Weckruf in der Morgenphase** (`morgen.py`, 2.18.0, Max
  am 30.11.2026): Licht 50 % und an, Saeule auf der Ampel (leise, `async_an(leise=True)`),
  Taster auf `halten`; Ende durch Taster (Licht nach 60 s aus, Saeule bleibt)
  oder Ausfahrt (`auto_drin` wahr -> falsch, nach 10 s Licht aus und Saeule auf
  Auto/Ruhe - nie die Steckdose). Der Standardablauf hat darum **zwei
  Bloecke** („Werktags", „Wochenende"); Tests, die den alten Nachlauf
  erwarten, frieren auf einen Samstag (`_berlin(..., "2026-11-21 ...")`),
  die Morgen-Tests auf einen Mittwoch.
- **Ein Nachlauf nur aus Sofort-Schritten brauchte ein Ende.** `_starten`
  setzte `ende` nur, wenn ein Schritt in der Zukunft lag; werktags liegen
  alle bei Sekunde 0, und `laeuft` blieb fuer immer stehen - kein Vorlauf
  mehr. Jetzt `(letzter or jetzt) + 1 s`.
- **Unter der eingefrorenen Uhr kommt `asyncio.sleep` nie zurueck.** Die
  Schleife misst mit derselben Uhr. Tests, die `freezer` und die Ampel
  zusammen brauchen, nehmen die Fixture `ampel_sofort` (keine Eroeffnung,
  keine Zwischenphasen) statt `schnelle_phasen` - sonst haengt
  `async_block_till_done` ewig.
- **Der Taster am Hauptlicht ist ein `input_select` plus eine
  `event`-Entitaet**, beides Optionen des Weckers (`CONF_TASTER_MODUS`,
  `CONF_TASTER_EVENT`). Das Skript auf dem Shelly liest den input_select
  (Repo ha-dashboard-max, `shelly-taster/`); die Integration schreibt ihn nur.
  Gehoert wird auf `event_type == single_push`; ein zweiter Druck waehrend
  der Minute aendert nichts.
- **Die Saeule kommt beim Druck von selbst** (`Druckermodus._drucker_gemeldet`):
  Lage wechselt von ausserhalb nach innerhalb `LAGE_IM_LAUF`, und
  `_darf_von_selbst()` (keine HA-Betriebsart, Status ruhe oder manuell).
  Dann `async_an(leise=True, von_selbst=True)`: kein Piep, ein Blitz aller
  Stufen (`DRUCKER_BLITZ_MS`) statt Selbsttest. Zurueck auf Auto nur, wenn
  `von_selbst` - von Hand gewaehlt bleibt. Die Anzeige nennt die
  HA-Betriebsart (`SaeuleStatusSensor`), nicht mehr „Manuell".

- **Eine Betriebsart endet nicht beim ersten Aussetzer der Saeule** (2.18.1).
  `_saeule_gemeldet` in ampel.py und drucker.py startet nur eine Frist
  (`SAEULE_WEG_MAX_S`, 180 s); kommt die Saeule vorher zurueck, wird das Bild
  neu gestellt. Vorher reichten 15 s Funkloch, und sie stand auf "Manuell" mit
  eingefrorenem Bild (1.12.2026, zweimal am Tag). Die Frist braucht einen
  eigenen Zeitgeber: der Coordinator ruft Zuhoerer nur beim Wechsel, nicht bei
  jedem weiteren Fehlversuch. Im Test die Abfrage wirklich scheitern lassen
  (`aioclient_mock.get(..., exc=TimeoutError())`), sonst holt der naechste
  Abfragetakt die Saeule "zurueck".
- **Die Morgenphase holt die Ampel nach** (`_saeule_pruefen`, alle 20 s). War
  die Saeule beim Beenden nicht da, fiel der Schritt aus und niemand fragte
  mehr (1.12.2026: Strom 04:55, erreichbar 05:10). Von Hand verlassen bleibt
  verlassen - aber nur, wenn die Saeule durchgehend da war.
- **Die Anmeldung der Saeule weckt ihren wartenden Eintrag**
  (`_wartenden_wecken` im Config-Flow). Nach einem HA-Neustart ohne Saeule
  steht der Eintrag auf SETUP_RETRY und versucht es nur alle 80 s; meldet sie
  sich an, wird sofort geladen. Sonst heisst es im Protokoll "nicht
  eingerichtet", obwohl sie schon im Netz ist.

- **Saeule: die Stunde wird gerechnet, nicht gemerkt** (Firmware 1.24.0).
  `zeitStunde` war die Stunde des Holens und blieb stehen - am 1.12.2026
  meldete die Saeule um halb fuenf am Nachmittag "stunde 5, nachtruhe true".
  `stundeJetzt()` rechnet aus `zeitEpoch` plus der seither vergangenen Zeit;
  `nachtruhe()` und das JSON nehmen sie.
- **Saeule: der Morgen vom 1.12.2026 ist am Tisch nicht nachzustellen
  gewesen.** Strom 04:55, laut Fritzbox ab 04:55:58 im WLAN (repeater2eg,
  -85 dBm), aber bis zum Aus- und Einstecken um 05:08 keine Antwort auf HTTP;
  der Stille-Wachhund schlug zweimal an (04:58, 05:04) und half nicht. Am USB:
  Warmstart, verspaetete Verbindung (`-DTEST_SPAETE_VERBINDUNG`: Modemfrist
  3 s statt 10) und nachgestellter Kaltstart mit Nachtruhe
  (`-DTEST_KALTSTART -DTEST_NACHTRUHE`: `+RESET` an den Koprozessor in
  `setup()`) - sieben Starts, alle nach 13-15 s erreichbar. Die drei
  Schalter bleiben im Sketch; uebersetzen mit
  `--build-property "compiler.cpp.extra_flags=-D..."`, `upload` nimmt den
  letzten Bau (kennt den Schalter nicht). **Nicht behaupten, es sei gefunden.**
  Naechster Schritt, wenn es wieder passiert: `/api/state` der Saeule und das
  serielle Protokoll sichern, BEVOR sie vom Strom geht.
- **Mitschreiben am USB:** `python3` (nicht `-I`, pyserial liegt im
  Benutzerpfad), Port oeffnen startet nichts neu, `/api/neustart` schon;
  `WiFi.begin()` blockiert selbst bis zur Verbindung (hoechstens
  `MODEM_TIMEOUT` 10 s) - am Platz der Saeule braucht der Aufbau 9,6 s.

- **Blinken von Hand: je Lampe ein Schalter "blinkt" und eine Zahl
  "Blinktakt"** (2.19.0, Firmware 1.25.0 fuer den Ton). Die Stufen gehen in
  einem Zug ueber `/api/stufen` - `async_blinken` liest das Bild aus
  `/api/state` (an, `takt_ms`, `versatz_ms`), aendert die eine Lampe und
  schreibt alles zurueck; so blinken mehrere nebeneinander, jede in ihrem
  Takt. Aus heisst aus (nicht Dauerlicht). Der Takt ist eine Einstellung in HA
  (`RestoreNumber`, `coordinator.blink_takt[nr]`), getaktet wird im Geraet.
  Der Ton: `/api/relais/6?an=1&blinken=<ms>`, mindestens 200 ms (Relais);
  die Firmware meldet am Ton immer `takt_ms` - daran erkennt die Integration,
  dass sie es kann (`ton_takt_moeglich`), sonst kommt eine klare Absage statt
  eines Dauertons. Die Warnleuchte bekommt keinen Takt, sie blitzt selbst.

- **Not-Halt an der Saeule** (Firmware 1.26.0, Integration 2.20.0, Max am
  2.12.2026). Die Warnleuchte ist "erstmal" raus: Ausgang 5 (D2) bleibt
  Nummer 5, traegt jetzt aber die Rolle `nothalt` - die LED im Taster (Siemens
  SIRIUS ACT, Kontaktblock NO). Der Taster haengt an **D8, Schliesser nach
  GND, interner Pull-up**: gedrueckt = LOW (`NOTHALT_GEDRUECKT_PEGEL`). Gelesen
  wird im Zeitgeber, entprellt ueber fuenf Proben. Gedrueckt blinken alle
  vier Stufen und die LED (600 ms) - **im Geraet**, auch ohne Netz, vor
  Startablauf, Test und Diagnose: `setzen()` nimmt dann nur noch von
  `nothaltPflegen()` etwas an. Der Ton bleibt, wie er gestellt ist. Die
  Alarmkopplung (`alarmWarnPflegen`) gilt nur noch fuer eine echte
  Warnleuchte (`R_WARN`). In `/api/state`: `nothalt`, `nothalt_pegel`; die LED
  meldet wie der Ton immer `takt_ms`. In HA: `binary_sensor … Not-Halt`
  (Klasse safety), `switch … Not-Halt LED`, dazu "blinkt" und "Blinktakt";
  der alte Warnleuchten-Schalter wird beim Einrichten aus der Registry
  entfernt. Nach einem Firmware-Wechsel den Saeulen-Eintrag neu laden, sonst
  fehlen die neuen Entitaeten.

- **Die Saeule hat keinen Not-Halt mehr** (Firmware 1.27.0, Max am 5.12.2026):
  Taster und LED sitzen jetzt an der Schaltbox. Der Eingang D8 ist geloescht,
  der Ausgang 5 (D2) in `LEUCHTEN` **auskommentiert** - `IDX_WARN` ist darum
  `KEIN_AUSGANG` (255) und `setzen()` ueberspringt ihn, `IDX_TON` ist Index 4,
  der Ton bleibt aber **Nummer 6**. Wer die Zeile zurueckholt, stellt
  `IDX_WARN = 4` und `IDX_TON = 5`. Die Integration legt Not-Halt-Sensor und
  LED-Schalter nur an, wenn die Firmware sie meldet; die verwaisten
  Entitaeten sind in Max' HA von Hand aus der Registry geloescht.
- **Update ueber Funk** (Firmware 1.27.0): `POST /api/update?url=http://...`
  - der WLAN-Prozessor laedt eine `.ota`-Datei (`OTAUpdate` aus dem Kern),
  prueft sie und spielt sie auf; Stand in `/api/state` unter `update`
  (`stand`, `schritt`, `code`). Werkzeug: `firmware/signalsaeule/funkupdate.py`
  baut, packt (LZSS + Kopf, selbst geschrieben, Format wie Arduinos
  `bin2ota.py`, Kennung 0x23411002) und wartet, bis die Saeule die neue
  Fassung meldet - am 5.12.2026 dreimal gelungen, je rund 30 s. Die Datei
  liegt dabei in Home Assistant unter `/config/www` (per SSH), **nicht** auf
  dem Rechner: dessen firewalld laesst die Saeule nicht herein (Code -6 =
  Server nicht erreichbar). Nur `http://`, kein TLS. Waehrend des Updates
  ist der Wachhund aus und alle Ausgaenge sind aus. Fehlercodes des
  WLAN-Prozessors: -6 Verbindung, -9/-10/-11 Kopf (Laenge, Pruefsumme,
  Kennung), -12 Laden.

- **Schaltbox** (`box.py`, Firmware `firmware/schaltbox`, 2.21.0, Max am
  5.12.2026): ESP32-S3 (N16R8) am eingebauten USB, komplett neue Firmware.
  Eingaenge Schliesser nach GND mit Pull-up: GPIO 1 Hauptschalter, GPIO 2
  Starttaster, GPIO 42 Not-Aus. Ausgaenge HIGH = an: GPIO 41 LED Starttaster,
  GPIO 40 LED Not-Aus. `/api/state` mit `"typ":"box"`, `eingaenge[]`,
  `leds[]`; `POST /api/led/<start|nothalt>?an=1&blinken=<ms>`; Ereignisstrom
  auf 8081. Eingaenge und LEDs sind getrennt (Firmware 1.2.0, Max am
  5.12.2026): kein Eingang schaltet von selbst eine LED, auch der Not-Aus
  nicht - nur die RGB-LED auf dem ESP zeigt die Eingaenge.
  Selbstanmeldung ueber den Schritt `box` (Feldnamen `name`, `host` stabil
  halten). `BoxCoordinator` erbt vom Garagen-Coordinator (`TYP`); in den
  Plattformdateien steht die Box-Pruefung **vor** der Garage, weil
  `isinstance(obj, GarageCoordinator)` sonst auch fuer die Box wahr ist. Die
  Entitaeten stehen alle in box.py (`entitaeten(coordinator, plattform)`).
  Bauen: `pio run -t upload` in firmware/schaltbox, Zugangsdaten in
  `secrets.ini` (WLAN, HA-Host, HA-Token; nicht im Repo). Beim allerersten
  Start nach dem Flashen kam mehrmals "WLAN getrennt, Grund 15", nach einem
  Neustart sofort verbunden - beobachten.

## Pruefen

```bash
# Integration gegen einen echten HA-Testkern
python -m venv .venv && .venv/bin/pip install pytest-homeassistant-custom-component
.venv/bin/pytest tests/

# Firmware Signalsaeule
cd firmware/signalsaeule && arduino-cli compile -b arduino:renesas_uno:unor4wifi signalsaeule
arduino-cli upload -b arduino:renesas_uno:unor4wifi -p /dev/ttyACM0 signalsaeule

# App (Gradle 8.11.x, nicht 9; AGP 8.9.3, compileSdk 36)
cd app && echo "sdk.dir=$HOME/Android/Sdk" > local.properties && gradle assembleRelease
```

Beim Flashen oeffnet jedes Oeffnen des seriellen Ports einen Reset; mitlesen
mit 115200 Baud. Grund 15 beim WLAN heisst falsches Kennwort.

Die Portrechte sind seit dem 14.11.2026 geregelt: `/etc/udev/rules.d/99-arduino.rules`
gibt alle Boards mit Vendor 2341 an die Gruppe `wheel`, in der max ist. Kein
`sudo chgrp` mehr vor jedem Upload.
- **Saeule: "Hinweis halten" ist eine Zugabe, kein Bild** (2.22.0, Max am
  5.12.2026: die Garage soll sich an der Saeule melden, und die Saeule soll
  dabei weiterarbeiten). `coordinator.hinweis_halten` legt die Hinweisleuchte
  als Dauerlicht ueber jedes Bild aus `async_stufen_stellen()`; die Betriebsart
  endet nicht. Gemerkt wird das Bild **ohne** die Zugabe (`_bild_gewollt`),
  sonst bliebe die Leuchte nach dem Ausschalten stehen. Steht die Saeule auf
  Auto (eigener Status), wird nur gemerkt und nichts geschickt - ein
  Stufenbefehl wuerde sie auf Manuell stellen. Der Schalter "Hinweis" daneben
  stellt weiter von Hand und beendet die Betriebsart.
- **Schaltbox: laeuft seit 5.12.2026 auf einem Raspberry Pi Pico W** (Firmware
  1.4.0, env `schaltbox-pico`, 192.168.1.200; Pins GP2/3/4 Eingaenge, GP6/7
  LEDs). Der S3 und ein ESP32-DevKit bauen weiter (`schaltbox`, `schaltbox32`).
  Was am Pico anders ist, steht im Kopf von `main.cpp`: kein
  Einrichtungs-WLAN, Einstellungen im LittleFS, Anmeldung bei Home Assistant
  als Schrittfolge aus `loop()` statt eigener Aufgabe, `WiFi.begin()`
  blockierend (`beginNoBlock` kam nie zustande). `lib_ldf_mode = chain+` ist
  noetig, sonst zieht die Bibliothekssuche ueber den ESP-Zweig fremde
  Bibliotheken herein. Aufspielen: `pio run -e schaltbox-pico -t upload`; der
  serielle Zugriff braucht einmal `tools/pico-seriell-freigeben.sh`.
- **Zugangsdaten nie als -D-Schalter.** Das WLAN-Kennwort hat Sonderzeichen
  und kam ueber `build_flags` verstuemmelt in die Firmware - ESP32 (Grund 15)
  und Pico kamen deshalb nicht ins WLAN, und es sah erst nach Hardware aus.
  `firmware/schaltbox/zugang.py` schreibt vor jedem Bau `include/zugang.h`.
  Pruefen: steht das Kennwort woertlich in `firmware.elf`? Ein Geraet, das
  schon einmal mit falschem Zugang lief, hat ihn gespeichert - seriell
  `wifi <ssid> <kennwort>` setzt ihn neu.
- **Neue Hardware = neues Geraet in Home Assistant** (die MAC ist die
  Kennung). Den alten Eintrag loeschen und die Entitaeten des neuen auf die
  alten Namen (`og_zimmer_max_schaltbox_*`) umbenennen, sonst zeigen
  Dashboard und Automationen ins Leere.
- **Die Saeule laeuft seit dem 6.12.2026 auf einem Raspberry Pi Pico W**
  (Firmware 2.0.x, `firmware/signalsaeule/pico`, PlatformIO, Kern arduino-pico).
  `pico/src/main.cpp` ist aus dem Sketch 1.27.0 entstanden und tut nach aussen
  dasselbe; der Sketch fuer den Arduino bleibt liegen, wird aber nicht mehr
  gepflegt. `arduino_secrets.h` und `seite.h` kommen weiter aus
  `signalsaeule/` (`-I ../signalsaeule`). Was anders ist:
  - **Pins der Reihe nach an der Stiftleiste** (Max' Verdrahtung, 2.0.3):
    Stift 1 GP0 gruen, Stift 2 GP1 orange, Stift 3 GND, Stift 4 GP2 rot,
    Stift 5 GP3 Hinweis, Stift 6 GP4 frei, Stift 7 GP5 Ton. 3,3 V statt 5 V.
    Die Nummern 1-4 und 6 in `/api/state` bleiben.
  - **Keine Matrix.** Die LED auf dem Board blinkt nur bei "lebt, kein Netz,
    keine Uhrzeit"; sie haengt am Funkchip, also nie aus der Unterbrechung
    stellen (`matrixSpiegeln()` heisst noch so und laeuft in der Schleife).
  - **Nie `WiFi.mode()` vor `WiFi.begin()`.** Der Kern haelt das fuer die
    ESP-Schreibweise und laesst `begin()` sofort zurueckkehren; die Verbindung
    kam dann "von selbst" nach dem Aufgeben, Server und Uhrzeit liefen 10 s
    zu spaet an und die Saeule kam jedes Mal still hoch (gemessen).
  - **Der Server gibt die Verbindung heraus, bevor die Anfrage da ist**
    (`aufAnfrageWarten`), anders als der Koprozessor des R4.
  - Zeitgeber: `add_repeating_timer_us(-10000, ...)`; Neustart aus der
    Unterbrechung nur mit `watchdog_reboot`, sonst `rp2040.reboot()`.
    Startgrund "Software" = Wachhund, /api/neustart oder Update.
  - **Funk-Update:** `./funkupdate-pico.py [adresse]` - baut, legt die
    `firmware.bin` nach `/config/www` in Home Assistant, die Saeule laedt sie
    mit `HTTPUpdate` in den Dateibereich (darum `filesystem_size = 1m`) und
    startet neu. Am 6.12.2026 dreimal gelungen (25-46 s), einmal mit echtem
    Fassungswechsel 2.0.0 -> 2.0.1.
  - **Startverhalten messen:** `werkzeug/starttest.py <adresse> [runden]`.
    Stand 2.0.2/2.0.3: nach rund 15 s erreichbar, fast immer im zweiten WLAN-Anlauf
    (der erste laeuft nach einem Warmstart in die 8-s-Frist), einmal 45 s.
    **Ein Kaltstart an der Steckdose ist nicht gemessen.**
- **Ersatz-Hardware uebernimmt den Eintrag** (2.24.0, `_ersatz_uebernehmen`
  im Config-Flow, fuer Saeule, Garage und Box): meldet sich ein Geraet mit
  neuer MAC und antwortet das einzige vorhandene derselben Art nicht mehr,
  werden Eintrag, Geraet und Entitaeten (unique_id `MAC_schluessel`) auf die
  neue MAC umgehaengt - alle Namen, der Verlauf und die Optionen bleiben.
  Lebt das alte noch, wird ein zweites Geraet angelegt. Die Antwort an die
  Firmware bleibt `already_configured`.
- **Dasselbe Board, andere Aufgabe** (`_board_umgewidmet`): der Pico der
  Schaltbox wurde am 6.12.2026 zur Saeule. Die MAC stand als Kennung am
  Eintrag der Box; ohne Freigabe haette die Anmeldung der Saeule die Adresse
  der **Box** ueberschrieben. Der alte Eintrag bekommt die Kennung
  `<mac>-ehemals-<typ>` und wartet auf ein neues Board seiner Art.
- **Die Selbstanmeldung geht vor einer Adresse aus dem Optionsdialog**
  (2.24.1, `_adresse_nachziehen`). `coordinator.host` nimmt die Option vor
  dem Eintrag; stand dort noch die alte Adresse, hiess es "Adresse steht" und
  abgefragt wurde weiter die alte. Bei Max stand `http://192.168.1.81` in den
  Optionen der Saeule.
- **Stand 6.12.2026 abends: die Saeule ist ausser Betrieb, die Schaltbox laeuft
  auf dem UNO R4 WiFi.** Am Pico (3,3 V) schalteten die MOSFET-Module und das
  Ton-Relais der Saeule nicht; ein Arduino Mega als 5-V-Stufe dahinter
  (`mega-ausgaenge`, Pico 2.1.0 - beides nie am Geraet gelaufen) war defekt
  (nimmt keinen Sketch an). Max: Saeule in Home Assistant **deaktiviert**
  (Eintrag bleibt, `disabled_by: user`) und aus dem Dashboard genommen
  (aufgehoben in `ha-dashboard-max/aus/saeule-dashboard.yaml`), bis ein neuer
  UNO R4 kommt - dann wieder der Sketch `signalsaeule/signalsaeule` darauf,
  Eintrag aktivieren, Dashboard-Bloecke zurueck, den Saeulen-Teil der
  Automation "KI · Garage" wieder einschalten.
- **Schaltbox auf dem UNO R4 WiFi** (`firmware/schaltbox/schaltbox-r4`,
  Firmware 1.6.0, 192.168.1.81 - der R4, der vorher die Saeule war). Max'
  Belegung (LEDs am 7.12. getauscht): D1 LED Not-Aus, D2 Starttaster, D3
  Hauptschalter, D4 Not-Aus (Schliesser nach GND), D7 LED Starttaster (5 V). **Update ueber Funk:**
  `firmware/signalsaeule/funkupdate.py --schaltbox` (24 s; am 7.12.2026 mit
  echtem Fassungswechsel 1.5.2 -> 1.5.3). Gelesen und geschaltet wird im Zeitgeber
  (100 Hz); Netzteile aus dem Saeulen-Sketch. Bauen:
  `arduino-cli compile -b arduino:renesas_uno:unor4wifi schaltbox-r4`, dann
  `upload -p <Port>`; `arduino_secrets.h` liegt daneben (nicht im Repo).
  Drei Neustarts gemessen: 12-13 s bis erreichbar, je ein WLAN-Versuch.
- **Kennungen freimachen, wenn ein Board die Aufgabe wechselt**
  (`_kennung_freimachen`, 2.24.2). Saeule und Box benutzen beide `MAC_rssi`;
  als der R4 der Saeule zur Box wurde, antwortete Home Assistant mit 500
  ("Unique id ... already in use"). Entitaeten und Geraet der alten Art
  bekommen `ehemals-` davor.
- **Schaltbox: beide LEDs im Gleichschritt** (2.25.0, R4-Firmware 1.5.4, Max
  am 7.12.2026). `POST /api/led/alle?an=1&blinken=<ms>` stellt alle LEDs in
  einem Zug mit demselben Takt und demselben Nullpunkt - zwei einzelne
  Befehle laegen um die Laufzeit einer Anfrage auseinander. Die Firmware
  meldet `"led_alle": true`; nur dann legt die Integration den Schalter
  "Alle LEDs blinken" und die Zahl "Alle LEDs Blinktakt" an (`KEY_ALLE`).
  Im Dashboard die Kachel "Beide blinken". Die ESP32/Pico-Fassung
  (`src/main.cpp`, 1.4.2) kann es auch, ist aber auf keinem Geraet.
- **Schaltbox: melden und am Starttaster quittieren** (`quittung.py`, 2.26.0,
  R4-Firmware 1.6.0, Max am 7.12.2026). Automationen legen Meldungen an die
  Box (Stoerung, Not-Halt), jede will **einzeln** quittiert werden, und nach
  der letzten gibt es ein Zeichen fuer Automationen.
  - **Aktionen** (`ha_wecker.schaltbox_…`, `services.yaml`, Texte in den
    Uebersetzungen unter `services`): `stoerung` (text, kennung, anzahl,
    warten, timeout), `nothalt`, `quittieren` (alle), `zuruecksetzen`,
    `blinken` (led, an, takt, dauer, wechsel), `animation` (dauer).
    `warten: true` haelt die Aktion an, bis quittiert ist, und antwortet mit
    `quittiert`. Eine Box muss nur genannt werden, wenn es mehrere gibt.
  - **Zeichen:** Busereignis `ha_wecker_schaltbox` (`ereignis`: gemeldet,
    quittiert, alle_quittiert, zurueckgesetzt; dazu art, text, kennung,
    offen), dasselbe als Ereignis-Entitaet "Quittierung"; Sensor "Offene
    Meldungen" (Liste als Attribut), Binaersensor "Meldung offen".
  - **LEDs:** offen = Not-Aus-LED blinkt 1000 ms, Start-LED aus; quittiert
    und noch etwas offen = Start-LED blitzt 250 ms; alles quittiert = beide
    3 s im Wechsel (300 ms), dann aus. Blitz und Bestaetigung laufen in der
    Box: `&dauer=<ms>` (geht von selbst aus) und bei `alle` `&wechsel=1`;
    die Firmware meldet `"led_dauer": true`, sonst lehnen die Aktionen ab.
  - **Gezaehlt wird am `zaehler` des Starttasters**, nicht am Zustand: zwei
    schnelle Druecke zwischen zwei Abfragen sind zwei. Ein kleinerer Zaehler
    oder eine kleinere Laufzeit heisst "Box neu gestartet" - neu aufsetzen und
    die Anzeige nachziehen.
  - **Die offenen Meldungen liegen im Store** und werden beim Abbau sofort
    gesichert (`async_stop` ist darum async); die verzoegerte Speicherung
    allein verlor sie bei einem Neuladen innerhalb einer Sekunde.
  - **Im Test nie `async_block_till_done()`, waehrend eine Aktion mit
    `warten` laeuft** - sie wartet absichtlich, und der Test haengt fuer immer
    (der ganze Lauf stand am 7.12. ueber sechs Minuten).
  - Die Automation "KI · Schaltbox: LEDs" und die Quittierung stellen dieselben
    LEDs; solange etwas offen ist, zieht die Quittierung ihr Bild nach.
- **Home Assistant kann den klingelnden Wecker beenden** (`weckbefehl.py`,
  2.27.0, App 2.11, Max am 7.12.2026: Not-Aus der Schaltbox soll den Wecker
  im Handy ausmachen). Die Regel "kein Hintergrunddienst" bleibt: nur solange
  es klingelt, fragt `RingService` (Faden `hawecker-befehl`) ueber denselben
  Webhook nach - gewohnter Rumpf plus `befehl_frage: {warten: 20}`. Home
  Assistant haelt die Anfrage offen und antwortet `{"befehl": "beenden" |
  "schlummern" | null}`, sobald `ha_wecker.weckruf_beenden` /
  `weckruf_schlummern` (oder der Knopf am Wecker) kommt.
  - Eine Frage setzt den gemeldeten Stand **nicht** neu - ausser Home
    Assistant weiss noch nichts vom Klingeln (verlorene Meldung nachholen).
  - Ein Befehl gilt nur, wenn es klingelt, und verfaellt nach 20 s oder mit
    dem Ende des Klingelns; sonst beendete er den naechsten Weckruf sofort.
  - Antwortet Home Assistant ohne JSON (Integration vor 2.27), hoert die App
    fuer diesen Weckruf auf zu fragen; ohne Verbindung versucht sie es mit
    wachsendem Abstand weiter. Der Faden darf den Ton nie stoeren (alles in
    `runCatching`).
  - **Der Testweckruf (ID -99) meldet kein `ringing`** - an ihm laesst sich
    das Beenden aus Home Assistant nicht pruefen, nur an einem echten Wecker.
  - **Im Emulator pruefen:** Debug-Bau (`src/debug/AndroidManifest.xml`
    erlaubt nur dort Klartext-HTTP), Adresse `http://10.0.2.2:<port>` in
    `shared_prefs/hawecker_prefs.xml`, ein kleiner Python-Server spielt den
    Webhook. Ausloesen: `adb root`, `adb shell cmd deviceidle tempwhitelist -d
    120000 de.starnberg.hawecker`, dann `am broadcast -n
    de.starnberg.hawecker/.AlarmReceiver -a de.starnberg.hawecker.FIRE --ei
    alarm_id -99` - ohne die Freigabe lehnt Android den Vordergrunddienst ab
    (echte Wecker sind ausgenommen). Am 7.12. fuenf Faelle so gemessen:
    beenden, schlummern, am Handy beendet bei offener Frage, alte
    Integration, Server weg.
- **Die Schaltbox macht nichts von selbst** (Max am 7.12.2026 abends: "alles
  ist getrennt ... er uebermittelt die Zustaende einfach bloed dem Home
  Assistant und darueber wird dann gesteuert"). Kein Eingang schaltet eine LED,
  und seit R4-Firmware 1.7.0 ist auch die **LED-Matrix von selbst dunkel**.
  Home Assistant bestellt sie (`matrix.py`, 2.28.0): `POST /api/matrix` mit
  `modus=aus|eingaenge`, `text=` (bis zwei Zeichen stehen, laengere laufen
  durch; `tempo=` ms je Spalte) oder `punkte=` (24 Hex-Zeichen, acht Zeilen zu
  zwoelf Punkten), dazu `dauer=` ms. In Home Assistant: Auswahl "Matrix"
  (Aus, Eingaenge, Text, Bilder), Textfeld "Matrix-Text", Aktion
  `ha_wecker.schaltbox_matrix` (bild, text, punkte, dauer, tempo).
  - Die Bilder liegen in `matrix.py` und gehen als Punkte an die Box - ein
    neues Bild braucht keine neue Firmware.
  - Gemerkt wird nichts: nach einem Neustart der Box ist die Matrix dunkel.
  - Im Sketch `uint8_t` statt des enum in der Signatur von `matrixStellen`:
    arduino-cli setzt seine Prototypen vor das enum (wie bei der Saeule).
  - Die Automationen, die Claude fuer die Box gebaut hatte (Taster, LEDs,
    Garagenwarnung), sind am selben Abend auf Max' Wunsch geloescht; nichts
    davon ungefragt wieder einbauen.
- **Die Schaltbox hat keine Sperre nach einem Ausfall** (2.30.2, Max am
  11.12.2026). 2.30.0/2.30.1 hielten nach einem Ausfall der Box abweichende
  Schalterstellungen zurueck (`sperre.py`); bei dem schwachen WLAN der Box
  schaukelte sich das in der ersten Nacht auf, und Max liess sie am selben
  Abend wieder entfernen. Der Code ist wieder der von 2.29.0: was die Box
  meldet, gilt sofort. Nicht ungefragt wieder einbauen - und wenn doch
  einmal, dann ohne zusaetzliche Abfragen an die Box (Commits 7395ba0 und
  9d1e417 zeigen den Stand).
- **Die Saeule laeuft seit dem 11.12.2026 wieder auf einem UNO R4 WiFi**
  (neues Board, Sketch `signalsaeule/signalsaeule`, Firmware 1.28.0,
  192.168.1.44) - und mit **neuer Belegung**, die die Angaben weiter oben
  ersetzt: D2 gruen, D3 orange, D4 rot, D5 Hinweis, D6 Tongeber (Relais),
  D7 Blitz-Warnleuchte (wieder da, Rolle `warn`, `IDX_WARN = 4`,
  `IDX_TON = 5`). Die Nummern 1-6 in `/api/state` sind geblieben. Der
  Eintrag in Home Assistant hat das neue Board bei der Selbstanmeldung von
  selbst uebernommen (Kennung und Adresse), blieb aber deaktiviert, bis Max
  ihn wieder einschaltet. Der Pico-Zweig (`pico/`) ist damit Geschichte.

## Anlauf der Schaltbox (R4-Sketch 1.9.0, Integration 2.32.0, 11.12.2026)

- **Die Box vergleicht ihre Schalter mit Home Assistant, nicht mit dem Stand von vorher** (Max:
  "nicht einfach im letzten Zustand"). Sie fragt im Anlauf alle 3 s per `/api/template`:
  Display da, Lichtautomatik, Licht, Arbeitsplatz (`switch.og_zimmer_max_plug_schreibtisch`),
  Not-Aus-Sperre. Not-Aus muss heraus sein; Hauptschalter = Arbeitsplatz (bei Sperre: Aus).
- **Im Anlauf sind die Eingaenge in Home Assistant "nicht verfuegbar"** (`BoxCoordinator.im_anlauf`).
  Deshalb gibt es bei der Freigabe keine Flanke an/aus: die Stellung wird uebernommen, keine
  Automation schaltet (sonst liefe bei Hauptschalter an -> aus "alles aus" samt PC-Herunterfahren).
  Nicht wieder auf "Stand von vorher melden" zurueckbauen.
- Die Automation loest die Not-Aus-Sperre auch bei `box_da`, wenn die Schalter richtig stehen.
- Tisch-Fassung: `--build-property "compiler.cpp.extra_flags=-DTEST_TISCH"`,
  `POST /api/test?haupt=&start=&notaus=&arbeitsplatz=0|1|2&sperre=0|1`.
- Stand 11.12. 13:35: 1.9.0 laeuft in der Box (per Funk). Gemessen beim Neustart: nach 10 s erreichbar,
  beide LEDs an, 2 s spaeter frei (Schalter passten), LEDs nach Licht/Automatik. Home Assistant sah
  nur verfuegbar -> nicht verfuegbar -> an; kein Skript lief, PC und Dosen blieben. Home Assistant
  bekam die Freigabe erst 13 s spaeter mit (Ereignisstrom nach dem Neustart noch nicht verbunden,
  Abfrage alle 15 s). Die Bettlampe ging fuer diese Zeit aus (ihre Automation, wie bei jedem Ausfall
  der Box). **Nicht geprueft:** der Fall "Schalter passen nicht" an der echten Box (Hinweis am Display).
- Stand 11.12. 16:26: in der Box laeuft 1.9.1 (meldet den Beginn ihres Funk-Updates sofort, Attribut `update`
  am Sensor Anlauf, Integration 2.33.0). Seit 2.32.1 verbindet die Integration den Ereignisstrom sofort neu,
  wenn die Box nach einem Ausfall wieder antwortet (`events_anstossen`): Home Assistant sah die Freigabe
  danach 1 s nach der Box statt 13 s.

## Kalender (kalender.py, calendar.py, 2.34.0, 12.12.2026)

- **Fuenfter Geraetetyp: die Kalender-App ueber das Add-on „Kalender-Bruecke".** Max wollte keine eigene
  Integration dafuer („nicht tausende Custom-Integrationen"). Das Add-on liegt nicht hier, sondern in
  `~/projekte/kalender-bruecke` (auf dem HA unter `/addons/kalender_bruecke`, Slug `local_kalender_bruecke`,
  Port 8130); seine Schnittstelle steht in `docs/kalender-bruecke-SPEZIFIKATION.md`.
- **Nur die App schreibt.** Jeder Schreibvorgang hier ist ein Auftrag in der Warteschlange des Add-ons und
  antwortet nur mit einer Auftragsnummer. **Nichts optimistisch in die Liste malen:** die App vergibt die
  Kennung und darf einen Termin verschieben. Nach einem Auftrag wird gleich und nach 60 s nachgesehen;
  die Wartezeit zeigt `sensor.kalender_wartende_auftraege`.
- **Nichts nachrechnen.** Fahrzeit, Anfahrt, Heimweg, Schichtplan kommen fertig aus der App. Die eine
  Ausnahme ist `tag_fuer()`: `POST /arbeit/{tag}` will den Schichttag, und das Ende einer Nachtschicht
  gehoert zum Tag davor.
- **Die Entitaets-IDs stehen fest** (`self.entity_id = "<plattform>.kalender_<schluessel>"`, wie in der
  Spezifikation) und haengen nicht am Namen des Eintrags.
- **Adresse `127.0.0.1`, nie `localhost`.** Im Kern von Home Assistant loest `localhost` nach IPv6 auf, und
  dort antwortet ein durchgereichter Add-on-Port nicht (am 12.12.2026 an Port 8099 gemessen: 127.0.0.1 -> 200,
  localhost -> keine Verbindung).
- **Ein alter Stand bleibt stehen** (2.34.1, Max am 12.12.2026: "sollen aus dem letzten Stand bleiben").
  Die Spezifikation schlaegt vor, die Entitaeten nach zwei Stunden ohne Abgleich auf "nicht verfuegbar" zu
  setzen; dann fiele "arbeitet" genau in der Arbeit ohne Netz aus. Nicht verfuegbar ist nur, wenn das Add-on
  nicht antwortet. Das Alter zeigen `binary_sensor.kalender_handy_frisch` und `sensor.kalender_letzter_abgleich`.
- **Ein Takt:** `/status` jede Minute; Termine (immer mit `blockierungen=1`, der Kalender „Termine" filtert
  selbst), Schichten und Aufgaben alle fuenf Minuten, bei geaendertem `stand` und nach einem Auftrag.
- **Ganztaegig kommt in zwei Sorten** (`ganztags_tage`, 2.35.0, am echten Stand vom 12.12.2026 gesehen):
  eigene Eintraege der App (Feiertage) von Mitternacht bis 23:59:59.999 Ortszeit, aus dem Android-Kalender
  uebernommene (Geburtstage) von Mitternacht bis 23:59:59.999 **UTC**. In Ortszeit gelesen dauerte ein
  Geburtstag zwei Tage. Beginnt ein Eintrag um Mitternacht UTC, zaehlen seine Tage in UTC.
- **Zwei Kalender: Arbeit und Persoenlich** (2.37.0, Max am 12.12.2026 - statt "Termine"/"Vollstaendig" aus
  der Spezifikation). `zur_arbeit()` teilt: Art `info` (Arbeitszeit, Feiertage) und die Fahrten, die an einer
  Arbeitszeit haengen, sind Arbeit; Termine, `block_manuell` und Fahrten zu Terminen sind persoenlich. Geholt wird
  immer mit `blockierungen=1`. "Arbeit" ist nur zum Ansehen (keine Features, Schreiben wird abgelehnt). Die alten
  Entitaeten werden beim Einrichten aus der Registry entfernt. Wo unten "vollstaendiger Kalender" steht, ist
  seither "Arbeit" gemeint.
- **Freie Tage stehen im vollstaendigen Kalender** (2.35.0, Max am 12.12.2026: "wenn ich frei eingetragen
  habe, muss das im Kalender stehen"). Die App schickt Arbeitstage als Eintraege (`info`), freie Tage nicht -
  sie werden aus `/schichten` gebaut (`frei_bloecke`): nur `schicht == "frei"`, also ausdruecklich
  eingetragen, nicht jedes Wochenende; aufeinanderfolgende Tage sind ein Eintrag, uid `frei-<erster Tag>`.
  Aendern/Loeschen wird abgelehnt (Hinweis auf `kalender_schicht_setzen`). Nicht im Kalender "Termine".
- **Dienstbeginn ist nicht Losfahren** (2.36.0, Max am 12.12.2026: "zwei getrennte Stiefel"). Dienstbeginn =
  dort sein (Schichtbeginn minus Vorlauf). Losfahren ist der Beginn der Anfahrt, zu Hause das Ende des
  Heimwegs: `sensor.kalender_abfahrt` und `sensor.kalender_heimkehr` (`arbeitsfahrt()`). Gezaehlt werden nur
  Fahrten, deren `gehoert_zu` auf einen Eintrag der Art `info` zeigt (Arbeitszeit), nicht die zum Zahnarzt -
  und gesucht wird nach der Uhr (naechste Fahrt, die noch nicht vorbei ist), nicht nach dem heutigen Tag.
  Schicht, Dienstbeginn und Dienstende gelten seit 2.36.1 fuer die **laufende Schicht** (`schicht_aktuell`),
  sonst fuer den heutigen Tag - nach Mitternacht in der Nachtschicht also weiter fuer sie, nicht fuer den neuen Tag.
- **Auf die Arbeitszeit-Eintraege der App ist kein Verlass - der Schichtplan gilt** (2.38.0, 14.12.2026). Am
  12.12. schickte die App 35 Arbeitszeit-Eintraege (`info`) samt Anfahrt und Heimweg, am 14.12. nur noch die
  vergangenen (und zwei davon doppelt); alle kommenden Dienste und die Feiertage fehlten, waehrend `/schichten`
  vollstaendig war. Max: "wieso zeigt Arbeit nicht den Schichtplan an?" Der Kalender "Arbeit" ergaenzt darum
  aus dem Plan (`aus_dem_schichtplan()`): jeder Arbeitstag, mit dem sich kein Eintrag der App ueberschneidet,
  und jeder Feiertag ohne Eintrag (uid `schicht-<tag>` / `feiertag-<tag>`). Was die App schickt, geht vor;
  doppelte Eintraege werden beim Abfragen zusammengelegt. **Abfahrt und Heimkehr lassen sich so nicht
  ersetzen**: ohne Anfahrt-Eintrag der App bleibt `sensor.kalender_abfahrt` unbekannt (die Fahrzeit kennt nur
  die App) - und damit bleiben Abfahrt-Seite und Abfahrt-Szene aus. Nicht schaetzen.
- **Die App nennt freie Tage "Arbeit"** (`titel`, entgegen der Spezifikation). `sensor.kalender_schicht`
  sagt an einem Tag ohne Arbeit darum selbst "Frei" bzw. "Feiertag". Die Art geblockter Zeit heisst
  `block_manuell`, nicht `block`.
- **Schreiben an Fahrten und Arbeitszeit wird abgelehnt** (`ARTEN_DER_APP`): die App baut sie selbst, ein
  Auftrag dagegen scheiterte nach zehn Zustellungen still.
- **Das Add-on aus dem ZIP baute nicht** - zwei Gruende, beide in 1.0.1 behoben: der Supervisor 2026.12 gibt
  `BUILD_FROM` nicht mehr mit (Basisbild steht jetzt als Vorgabe im Dockerfile), und `pip install
  aiohttp==3.10.11` wollte unter Python 3.14 uebersetzen (jetzt `apk add py3-aiohttp`). Der Dienst selbst
  besteht eine Pruefung gegen die Spezifikation (30 Punkte, lokal und im gebauten Container).

## Stoppuhr und Timer in der App (2.13, 14.12.2026)

- **Zwei neue Seiten in der Leiste** (`v-stopwatch`, `v-timer`), Aussehen in `assets/ui/zeit.css`, Logik im
  Abschnitt „Stoppuhr und Timer" in app.js. Entstanden als bedienbares Mockup, von Max Stueck fuer Stueck
  entruempelt: **keine Infotexte, kein „+ 1 min", keine Bezeichnung, kein Durchschnitt** - nichts davon
  ungefragt wieder einbauen. „Zuletzt" zeigt genau drei Dauern.
- **Die Anordnung ist ein Block mit festen Abstaenden**, mittig zwischen Kopf und Leiste; das Zifferblatt
  nimmt die Hoehe, die uebrig bleibt (`--blatt`, `--rest`, `--rahmen` in zeit.css, gemessene Werte). Die Teile
  einzeln ueber die Hoehe zu verteilen war die Fassung, die Max „sehr buggy" nannte. Blatt und Haupttaste
  stehen auf beiden Seiten an derselben Stelle; beim Starten springt nichts (beide unteren Gruppen liegen im
  selben Rasterfeld).
- **Ringfarbe des Timers nach dem Anteil der Restzeit** (Max am Beispiel 1 Minute: bis 15 s nichts, 15 -> 10 s
  nach Orange, 10 -> 3 s nach Rot): `TM_ORANGE_AB` 25 %, `TM_ORANGE_DA` 1/6, `TM_ROT_DA` 5 %.
- **Die Stoppuhr lebte bis 2.14 nur in der Seite** (Zeitstempel im `localStorage`, darum laeuft sie ueber ein
  Prozessende weiter; seit 2.15 ist der Stand im Backend der gueltige, siehe „Live-Benachrichtigungen"). **Der Timer liegt im Backend** (`Kurzzeit.kt`, eigene Einstellungsdatei `hawecker_timer`), weil er bei
  geschlossener App klingeln muss; die Seite fragt ueber `Android.timer…()` und bekommt jedes Mal den Stand.
  Ohne Bruecke (Vorschau am Rechner) laeuft er nur in der Seite.
- **Am Klingeln haengt kein Dienst.** Das Ende plant der AlarmManager, die Anzeige oben zaehlt das
  System selbst (Chronometer); seit 2.15 stellt der `TimerService` nur den Balken nach. Geplant wird mit `setExactAndAllowWhileIdle`, **nicht** mit `setAlarmClock`:
  sonst stuende das Timer-Ende im System als „naechster Wecker" (Sperrbildschirm, Sensor der HA-App).
- **Klingeln geht ueber den Weckruf** mit der kuenstlichen ID `TIMER_ID = -98`: `RingService`, `RingPlayer`
  (Standard-Weckton), `RingActivity` mit ring.html im Timer-Zustand (Zeit laeuft ins Minus, „Nochmal" statt
  Schlummern). Die ID ist negativ, damit er nie als klingelnder Wecker gilt: kein `ringing`, keine
  Frage nach Befehlen (`if (!timer)` in `RingService`). Seit 2.14 sieht Home Assistant ihn trotzdem - als
  eigenen Block, siehe den naechsten Abschnitt. Beendet wird ueber `ACTION_TIMER_STOP`, nie ueber
  `ACTION_DISMISS` - sonst bliebe der Stand auf „fertig".
- **Wecker vor Timer.** Laeuft der Timer ab, waehrend ein Wecker klingelt, wartet er (alle 10 s neu) und
  klingelt danach; klingelt der Timer und ein Wecker kommt, uebernimmt der Wecker (`Kurzzeit.verdraengt`,
  `RingActivity.onNewIntent` baut die Seite neu auf).
- **`RingState.seiteId` gehoert zu `seiteOffen`.** Beim Wechsel Wecker -> Timer schliesst die alte Seite erst
  einen Augenblick nach dem Stoppen; ohne die ID hielt der Dienst sie fuer die eigene und oeffnete keine neue
  (im Emulator gemessen: nur der Hinweis oben, 0,3 s nach dem Stoppen des Weckers).
- **Im Emulator geprueft** (AVD `tacho` mit `-read-only`, `wm size 1080x2340`, `wm density 420`, Debug-Bau):
  Timer mit offener App, mit beendetem Prozess und dunklem Bildschirm im erzwungenen Ruhezustand
  (`dumpsys deviceidle force-idle`), Nochmal, Pause/Weiter, Abbrechen, Stopp in der Benachrichtigung, beide
  Reihenfolgen Wecker/Timer, Stoppuhr ueber ein Prozessende. Den Timer-Ablauf von Hand ausloesen:
  `adb root`, dann `am broadcast -n de.starnberg.hawecker/.AlarmReceiver -a de.starnberg.hawecker.TIMER`.
  **Nicht geprueft:** das Samsung-Handy, der Ton, ein Neustart des Handys bei laufendem Timer.
- **Achtung beim Tippen per adb:** die Leiste zeigt nur am aktiven Reiter den Text, die Symbole stehen darum
  je nach Seite woanders.
- Bei entsperrtem Handy legt Android (Emulator, API 34) den Hinweis oben ueber die Weckruf-Seite - beim
  Wecker genauso wie beim Timer; das war schon vor 2.13 so.

## Stoppuhr und Timer in Home Assistant (App 2.14, Integration 2.39.0, 15.12.2026)

- **Zwei Bloecke im gewohnten Rumpf**, `timer` und `stoppuhr`, dazu `device_ts` (`api_version` 4). Darin stehen
  nur Zeitpunkte; gemeldet wird bei jedem Ereignis (Start, Pause, Weiter, Runde, abgelaufen, gestoppt,
  Nochmal, abgebrochen, zurueckgesetzt), nie im Takt - die Regel "kein Hintergrunddienst" gilt weiter.
  Restzeit, Nachlauf und laufende Zeit zaehlt Home Assistant selbst (`kurzzeit.py`, Sekundentakt nur solange
  etwas laeuft; die Stoppuhr nach einer Stunde alle 10 s, der Nachlauf hoechstens 30 min).
- **Ein abgelaufener Timer ist kein Weckruf und bleibt es** (Max am 15.12.2026: "erstmal noch nicht irgendein
  Alarm an der Signalsaeule"). `ringing` bleibt falsch; `test_abgelaufener_timer_ist_kein_weckruf` haelt fest,
  dass weder Licht noch Saeule noch das Protokoll des Weckablaufs etwas davon merken. Nicht ungefragt an den
  Weckablauf haengen - wer etwas will, nimmt `binary_sensor … Timer abgelaufen` in einer eigenen Automation.
- **Die Uhren werden abgeglichen:** `versatz_ms` = Empfangszeit in Home Assistant minus `device_ts`. Alle
  Zeitpunkte der App gehen durch `zeitpunkt()`; nie einen `…_ts` roh mit der Uhr von Home Assistant vergleichen.
- **Die Stoppuhr lebt weiter in der Seite.** `swSichern(ereignis)` legt ihren Stand ueber
  `Android.stoppuhrMelden(json)` im Backend ab (`Kurzzeit.stoppuhrSetzen`, Einstellungsdatei `hawecker_timer`,
  Schluessel `stoppuhr`); gemeldet wird nur, wenn er sich geaendert hat. Die Zeitpunkte `beginn`, `halt`,
  `weiter`, `zurueck` und je Runde `um` gibt es nur fuer Home Assistant - die Anzeige braucht sie nicht.
- **`HaPush` verschluckt nichts mehr.** Frueher fiel eine Meldung weg, wenn gerade eine unterwegs war (`busy`);
  jetzt wird danach noch einmal gesendet (`nochmal`, die wartenden `PendingResult` werden erst dann
  freigegeben). Im Emulator gemessen: drei Runden in 0,5 s kamen alle an. Der Rumpf wird beim Senden gebaut,
  `device_ts` ist also immer frisch.
- **Der Timer meldet aus dem Empfaenger** (`AlarmReceiver`: abgelaufen, Stopp/Nochmal/Pause/Weiter aus der
  Benachrichtigung und von der Weckruf-Seite) und aus der Bruecke (`UiBridge.timer…`). `Kurzzeit.schreiben`
  haelt mit jedem `ereignis` die Zeitpunkte fest; "gestoppt" = klingelte und wurde abgeschaltet (mit
  `nachlauf_ms`), "abgebrochen" = lief noch (in Home Assistant "Zurueckgesetzt").
- **Im Emulator gegen einen Test-Webhook geprueft** (Debug-Bau, `ha_adresse` = `http://10.0.2.2:<port>` in
  `hawecker_prefs.xml`): Stoppuhr mit Runden, Pause, Weiter, Zuruecksetzen; Timer mit Pause/Weiter, Ablauf bei
  offener und bei beendeter App, Nochmal, Abbrechen, Stopp am Schieber (Nachlauf 12,4 s). `ringing` blieb
  ueberall falsch, keine Frage nach Befehlen. **Nicht geprueft:** das Samsung-Handy, der Weg ueber das Internet,
  wie die Entitaeten in Max' Home Assistant aussehen, solange die App 2.14 dort noch nicht installiert ist
  (bis dahin "nicht verfuegbar").

## Live-Benachrichtigungen fuer Timer und Stoppuhr (App 2.15, 15.12.2026)

- **Max: "ich will das timer und stoppuhr auch als live benachtigung angezeigt werden."** Beide sind
  `NotificationCompat` mit `setRequestPromotedOngoing(true)` auf stillen Kanaelen (`hawecker_timer`,
  `hawecker_stoppuhr`, IMPORTANCE_LOW - dieselbe Begruendung wie bei der Vorwarnung).
- **Laeuft etwas, gibt es keinen Kurztext** (`setShortCriticalText`): dann zeigt die Live-Anzeige von Android 16
  den Chronometer des Systems, sekundengenau und ohne Zutun der App. Nur angehalten steht dort die feste Zeit.
- **Timer: der Balken braucht einen Takt, darum `TimerService`** (Vordergrunddienst specialUse wie der
  `VorwarnService`, nur solange der Timer laeuft; Takt = ein Hundertstel der Dauer, 1-15 s). Farbe wie der Ring
  (`Verlauf.timerFarbe`, dieselben Schwellen wie `TM_ORANGE_AB` & Co. in app.js - beide Stellen zusammen aendern).
  Alle Wege gehen ueber `Kurzzeit.anzeigen()`: laeuft -> `TimerService.start`, sonst `TimerService.stop`. Der
  Dienst loest die Benachrichtigung beim Ende vom Dienst (`STOP_FOREGROUND_DETACH`) und stellt sie dann passend
  (angehalten bleibt sie, sonst weg) - ein blosses `stopService` nahme sie weg und sie kaeme flackernd wieder.
  Darf der Dienst nicht starten, steht die Benachrichtigung trotzdem (nur der Balken bleibt stehen).
  **Das Klingeln haengt nicht am Dienst**, das plant weiter der AlarmManager.
- **Stoppuhr: kein Dienst**, der Chronometer zaehlt hoch (`setWhen(seit - summe)`). Die Tasten der
  Benachrichtigung (`ACTION_UHR_HALT/WEITER/RUNDE/NEU` im `AlarmReceiver`) gehen an `Kurzzeit.stoppuhrAktion` -
  **dieselben Schritte wie die Tasten in app.js, an zwei Stellen gepflegt**. Seither ist der Stand im Backend
  der gueltige: die Seite liest ihn beim Oeffnen (`Android.stoppuhr()`, `swLaden`) und nach einer Taste der
  Benachrichtigung (`window.stoppuhrNeu`, ueber die Zuhoerer von `Kurzzeit`); dabei schreibt sie **nicht**
  zurueck. `stoppuhrSetzen` (Seite -> Backend) ruft die Zuhoerer nicht, sonst liefe es im Kreis.
- **Nach einem Neustart des Handys** stellt `Kurzzeit.nachStart` beide Anzeigen wieder her.
- **Im Emulator geprueft** (API 34, Debug-Bau): Balken laeuft mit (5 -> 33 -> 59 -> 87 %, am Ende orange),
  Pause/Weiter/Abbrechen aus der Benachrichtigung bei geschlossener Seite, Ablauf (Dienst und Anzeige weg,
  Weckruf-Seite da), Prozess abgeschossen (Dienst kam von selbst wieder); Stoppuhr mit Runde, Stopp, Weiter,
  Zuruecksetzen aus der Benachrichtigung, offene Seite zieht mit, Antippen oeffnet die Stoppuhr-Seite.
  **Nicht geprueft:** die Live-Anzeige in der Statusleiste selbst (gibt es erst ab Android 16, der Emulator hat
  API 34), das Samsung-Handy, ein Neustart des Handys.

## Timer stoppen aus Home Assistant und genaue Zeitpunkte (App 2.16, Integration 2.41.0, 15.12.2026)

Max: der Timer soll am runden Display stehen, im Minus weiterzaehlen und sich "mit dem Not-Aus wie beim
Wecker" stoppen lassen.

- **`ha_wecker.timer_stoppen`** (`weckbefehl.py`): derselbe Weg wie beim Wecker - seit App 2.16 fragt
  `RingService` auch beim klingelnden Timer nach (`befehl_frage`), die Antwort heisst `timer_stoppen` und
  endet in `ACTION_TIMER_STOP`. Der Timer bleibt kein Weckruf: `weckruf_beenden` ruehrt ihn nicht an,
  `timer_stoppen` keinen Wecker; die Frage eines Timers nimmt nie einen Wecker-Befehl (`_nehmen(timer)`),
  auch nicht, wenn ein Wecker ihn gerade abgeloest hat und seine Frage noch offen ist. Die App schliesst
  dafuer beim Wechsel die alte Frage. Eine Meldung ohne `ringing` verwirft den Befehl nicht mehr, solange
  der Timer klingelt.
- **`weckbefehl.py` darf `kurzzeit.py` nicht einbinden** (Kreis ueber `entity.py`): das Wort der App fuer
  den klingelnden Timer steht dort als `TIMER_KLINGELT_APP = "fertig"`.
- **Genaue Zeitpunkte** am `sensor … Timer`: `ende_ts` (laeuft), `rest_ms` (angehalten), `abgelaufen_ts`
  (klingelt) - Sekunden seit 1970 nach der Uhr von Home Assistant, auf die Millisekunde. Grund (gemessen
  am 15.12.2026): die Sekunden-Sensoren ticken ab dem Empfang der Meldung, nicht auf den Sekundenwechsel
  des Timers, und liegen darum 0-1 s hinter dem Handy (in Max' Lauf 0,01 s und 0,33 s). Die Rundanzeige
  rechnet seit 2.23.0 aus `ende_ts` selbst und trifft das Ende auf rund 50 ms.
- **Am Not-Aus** haengt es in `~/projekte/ha-dashboard-max/ki-automationen/schaltbox-taster.yaml`: klingelt
  der Timer, blinken beide LEDs wie beim Wecker, und der Not-Aus stoppt nur ihn (schaltet nichts aus).
- **Nicht geprueft:** der ganze Weg mit dem echten Handy (App 2.16 muss Max installieren) - im Test nur der
  Befehlsweg der Integration.

## Kopplung Schaltbox <-> Display ueber zwei Adern (R4-Sketch 1.11.0, Rundanzeige 2.21.0, Integration 2.40.0, 15.12.2026)

- **Zweck:** Die Box haengt schwach am WLAN (-83 bis -90 dBm) und fiel nachts fuer 15-46 s aus; dann war der
  Taster tot (Max am 14.12.). Jetzt liest das Display die Box ueber zwei Adern und reicht ihren Stand an Home
  Assistant weiter; LED-Befehle gehen denselben Weg zurueck. **Die Box entscheidet weiter nichts selbst**, das
  Display auch nicht - es reicht nur durch.
- **Verdrahtung:** Arduino I2C-Slave `0x42` an A4 (SDA) / A5 (SCL), Display-ESP32 Master an GPIO 21 / 22, je
  2 kOhm an 3V3, Masse gemeinsam (Schaltbild: `~/projekte/rundanzeige/entwurf/kopplung-schaltbild.svg`). Das
  Protokoll steht im Sketch beim Block "Kopplung": 6 Byte Probe hin, 20 Byte zurueck (Schalterlage, drei Zaehler,
  Echo, Laufzeit, Nummer des letzten LED-Befehls, CRC16), LED-Befehl 11 Byte.
- **Ohne die SMBus-Schwelle geht es nicht - gemessen, nicht vermutet.** Die Leitungen ruhen auf 3,2 V, der RA4M1
  an 5 V will am I2C-Eingang rund 3,5 V fuer HIGH: 196 von 198 Runden scheiterten. `R_IIC1->ICMR3_b.SMBS = 1`
  stellt die Eingaenge um (im Sketch Standard); damit 9709 Runden ohne einen Fehler, Runde hoechstens 20 ms.
  Das Bit **nach** `Wire.begin()` setzen, sonst ueberschreibt die Einrichtung es.
- **Die eingebauten Pull-ups bleiben aus** (`Wire.begin()` schaltet sie ein, sie ziehen nach 5 V): danach
  `R_IOPORT_PinCfg(...)` ohne Pull-up, wie im Sketch. `Wire.write(puffer, n)` im Slave uebergibt nur den Zeiger -
  der Puffer muss statisch sein; die Rueckrufe laufen in der Unterbrechung (keine Strings, kein Netz). Der
  LED-Befehl wird dort unter gesperrten Unterbrechungen gestellt.
- **Die Box schaltet die Kopplung von selbst ein, aber nicht sofort:** 30 s nach dem ersten WLAN, ohne WLAN nach
  150 s. `POST /api/kopplung?an=0` sperrt sie bis zum naechsten Start - das ist der Rettungsweg, falls sich die Box
  an der Kopplung einmal aufhaengt (dann stromlos machen, in den ersten 30 s sperren, per Funk neu bespielen).
  Diese Frist nicht wegkuerzen.
- **Display:** fragt alle 50 ms, meldet jede Aenderung von Schaltern/Zaehlern sofort als Ereignis
  `ha_wecker_box_kopplung` (ueber den WebSocket "Sofortweg", sonst per `POST /api/events/...`), sonst alle 5 s ein
  Lebenszeichen; antwortet die Box 1,5 s nicht, einmal `"da": false`. Die Meldungen stehen in einer Schlange
  (16 Plaetze) und gehen der Reihe nach hinaus. `GET /box/led?ziel=start|nothalt|alle&an=&blinken=&dauer=&wechsel=`
  reicht einen LED-Befehl durch und antwortet erst 200, wenn die Box ihn bestaetigt hat. Statusseite: drei Zeilen
  "kopplung ...". Hinweis am Display "SCHALTBOX antwortet nicht" nur, wenn die Box in Home Assistant "nicht
  verfuegbar" ist **und** 20 s nichts ueber die Adern kam.
- **Integration (`box.py`):** `_kopplung_ereignis` setzt den Stand in `coordinator.data` ein - bewusst **nicht**
  ueber `async_set_updated_data` (das stellte bei jedem Lebenszeichen die Abfrage der Box zurueck). Scheitert die
  Abfrage im WLAN und ist die Kopplung frisch (Lebenszeichen juenger als 12 s), gilt der Stand weiter
  (`_box_weg`, Attribut `weg` = wlan / display / keiner am Binaersensor "Verbindung ueber das Display").
  LED-Befehle (`/api/led/...`) gehen dann an das Display (Adresse aus dem Ereignis, `von`); Matrix und alles
  andere nicht.
- **Zwei Wege heisst: Meldungen koennen sich ueberholen.** `_ordnen` laesst je Eingang nie einen aelteren Stand
  ueber einen neueren (Rang = 2 x Zaehler + losgelassen) - sonst zaehlte ein Druck doppelt oder ein Taster bliebe
  "gedrueckt" stehen. Das gilt nur, solange die Kopplung in den letzten 60 s etwas gemeldet hat; ohne Kopplung
  ist alles wie vor 2.40.0. Ein Neustart der Box wird aus ihrer Laufzeit erkannt (`_neustart_pruefen`), nicht aus
  den Zaehlern, und hebt die Ordnung auf - sonst hinge nach einem Neustart der alte Stand fest.
- **Grenzen:** Der Anlauf der Box brauchte bis 1.11.0 ihr WLAN (seit 1.12.0 nicht mehr, siehe den Abschnitt darunter). Nach einem Neustart
  von Home Assistant ohne WLAN der Box gibt es keinen Stand, in den sich die Meldungen einsetzen liessen - der
  Eintrag wartet dann wie bisher. Ueber die Adern kommen nur 16 Bit je Zaehler (werden am bekannten Stand
  fortgesetzt).
- Im Test stellt die eingefrorene Uhr nach `freezer.tick` die Abfrage faellig: die Mock-Antwort der Box muss zum
  gespielten Stand passen (`box_meldet` im Neustart-Test), sonst "meldet" die Box den alten Stand zurueck.
- **Am Geraet gemessen (15.12., Testplatz):** Kopplung 27 s nach dem Update von selbst an; Ereignisse 2-8 ms nach
  dem Lesen in Home Assistant; LED-Befehl ueber das Display nach 60 ms bestaetigt und von der Box ausgefuehrt.
- Das Funk-Update der Box dauerte am 15.12. zweimal rund 26-78 s und einmal mehrere Minuten (WLAN -87 dBm); das
  Werkzeug meldete "Zeit abgelaufen", die Box kam danach von selbst mit der neuen Fassung.

## Schaltbox ohne eigenes WLAN benutzbar, Repeater-Suche (R4-Sketch 1.12.0, Rundanzeige 2.24.0, 15.12.2026)

Max, nachdem die Box am neuen Platz zwar lief, aber im WLAN nicht erreichbar war und darum nie frei wurde: "genau
deswegen haben wir doch die Verbindung zwischen Arduino und ESP gemacht ... im Hintergrund laeuft es dann halt
ueber ein ESP. Und ich bekomme eigentlich nicht viel davon mit."

- **Freigabe ueber das Kabel.** Solange die Box nicht frei ist, schickt das Display ihr jede Sekunde den Stand von
  Home Assistant (I2C-Meldung `0xB3`, 4 Byte: Bits 0 bekannt, 1 Lichtautomatik, 2 Licht, 3-4 Arbeitsplatz, 5
  Not-Aus-Sperre; die Werte stehen als Zeile `anlauf=` in der Vorlage des Displays). `anlaufUeberKabel()` in der Box
  nimmt ihn, wenn er juenger als 5 s ist, und geht **vor** der Frage ueber WLAN (die haelt bei schwachem WLAN die
  Schleife auf). Die Box bestaetigt mit Bit 7 der Lage; nur dann bildet das Display den Schalter-Hinweis selbst
  (dieselbe Regel wie `anlaufSchalterStimmen`) - mit einer aelteren Box bleibt "BOX MELDET SICH AN".
- **Ohne WLAN startet die Kopplung nach 90 s** (vorher 150 s). Die 30 s nach dem ersten WLAN bleiben (Rettungsweg).
- **Der Stille-Neustart bleibt, auch wenn das Display die Box liest** (1.12.1). 1.12.0 liess ihn dann aus; am
  15.12.2026 um 17:22:52 - 24 min nach dem Start - antwortete die Box nicht mehr im WLAN (Ping ging, Port 80
  abgelehnt, ueber die Adern lief sie weiter, ein Neustart-Befehl ueber das Kabel wirkte erst nach 43 s: die Schleife
  kroch) und waere so stehen geblieben. Ursache ungeklaert (derselbe Zustand wie am 8.12. und wie die Saeule seit
  15.12. 13:57); ein Neustart heilte es.
- **Home Assistant merkt den letzten Stand der Box** (2.43.0, `box.py` "Gemerkter Stand", Store
  `ha_wecker.schaltbox_stand.<entry_id>`, alle 15 min nach einer gelungenen Abfrage). Antwortet die Box beim
  Einrichten nicht, laedt der Eintrag trotzdem (`async_aus_gemerktem_stand`, nur mit Kopplung Fassung 2): alles
  "nicht verfuegbar" und im Anlauf, bis das Display sie meldet - die erste Meldung gilt ganz (wie nach einem
  Neustart der Box, `_erst_ueber_display`). Ohne gemerkten Stand wartet der Eintrag wie bisher. Vorher war die Box
  nach einem HA-Neustart ohne ihr WLAN trotz Kabel tot (15.12., vier Minuten). Am Geraet ist dieser Fall nicht
  nachgestellt, nur im Test.
- **Neustart ueber das Kabel:** `http://rundanzeige/box/neustart` (Meldung `0xB4`).
- **Repeater-Suche (`funkPflegen`)**: 20 s nach jedem Verbinden und danach alle 10 min bei schwachem Empfang
  (< -70 dBm) sucht die Box (`WiFi.scanNetworks`), und ist ein anderer Zugangspunkt 8 dB staerker, verbindet sie bis
  zu viermal neu, bis sie an ihm haengt (der Baustein nimmt keine Wunschadresse an). Gelingt es nicht, waechst der
  Abstand bis 2 h. Stand in `/api/state` unter `funk`. Am 15.12. am Platz der Box: sie haengt schon am staerksten,
  den sie hoert (repeater2eg, -85 dBm) - mehr gibt der Platz nicht her, die Rettung ist das Kabel.
- **Pruefen ohne Neustart:** `POST /api/anlauf?neu=1&kabel=1` stoesst den Anlauf neu an und laesst dafuer nur den Weg
  ueber das Display gelten; `anlauf.grund` in `/api/state` sagt, wodurch freigegeben wurde. Gemessen am 15.12.:
  frei nach 2,0 s, Grund "ueber das Display", Home Assistant sah nur verfuegbar -> nicht verfuegbar -> an, keine
  Automation schaltete. **Nicht geprueft:** ein Einschalten ganz ohne WLAN und der Schalter-Hinweis am Display.
- Freier Speicher der Box mit 1.12.0: 4,1 kB (`ram_frei`) - vor weiteren Feldern im JSON darauf sehen.

## Der Fehlgriff vom 15.12.2026 und was daraus folgt (Integration 2.42.0, funkupdate.py)

- `./funkupdate.py --help` hat das **Saeulen-Programm auf die Schaltbox** gespielt: keine Hilfe, unbekannte Schalter
  uebergangen, Vorgabe-Adresse .81 (dort sitzt die Box). Jetzt: `--help` zeigt die Hilfe, unbekannte Schalter brechen
  ab, die Vorgabe ist je Geraet richtig (.44 / .81), und **aufgespielt wird nur, wenn `typ` in `/api/state` zum
  Programm passt** (sonst `--trotzdem`). Ein Werkzeug nie probeweise starten - den Quelltext lesen.
- Home Assistant hat dabei die Eintraege verdreht (Saeulen-Eintrag auf die Box, Kennungen `ehemals-`, Entitaeten der
  Box doppelt). **Seit 2.42.0 aendert `_board_umgewidmet` nichts mehr:** gehoert die MAC zu einem Eintrag anderer Art,
  wird die Anmeldung abgelehnt (`anderes_geraet`) und es gibt eine Meldung in Home Assistant; kommt das richtige
  Programm zurueck, verschwindet sie. Soll ein Board wirklich die Aufgabe wechseln: alten Eintrag von Hand loeschen.
- **Home Assistant nie anhalten oder neu starten und nie in `.storage` schreiben, ohne Max vorher zu fragen** - auch
  nicht, um einen eigenen Fehler zu reparieren (so geschehen am 15.12., Max war zu Recht veraergert).
- **Was Claude in Max' Home Assistant darf** (Max am 15.12.2026 abends): neu starten ja, **stoppen nie**; frei
  entscheiden an der Schaltbox, an dieser Integration und am Max-Dashboard - alles andere in Home Assistant ist tabu.

## Zimmersteuerung an der Schaltbox (zimmer.py, 2.44.0, 15.12.2026)

Max: "eine Automatisierung ist immer sehr, wenn man was anderes macht, als die Automatisierung erwartet,
funktioniert sie dann nicht. Das moechte ich gerne halt, dass das bei der Integration nicht so passiert." Die drei
Automationen aus `~/projekte/ha-dashboard-max/ki-automationen` (schaltbox-taster, bettlampe, bettlampe-ausgleich)
sind hier nachgebaut - ihr Kopftext dort beschreibt weiter, was Max wollte.

- **Ein Zustand, daraus das Bild.** `_led_soll()` und `_bett()` rechnen bei jedem Anlass aus der ganzen Lage und
  senden nur bei Aenderung. Wer etwas dazubaut, haengt es in diese Rechnung und schreibt keine Schrittfolge
  ("erst blinken, dann zurueckstellen") - genau daran hingen die Automationen.
- **Eingerichtet in den Optionen der Box** (`zimmer`: Entitaeten und Werte, Vorgaben in `VORGABE`; Max' Stand liegt
  in `ha-dashboard-max/zimmer.json`). Ohne die Option gibt es nichts. Gearbeitet wird nur, solange
  `switch.<box>_zimmersteuerung` an ist; aus = mitlesen. Der Optionsdialog der Box behaelt jetzt die uebrigen
  Optionen (frueher ersetzte er alle).
- **Der Taster wird am Zaehler der Box gelesen** (`_start`), am Coordinator, nicht ueber Entitaeten: kurz (nach
  0,4 s ohne zweiten Druck), lang (0,6 s), doppelt. Die Box zaehlt beim Druecken.
- **Dimmen**: `Light.Set` mit Uebergangszeit bis ans Ende, beim Loslassen ein zweites auf den gerechneten Wert;
  nennt das Display binnen 0,4 s seine Zahl (`dimmwert`), gilt die. **Nie `Light.DimUp/DimDown/DimStop`**: beim
  Stopp sprang der Dimmer 2-9 % weiter (gemessen). Die Aufgabe laeuft als Hintergrundaufgabe - sie wartet auf den
  Menschen, und `async_block_till_done()` wuerde sonst haengen.
- **Die Uhr der Steuerung ist `zimmer._jetzt()`**, im Test von Hand gestellt (`_Uhr`). Nie `time.monotonic` selbst
  ersetzen - die Ereignisschleife misst damit.
- **Im Test brauchen Hauptschalter und Not-Aus steigende Zaehler** (`_Schalter`): ohne haelt `_ordnen` die Meldung
  fuer veraltet und nichts kommt an.
- **Merker im Store** (`ha_wecker.zimmer.<entry_id>`); `spiegel` schreibt einzelne in alte Helfer zurueck, solange
  Rundanzeige, Box und Dashboard sie dort lesen (Sperre, Dimm-Richtung ...). `helfer` holt beim ersten Einschalten
  einmal den Stand der alten Helfer.
- "Alles an"/"alles aus" am Arbeitsplatz bleiben die zwei Skripte; die Steuerung startet und bricht sie nur ab.
- **Hauptschalter und Not-Aus nie vortaeuschen** (der Aus-Ablauf faehrt den PC herunter, auf dem Claude laeuft).

## Schicht-Wecker (App 2.17/2.18, Integration 2.68.0/2.69.0, 19.12.2026)

- **Max: "Wecker fuer Schichten" - Nachtschicht 14 Uhr, Fruehschicht 5 Uhr, frei 9 Uhr.** Ein Wecker hat
  statt Wochentagen `schichten` (Arten von Tagen).
- **Er klingelt am Tag NACH der Schicht - bei jeder Schicht.** 2.17/2.68.0 liess ihn am Tag der Schicht
  klingeln (den Nacht-Wecker also am Nachmittag davor). Max am selben Tag, zweimal: "Das habe ich mir nicht
  vorgestellt. Nachtschicht am Sonntag auf Montag - am Montag soll der Wecker klingeln, wo ich Nacht
  eingestellt habe." Und als ich nur die Nachtschicht verschob: "Nicht nur die Nachtschicht, bei jeder
  Schicht. Das ist ja das, wo ich dann aufstehen soll am naechsten Tag." Die Uhrzeit eines Schicht-Weckers
  ist also die, zu der er nach dieser Schicht aufsteht. Nicht wieder umdrehen, keine Sonderfaelle dazubauen.
- **Folge, die ich Max genannt habe (seine Antwort steht aus):** am ersten Fruehdienst nach freien Tagen
  klingelt der Frei-Wecker, nicht der Frueh-Wecker - der Tag davor war frei.
- **Die Regel steht nur in `kalender.wecktage_aus`** (seit 2.69.0); die App bekommt das Ergebnis und schlaegt
  nach (`Schichtplan.arten`). Darum hat das Update von Home Assistant allein auch die App 2.17 berichtigt.
- **Art eines Tages** (`kalender.tagesart`): die eingetragene Schicht, sonst `arbeit` (Arbeitstag ohne
  Eintrag) oder `frei`. Die Namen stehen an drei Stellen und gehoeren zusammen: `TAGESARTEN` in kalender.py,
  `Schichtplan.NAMEN` in der App, `SCHICHT` in app.js.
- **Der Plan kommt mit der Antwort auf den Webhook** (`schichtplan_fuer_app`, ab gestern; Tag -> wessen
  Wecker dort klingelt, nicht die rohe Schicht des Tages), nicht ueber einen
  eigenen Weg. Die App legt ihn ab (`Schichtplan.kt`, Einstellungsdatei `hawecker_schichtplan`) und rechnet
  selbst (`Alarm.occurrences`); `AlarmStore.all` laedt ihn, bevor ein Wecker gefragt wird. Ein alter Plan gilt
  weiter. Tage, die der Plan nicht kennt, gibt es nicht - lieber kein Termin als ein geratener.
- **Aendert sich der Plan** (`Schichtplan.uebernehmen` vergleicht nur ab heute - dass vorn jeden Tag einer
  wegfaellt, ist keine Aenderung): neu planen, Seite neu zeichnen, noch einmal melden (`HaPush.planAusAntwort`).
- **Auffrischen:** solange ein Schicht-Wecker an ist, alle zwei Stunden ein ungenauer Alarm
  (`AlarmScheduler.planHolenPlanen`, `ACTION_PLAN`) - eine Meldung, die Antwort traegt den Plan. Kein Dienst.
- **Home Assistant rechnet selbst** (`_termin_rechnen(alarm, jetzt, arten)`), wie bei den Wochentagen; ohne
  Plan gilt `next_trigger` der App. `_setup_kalender` schickt `SIGNAL_WECKER_ALLE`, wenn sich die Wecktage
  aendern - sonst merkten Weckablauf und Stromplan eine verschobene Schicht erst bei der naechsten Meldung.
- **Sichern ohne gewaehlte Schicht wird abgelehnt** (der Wecker haette nie einen Termin); ein Schicht-Wecker
  ohne Termin zeigt an der Kachel "kein Schichtplan" bzw. "kein Termin im Plan".
- **Im Emulator gegen einen Test-Webhook geprueft** (API 34): anlegen ueber die Seite, Plan kommt mit der
  Antwort, geaenderter Plan zieht die Weckzeit nach (zweite Meldung mit dem neuen Termin), Klingeln zur
  gestellten Minute, danach der naechste passende Tag, Neustart der App ohne Netz plant aus dem abgelegten
  Plan. Nach der ersten Korrektur (nur Nacht verschoben) im Emulator: Nacht-Wecker "Mo 21.12." bei
  Nachtschicht ab So 20.12. Die endgueltige Regel (jede Schicht) aendert nur `wecktage_aus` und ist dort
  mit Tests belegt, im Emulator nicht noch einmal gefahren. **Nicht geprueft:** das
  Samsung-Handy, der Zwei-Stunden-Takt im echten Leerlauf, Max' echter Plan in der App.

## Mehrere Wecker auf einmal (App 2.18, 19.12.2026)

- **Max: "mehrere Wecker auf einmal auswaehlen und zum Beispiel loeschen".** Knopf "Auswählen" oben rechts auf
  der Weckerseite; dann waehlt ein Tipp die Kachel (Haken statt Schalter), und statt der Leiste unten steht
  Alle / Ein / Aus / Löschen (`wahlSetzen`, `wahlKippen` in app.js). Alles in der Seite, kein Kotlin: am Ende
  geht die ganze Liste wie immer ueber `save()`.
- **Loeschen braucht zwei Tipps** ("2 löschen?", faellt nach 3,5 s zurueck) - kein Dialog, aber auch kein
  Versehen. Zurueck-Geste und "Fertig" beenden die Auswahl; lange druecken tut in der Auswahl nichts.
- Der Einstieg ist ein Knopf und nicht langes Druecken: das oeffnet seit jeher das Bearbeiten.
- Im Emulator geprueft: waehlen, zwei loeschen (Rueckfrage, Zurueckfallen), Alle + Aus, Zurueck-Geste.

## Musikmodus (zimmer.py, 2.75.0, 27.12.2026)

- **Max: Knopf am Dashboard "Musikmodus" / "Musikmodus beenden".** `switch.<box>_musikmodus` (`ZimmerMusik`,
  `zimmer.musik_setzen`): Hauptlicht aus, die Bettlampe wird nicht mehr angefasst (`_bett`, `_bett_folgt`,
  `_bettlampe_gemeldet` kehren um - Max stellt ihren Musikmodus in der Govee-App, ueber die Integration stuerzt
  die Lampe ab), kein Abendmodus, beide LEDs der Box `bunt` im Wechsel (`musik_takt_ms`, fester Takt - **nicht**
  der Rhythmus des Liedes). Beenden bringt das Licht zurueck, wenn es vorher an war; Hauptschalter aus und
  Not-Aus beenden ihn. Der Wecker geht vor.
- Der PC haengt am selben Schalter: die PC-Wache (`ha-dashboard-max/pc-wache`) startet beim Wechsel auf an
  Spotify und danach die Karaoke-App im Vollbild (KWin-Skript), beim Ausschalten verlaesst sie das Vollbild.
- **Offen:** LEDs im echten Musikrhythmus und etwas am Display (Rundanzeige) - nicht gebaut.

## Abwesend (zimmer.py, 2.76.0, 30.12.2026)

Max: "Ich bin jetzt fuer die naechsten Tage nicht da" - Schalter `switch.…_schaltbox_abwesend`
(`Zimmer.abwesend_setzen`). Solange er an ist:

- `_tut_was()` ist falsch: kein Taster der Box, kein Wecker/Timer, keine Bettlampe, kein Abendmodus. Auch der
  Weckablauf (`ablauf._ausfuehren`), das Ersatz-Wecken und das Einschalten der Saeulen-Dose (`strom._schalten`)
  ruhen - sie fragen `zimmer.abwesend(hass)`.
- Die Helligkeits-Automatik geht aus und bleibt aus (wer sie einschaltet, bekommt sie wieder ausgeschaltet).
- Beide RGB-LEDs zeigen den Effekt `saege` (Box-Firmware ab 1.20.0, Kabelweg ueber das Display ab Rundanzeige
  2.45.0): weich von aus bis voll, hart zurueck, abwechselnd `abwesend_farbe` (weiss) und `abwesend_farbe2` (rot).
- Das Display zeigt nur die Uhr: seine Vorlage liest den Schalter (`weg`) und blendet alles andere aus.
- Wandtaster: `abwesend_taster` (input_select des Dimmer-Skripts) bekommt `weiterleiten` - der Taster schaltet
  nichts. Drei Druecke binnen `abwesend_drucke_s` (auch als double/triple_push gemeldet) beenden den Modus.
  Faellt Home Assistant 30 s aus, schaltet der Dimmer von selbst auf "normal" zurueck (sein Skript).
- Hauptlicht (2.76.1, Max' Korrektur): es geht nie von selbst an. Von `abwesend_vor_min` vor Sonnenuntergang bis
  `abwesend_nach_min` nach Sonnenaufgang ist der Wandtaster ein normaler Taster (input_select auf `normal`),
  am Tag abgekoppelt; am Ende der Zeit geht das Licht aus.
- Bettlampe und die Dosen der Saeule (`wecker_an`, `abend_aus`) gehen aus und bleiben aus (`_abwesend_ruhe`).
- Startet die Box neu, haengt sie im Anlauf ("Hauptschalter auf ... stellen") - es ist niemand da, darum gibt
  `_abwesend_freigeben` sie ueber `/api/anlauf?frei=1` frei. Die Schalter werden dabei nicht vorgetaeuscht.
