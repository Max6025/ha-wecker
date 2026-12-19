package de.starnberg.hawecker

import android.content.BroadcastReceiver
import android.content.Context
import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import org.json.JSONObject

/**
 * Meldet den Stand von Weckern, Stoppuhr und Timer an Home Assistant - per Webhook, rein ereignisgesteuert.
 *
 * Kein Dienst, kein Intervall, kein Hintergrundbetrieb: gesendet wird nur,
 * wenn sich wirklich etwas aendert (Wecker angelegt, geaendert, geschaltet,
 * klingelt, geschlummert, gestoppt) sowie nach einem Neustart. Dazwischen
 * laeuft nichts. Schlaegt ein Versand fehl, plant die App genau einen
 * Wiederholungsversuch ueber den AlarmManager - auch das kostet im Leerlauf
 * nichts.
 *
 * Einzige Ausnahme, seit 2.11: solange ein Weckruf klingelt, fragt der
 * Weckruf-Dienst nach einem Befehl von Home Assistant ([befehlFragen]).
 */
object HaPush {

    private val lock = Any()
    private var busy = false
    /** Waehrend des Versands hat sich wieder etwas geaendert: danach gleich noch einmal senden. */
    private var nochmal = false
    private val wartende = ArrayList<BroadcastReceiver.PendingResult>()

    fun configured(ctx: Context): Boolean {
        val url = Prefs.webhookUrl(ctx)
        return Prefs.pushEnabled(ctx) && url.startsWith("http")
    }

    /**
     * Push im Hintergrundthread. [pending] ist das Ergebnis von goAsync() eines
     * BroadcastReceivers - damit bleibt der Prozess bis zum Ende am Leben.
     */
    fun pushAsync(
        ctx: Context,
        pending: BroadcastReceiver.PendingResult? = null
    ) {
        val app = ctx.applicationContext
        if (!configured(app)) {
            runCatching { pending?.finish() }
            return
        }
        // Laeuft schon ein Versand, wird danach noch einmal gesendet. Frueher fiel
        // die zweite Meldung weg - bei Stoppuhr und Timer folgen Aenderungen aber
        // dicht aufeinander (Runde, Runde, Stopp), und die letzte muss ankommen.
        synchronized(lock) {
            if (busy) {
                nochmal = true
                pending?.let { wartende.add(it) }
                return
            }
            busy = true
        }
        Thread {
            val fertig = ArrayList<BroadcastReceiver.PendingResult>()
            pending?.let { fertig.add(it) }
            try {
                while (true) {
                    val ok = runCatching { send(app) }.getOrDefault(false)
                    runCatching {
                        if (ok) AlarmScheduler.cancelPushRetry(app) else AlarmScheduler.schedulePushRetry(app)
                    }
                    val weiter = synchronized(lock) {
                        fertig.addAll(wartende)
                        wartende.clear()
                        // nach einem Fehlschlag nicht gleich wieder: der Wiederholungsversuch ist geplant
                        val w = nochmal && ok
                        nochmal = false
                        if (!w) busy = false
                        w
                    }
                    if (!weiter) break
                }
            } finally {
                synchronized(lock) {
                    busy = false
                    fertig.addAll(wartende)
                    wartende.clear()
                }
                fertig.forEach { runCatching { it.finish() } }
            }
        }.apply { isDaemon = true; name = "hawecker-push" }.start()
    }

    /**
     * Sofortiger Versand fuer den Knopf „Testen": Ergebnis als (ok, Text).
     * Schickt auch bei ausgeschaltetem Push, damit man die Zugangsdaten pruefen kann.
     */
    fun testen(ctx: Context): Pair<Boolean, String> {
        if (Prefs.webhookId(ctx).isEmpty()) return false to "Webhook-ID fehlt."
        val ok = runCatching { send(ctx) }.getOrDefault(false)
        val letzter = Prefs.lastPushResult(ctx)
        return if (ok) {
            true to "Verbindung steht. Home Assistant hat den Weckerstand angenommen."
        } else {
            val m = letzter.substringAfter(" ", letzter)
            when {
                m.contains("Fehler 404") || m.contains("Fehler 405") ->
                    false to "Home Assistant kennt diese Webhook-ID nicht. ID prüfen (404)."
                m.contains("Fehler 4") -> false to "Home Assistant hat abgelehnt: $m"
                m.contains("Fehler 5") -> false to "Home Assistant meldet einen Fehler: $m"
                m.contains("timed out") || m.contains("Timeout", true) ->
                    false to "Zeitüberschreitung – keine Antwort von ${Prefs.haAdresse(ctx)}."
                else -> false to "Keine Verbindung zu ${Prefs.haAdresse(ctx)}. Adresse, Netz und ID prüfen."
            }
        }
    }

