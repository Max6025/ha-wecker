package de.starnberg.hawecker

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

/**
 * Haelt den laufenden Weckruf. Als Vordergrunddienst, damit Ton und
 * Vollbild-Benachrichtigung auch bei ausgeschaltetem Bildschirm sicher laufen
 * und nicht an der kurzen Lebensdauer eines BroadcastReceivers haengen.
 */
class RingService : Service() {

    companion object {
        const val EXTRA_ID = "ring_alarm_id"
        private const val TIMEOUT_MS = 10 * 60 * 1000L
        private const val FRAGE_WARTEN_S = 20

        fun start(ctx: Context, id: Int) {
            val i = Intent(ctx, RingService::class.java).putExtra(EXTRA_ID, id)
            runCatching { ContextCompat.startForegroundService(ctx, i) }
        }

        fun stop(ctx: Context) {
            runCatching { ctx.stopService(Intent(ctx, RingService::class.java)) }
        }
    }

    private val handler = Handler(Looper.getMainLooper())
    private var timeout: Runnable? = null
    private var vollbildVersuche = 0

    // Befehle von Home Assistant (beenden, schlummern) - nur solange es klingelt
    @Volatile
    private var lebt = true
    @Volatile
    private var frageVerbindung: java.net.HttpURLConnection? = null
    private var frager: Thread? = null
    private var fragerId = -1

    /**
     * Fragt Home Assistant, solange dieser Weckruf klingelt, ob er beendet
     * werden soll (siehe HaPush.befehlFragen). Laeuft neben dem Weckruf her und
     * darf ihn nie stoeren: jeder Fehler endet hier, der Ton laeuft weiter.
     *
     * Seit 2.16 fragt auch der klingelnde Timer. Er hoert nur auf seinen eigenen
     * Befehl "timer_stoppen" (Aktion ha_wecker.timer_stoppen, Integration 2.41.0)
     * und endet ueber ACTION_TIMER_STOP; "beenden" und "schlummern" gelten nur
     * einem Wecker.
     */
    private fun befehleAbholen(id: Int) {
        if (frager?.isAlive == true && fragerId == id) return
        // Fragt noch der Faden des vorigen Klingelns (Wecker loest den Timer ab),
        // seine offene Frage schliessen - sonst holte sie den Befehl des neuen ab.
        frageVerbindung?.let { c -> Thread { runCatching { c.disconnect() } }.start() }
        fragerId = id
        frager = Thread {
            runCatching {
                var fehler = 0
                while (lebt && RingState.ringingId == id) {
                    val befehl = HaPush.befehlFragen(this, FRAGE_WARTEN_S) { frageVerbindung = it }
                    if (!lebt || RingState.ringingId != id) break
                    val timer = id == AlarmReceiver.TIMER_ID
                    when {
                        timer && befehl == "timer_stoppen" -> {
                            sendBroadcast(
                                Intent(this, AlarmReceiver::class.java)
                                    .setAction(AlarmReceiver.ACTION_TIMER_STOP)
                                    .putExtra(AlarmReceiver.EXTRA_ID, id)
                            )
                            break
                        }
                        !timer && (befehl == "beenden" || befehl == "schlummern") -> {
                            sendBroadcast(
                                Intent(this, AlarmReceiver::class.java)
                                    .setAction(
                                        if (befehl == "beenden") AlarmReceiver.ACTION_DISMISS
                                        else AlarmReceiver.ACTION_SNOOZE
                                    )
                                    .putExtra(AlarmReceiver.EXTRA_ID, id)
                            )
                            break
                        }
                        // Home Assistant kennt die Frage nicht (Integration vor 2.27): aufhoeren
                        befehl == HaPush.BEFEHL_UNBEKANNT -> break
                        befehl == HaPush.BEFEHL_FEHLER -> {
                            fehler++
                            Thread.sleep(minOf(2000L * fehler, 15000L))
                        }
                        else -> fehler = 0
                    }
                }
            }
        }.apply { isDaemon = true; name = "hawecker-befehl" }
        frager?.start()
    }

