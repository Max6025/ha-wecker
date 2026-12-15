package de.starnberg.hawecker

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject

/**
 * Der Timer (Seite "Timer" der Oberflaeche, seit 2.13). Sein Stand liegt hier
 * und nicht in der Seite, weil er auch bei geschlossener App klingeln muss.
 *
 * Das Ende wird ueber den AlarmManager geplant, und erst wenn es klingelt,
 * startet der Weckruf-Dienst (RingService) wie bei einem Wecker - mit der
 * kuenstlichen ID [AlarmReceiver.TIMER_ID]. Solange der Timer laeuft, stellt
 * der [TimerService] nur den Balken der Live-Benachrichtigung nach (seit 2.15);
 * am Klingeln haengt er nicht.
 *
 * Geplant wird mit setExactAndAllowWhileIdle und bewusst NICHT mit
 * setAlarmClock: sonst stuende das Ende des Timers im System als "naechster
 * Wecker" (Sperrbildschirm, Wecker-Symbol, Sensor der Home-Assistant-App).
 *
 * Home Assistant sieht den Timer seit 2.14 als eigenen Block "timer" im
 * Webhook-Rumpf ([haJson]) - aber nie als klingelnden Wecker: die ID ist
 * negativ, `ringing` bleibt falsch, und damit laeuft dort kein Weckablauf
 * (Licht, Saeule). Gemeldet wird wie bei den Weckern nur, wenn sich etwas
 * aendert; die laufende Zeit rechnet Home Assistant selbst aus den Zeitpunkten.
 *
 * Hier liegt auch der Stand der Stoppuhr. Gezeichnet wird sie in der Seite
 * (app.js), die ihren Stand bei jeder Aenderung hier ablegt; seit 2.15 kann
 * auch die Benachrichtigung sie bedienen ([stoppuhrAktion]), und die Seite
 * liest beim Oeffnen den Stand von hier.
 */
object Kurzzeit {

    const val NEU = "neu"
    const val LAEUFT = "laeuft"
    const val PAUSE = "pause"
    /** Abgelaufen und klingelt gerade. */
    const val FERTIG = "fertig"

    // Was zuletzt passiert ist (Feld "ereignis" fuer Home Assistant)
    private const val E_GESTARTET = "gestartet"
    private const val E_NOCHMAL = "nochmal"
    private const val E_ANGEHALTEN = "angehalten"
    private const val E_FORTGESETZT = "fortgesetzt"
    private const val E_ABGELAUFEN = "abgelaufen"
    /** Klingelte und wurde abgeschaltet. */
    private const val E_GESTOPPT = "gestoppt"
    /** Lief noch und wurde abgebrochen. */
    private const val E_ABGEBROCHEN = "abgebrochen"
    /** Klingelte, dann kam ein Wecker und hat uebernommen. */
    private const val E_ABGELOEST = "vom_wecker_abgeloest"
    /** Das Handy war aus, als er ablief. */
    private const val E_VERPASST = "verpasst"

    private const val REQ_ENDE = 400021
    private const val REQ_ZEIGEN = 400022
    private const val REQ_ZEIGEN_UHR = 400023
    private const val MAX_S = 23 * 3600 + 59 * 60 + 59
    private const val ZULETZT_MAX = 3
    /** Liegt das Ende beim Einschalten des Handys laenger zurueck, klingelt nichts mehr. */
    private const val VERPASST_MS = 10 * 60 * 1000L

    private val lock = Any()
    private val listeners = ArrayList<() -> Unit>()

    private fun p(ctx: Context) = ctx.getSharedPreferences("hawecker_timer", Context.MODE_PRIVATE)

    class Stand(
        val zustand: String,
        /** Gewaehlte Dauer in Sekunden. */
        val grund: Int,
        /** Uhrzeit des Ablaufs (ms), gilt bei [LAEUFT] und [FERTIG]. */
        val ende: Long,
        /** Restzeit (ms), gilt bei [PAUSE]. */
        val rest: Long,
        /** Zuletzt benutzte Dauern in Sekunden, die neueste zuerst. */
        val zuletzt: List<Int>
    )

