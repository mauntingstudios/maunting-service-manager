package com.mauntingstudios.secure_browser

import android.app.ActivityManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Der Dauerdienst: hört zu, auch wenn die App geschlossen ist.
 *
 * ## Warum ein Vordergrunddienst mit eigener Verbindung
 *
 * Eine beendete App hat keine Verbindung. Auf einem Android-Gerät gibt es drei
 * Wege, trotzdem etwas zu erfahren: über Google (FCM), über eine zweite App
 * (UnifiedPush-Verteiler) oder über die App selbst, die eine Verbindung hält.
 * Dieser Dienst ist der dritte Weg — kein Google, keine zweite Installation.
 *
 * Der Preis steht in der Benachrichtigung, die das System verlangt: „läuft im
 * Hintergrund". Sie ist nicht abschaltbar, und ohne Akku-Ausnahme beenden
 * Samsung und Xiaomi den Dienst nach Stunden. Beides ist ehrlicher als die
 * Behauptung, es gehe ohne.
 *
 * ## Warum ein eigener Prozess
 *
 * `MainActivity` beendet beim Schließen absichtlich den Prozess, damit die
 * Tauri-Umgebung beim nächsten Öffnen frisch startet. Ein Dienst im selben
 * Prozess stürbe mit. Deshalb steht im Manifest `android:process=":dienst"`
 * (Punkt 20 der Projektregeln: was offen ist, muss auch offen bleiben).
 *
 * Die Folge: zwei Prozesse teilen sich **keine** Ablage. Die Oberfläche
 * schreibt, was der Mensch geschaltet hat (`PREFS`), der Dienst schreibt, was
 * er zuletzt bekam (`PREFS_LAUF`). Prozessübergreifende Deaktivierung wird über
 * eine Marker-Datei (`dienst_deaktiviert`) synchronisiert.
 */
class Hintergrunddienst : Service() {

