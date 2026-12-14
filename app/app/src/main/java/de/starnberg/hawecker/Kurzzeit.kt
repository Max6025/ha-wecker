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
 * Ein Dienst laeuft dafuer nicht: das Ende wird ueber den AlarmManager geplant,
 * und erst wenn es klingelt, startet der Weckruf-Dienst (RingService) wie bei
 * einem Wecker - mit der kuenstlichen ID [AlarmReceiver.TIMER_ID].
 *
 * Geplant wird mit setExactAndAllowWhileIdle und bewusst NICHT mit
 * setAlarmClock: sonst stuende das Ende des Timers im System als "naechster
 * Wecker" (Sperrbildschirm, Wecker-Symbol, Sensor der Home-Assistant-App).
 *
 * Home Assistant erfaehrt vom Timer nichts: die ID ist negativ, damit gilt er
 * nirgends als klingelnder Wecker (RingState.isRinging, ApiPayload).
 */
object Kurzzeit {

    const val NEU = "neu"
    const val LAEUFT = "laeuft"
    const val PAUSE = "pause"
    /** Abgelaufen und klingelt gerade. */
    const val FERTIG = "fertig"

    private const val REQ_ENDE = 400021
    private const val REQ_ZEIGEN = 400022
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

    private fun schreiben(ctx: Context, zustand: String, grund: Int, ende: Long, rest: Long, zuletzt: List<Int>? = null) {
        val e = p(ctx).edit()
            .putString("zustand", zustand)
            .putInt("grund", grund)
            .putLong("ende", ende)
            .putLong("rest", rest)
        if (zuletzt != null) e.putString("zuletzt", JSONArray(zuletzt).toString())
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

    // ------------------------------------------------------------------ Bedienung

    fun starten(ctx: Context, sekunden: Int) {
        val s = sekunden.coerceIn(1, MAX_S)
        synchronized(lock) {
            val alt = stand(ctx)
            if (alt.zustand == FERTIG) klingelnBeenden(ctx)
            // vorn einreihen, doppelte heraus, hoechstens drei (Max, 14.12.2026)
            val zuletzt = (listOf(s) + alt.zuletzt.filter { it != s }).take(ZULETZT_MAX)
            val ende = System.currentTimeMillis() + s * 1000L
            schreiben(ctx, LAEUFT, s, ende, 0L, zuletzt)
            planen(ctx, ende)
            Notifications.showTimer(ctx, stand(ctx))
        }
        melden()
    }

    fun pause(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != LAEUFT) return
            val rest = (s.ende - System.currentTimeMillis()).coerceAtLeast(0L)
            schreiben(ctx, PAUSE, s.grund, 0L, rest)
            planungLoeschen(ctx)
            Notifications.showTimer(ctx, stand(ctx))
        }
        melden()
    }

    fun weiter(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != PAUSE) return
            val ende = System.currentTimeMillis() + s.rest
            schreiben(ctx, LAEUFT, s.grund, ende, 0L)
            planen(ctx, ende)
            Notifications.showTimer(ctx, stand(ctx))
        }
        melden()
    }

    /** Abbrechen des laufenden Timers oder Stoppen des klingelnden. */
    fun beenden(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand == FERTIG) klingelnBeenden(ctx)
            schreiben(ctx, NEU, s.grund, 0L, 0L)
            planungLoeschen(ctx)
            Notifications.cancelTimer(ctx)
        }
        melden()
    }

    /** "Nochmal" auf der Weckruf-Seite: dieselbe Dauer von vorn. */
    fun nochmal(ctx: Context) {
        val grund = stand(ctx).grund
        if (grund > 0) starten(ctx, grund) else beenden(ctx)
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
            schreiben(ctx, FERTIG, s.grund, s.ende, 0L)
            Notifications.cancelTimer(ctx)
        }
        melden()
        return true
    }

    /** Ein Wecker klingelt, waehrend der Timer klingelt: der Timer ist damit erledigt. */
    fun verdraengt(ctx: Context) {
        synchronized(lock) {
            val s = stand(ctx)
            if (s.zustand != FERTIG) return
            schreiben(ctx, NEU, s.grund, 0L, 0L)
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
                        schreiben(ctx, NEU, s.grund, 0L, 0L)
                        Notifications.cancelTimer(ctx)
                    } else {
                        planen(ctx, s.ende)
                        Notifications.showTimer(ctx, s)
                    }
                PAUSE -> Notifications.showTimer(ctx, s)
                // klingelte beim Ausschalten: der Dienst ist weg, also aufraeumen
                FERTIG -> if (RingState.ringingId != AlarmReceiver.TIMER_ID) schreiben(ctx, NEU, s.grund, 0L, 0L)
            }
        }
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

    /** Oeffnet die App auf der Seite "Timer" (Antippen der Benachrichtigung). */
    fun zeigen(ctx: Context): PendingIntent =
        PendingIntent.getActivity(
            ctx, REQ_ZEIGEN,
            Intent(ctx, MainActivity::class.java)
                .putExtra(MainActivity.EXTRA_SEITE, "timer")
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