    private fun vollbildOeffnen(id: Int) {
        val schonOffen = RingState.seiteOffen && RingState.seiteId == id
        if (RingState.ringingId != id || schonOffen || vollbildVersuche >= 4) return
        vollbildVersuche++
        runCatching {
            startActivity(
                Intent(this, RingActivity::class.java)
                    .putExtra(AlarmReceiver.EXTRA_ID, id)
                    .addFlags(
                        Intent.FLAG_ACTIVITY_NEW_TASK or
                            Intent.FLAG_ACTIVITY_CLEAR_TOP or
                            Intent.FLAG_ACTIVITY_NO_USER_ACTION or
                            Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS
                    )
            )
        }
        handler.postDelayed({ vollbildOeffnen(id) }, 1500)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val id = intent?.getIntExtra(EXTRA_ID, -1) ?: -1
        val alarm = AlarmReceiver.resolveAlarm(this, id)
        if (alarm == null) {
            stopSelf()
            return START_NOT_STICKY
        }

        RingState.ringingId = alarm.id
        RingState.ringingSince = System.currentTimeMillis()

        Notifications.ensureChannels(this)
        val notif = Notifications.buildRinging(this, alarm)
        runCatching {
            if (Build.VERSION.SDK_INT >= 34) {
                ServiceCompat.startForeground(
                    this, AlarmReceiver.RING_NOTIFICATION_ID, notif,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                )
            } else {
                startForeground(AlarmReceiver.RING_NOTIFICATION_ID, notif)
            }
        }.onFailure {
            // Falls der Vordergrunddienst abgelehnt wird: wenigstens die
            // Vollbild-Benachrichtigung posten.
            Notifications.showRinging(this, alarm)
        }

        RingPlayer.start(this, alarm)

        // Vollbild direkt oeffnen. Bei ausgeschaltetem Bildschirm macht das der
        // FullScreenIntent der Benachrichtigung; bei eingeschaltetem, entsperrtem
        // Handy zeigt Android davon nur einen Hinweis oben - dann hilft nur der
        // direkte Start, den Android mit der Freigabe "Ueber anderen Apps
        // anzeigen" durchlaesst. Ein paar Anlaeufe, falls der erste verschluckt wird.
        vollbildVersuche = 0
        vollbildOeffnen(alarm.id)

        timeout?.let { handler.removeCallbacks(it) }
        // Der Timer ist kein Wecker: er endet ueber seinen eigenen Weg. Gemeldet
        // hat ihn schon der Empfaenger (Block "timer", nie als "ringing"). Nach
        // Befehlen fragt er seit 2.16 trotzdem - nur nach seinem eigenen
        // ("timer_stoppen"), siehe befehleAbholen.
        val timer = alarm.id == AlarmReceiver.TIMER_ID
        val t = Runnable {
            sendBroadcast(
                Intent(this, AlarmReceiver::class.java)
                    .setAction(if (timer) AlarmReceiver.ACTION_TIMER_STOP else AlarmReceiver.ACTION_DISMISS)
                    .putExtra(AlarmReceiver.EXTRA_ID, alarm.id)
            )
        }
        timeout = t
        handler.postDelayed(t, TIMEOUT_MS)

        if (!timer) HaPush.pushAsync(this)
        befehleAbholen(alarm.id)
        return START_STICKY
    }

    override fun onDestroy() {
        super.onDestroy()
        lebt = false
        // die offene Frage an Home Assistant abbrechen - nicht im Hauptstrang
        frageVerbindung?.let { c -> Thread { runCatching { c.disconnect() } }.start() }
        timeout?.let { handler.removeCallbacks(it) }
        RingPlayer.stop()
        RingState.ringingId = -1
        RingState.ringingSince = 0L
    }
}
