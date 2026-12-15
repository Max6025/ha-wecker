package de.starnberg.hawecker

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import android.os.Build

object Notifications {

    const val CH_RING = "hawecker_ring"

    /**
     * v3: IMPORTANCE_LOW, weil Android (und erst recht Samsung) bei einem
     * Kanal mit IMPORTANCE_DEFAULT trotz setSound(null) einen Ton spielen
     * kann; bei LOW gibt es nie Ton oder Vibration. Live-Benachrichtigungen
     * verlangen nur "nicht IMPORTANCE_MIN", LOW reicht also. Ein neuer Name,
     * weil ein angelegter Kanal nicht mehr umgestellt werden kann.
     */
    const val CH_PREWARN = "hawecker_prewarn_v3"

    /** Schlafenszeit: stille Dauer-Anzeige, solange das Fenster laeuft. */
    const val CH_SLEEP = "hawecker_sleep_v3"

    /** Benachrichtigungs-IDs der Vorwarnungen: Basis plus Wecker-ID. */
    /** Live-Benachrichtigung des laufenden oder angehaltenen Timers. */
    const val CH_TIMER = "hawecker_timer"
    const val TIMER_NOTIF_ID = 4810

    /** Live-Benachrichtigung der Stoppuhr. */
    const val CH_STOPPUHR = "hawecker_stoppuhr"
    const val STOPPUHR_NOTIF_ID = 4811

    const val PRE_NOTIF_BASE = 5000
    const val SLEEP_NOTIF_ID = 4800

