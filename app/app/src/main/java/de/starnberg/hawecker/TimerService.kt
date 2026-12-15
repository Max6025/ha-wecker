package de.starnberg.hawecker

import android.app.NotificationManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

/**
 * Live-Benachrichtigung des laufenden Timers (seit 2.15): der Balken soll
 * mitlaufen, und das geht nur, wenn jemand die Anzeige neu stellt. Darum laeuft
 * dieser kurze Vordergrunddienst - nur solange der Timer laeuft, wie der
 * [VorwarnService] nur in den Minuten vor dem Weckruf. Angehalten, abgelaufen
 * oder abgebrochen ist er wieder weg.
 *
 * Die Zeit selbst zaehlt das System (Chronometer in der Benachrichtigung); der
 * Dienst stellt nur Balken und Farbe nach. Das Ende des Timers plant weiter der
 * AlarmManager (Kurzzeit.kt) - faellt der Dienst aus, klingelt es trotzdem.
 */
class TimerService : Service() {

    companion object {
        private const val ACTION_ENDE = "de.starnberg.hawecker.TIMER_DIENST_ENDE"

        /** Der Dienst laeuft in diesem Prozess. */
        @Volatile
        var aktiv = false
            private set

        fun start(ctx: Context) {
            runCatching { ContextCompat.startForegroundService(ctx, Intent(ctx, TimerService::class.java)) }
                .onFailure {
                    // Dienst nicht erlaubt (aus dem Hintergrund): die Benachrichtigung
                    // steht trotzdem, die Zeit zaehlt das System - nur der Balken bleibt stehen.
                    Notifications.showTimer(ctx, Kurzzeit.stand(ctx))
                }
        }

        /**
         * Timer laeuft nicht mehr. Der Dienst gibt die Benachrichtigung selbst
         * frei und stellt sie passend zum Stand (angehalten: bleibt, sonst weg) -
         * ein blosses stopService nahme sie erst weg, und sie kaeme flackernd wieder.
         */
        fun stop(ctx: Context) {
            if (!aktiv) {
                Notifications.showTimer(ctx, Kurzzeit.stand(ctx))
                return
            }
            runCatching { ctx.startService(Intent(ctx, TimerService::class.java).setAction(ACTION_ENDE)) }
                .onFailure {
                    runCatching { ctx.stopService(Intent(ctx, TimerService::class.java)) }
                    Notifications.showTimer(ctx, Kurzzeit.stand(ctx))
                }
        }
    }

    private val handler = Handler(Looper.getMainLooper())
    private var takt = 1000L

    private val schritt = object : Runnable {
        override fun run() {
            if (!aktualisieren()) return
            handler.postDelayed(this, takt)
        }
    }

    /** Beim Einschalten des Bildschirms sofort nachstellen (der Takt ruht im Tiefschlaf). */
    private val bildschirm = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            handler.removeCallbacks(schritt)
            handler.post(schritt)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        aktiv = true
        runCatching {
            ContextCompat.registerReceiver(
                this, bildschirm, IntentFilter(Intent.ACTION_SCREEN_ON), ContextCompat.RECEIVER_NOT_EXPORTED
            )
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_ENDE) {
            beenden()
            return START_NOT_STICKY
        }
        val s = Kurzzeit.stand(this)
        // Android verlangt nach startForegroundService immer ein startForeground
        vordergrund(s)
        if (s.zustand != Kurzzeit.LAEUFT) {
            beenden()
            return START_NOT_STICKY
        }
        // ein Hundertstel der Dauer je Schritt: der Balken wandert sichtbar, ohne zu hetzen
        takt = (s.grund * 10L).coerceIn(1000L, 15_000L)
        handler.removeCallbacks(schritt)
        handler.postDelayed(schritt, takt)
        // Beendet Android den Prozess, kommt der Dienst wieder und liest den Stand neu
        return START_STICKY
    }

    private fun vordergrund(s: Kurzzeit.Stand) {
        val n = Notifications.buildTimer(this, s) ?: Notifications.buildTimerLeer(this)
        runCatching {
            if (Build.VERSION.SDK_INT >= 34) {
                ServiceCompat.startForeground(
                    this, Notifications.TIMER_NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                )
            } else {
                startForeground(Notifications.TIMER_NOTIF_ID, n)
            }
        }
    }

    /** Anzeige neu stellen; false, wenn der Dienst zu Ende ist. */
    private fun aktualisieren(): Boolean {
        val s = Kurzzeit.stand(this)
        if (s.zustand != Kurzzeit.LAEUFT) {
            beenden()
            return false
        }
        val n = Notifications.buildTimer(this, s) ?: return false
        runCatching {
            (getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
                .notify(Notifications.TIMER_NOTIF_ID, n)
        }
        return true
    }

    private fun beenden() {
        handler.removeCallbacks(schritt)
        // Die Benachrichtigung vom Dienst loesen, dann erst passend stellen:
        // angehalten bleibt sie stehen, sonst raeumt showTimer sie weg.
        runCatching { ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_DETACH) }
        aktiv = false
        Notifications.showTimer(this, Kurzzeit.stand(this))
        stopSelf()
    }

    override fun onDestroy() {
        handler.removeCallbacks(schritt)
        runCatching { unregisterReceiver(bildschirm) }
        aktiv = false
        super.onDestroy()
    }
}