    const val BEFEHL_NICHTS = ""
    const val BEFEHL_FEHLER = "fehler"
    const val BEFEHL_UNBEKANNT = "unbekannt"

    /**
     * Fragt Home Assistant, ob der klingelnde Weckruf beendet oder geschlummert
     * werden soll (Aktionen `ha_wecker.weckruf_beenden` / `weckruf_schlummern`,
     * z. B. vom Not-Aus der Schaltbox). Nur der Weckruf-Dienst ruft das auf,
     * also nur solange es klingelt - sonst laeuft weiterhin nichts.
     *
     * Home Assistant haelt die Anfrage bis zu [wartenS] Sekunden offen und
     * antwortet, sobald ein Befehl kommt. Der Rumpf ist der gewohnte Stand
     * plus `befehl_frage`; eine aeltere Integration nimmt ihn als normale
     * Meldung an und antwortet ohne JSON - dann kommt [BEFEHL_UNBEKANNT].
     *
     * Rueckgabe: "beenden", "schlummern", [BEFEHL_NICHTS], [BEFEHL_UNBEKANNT]
     * oder [BEFEHL_FEHLER] (keine Verbindung).
     */
    fun befehlFragen(
        ctx: Context,
        wartenS: Int,
        verbindung: (HttpURLConnection?) -> Unit = {}
    ): String {
        if (!configured(ctx)) return BEFEHL_UNBEKANNT
        var conn: HttpURLConnection? = null
        return try {
            val body = ApiPayload.build(ctx)
                .put("befehl_frage", JSONObject().put("warten", wartenS))
                .toString()
            conn = URL(Prefs.webhookUrl(ctx)).openConnection() as HttpURLConnection
            verbindung(conn)
            conn.requestMethod = "POST"
            conn.connectTimeout = 10000
            conn.readTimeout = (wartenS + 10) * 1000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            conn.outputStream.use { it.write(body.toByteArray(StandardCharsets.UTF_8)) }
            val code = conn.responseCode
            if (code !in 200..299) return if (code in 400..499) BEFEHL_UNBEKANNT else BEFEHL_FEHLER
            val text = conn.inputStream.bufferedReader().use(BufferedReader::readText)
            val json = runCatching { JSONObject(text) }.getOrNull() ?: return BEFEHL_UNBEKANNT
            if (!json.has("befehl")) return BEFEHL_UNBEKANNT
            if (json.isNull("befehl")) BEFEHL_NICHTS else json.optString("befehl", BEFEHL_NICHTS)
        } catch (_: Exception) {
            BEFEHL_FEHLER
        } finally {
            verbindung(null)
            runCatching { conn?.disconnect() }
        }
    }

    /**
     * Schichtplan aus der Antwort ablegen. Hat er sich geaendert und haengt ein
     * Wecker daran, wird neu geplant, die Seite neu gezeichnet und noch einmal
     * gemeldet - die naechste Weckzeit ist jetzt eine andere.
     */
    private fun planAusAntwort(ctx: Context, text: String) {
        if (!text.trimStart().startsWith("{")) return
        val plan = JSONObject(text).optJSONObject("schichtplan") ?: return
        if (!Schichtplan.uebernehmen(ctx, plan)) return
        if (AlarmStore.all(ctx).none { it.isSchicht() }) return
        AlarmStore.notifyChanged(ctx)
        pushAsync(ctx)
    }

    private fun send(ctx: Context): Boolean {
        val target = Prefs.webhookUrl(ctx)
        val body = ApiPayload.build(ctx).toString()
        val stamp = SimpleDateFormat("dd.MM. HH:mm:ss", Locale.GERMANY).format(Date())

        var conn: HttpURLConnection? = null
        return try {
            conn = URL(target).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 15000
            conn.readTimeout = 15000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            conn.outputStream.use { it.write(body.toByteArray(StandardCharsets.UTF_8)) }
            val code = conn.responseCode
            if (code in 200..299) {
                Prefs.setLastPushResult(ctx, "$stamp OK ($code)")
                // Die Antwort traegt den Schichtplan (Integration ab 2.68.0); eine aeltere sagt nur "ok"
                runCatching {
                    planAusAntwort(ctx, conn.inputStream.bufferedReader().use(BufferedReader::readText))
                }
                true
            } else {
                val msg = runCatching {
                    conn.errorStream?.bufferedReader()?.use(BufferedReader::readText)
                }.getOrNull()?.take(60).orEmpty()
                Prefs.setLastPushResult(ctx, "$stamp Fehler $code $msg".trim())
                false
            }
        } catch (e: Exception) {
            Prefs.setLastPushResult(ctx, "$stamp ${e.message?.take(70) ?: "Netzwerkfehler"}")
            false
        } finally {
            runCatching { conn?.disconnect() }
        }
    }
}