    fun stand(ctx: Context): Stand {
        val s = p(ctx)
        val zuletzt = ArrayList<Int>()
        runCatching {
            val a = JSONArray(s.getString("zuletzt", "[]"))
            for (i in 0 until a.length()) zuletzt.add(a.getInt(i))
        }
        return Stand(
            s.getString("zustand", NEU) ?: NEU,
            s.getInt("grund", 0),
            s.getLong("ende", 0L),
            s.getLong("rest", 0L),
            zuletzt
        )
    }

    /**
     * [ereignis] ist das, was gerade passiert ist - fuer Home Assistant, das
     * daran und an den Zeitpunkten sieht, wann gestartet, angehalten,
     * fortgesetzt, abgelaufen und gestoppt wurde.
     */
    private fun schreiben(
        ctx: Context, zustand: String, grund: Int, ende: Long, rest: Long,
        zuletzt: List<Int>? = null, ereignis: String? = null
    ) {
        val e = p(ctx).edit()
            .putString("zustand", zustand)
            .putInt("grund", grund)
            .putLong("ende", ende)
            .putLong("rest", rest)
        if (zuletzt != null) e.putString("zuletzt", JSONArray(zuletzt).toString())
        if (ereignis != null) {
            val jetzt = System.currentTimeMillis()
            e.putString("ereignis", ereignis).putLong("ereignis_ts", jetzt)
            when (ereignis) {
                E_GESTARTET, E_NOCHMAL ->
                    e.putLong("gestartet_ts", jetzt).putLong("angehalten_ts", 0L).putLong("fortgesetzt_ts", 0L)
                        .putLong("abgelaufen_ts", 0L).putLong("gestoppt_ts", 0L).putLong("nachlauf_ms", 0L)
                E_ANGEHALTEN -> e.putLong("angehalten_ts", jetzt)
                E_FORTGESETZT -> e.putLong("fortgesetzt_ts", jetzt)
                E_ABGELAUFEN -> e.putLong("abgelaufen_ts", ende)
                // wie lange es geklingelt hat, bis jemand abgeschaltet hat
                E_GESTOPPT, E_ABGELOEST ->
                    e.putLong("gestoppt_ts", jetzt)
                        .putLong("nachlauf_ms", (jetzt - p(ctx).getLong("abgelaufen_ts", jetzt)).coerceAtLeast(0L))
                E_ABGEBROCHEN, E_VERPASST -> e.putLong("gestoppt_ts", jetzt).putLong("nachlauf_ms", 0L)
            }
        }
        // commit: der Empfaenger liest den Stand gleich danach in einem anderen Aufruf
        e.commit()
    }

    /** Fuer die Oberflaeche (app.js, tmRuf). */
    fun json(ctx: Context): String {
        val s = stand(ctx)
        // "fertig" ohne laufenden Weckruf-Dienst (Prozess beendet): fuer die Seite ist das "neu"
        val zustand = if (s.zustand == FERTIG && RingState.ringingId != AlarmReceiver.TIMER_ID) NEU else s.zustand
        return JSONObject()
            .put("zustand", zustand)
            .put("grund", s.grund)
            .put("dauer", s.grund * 1000L)
            .put("ende", s.ende)
            .put("rest", s.rest)
            .put("zuletzt", JSONArray(s.zuletzt))
            .toString()
    }

    // ------------------------------------------------------------------ Home Assistant

    private fun oderNull(v: Long): Any = if (v > 0L) v else JSONObject.NULL

