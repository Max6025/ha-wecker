package de.starnberg.hawecker

/** Laufzeit-Zustand: welcher Wecker klingelt gerade. */
object RingState {
    @Volatile
    var ringingId: Int = -1

    @Volatile
    var ringingSince: Long = 0L

    /** Die Weckruf-Seite (RingActivity) ist gerade zu sehen. */
    @Volatile
    var seiteOffen: Boolean = false

    /**
     * Fuer welchen Weckruf die Seite offen ist. Loest ein Weckruf den anderen ab
     * (Wecker und Timer), schliesst die alte Seite erst einen Augenblick spaeter;
     * ohne die ID hielte der Dienst sie fuer die eigene und oeffnete keine neue.
     */
    @Volatile
    var seiteId: Int = -1

    fun isRinging() = ringingId >= 0
}