    companion object {
        private const val TAG = "MsmDienst"
        const val KANAL_STATUS = "msm_dienst_status"
        const val KANAL_MELDUNG = "msm_meldungen"
        private const val ID_STATUS = 4711

        /** Was der Mensch geschaltet hat. Geschrieben nur von der Oberfläche. */
        private const val PREFS = "msm_dienst"

        /** Was der Dienst zuletzt bekam. Geschrieben nur vom Dienst. */
        private const val PREFS_LAUF = "msm_dienst_lauf"

        private const val MARKER_DEAKTIVIERT = "dienst_deaktiviert"

        private const val KEY_AKTIV = "aktiv"
        private const val KEY_AUSWEIS = "ausweis"
        private const val KEY_BASIS = "basis"
        private const val KEY_GESEHEN = "gesehen"
        private const val GESEHEN_MAX = 100

        const val EXTRA_AUSWEIS = "ausweis"
        const val EXTRA_BASIS = "basis"

        fun einstellungen(ctx: Context) =
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

        /** Ablage des Dienstes. Nur aus dem Dienstprozess lesen und schreiben. */
        fun laufAblage(ctx: Context) =
            ctx.getSharedPreferences(PREFS_LAUF, Context.MODE_PRIVATE)

        private fun markerDatei(ctx: Context): File = File(ctx.filesDir, MARKER_DEAKTIVIERT)

        private fun setzeMarkerDeaktiviert(ctx: Context, deaktiviert: Boolean) {
            runCatching {
                val f = markerDatei(ctx)
                if (deaktiviert) {
                    f.writeText("1")
                } else if (f.exists()) {
                    f.delete()
                }
            }
        }

        /** Hat der Mensch ihn eingeschaltet und liegt ein Ausweis vor? */
        fun istEingeschaltet(ctx: Context): Boolean {
            if (markerDatei(ctx).exists()) return false
            val prefs = einstellungen(ctx)
            return prefs.getBoolean(KEY_AKTIV, false) &&
                (prefs.getString(KEY_AUSWEIS, "") ?: "").length == 64
        }

        fun einrichten(ctx: Context, ausweis: String, basis: String) {
            setzeMarkerDeaktiviert(ctx, false)
            einstellungen(ctx).edit()
                .putBoolean(KEY_AKTIV, true)
                .putString(KEY_AUSWEIS, ausweis)
                .putString(KEY_BASIS, basis.trimEnd('/'))
                .apply()
        }

        /**
         * Startet den Dienst mit dem, was die Oberfläche hinterlegt hat.
         */
        fun starten(ctx: Context) {
            val prefs = einstellungen(ctx)
            if (!istEingeschaltet(ctx)) return
            val absicht = Intent(ctx, Hintergrunddienst::class.java)
                .putExtra(EXTRA_AUSWEIS, prefs.getString(KEY_AUSWEIS, "") ?: "")
                .putExtra(EXTRA_BASIS, prefs.getString(KEY_BASIS, "") ?: "")
            starte(ctx, absicht)
        }

        /** Aus: Merker weg, Dienst weg. Der Ausweis wird woanders widerrufen. */
        fun stoppen(ctx: Context) {
            setzeMarkerDeaktiviert(ctx, true)
            einstellungen(ctx).edit().putBoolean(KEY_AKTIV, false).apply()
            ctx.stopService(Intent(ctx, Hintergrunddienst::class.java))
        }

        /** Nach Neustart oder Update — nur, wenn er eingeschaltet war. */
        fun nachNeustart(ctx: Context) {
            if (istEingeschaltet(ctx)) starten(ctx)
        }

        private fun starte(ctx: Context, absicht: Intent) {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    ctx.startForegroundService(absicht)
                } else {
                    ctx.startService(absicht)
                }
            } catch (e: Exception) {
                // Auf Android 12+ kann Hintergrundstart bei App-Restriktion blockiert sein.
                Log.w(TAG, "Dienststart durch System blockiert: ${e.message}")
            }
        }
    }

    private var faden: Thread? = null
    private var netzCallback: ConnectivityManager.NetworkCallback? = null
    private var aktuellesNetz: Network? = null

    @Volatile private var laeuft = false
    @Volatile private var verbindung: HttpURLConnection? = null
    @Volatile private var neuVerbinden = false

    private class AusweisUngueltig : Exception("Der Kanal-Ausweis gilt nicht mehr")

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        kanaeleAnlegen()
        registriereNetzWechsel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val geaendert = nehmeAn(intent)
        startForeground(ID_STATUS, statusMeldung())
        if (faden == null) {
            laeuft = true
            faden = Thread({ schleife() }, "msm-hintergrunddienst").also { it.start() }
        } else if (geaendert) {
            neuVerbinden = true
            runCatching { verbindung?.disconnect() }
        }
        return START_STICKY
    }

    private fun registriereNetzWechsel() {
        runCatching {
            val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            val request = NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .build()
            val cb = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    val alt = aktuellesNetz
                    aktuellesNetz = network
                    if (alt != null && alt != network && laeuft && verbindung != null) {
                        neuVerbinden = true
                        runCatching { verbindung?.disconnect() }
                    }
                }

                override fun onLost(network: Network) {
                    if (aktuellesNetz == network) {
                        aktuellesNetz = null
                    }
                }
            }
            cm.registerNetworkCallback(request, cb)
            netzCallback = cb
        }
    }

    private fun nehmeAn(intent: Intent?): Boolean {
        if (intent == null) return false
        val neu = mutableMapOf<String, String>()
        intent.getStringExtra(EXTRA_AUSWEIS)?.let { neu[KEY_AUSWEIS] = it }
        intent.getStringExtra(EXTRA_BASIS)?.let { neu[KEY_BASIS] = it.trimEnd('/') }
        if (neu.isEmpty()) return false
        val edit = laufAblage(this).edit()
        for ((schluessel, wert) in neu) edit.putString(schluessel, wert)
        edit.apply()
        return true
    }

    override fun onDestroy() {
        laeuft = false
        aktuellesNetz = null
        netzCallback?.let { cb ->
            runCatching {
                val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
                cm.unregisterNetworkCallback(cb)
            }
        }
        netzCallback = null
        runCatching { verbindung?.disconnect() }
        faden?.interrupt()
        faden = null
        super.onDestroy()
    }

    // ── Verbindung ─────────────────────────────────────────────────────────

    private fun schleife() {
        var wartezeit = 5_000L
        while (laeuft) {
            val prefs = laufAblage(this)
            val ausweis = prefs.getString(KEY_AUSWEIS, "") ?: ""
            val basis = prefs.getString(KEY_BASIS, "") ?: ""
            if (ausweis.length != 64 || basis.isEmpty()) {
                stopSelf()
                return
            }
            try {
                verbinde(basis, ausweis)
                wartezeit = 5_000L
            } catch (e: AusweisUngueltig) {
                ausweisAbgelaufen()
                return
            } catch (e: Exception) {
                if (!laeuft) return
                Log.w(TAG, "Verbindung beendet: ${e.message}")
            } finally {
                runCatching { verbindung?.disconnect() }
                verbindung = null
            }
            if (!laeuft) return
            if (neuVerbinden) {
                neuVerbinden = false
                wartezeit = 3_000L
            }
            try {
                if (wartezeit > 0) Thread.sleep(wartezeit)
            } catch (e: InterruptedException) {
                return
            }
            wartezeit = (wartezeit * 2).coerceAtMost(60_000L)
        }
    }

    private fun verbinde(basis: String, ausweis: String) {
        val conn = URL("$basis/api/events/live").openConnection() as HttpURLConnection
        conn.requestMethod = "GET"
        conn.setRequestProperty("Authorization", "Bearer $ausweis")
        conn.setRequestProperty("Accept", "text/event-stream")
        conn.setRequestProperty("Cache-Control", "no-cache")
        conn.connectTimeout = 15_000
        conn.readTimeout = 45_000
        verbindung = conn

        val status = conn.responseCode
        if (status == 401 || status == 403) throw AusweisUngueltig()
        if (status != 200) throw IllegalStateException("HTTP $status")

        conn.inputStream.bufferedReader().use { leser ->
            var ereignis = "message"
            val daten = StringBuilder()
            while (laeuft) {
                val zeile = leser.readLine() ?: break
                when {
                    zeile.startsWith("event:") -> ereignis = zeile.removePrefix("event:").trim()
                    zeile.startsWith("data:") -> daten.appendLine(zeile.removePrefix("data:").trim())
                    zeile.isBlank() -> {
                        val inhalt = daten.toString()
                        daten.setLength(0)
                        val art = ereignis
                        ereignis = "message"
                        when (art) {
                            "ready" -> stromBereit(basis, ausweis, inhalt)
                            "sync" -> verarbeiten(inhalt)
                            "shutdown" -> {
                                val reason = runCatching {
                                    JSONObject(inhalt).optString("reason", "")
                                }.getOrDefault("")
                                if (
                                    reason == "session_revoked" ||
                                    reason == "channel_revoked" ||
                                    reason == "account_disabled"
                                ) {
                                    ausweisAbgelaufen()
                                    return
                                }
                                // Panel-Neustart / Rollout: Token behalten und sauber neu verbinden
                                neuVerbinden = true
                                return
                            }
                        }
                    }
                }
            }
        }
    }

    /** Nach `ready`: sagen, wer wir sind und was wir hören wollen. */
    private fun stromBereit(basis: String, ausweis: String, inhalt: String) {
        val json = runCatching { JSONObject(inhalt) }.getOrNull() ?: return
        val connId = json.optString("conn_id", "")
        if (connId.isEmpty()) return
        post(basis, ausweis, "/api/events/presence", JSONObject().apply {
            put("conn_id", connId)
            put("zustand", "dienst")
        }.toString())
    }

    private fun post(basis: String, ausweis: String, pfad: String, koerper: String) {
        try {
            val conn = URL("$basis$pfad").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.setRequestProperty("Authorization", "Bearer $ausweis")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            conn.connectTimeout = 10_000
            conn.readTimeout = 15_000
            conn.outputStream.use { it.write(koerper.toByteArray(Charsets.UTF_8)) }
            if (conn.responseCode !in 200..299) {
                Log.w(TAG, "$pfad antwortete ${conn.responseCode}")
            }
            conn.disconnect()
        } catch (e: Exception) {
            Log.w(TAG, "$pfad nicht erreichbar: ${e.message}")
        }
    }

    // ── Meldung ────────────────────────────────────────────────────────────

    private fun verarbeiten(inhalt: String) {
        val json = runCatching { JSONObject(inhalt) }.getOrNull() ?: return
        val type = json.optString("type", "")

        if (type == "message_created" || type == "new_message") {
            if (!json.optBoolean("melden", true)) return
            if (json.optBoolean("is_self_sync", false)) return
            val msg = json.optJSONObject("message") ?: json
            val clientUuid = msg.optString("client_uuid", json.optString("client_uuid", ""))
            if (clientUuid.isNotEmpty() && schonGesehen(clientUuid)) return

            val senderName = msg.optString("sender_name", "")
                .ifEmpty { json.optString("sender_name", "") }
                .ifEmpty { "Jemand" }
            val chatType = msg.optString("chat_type", json.optString("chat_type", "direct"))
            val chatId = msg.optInt("chat_id", json.optInt("chat_id", 0))
            val titel = if (chatType == "group") "Gruppe: $senderName" else senderName
            val text = "Neue Nachricht"

            melden(
                titel = titel,
                text = text,
                chatType = chatType,
                chatId = chatId,
                chatRoute = if (chatId > 0) "/chat?type=$chatType&id=$chatId" else "/chat",
                notifId = ("chat:$chatType:$chatId").hashCode(),
            )
            return
        }

        if (type == "friend_request_received") {
            if (!json.optBoolean("melden", true)) return
            val kennung = json.optString("ereignis", "")
            if (kennung.isNotEmpty() && schonGesehen(kennung)) return
            val name = json.optString("from_username", "").ifEmpty { "Jemand" }
            melden(
                titel = "Neue Freundschaftsanfrage",
                text = "$name möchte mit dir befreundet sein.",
                chatRoute = "/chat",
                notifId = ("fr:$kennung").hashCode(),
            )
            return
        }

        if (type == "direct_call_invitation" || type == "incoming_call") {
            if (!json.optBoolean("melden", true)) return
            val tok = json.optString("signaling_token", "")
            if (tok.isNotEmpty() && schonGesehen("call:$tok")) return
            val callerName = json.optString("caller_username", "")
                .ifEmpty { json.optString("caller_name", "") }
                .ifEmpty { "Jemand" }
            melden(
                titel = "Eingehender Anruf",
                text = "$callerName ruft an...",
                chatRoute = "/chat",
                notifId = 4721,
                kategorie = NotificationCompat.CATEGORY_CALL,
            )
            return
        }

        if (type == "group_call_started") {
            if (!json.optBoolean("melden", true)) return
            val tok = json.optString("room_token", "")
            if (tok.isNotEmpty() && schonGesehen("gcall:$tok")) return
            val groupId = json.optInt("group_id", 0)
            val starterName = json.optJSONObject("starter")
                ?.optString("username", "")
                ?.ifEmpty { "Gruppenmitglied" }
                ?: "Gruppenmitglied"
            melden(
                titel = "Gruppenanruf gestartet",
                text = "$starterName hat einen Anruf gestartet.",
                chatType = "group",
                chatId = groupId,
                chatRoute = if (groupId > 0) "/chat?type=group&id=$groupId" else "/chat",
                notifId = 4722,
                kategorie = NotificationCompat.CATEGORY_CALL,
            )
            return
        }

        if (type == "e2ee_blind_message") {
            if (json.optBoolean("is_control", false)) return
            if (!json.optBoolean("melden", true)) return

            val kennung = json.optString("ereignis", "")
            if (kennung.isNotEmpty() && schonGesehen(kennung)) return

            val notifId = if (kennung.isNotEmpty()) ("blind:$kennung").hashCode() else 4723
            melden(
                titel = "Neue Nachricht",
                text = "Du hast eine neue verschlüsselte Nachricht erhalten.",
                chatRoute = "/chat",
                notifId = notifId,
            )
            return
        }
    }

    private fun schonGesehen(kennung: String): Boolean {
        val prefs = laufAblage(this)
        val roh = prefs.getString(KEY_GESEHEN, "[]") ?: "[]"
        val liste = runCatching { JSONArray(roh) }.getOrElse { JSONArray() }
        for (i in 0 until liste.length()) {
            if (liste.optString(i) == kennung) return true
        }
        val neu = JSONArray()
        val start = maxOf(0, liste.length() - GESEHEN_MAX + 1)
        for (i in start until liste.length()) neu.put(liste.optString(i))
        neu.put(kennung)
        prefs.edit().putString(KEY_GESEHEN, neu.toString()).apply()
        return false
    }

    /**
     * Läuft die Oberfläche dieser App gerade im aktiven Vordergrund bei eingeschaltetem Display?
     */
    private fun appSichtbar(): Boolean {
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        if (!pm.isInteractive) return false
        val am = getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val prozesse = am.runningAppProcesses ?: return false
        return prozesse.any {
            it.processName == packageName &&
                it.importance == ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND
        }
    }

    private fun melden(
        titel: String,
        text: String,
        erzwingen: Boolean = false,
        chatType: String? = null,
        chatId: Int = 0,
        chatRoute: String? = null,
        notifId: Int = (System.currentTimeMillis() % 100_000).toInt(),
        kategorie: String = NotificationCompat.CATEGORY_MESSAGE,
    ) {
        if (!erzwingen && appSichtbar()) return
        val absicht = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        if (!chatType.isNullOrEmpty()) absicht.putExtra("chat_type", chatType)
        if (chatId > 0) absicht.putExtra("chat_id", chatId)
        if (!chatRoute.isNullOrEmpty()) absicht.putExtra("chat_route", chatRoute)
        val click = PendingIntent.getActivity(
            this, notifId, absicht,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val meldung = NotificationCompat.Builder(this, KANAL_MELDUNG)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(titel)
            .setContentText(text)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(kategorie)
            .setAutoCancel(true)
            .setContentIntent(click)
            .build()
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        manager.notify(notifId, meldung)
    }

    private fun statusMeldung(): Notification {
        val absicht = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val click = PendingIntent.getActivity(
            this, 0, absicht,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, KANAL_STATUS)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("Benachrichtigungen aktiv")
            .setContentText("Die App hält die Verbindung offen.")
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .setContentIntent(click)
            .build()
    }

    private fun kanaeleAnlegen() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        manager.createNotificationChannel(
            NotificationChannel(
                KANAL_STATUS,
                "Hintergrunddienst",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "Hält die Verbindung für Benachrichtigungen offen."
                setShowBadge(false)
            },
        )
        manager.createNotificationChannel(
            NotificationChannel(
                KANAL_MELDUNG,
                "Nachrichten",
                NotificationManager.IMPORTANCE_HIGH,
            ).apply {
                description = "Neue Nachrichten aus dem Messenger"
                setShowBadge(true)
                enableVibration(true)
            },
        )
    }

    private fun ausweisAbgelaufen() {
        setzeMarkerDeaktiviert(this, true)
        einstellungen(this).edit().putBoolean(KEY_AKTIV, false).apply()
        laufAblage(this).edit().remove(KEY_AUSWEIS).remove(KEY_BASIS).apply()
        melden(
            titel = "Benachrichtigungen angehalten",
            text = "Bitte im Profil neu einschalten — die Anmeldung wurde beendet.",
            erzwingen = true,
            notifId = 4712,
        )
        stopSelf()
    }
}