    /**
     * Block "timer" im Webhook-Rumpf (ApiPayload). Zeitpunkte in Millisekunden
     * nach der Uhr des Handys; Home Assistant gleicht sie ueber `device_ts` mit
     * seiner eigenen Uhr ab und zaehlt Restzeit und Nachlauf selbst.
     */
    fun haJson(ctx: Context): JSONObject {
        val s = stand(ctx)
        val q = p(ctx)
        val zustand = if (s.zustand == FERTIG && RingState.ringingId != AlarmReceiver.TIMER_ID) NEU else s.zustand
        val jetzt = System.currentTimeMillis()
        val rest: Any = when (zustand) {
            LAEUFT -> (s.ende - jetzt).coerceAtLeast(0L)
            PAUSE -> s.rest
            else -> JSONObject.NULL
        }
        return JSONObject()
            .put("zustand", zustand)
            .put("dauer_s", s.grund)
            .put("ende_ts", if (zustand == LAEUFT || zustand == FERTIG) oderNull(s.ende) else JSONObject.NULL)
            .put("rest_ms", rest)
            .put("gestartet_ts", oderNull(q.getLong("gestartet_ts", 0L)))
            .put("angehalten_ts", oderNull(q.getLong("angehalten_ts", 0L)))
            .put("fortgesetzt_ts", oderNull(q.getLong("fortgesetzt_ts", 0L)))
            .put("abgelaufen_ts", oderNull(q.getLong("abgelaufen_ts", 0L)))
            .put("gestoppt_ts", oderNull(q.getLong("gestoppt_ts", 0L)))
            .put("nachlauf_ms", q.getLong("nachlauf_ms", 0L))
            .put("ereignis", q.getString("ereignis", null) ?: JSONObject.NULL)
            .put("ereignis_ts", oderNull(q.getLong("ereignis_ts", 0L)))
            .put("zuletzt_s", JSONArray(s.zuletzt))
    }

    /**
     * Die Seite legt den Stand der Stoppuhr ab (app.js, swSichern). Liefert
     * true, wenn er sich geaendert hat - nur dann wird Home Assistant gemeldet.
     */
    fun stoppuhrSetzen(ctx: Context, json: String): Boolean {
        val neu = runCatching { JSONObject(json) }.getOrNull() ?: return false
        val text = neu.toString()
        if (text.length > 200_000 || text == p(ctx).getString("stoppuhr", null)) return false
        p(ctx).edit().putString("stoppuhr", text).commit()
        Notifications.showStoppuhr(ctx)
        return true
    }

    /** Der abgelegte Stand, wie die Seite ihn schreibt - sie liest ihn beim Oeffnen (app.js). */
    fun stoppuhrText(ctx: Context): String = p(ctx).getString("stoppuhr", "") ?: ""

    private fun uhr(ctx: Context): JSONObject =
        runCatching { JSONObject(p(ctx).getString("stoppuhr", "{}") ?: "{}") }.getOrDefault(JSONObject())

    class Uhr(
        val laeuft: Boolean,
        /** Gelaufene Zeit bis zum letzten Start (ms). */
        val summe: Long,
        /** Uhrzeit des letzten Starts (ms), gilt wenn sie laeuft. */
        val seit: Long,
        /** Uhrzeit des ersten Starts (ms). */
        val beginn: Long,
        val runden: Int,
        val letzteRunde: Long
    )

    /** Fuer die Benachrichtigung. */
    fun stoppuhrStand(ctx: Context): Uhr {
        val s = uhr(ctx)
        val runden = s.optJSONArray("runden") ?: JSONArray()
        val letzte = runden.optJSONObject(runden.length() - 1)
        val jetzt = System.currentTimeMillis()
        return Uhr(
            s.optBoolean("laeuft", false),
            s.optLong("summe", 0L).coerceAtLeast(0L),
            s.optLong("seit", 0L).coerceAtMost(jetzt),
            s.optLong("beginn", 0L),
            runden.length(),
            letzte?.optLong("zeit", 0L) ?: 0L
        )
    }

    const val UHR_HALT = "halt"
    const val UHR_WEITER = "weiter"
    const val UHR_RUNDE = "runde"
    const val UHR_NEU = "neu"

