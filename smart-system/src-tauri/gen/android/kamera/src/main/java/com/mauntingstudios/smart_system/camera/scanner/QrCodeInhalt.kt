package com.mauntingstudios.smart_system.camera.scanner

import java.util.Locale

/**
 * Entscheidet, ob ein gescannter QR-Inhalt als Web-Link geöffnet werden darf.
 *
 * Nur http- und https-Links mit Host werden geöffnet. Alles andere (Text,
 * andere Schemata wie `javascript:` oder `file:`) bleibt reiner Anzeigetext.
 */
object QrCodeInhalt {

    fun oeffnbarerLink(inhalt: String): String? {
        val text = inhalt.trim()
        if (text.isEmpty()) return null
        val trenner = text.indexOf("://")
        if (trenner <= 0) return null
        val schema = text.substring(0, trenner).lowercase(Locale.ROOT)
        if (schema != "http" && schema != "https") return null

        val nachSchema = text.substring(trenner + 3)
        val hostTeil = nachSchema
            .substringBefore('/')
            .substringBefore('?')
            .substringBefore('#')
            .substringBefore('\\')
        if (hostTeil.isBlank()) return null
        if (hostTeil.startsWith(":")) return null
        return text
    }
}
