package de.starnberg.hawecker

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.PowerManager

class AlarmReceiver : BroadcastReceiver() {

    companion object {
        const val ACTION_FIRE = "de.starnberg.hawecker.FIRE"
        const val ACTION_SNOOZE = "de.starnberg.hawecker.SNOOZE"
        const val ACTION_DISMISS = "de.starnberg.hawecker.DISMISS"
        const val ACTION_PREWARN = "de.starnberg.hawecker.PREWARN"
        const val ACTION_SKIP_TODAY = "de.starnberg.hawecker.SKIP_TODAY"
        const val ACTION_DISABLE = "de.starnberg.hawecker.DISABLE"
        const val ACTION_PUSH_RETRY = "de.starnberg.hawecker.PUSH_RETRY"
        /** Schichtplan auffrischen: melden, die Antwort traegt den Plan (AlarmScheduler.planHolenPlanen). */
        const val ACTION_PLAN = "de.starnberg.hawecker.SCHICHTPLAN"
        const val ACTION_SLEEP_START = "de.starnberg.hawecker.SLEEP_START"
        const val ACTION_SLEEP_END = "de.starnberg.hawecker.SLEEP_END"
        /** Timer (Kurzzeit.kt): Ende erreicht, und die Bedienung aus Benachrichtigung und Weckruf-Seite. */
        const val ACTION_TIMER = "de.starnberg.hawecker.TIMER"
        const val ACTION_TIMER_STOP = "de.starnberg.hawecker.TIMER_STOP"
        const val ACTION_TIMER_AGAIN = "de.starnberg.hawecker.TIMER_AGAIN"
        const val ACTION_TIMER_PAUSE = "de.starnberg.hawecker.TIMER_PAUSE"
        const val ACTION_TIMER_WEITER = "de.starnberg.hawecker.TIMER_WEITER"
        /** Stoppuhr: die Tasten ihrer Benachrichtigung (seit 2.15). */
        const val ACTION_UHR_HALT = "de.starnberg.hawecker.UHR_HALT"
        const val ACTION_UHR_WEITER = "de.starnberg.hawecker.UHR_WEITER"
        const val ACTION_UHR_RUNDE = "de.starnberg.hawecker.UHR_RUNDE"
        const val ACTION_UHR_NEU = "de.starnberg.hawecker.UHR_NEU"
        const val EXTRA_ID = "alarm_id"
        const val RING_NOTIFICATION_ID = 4711

        /** Kuenstliche ID fuer den Testweckruf aus den Einstellungen. */
        const val TEST_ID = -99

        /**
         * Kuenstliche ID fuer den abgelaufenen Timer. Negativ, damit er nirgends
         * als klingelnder Wecker gilt: Home Assistant erfaehrt nichts von ihm.
         */
        const val TIMER_ID = -98

        fun resolveAlarm(ctx: Context, id: Int): Alarm? = when {
            id == TEST_ID -> Alarm(
                id = TEST_ID,
                label = "Testweckruf",
                enabled = true,
                catId = CategoryStore.all(ctx).first().id,
                tone = Prefs.defTone(ctx),
                vibe = "Herzschlag",
                snoozeMinutes = 1
            )
            id == TIMER_ID -> {
                val ende = java.util.Calendar.getInstance().apply {
                    timeInMillis = Kurzzeit.stand(ctx).ende.takeIf { it > 0L } ?: System.currentTimeMillis()
                }
                Alarm(
                    id = TIMER_ID,
                    label = "Timer",
                    hour = ende.get(java.util.Calendar.HOUR_OF_DAY),
                    minute = ende.get(java.util.Calendar.MINUTE),
                    enabled = true,
                    catId = CategoryStore.all(ctx).first().id,
                    tone = Prefs.defTone(ctx),
                    vibe = "Herzschlag",
                    snoozeMinutes = 0
                )
            }
            id >= 0 -> AlarmStore.get(ctx, id)
            else -> null
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        val ctx = context.applicationContext
        val id = intent.getIntExtra(EXTRA_ID, -1)

        // Haelt den Prozess waehrend des Netzwerkversands am Leben.
        val pending = goAsync()

        when (intent.action) {
            ACTION_PUSH_RETRY -> {
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_PLAN -> {
                AlarmScheduler.planHolenPlanen(ctx)
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_TIMER -> {
                if (Kurzzeit.abgelaufen(ctx)) {
                    // wie beim Weckruf: nur die CPU wach halten, den Bildschirm weckt die Benachrichtigung
                    val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
                    val wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "hawecker:timer")
                    runCatching { wl.acquire(30_000L) }
                    RingState.ringingId = TIMER_ID
                    RingState.ringingSince = System.currentTimeMillis()
                    RingService.start(ctx, TIMER_ID)
                    if (wl.isHeld) runCatching { wl.release() }
                    // Home Assistant sieht "abgelaufen" - als Timer, nicht als klingelnden Wecker
                    HaPush.pushAsync(ctx, pending)
                    return
                }
                runCatching { pending.finish() }
                return
            }

            ACTION_TIMER_STOP, ACTION_TIMER_AGAIN, ACTION_TIMER_PAUSE, ACTION_TIMER_WEITER -> {
                when (intent.action) {
                    ACTION_TIMER_STOP -> Kurzzeit.beenden(ctx)
                    ACTION_TIMER_AGAIN -> Kurzzeit.nochmal(ctx)
                    ACTION_TIMER_PAUSE -> Kurzzeit.pause(ctx)
                    else -> Kurzzeit.weiter(ctx)
                }
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_UHR_HALT, ACTION_UHR_WEITER, ACTION_UHR_RUNDE, ACTION_UHR_NEU -> {
                val geaendert = Kurzzeit.stoppuhrAktion(
                    ctx,
                    when (intent.action) {
                        ACTION_UHR_HALT -> Kurzzeit.UHR_HALT
                        ACTION_UHR_WEITER -> Kurzzeit.UHR_WEITER
                        ACTION_UHR_RUNDE -> Kurzzeit.UHR_RUNDE
                        else -> Kurzzeit.UHR_NEU
                    }
                )
                if (geaendert) HaPush.pushAsync(ctx, pending) else runCatching { pending.finish() }
                return
            }

            ACTION_SNOOZE -> {
                stopRinging(ctx)
                if (id >= 0) AlarmScheduler.snooze(ctx, id)
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_DISMISS -> {
                stopRinging(ctx)
                if (id >= 0) AlarmScheduler.dismiss(ctx, id)
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_SLEEP_START, ACTION_SLEEP_END -> {
                // Anzeige nach dem tatsaechlichen Fenster richten und das
                // naechste Ereignis planen; HA bekommt den neuen Zustand.
                AlarmScheduler.scheduleSleep(ctx)
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_PREWARN -> {
                val a = if (id >= 0) AlarmStore.get(ctx, id) else null
                if (a != null && a.enabled && !a.skipNext) {
                    VorwarnService.start(ctx, a.id)
                }
                runCatching { pending.finish() }
                return
            }

            ACTION_SKIP_TODAY -> {
                Notifications.cancelPrewarn(ctx, id)
                val a = if (id >= 0) AlarmStore.get(ctx, id) else null
                if (a != null) {
                    a.snoozedUntil = 0L
                    if (a.isRepeating()) a.skipNext = true else a.enabled = false
                    AlarmStore.save(ctx, a)
                }
                HaPush.pushAsync(ctx, pending)
                return
            }

            ACTION_DISABLE -> {
                Notifications.cancelPrewarn(ctx, id)
                val a = if (id >= 0) AlarmStore.get(ctx, id) else null
                if (a != null) {
                    a.enabled = false
                    a.snoozedUntil = 0L
                    a.skipNext = false
                    AlarmStore.save(ctx, a)
                }
                HaPush.pushAsync(ctx, pending)
                return
            }
        }

        val alarm = resolveAlarm(ctx, id)
        if (alarm == null || !alarm.enabled) {
            runCatching { pending.finish() }
            return
        }

        // Nur die CPU wach halten. Den Bildschirm weckt die Vollbild-
        // Benachrichtigung selbst - schaltet man ihn hier vorher ein, gilt das
        // Geraet ohne Sperre als "in Benutzung" und es kommt nur ein Hinweis
        // oben statt der Weckruf-Seite.
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
        val wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "hawecker:fire")
        runCatching { wl.acquire(30_000L) }

        // Snooze-Marker loeschen, sonst wuerde sofort wieder geplant werden
        if (id >= 0 && alarm.snoozedUntil > 0L) {
            alarm.snoozedUntil = 0L
            AlarmStore.save(ctx, alarm)
        }

        Notifications.cancelPrewarn(ctx, alarm.id)

        // Klingelt gerade der Timer, uebernimmt der Wecker: Ton, Benachrichtigung und Seite
        // (die offene Timer-Seite baut sich neu auf: RingState.seiteId, RingActivity.onNewIntent)
        if (RingState.ringingId == TIMER_ID) Kurzzeit.verdraengt(ctx)

        RingState.ringingId = alarm.id
        RingState.ringingSince = System.currentTimeMillis()

        // Der Dienst postet die Vollbild-Benachrichtigung, startet den Ton
        // und oeffnet die Vollbild-Activity.
        RingService.start(ctx, alarm.id)

        if (wl.isHeld) runCatching { wl.release() }
        HaPush.pushAsync(ctx, pending)
    }

    private fun stopRinging(ctx: Context) {
        if (RingState.ringingId == TIMER_ID) Kurzzeit.verdraengt(ctx)
        RingState.ringingId = -1
        RingState.ringingSince = 0L
        RingPlayer.stop()
        RingService.stop(ctx)
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.cancel(RING_NOTIFICATION_ID)
        ctx.sendBroadcast(Intent(RingActivity.ACTION_CLOSE).setPackage(ctx.packageName))
    }
}