    /**
     * Bedienung der Stoppuhr aus der Benachrichtigung - dieselben Schritte wie die
     * Tasten der Seite (app.js, sw-k-haupt / sw-k-runde / sw-k-neu). Eine offene
     * Seite erfaehrt es ueber die Zuhoerer und liest den Stand neu.
     */
    fun stoppuhrAktion(ctx: Context, was: String): Boolean {
        synchronized(lock) {
            val s = uhr(ctx)
            val jetzt = System.currentTimeMillis()
            val laeuft = s.optBoolean("laeuft", false)
            val summe = s.optLong("summe", 0L).coerceAtLeast(0L)
            val seit = s.optLong("seit", 0L).coerceAtMost(jetzt)
            val runden = s.optJSONArray("runden") ?: JSONArray()
            val ereignis: String
            when (was) {
                UHR_HALT -> {
                    if (!laeuft) return false
                    s.put("summe", summe + (jetzt - seit)).put("laeuft", false).put("halt", jetzt)
                    ereignis = "angehalten"
                }
                UHR_WEITER -> {
                    if (laeuft) return false
                    val erster = summe == 0L && runden.length() == 0
                    if (erster) s.put("beginn", jetzt).put("halt", 0L).put("weiter", 0L) else s.put("weiter", jetzt)
                    s.put("seit", jetzt).put("laeuft", true)
                    ereignis = if (erster) "gestartet" else "fortgesetzt"
                }
                UHR_RUNDE -> {
                    if (!laeuft) return false
                    // auf Hundertstel abgeschnitten wie die Anzeige
                    val gesamt = (summe + (jetzt - seit)) / 10 * 10
                    val zeit = gesamt - (runden.optJSONObject(runden.length() - 1)?.optLong("gesamt", 0L) ?: 0L)
                    if (zeit <= 0L) return false
                    runden.put(JSONObject().put("zeit", zeit).put("gesamt", gesamt).put("um", jetzt))
                    s.put("runden", runden)
                    ereignis = "runde"
                }
                UHR_NEU -> {
                    if (laeuft || (summe == 0L && runden.length() == 0)) return false
                    s.put("summe", 0L).put("seit", 0L).put("runden", JSONArray())
                        .put("beginn", 0L).put("halt", 0L).put("weiter", 0L).put("zurueck", jetzt)
                    ereignis = "zurueckgesetzt"
                }
                else -> return false
            }
            s.put("ereignis", ereignis).put("ereignisUm", jetzt)
            p(ctx).edit().putString("stoppuhr", s.toString()).commit()
            Notifications.showStoppuhr(ctx)
        }
        melden()
        return true
    }

    /** Block "stoppuhr" im Webhook-Rumpf, aus dem Stand der Seite. */
    fun stoppuhrJson(ctx: Context): JSONObject {
        val s = uhr(ctx)
        val laeuft = s.optBoolean("laeuft", false)
        val summe = s.optLong("summe", 0L).coerceAtLeast(0L)
        val runden = JSONArray()
        val alt = s.optJSONArray("runden") ?: JSONArray()
        for (i in 0 until alt.length()) {
            val r = alt.optJSONObject(i) ?: continue
            runden.put(
                JSONObject().put("nr", i + 1)
                    .put("zeit_ms", r.optLong("zeit", 0L))
                    .put("gesamt_ms", r.optLong("gesamt", 0L))
                    .put("ts", oderNull(r.optLong("um", 0L)))
            )
        }
        return JSONObject()
            .put("zustand", if (laeuft) "laeuft" else if (summe > 0L || runden.length() > 0) "angehalten" else "bereit")
            // gelaufene Zeit bis zum letzten Start; laeuft sie, kommt die Zeit seit "seit_ts" dazu
            .put("summe_ms", summe)
            .put("seit_ts", if (laeuft) oderNull(s.optLong("seit", 0L)) else JSONObject.NULL)
            .put("gestartet_ts", oderNull(s.optLong("beginn", 0L)))
            .put("angehalten_ts", oderNull(s.optLong("halt", 0L)))
            .put("fortgesetzt_ts", oderNull(s.optLong("weiter", 0L)))
            .put("zurueckgesetzt_ts", oderNull(s.optLong("zurueck", 0L)))
            .put("ereignis", s.optString("ereignis", "").ifEmpty { JSONObject.NULL })
            .put("ereignis_ts", oderNull(s.optLong("ereignisUm", 0L)))
            .put("runden", runden)
    }