    private fun nm(ctx: Context) =
        ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    fun ensureChannels(ctx: Context) {
        val manager = nm(ctx)

        manager.createNotificationChannel(
            NotificationChannel(CH_RING, "Weckruf", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Der klingelnde Wecker"
                setSound(null, null)
                enableVibration(false)
                setBypassDnd(true)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
        )

        manager.createNotificationChannel(
            // IMPORTANCE_LOW: nie Ton, nie Vibration. Fuer Live-Benachrichtigungen
            // (Android 16) darf der Kanal nur nicht IMPORTANCE_MIN sein.
            NotificationChannel(CH_PREWARN, "Vorwarnung", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Stiller Hinweis kurz vor dem Weckruf, als Live-Benachrichtigung"
                setSound(null, null)
                enableVibration(false)
                vibrationPattern = null
                enableLights(false)
                setShowBadge(false)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
        )

        manager.createNotificationChannel(
            NotificationChannel(CH_SLEEP, "Schlafenszeit", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Stille Anzeige waehrend der Schlafenszeit"
                setSound(null, null)
                enableVibration(false)
                vibrationPattern = null
                enableLights(false)
                setShowBadge(false)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
        )

        manager.createNotificationChannel(
            NotificationChannel(CH_TIMER, "Timer", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Stille Live-Anzeige mit Countdown, solange ein Timer läuft"
                setSound(null, null)
                enableVibration(false)
                vibrationPattern = null
                enableLights(false)
                setShowBadge(false)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
        )

        manager.createNotificationChannel(
            NotificationChannel(CH_STOPPUHR, "Stoppuhr", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Stille Live-Anzeige, solange die Stoppuhr läuft oder angehalten ist"
                setSound(null, null)
                enableVibration(false)
                vibrationPattern = null
                enableLights(false)
                setShowBadge(false)
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
        )

        // Alten Dienst-Kanal aufraeumen
        runCatching { manager.deleteNotificationChannel("hawecker_service") }
        runCatching { manager.deleteNotificationChannel("hawecker_service_v2") }
        runCatching { manager.deleteNotificationChannel("hawecker_prewarn") }
        runCatching { manager.deleteNotificationChannel("hawecker_sleep") }
        runCatching { manager.deleteNotificationChannel("hawecker_prewarn_v2") }
        runCatching { manager.deleteNotificationChannel("hawecker_sleep_v2") }
    }

    // ------------------------------------------------------------------
    //  Live-Benachrichtigung (Android 16 "Live Updates", Samsung-Leiste)
    // ------------------------------------------------------------------

    /**
     * Bittet das System, die Benachrichtigung als Live-Update oben zu zeigen
     * (Statusleisten-Chip, Sperrbildschirm, Samsung Now Bar). Gibt es die
     * Schnittstelle nicht (vor Android 16), bleibt es eine normale laufende
     * Benachrichtigung mit Countdown. Ueber Reflexion, damit die App mit
     * compileSdk 35 gebaut werden kann.
     */
    private fun promote(b: Notification.Builder, shortText: String) {
        if (Build.VERSION.SDK_INT < 36) return
        runCatching {
            Notification.Builder::class.java
                .getMethod("setRequestPromotedOngoing", Boolean::class.javaPrimitiveType)
                .invoke(b, true)
        }
        runCatching {
            Notification.Builder::class.java
                .getMethod("setShortCriticalText", CharSequence::class.java)
                .invoke(b, shortText)
        }
    }

    /** Darf die App Live-Benachrichtigungen zeigen? Vor Android 16 immer "ja". */
    fun canPromote(ctx: Context): Boolean =
        runCatching { NotificationManagerCompat.from(ctx).canPostPromotedNotifications() }.getOrDefault(true)

    // ------------------------------------------------------------------
    //  Weckruf
    // ------------------------------------------------------------------

    fun showRinging(ctx: Context, alarm: Alarm) {
        nm(ctx).notify(AlarmReceiver.RING_NOTIFICATION_ID, buildRinging(ctx, alarm))
    }

    /** Darf die App eine Vollbild-Benachrichtigung ausloesen? (Android 14+) */
    fun canUseFullScreenIntent(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < 34) return true
        return runCatching { nm(ctx).canUseFullScreenIntent() }.getOrDefault(true)
    }

    fun buildRinging(ctx: Context, alarm: Alarm): Notification {
        ensureChannels(ctx)
        if (alarm.id == AlarmReceiver.TIMER_ID) return buildTimerRinging(ctx, alarm)

        val full = PendingIntent.getActivity(
            ctx, 900 + alarm.id,
            Intent(ctx, RingActivity::class.java)
                .putExtra(AlarmReceiver.EXTRA_ID, alarm.id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val snooze = broadcast(ctx, 910 + alarm.id, AlarmReceiver.ACTION_SNOOZE, alarm.id)
        val dismiss = broadcast(ctx, 920 + alarm.id, AlarmReceiver.ACTION_DISMISS, alarm.id)

        val title = if (alarm.label.isBlank()) "Wecker" else alarm.label
        val b = Notification.Builder(ctx, CH_RING)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("$title - ${alarm.timeString()}")
            .setContentText("Weckruf laeuft")
            .setCategory(Notification.CATEGORY_ALARM)
            .setOngoing(true)
            .setAutoCancel(false)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setFullScreenIntent(full, true)
            .setContentIntent(full)
            .addAction(action("Schlummern", snooze))
            .addAction(action("Stopp", dismiss))
        promote(b, "Weckruf")
        return b.build()
    }

    // ------------------------------------------------------------------
    //  Vorwarnung als Live-Benachrichtigung
    // ------------------------------------------------------------------

    /**
     * Erscheint [minutesBefore] Minuten vor dem Weckruf oben als Live-Update
     * mit laufendem Countdown. Antippen oeffnet den kleinen Dialog
     * (heute aus / ausschalten / lassen), die Knoepfe tun es direkt.
     */
    fun showPrewarn(ctx: Context, alarm: Alarm, minutesBefore: Int) {
        if (alarm.nextTriggerAt() <= 0L) return
        runCatching { nm(ctx).notify(PRE_NOTIF_BASE + alarm.id, buildPrewarn(ctx, alarm, minutesBefore)) }
    }

    /**
     * Live-Benachrichtigung wie in der Kalender-App: ongoing, promoted, kurzer
     * Text fuer den Chip in der Statusleiste und ein Verlaufsbalken in der
     * Kategoriefarbe, der sich bis zum Weckruf fuellt. Der VorwarnService
     * stellt sie alle 20 s neu; der Countdown-Text laeuft dazwischen als
     * Chronometer weiter.
     */
    fun buildPrewarn(ctx: Context, alarm: Alarm, minutesBefore: Int): Notification {
        ensureChannels(ctx)
        val now = System.currentTimeMillis()
        val fireAt = alarm.nextTriggerAt(now).let { if (it > 0) it else now + 60_000L }
        val fenster = (minutesBefore.coerceAtLeast(1) * 60_000L)
        val rest = (fireAt - now).coerceAtLeast(0L)
        val prozent = (100 - rest * 100 / fenster).toInt().coerceIn(0, 100)
        val kat = CategoryStore.get(ctx, alarm.catId)
        val farbe = Verlauf.farbe(kat.farbe)

        val open = PendingIntent.getActivity(
            ctx, 930 + alarm.id,
            Intent(ctx, PrewarnActivity::class.java)
                .putExtra(AlarmReceiver.EXTRA_ID, alarm.id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val skip = broadcast(ctx, 940 + alarm.id, AlarmReceiver.ACTION_SKIP_TODAY, alarm.id)
        val off = broadcast(ctx, 950 + alarm.id, AlarmReceiver.ACTION_DISABLE, alarm.id)

        val title = if (alarm.label.isBlank()) "Wecker ${alarm.timeString()}"
        else "${alarm.label} · ${alarm.timeString()}"
        val restMin = (rest + 59_999L) / 60_000L
        val kurz = if (rest >= 60_000L) "$restMin Min" else "${(rest / 1000L).coerceAtLeast(1)} s"

        val b = NotificationCompat.Builder(ctx, CH_PREWARN)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle(title)
            .setContentText("Klingelt in $kurz")
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setAutoCancel(false)
            .setShowWhen(false)
            .setColor(farbe)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setContentIntent(open)
            .setRequestPromotedOngoing(true)
            .setShortCriticalText(kurz)
            .setStyle(
                NotificationCompat.ProgressStyle()
                    .setStyledByProgress(false)
                    .setProgressSegments(Verlauf.segmente(Verlauf.hell(farbe), farbe, prozent))
                    .setProgress(prozent)
            )
        if (alarm.isRepeating()) b.addAction(NotificationCompat.Action.Builder(0, "Nur heute aus", skip).build())
        b.addAction(NotificationCompat.Action.Builder(0, "Ausschalten", off).build())
        return b.build()
    }

    fun cancelPrewarn(ctx: Context, id: Int) {
        VorwarnService.stop(ctx)
        runCatching { nm(ctx).cancel(PRE_NOTIF_BASE + id) }
    }

    // ------------------------------------------------------------------
    //  Timer
    // ------------------------------------------------------------------

    private fun dauerText(sekunden: Long): String {
        val std = sekunden / 3600
        val min = sekunden / 60 % 60
        val sek = sekunden % 60
        return if (std > 0) String.format(java.util.Locale.GERMANY, "%d:%02d:%02d", std, min, sek)
        else String.format(java.util.Locale.GERMANY, "%02d:%02d", min, sek)
    }

    /** Der abgelaufene Timer klingelt: dieselbe Vollbild-Benachrichtigung wie beim Weckruf. */
    private fun buildTimerRinging(ctx: Context, alarm: Alarm): Notification {
        val full = PendingIntent.getActivity(
            ctx, 900 + alarm.id,
            Intent(ctx, RingActivity::class.java)
                .putExtra(AlarmReceiver.EXTRA_ID, alarm.id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val grund = Kurzzeit.stand(ctx).grund.toLong()
        val b = Notification.Builder(ctx, CH_RING)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("Timer abgelaufen")
            .setContentText("${dauerText(grund)} · abgelaufen um ${alarm.timeString()} Uhr")
            .setCategory(Notification.CATEGORY_ALARM)
            .setOngoing(true)
            .setAutoCancel(false)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setFullScreenIntent(full, true)
            .setContentIntent(full)
            .addAction(action("Nochmal", broadcast(ctx, 961, AlarmReceiver.ACTION_TIMER_AGAIN, alarm.id)))
            .addAction(action("Stopp", broadcast(ctx, 962, AlarmReceiver.ACTION_TIMER_STOP, alarm.id)))
        promote(b, "Timer")
        return b.build()
    }

    /**
     * Stille Anzeige, solange der Timer laeuft oder angehalten ist. Den
     * Countdown zaehlt das System selbst (Chronometer) - dafuer laeuft kein
     * Dienst und nichts wird im Takt neu geschickt.
     */
    /**
     * Live-Benachrichtigung des Timers (seit 2.15): oben als Live-Anzeige mit
     * Countdown (Android 16), aufgeklappt mit Balken, der mit der Zeit waechst und
     * gegen Ende orange und rot wird wie der Ring auf der Timer-Seite. Die Zeit
     * zaehlt das System selbst (Chronometer); den Balken stellt der TimerService
     * nach. Liefert null, wenn kein Timer laeuft oder angehalten ist.
     */
    fun buildTimer(ctx: Context, s: Kurzzeit.Stand): Notification? {
        ensureChannels(ctx)
        val laeuft = s.zustand == Kurzzeit.LAEUFT
        if (!laeuft && s.zustand != Kurzzeit.PAUSE) return null
        val gesamt = (s.grund * 1000L).coerceAtLeast(1000L)
        val rest = (if (laeuft) s.ende - System.currentTimeMillis() else s.rest).coerceIn(0L, gesamt)
        val prozent = (100 - rest * 100 / gesamt).toInt().coerceIn(0, 100)
        val farbe = Verlauf.timerFarbe(rest.toFloat() / gesamt)
        val id = AlarmReceiver.TIMER_ID
        val b = NotificationCompat.Builder(ctx, CH_TIMER)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setAutoCancel(false)
            .setColor(farbe)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setContentIntent(Kurzzeit.zeigen(ctx, "timer"))
            // sonst haelt Android die Anzeige eines Vordergrunddienstes bis zu 10 s zurueck
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setRequestPromotedOngoing(true)
            .setStyle(
                NotificationCompat.ProgressStyle()
                    .setStyledByProgress(false)
                    .setProgressSegments(Verlauf.segmente(Verlauf.hell(farbe), farbe, prozent))
                    .setProgress(prozent)
            )
        if (laeuft) {
            val um = java.text.SimpleDateFormat("HH:mm", java.util.Locale.GERMANY).format(java.util.Date(s.ende))
            // Kein Kurztext: dann zeigt die Live-Anzeige oben den Countdown des Systems,
            // sekundengenau und ohne dass die App dafuer etwas tun muss.
            b.setContentTitle("Timer · ${dauerText(s.grund.toLong())}")
                .setContentText("Fertig um $um Uhr")
                .setShowWhen(true)
                .setWhen(s.ende)
                .setUsesChronometer(true)
                .setChronometerCountDown(true)
                .addAction(NotificationCompat.Action.Builder(0, "Pause", broadcast(ctx, 963, AlarmReceiver.ACTION_TIMER_PAUSE, id)).build())
        } else {
            val noch = dauerText((s.rest + 999L) / 1000L)
            b.setContentTitle("Timer angehalten")
                .setContentText("Noch $noch von ${dauerText(s.grund.toLong())}")
                .setShowWhen(false)
                .setShortCriticalText(noch)
                .addAction(NotificationCompat.Action.Builder(0, "Weiter", broadcast(ctx, 964, AlarmReceiver.ACTION_TIMER_WEITER, id)).build())
        }
        b.addAction(NotificationCompat.Action.Builder(0, "Abbrechen", broadcast(ctx, 962, AlarmReceiver.ACTION_TIMER_STOP, id)).build())
        return b.build()
    }

    /** Nur fuer den Augenblick, in dem der TimerService startet und kein Timer mehr laeuft. */
    fun buildTimerLeer(ctx: Context): Notification {
        ensureChannels(ctx)
        return NotificationCompat.Builder(ctx, CH_TIMER)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setContentTitle("Timer")
            .setOnlyAlertOnce(true)
            .build()
    }

    /** Stellt die Benachrichtigung des Timers passend zum Stand - oder raeumt sie weg. */
    fun showTimer(ctx: Context, s: Kurzzeit.Stand) {
        val n = buildTimer(ctx, s)
        if (n == null) {
            cancelTimer(ctx)
            return
        }
        runCatching { nm(ctx).notify(TIMER_NOTIF_ID, n) }
    }

    // ------------------------------------------------------------------
    //  Stoppuhr
    // ------------------------------------------------------------------

    /** "00:53,78" - wie die Stoppuhr-Seite. */
    private fun genauText(ms: Long): String {
        val h = ms.coerceAtLeast(0L) / 10
        return "${dauerText(h / 100)},${String.format(java.util.Locale.GERMANY, "%02d", h % 100)}"
    }

    /**
     * Live-Benachrichtigung der Stoppuhr (seit 2.15). Laeuft sie, zaehlt das
     * System die Zeit selbst hoch (Chronometer) - dafuer braucht es keinen Dienst.
     * Angehalten steht die Zeit fest; zurueckgesetzt ist die Anzeige weg.
     */
    fun showStoppuhr(ctx: Context) {
        ensureChannels(ctx)
        val u = Kurzzeit.stoppuhrStand(ctx)
        if (!u.laeuft && u.summe <= 0L) {
            cancelStoppuhr(ctx)
            return
        }
        val b = NotificationCompat.Builder(ctx, CH_STOPPUHR)
            .setSmallIcon(R.drawable.ic_stat_alarm)
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setAutoCancel(false)
            .setColor(0xFF4E97F5.toInt())
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setContentIntent(Kurzzeit.zeigen(ctx, "stopwatch"))
            .setRequestPromotedOngoing(true)
        fun taste(text: String, req: Int, action: String) =
            NotificationCompat.Action.Builder(0, text, broadcast(ctx, req, action, 0)).build()
        if (u.laeuft) {
            val text = if (u.runden > 0) "Runde ${u.runden + 1} · letzte ${genauText(u.letzteRunde)}"
            else "Läuft seit " + java.text.SimpleDateFormat("HH:mm", java.util.Locale.GERMANY)
                .format(java.util.Date(if (u.beginn > 0L) u.beginn else u.seit)) + " Uhr"
            b.setContentTitle("Stoppuhr")
                .setContentText(text)
                .setShowWhen(true)
                // der Augenblick, an dem die Uhr bei null gestanden haette
                .setWhen(u.seit - u.summe)
                .setUsesChronometer(true)
                .addAction(taste("Stopp", 971, AlarmReceiver.ACTION_UHR_HALT))
                .addAction(taste("Runde", 972, AlarmReceiver.ACTION_UHR_RUNDE))
        } else {
            val runden = when (u.runden) { 0 -> ""; 1 -> " · 1 Runde"; else -> " · ${u.runden} Runden" }
            b.setContentTitle("Stoppuhr angehalten")
                .setContentText(genauText(u.summe) + runden)
                .setShowWhen(false)
                .setShortCriticalText(dauerText(u.summe / 1000L))
                .addAction(taste("Weiter", 973, AlarmReceiver.ACTION_UHR_WEITER))
                .addAction(taste("Zurücksetzen", 974, AlarmReceiver.ACTION_UHR_NEU))
        }
        runCatching { nm(ctx).notify(STOPPUHR_NOTIF_ID, b.build()) }
    }

    fun cancelStoppuhr(ctx: Context) {
        runCatching { nm(ctx).cancel(STOPPUHR_NOTIF_ID) }
    }

    fun cancelTimer(ctx: Context) {
        runCatching { nm(ctx).cancel(TIMER_NOTIF_ID) }
    }

    // ------------------------------------------------------------------
    //  Schlafenszeit
    // ------------------------------------------------------------------

    /** Stille Live-Anzeige "Schlafenszeit bis HH:MM", Countdown bis zum Ende. */
    fun showSleep(ctx: Context, window: SleepTime.Window) {
        ensureChannels(ctx)
        val open = PendingIntent.getActivity(
            ctx, 960,
            Intent(ctx, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val next = AlarmScheduler.nextAlarm(ctx)
        val text = if (next != null && next.second <= window.end + 60_000L)
            "Wecker ${next.first.timeString()} - noch"
        else
            "Bis ${SleepTime.timeString(Prefs.sleepEnd(ctx))} - noch"

        val b = NotificationCompat.Builder(ctx, CH_SLEEP)
            .setSmallIcon(R.drawable.ic_stat_sleep)
            .setContentTitle("Schlafenszeit")
            .setContentText(text)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setAutoCancel(false)
            .setWhen(window.end)
            .setShowWhen(true)
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setTimeoutAfter(window.end - System.currentTimeMillis() + 60_000L)
            .setContentIntent(open)
            .setRequestPromotedOngoing(true)
            .setShortCriticalText("Schlafen")
        nm(ctx).notify(SLEEP_NOTIF_ID, b.build())
    }

    fun cancelSleep(ctx: Context) {
        runCatching { nm(ctx).cancel(SLEEP_NOTIF_ID) }
    }

    // ------------------------------------------------------------------

    private fun broadcast(ctx: Context, req: Int, action: String, id: Int): PendingIntent =
        PendingIntent.getBroadcast(
            ctx, req,
            Intent(ctx, AlarmReceiver::class.java)
                .setAction(action)
                .putExtra(AlarmReceiver.EXTRA_ID, id),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

    private fun action(label: String, pi: PendingIntent): Notification.Action =
        Notification.Action.Builder(null as android.graphics.drawable.Icon?, label, pi).build()
}
