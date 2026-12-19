package de.starnberg.hawecker

import android.content.Context
import org.json.JSONObject
import java.util.Calendar
import java.util.Locale

/**
 * Der Schichtplan aus Home Assistant (seit 2.17): Tag -> Schicht, deren Wecker dort klingelt.
 *
 * Home Assistant kennt ihn aus dem Kalender und legt ihn in jede Antwort auf
 * eine Meldung der App ([HaPush]). Hier wird er abgelegt, damit die
 * Schicht-Wecker auch ohne Netz und nach einem Neustart klingeln - ein alter
 * Plan gilt weiter, bis ein neuer kommt.
 *
 * An welchem Tag welcher Wecker klingelt, rechnet Home Assistant (kalender.py,
 * wecktage_aus): immer am Tag nach der Schicht (Max, 19.12.2026 - "das ist ja
 * das, wo ich dann aufstehen soll am naechsten Tag"). Hier steht nur das
 * Ergebnis; mehrere Arten an einem Tag (mit Komma) wuerden verstanden.
 */
object Schichtplan {

    private const val PREFS = "hawecker_schichtplan"
    private const val KEY_TAGE = "tage"
    private const val KEY_STAND = "stand"

    /** Die Arten, wie Home Assistant sie nennt (kalender.py, TAGESARTEN), mit Namen fuer Meldungen. */
    val NAMEN: Map<String, String> = linkedMapOf(
        "frueh" to "Früh",
        "spaet" to "Spät",
        "nacht" to "Nacht",
        "frei" to "Frei",
        "tag12" to "Tag 12 h",
        "nacht12" to "Nacht 12 h",
        "arbeit" to "Arbeit"
    )

    private val lock = Any()

    @Volatile
    private var tage: Map<String, String>? = null

    /** Wann der Plan zuletzt aus Home Assistant kam (ms), 0 = noch nie. */
    @Volatile
    var stand: Long = 0L
        private set

    private fun p(ctx: Context) =
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Einmal je Prozess aus dem Speicher lesen; [AlarmStore.all] ruft das vor jedem Wecker. */
    fun laden(ctx: Context) {
        if (tage != null) return
        synchronized(lock) {
            if (tage != null) return
            val m = HashMap<String, String>()
            runCatching {
                val o = JSONObject(p(ctx).getString(KEY_TAGE, "{}") ?: "{}")
                for (k in o.keys()) m[k] = o.optString(k)
            }
            stand = p(ctx).getLong(KEY_STAND, 0L)
            tage = m
        }
    }

    fun da(): Boolean = !tage.isNullOrEmpty()

    /** Wessen Wecker an dem Tag klingelt ("2026-12-21" -> ["nacht12"]); leer = keiner. */
    fun arten(tag: String): List<String> = tage?.get(tag)?.split(",") ?: emptyList()

    /** Letzter Tag, den der Plan kennt. */
    fun bis(): String = tage?.keys?.maxOrNull() ?: ""

    fun tag(cal: Calendar): String = String.format(
        Locale.US, "%04d-%02d-%02d",
        cal.get(Calendar.YEAR), cal.get(Calendar.MONTH) + 1, cal.get(Calendar.DAY_OF_MONTH)
    )

    /**
     * Plan aus der Antwort von Home Assistant uebernehmen (`{"tage": {"2026-12-20": "nacht12", ...}}`).
     * Liefert true, wenn sich ab heute etwas geaendert hat - dass der Plan jeden
     * Tag vorn einen Tag verliert, ist keine Aenderung.
     */
    fun uebernehmen(ctx: Context, plan: JSONObject): Boolean {
        val o = plan.optJSONObject("tage") ?: return false
        val neu = HashMap<String, String>()
        for (k in o.keys()) {
            val art = o.optString(k)
            if (k.length == 10 && art.isNotEmpty()) neu[k] = art
        }
        if (neu.isEmpty()) return false
        laden(ctx)
        synchronized(lock) {
            val heute = tag(Calendar.getInstance())
            val alt = tage ?: emptyMap()
            val geaendert = neu.filterKeys { it >= heute } != alt.filterKeys { it >= heute }
            stand = System.currentTimeMillis()
            tage = neu
            p(ctx).edit()
                .putString(KEY_TAGE, JSONObject(neu as Map<*, *>).toString())
                .putLong(KEY_STAND, stand)
                .apply()
            return geaendert
        }
    }
}