    // ------------------------------------------------------------------ Bedienung

    fun starten(ctx: Context, sekunden: Int, ereignis: String = E_GESTARTET) {
        val s = sekunden.coerceIn(1, MAX_S)
        synchronized(lock) {
            val alt = stand(ctx)
            if (alt.zustand == FERTIG) klingelnBeenden(ctx)
            // vorn einreihen, doppelte heraus, hoechstens drei (Max, 14.12.2026)
            val zuletzt = (listOf(s) + alt.zuletzt.filter { it != s }).take(ZULETZT_MAX)
            val ende = System.currentTimeMillis() + s * 1000L
            schreiben(ctx, LAEUFT, s, ende, 0L, zuletzt, ereignis)
            planen(ctx, ende)
            anzeigen(ctx)
        }
        melden()
    }

    fun pause(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != LAEUFT) return
            val rest = (s.ende - System.currentTimeMillis()).coerceAtLeast(0L)
            schreiben(ctx, PAUSE, s.grund, 0L, rest, ereignis = E_ANGEHALTEN)
            planungLoeschen(ctx)
            anzeigen(ctx)
        }
        melden()
    }

    fun weiter(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != PAUSE) return
            val ende = System.currentTimeMillis() + s.rest
            schreiben(ctx, LAEUFT, s.grund, ende, 0L, ereignis = E_FORTGESETZT)
            planen(ctx, ende)
            anzeigen(ctx)
        }
        melden()
    }

    /** Abbrechen des laufenden Timers oder Stoppen des klingelnden. */
    fun beenden(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand == NEU) return
            if (s.zustand == FERTIG) klingelnBeenden(ctx)
            schreiben(ctx, NEU, s.grund, 0L, 0L, ereignis = if (s.zustand == FERTIG) E_GESTOPPT else E_ABGEBROCHEN)
            planungLoeschen(ctx)
            anzeigen(ctx)
        }
        melden()
    }

    /** "Nochmal" auf der Weckruf-Seite: dieselbe Dauer von vorn. */
    fun nochmal(ctx: Context) {
        val grund = stand(ctx).grund
        if (grund > 0) starten(ctx, grund, E_NOCHMAL) else beenden(ctx)
    }

    // ------------------------------------------------------------------ Ablauf

    /**
     * Der AlarmManager meldet das Ende. Liefert true, wenn jetzt geklingelt
     * werden soll. Klingelt gerade ein Wecker, hat der Vorrang: der Timer
     * wartet und meldet sich danach (die Zeit laeuft derweil ins Minus).
     */
    fun abgelaufen(ctx: Context): Boolean {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != LAEUFT) return false
            val jetzt = System.currentTimeMillis()
            if (s.ende - jetzt > 1500L) {
                // zu frueh (alte Planung): fuer das richtige Ende neu planen
                planen(ctx, s.ende)
                return false
            }
            val belegt = RingState.ringingId
            if (belegt != -1 && belegt != AlarmReceiver.TIMER_ID) {
                planen(ctx, jetzt + 10_000L)
                return false
            }
            schreiben(ctx, FERTIG, s.grund, s.ende, 0L, ereignis = E_ABGELAUFEN)
            anzeigen(ctx)
        }
        melden()
        return true
    }

    /** Ein Wecker klingelt, waehrend der Timer klingelt: der Timer ist damit erledigt. */
    fun verdraengt(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != FERTIG) return
            schreiben(ctx, NEU, s.grund, 0L, 0L, ereignis = E_ABGELOEST)
        }
        melden()
    }

    /** Nach dem Einschalten des Handys, einem App-Update oder einer verstellten Uhr. */
    fun nachStart(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            val jetzt = System.currentTimeMillis()
            when (s.zustand) {
                LAEUFT ->
                    if (jetzt - s.ende > VERPASST_MS) {
                        schreiben(ctx, NEU, s.grund, 0L, 0L, ereignis = E_VERPASST)
                        anzeigen(ctx)
                    } else {
                        planen(ctx, s.ende)
                        anzeigen(ctx)
                    }
                PAUSE -> anzeigen(ctx)
                // klingelte beim Ausschalten: der Dienst ist weg, also aufraeumen
                FERTIG -> if (RingState.ringingId != AlarmReceiver.TIMER_ID) {
                    schreiben(ctx, NEU, s.grund, 0L, 0L, ereignis = E_GESTOPPT)
                }
            }
        }
        // Nach einem Neustart des Handys sind alle Benachrichtigungen weg
        Notifications.showStoppuhr(ctx)
    }

    /**
     * Live-Benachrichtigung des Timers passend zum Stand: laeuft er, haelt der
     * TimerService sie (und stellt den Balken nach); sonst geht der Dienst, und
     * die Anzeige bleibt (angehalten) oder verschwindet.
     */
    private fun anzeigen(ctx: Context) {
        if (stand(ctx).zustand == LAEUFT) TimerService.start(ctx) else TimerService.stop(ctx)
    }

    private fun klingelnBeenden(ctx: Context) {
        if (RingState.ringingId != AlarmReceiver.TIMER_ID) return
        RingState.ringingId = -1
        RingState.ringingSince = 0L
        RingPlayer.stop()
        RingService.stop(ctx)
        runCatching {
            (ctx.getSystemService(Context.NOTIFICATION_SERVICE) as android.app.NotificationManager)
                .cancel(AlarmReceiver.RING_NOTIFICATION_ID)
        }
        ctx.sendBroadcast(Intent(RingActivity.ACTION_CLOSE).setPackage(ctx.packageName))
    }

    // ------------------------------------------------------------------ Planung

    private fun pending(ctx: Context, create: Boolean): PendingIntent? {
        val i = Intent(ctx, AlarmReceiver::class.java).setAction(AlarmReceiver.ACTION_TIMER)
        val flags = PendingIntent.FLAG_IMMUTABLE or
            (if (create) PendingIntent.FLAG_UPDATE_CURRENT else PendingIntent.FLAG_NO_CREATE)
        return PendingIntent.getBroadcast(ctx, REQ_ENDE, i, flags)
    }

    private fun planen(ctx: Context, at: Long) {
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val pi = pending(ctx, true) ?: return
        try {
            am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
        } catch (_: Exception) {
            // ohne die Freigabe fuer exakte Wecker: ungenau, aber auch im Ruhezustand
            runCatching { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) }
        }
    }

    private fun planungLoeschen(ctx: Context) {
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        pending(ctx, false)?.let { runCatching { am.cancel(it) }; it.cancel() }
    }

    /** Oeffnet die App auf der Seite "timer" oder "stopwatch" (Antippen der Benachrichtigung). */
    fun zeigen(ctx: Context, seite: String): PendingIntent =
        PendingIntent.getActivity(
            ctx, if (seite == "timer") REQ_ZEIGEN else REQ_ZEIGEN_UHR,
            Intent(ctx, MainActivity::class.java)
                .putExtra(MainActivity.EXTRA_SEITE, seite)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

    // ------------------------------------------------------------------ Zuhoerer

    private fun melden() {
        val copy = synchronized(listeners) { ArrayList(listeners) }
        copy.forEach { runCatching { it() } }
    }

    fun addListener(l: () -> Unit) = synchronized(listeners) { listeners.add(l) }
    fun removeListener(l: () -> Unit) = synchronized(listeners) { listeners.remove(l) }
}
