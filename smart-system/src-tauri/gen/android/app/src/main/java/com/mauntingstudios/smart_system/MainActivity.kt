package com.mauntingstudios.smart_system

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.FileProvider
import java.io.File
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class MainActivity : TauriActivity() {
  companion object {
    const val ACTION_OPEN_WALLET = "com.mauntingstudios.smart_system.OPEN_WALLET"
    const val ACTION_OPEN_VAULT = "com.mauntingstudios.smart_system.OPEN_VAULT"
  }

  /** Der Debug-Bau der Kamera traegt denselben Suffix wie MSS selbst. */
  private fun kameraPaket(): String =
    if (BuildConfig.DEBUG) "com.mauntingstudios.msm.kamera.dev" else "com.mauntingstudios.msm.kamera"

  /**
   * Ränder in CSS-Pixeln, die ältere WebViews nicht als env(safe-area-inset-*)
   * melden: unten die Gesten- bzw. Navigationsleiste, oben Statusleiste und
   * Kamera-Ausschnitt, seitlich die Ränder im Querformat. Die Oberfläche nimmt
   * das Größere von beiden (`--msm-*-sicher`, lib/gestenleiste.ts).
   */
  @Volatile private var rand = mapOf("oben" to 0f, "links" to 0f, "rechts" to 0f, "unten" to 0f)
  @Volatile private var walletAngefordert = false
  @Volatile private var vaultAngefordert = false
  @Volatile private var vaultAufnahmeUri: String? = null
  @Volatile private var chatRouteAngefordert: String? = null
  private var hauptWebView: WebView? = null

  override fun onWebViewCreate(webView: WebView) {
    super.onWebViewCreate(webView)
    hauptWebView = webView
    // Erst hier: Rust setzt die WebView nach onCreate als Inhalt und überdeckte
    // einen früher gesetzten Hinweis. `post` kommt nach diesem Setzen.
    val kennung = webView.settings.userAgentString.orEmpty()
    if (WebviewPruefung.zuAlt(kennung)) {
      webView.post { zuAltZeigen(WebviewPruefung.chromeVersion(kennung) ?: 0) }
      return
    }
    // Gelesen beim Start der Seite; Änderungen schiebt das Layout nach.
    webView.addJavascriptInterface(object {
      @JavascriptInterface fun unten(): Float = rand.getValue("unten")
      @JavascriptInterface fun oben(): Float = rand.getValue("oben")
      @JavascriptInterface fun links(): Float = rand.getValue("links")
      @JavascriptInterface fun rechts(): Float = rand.getValue("rechts")
      @JavascriptInterface fun querformat(aktiv: Boolean) {
        runOnUiThread {
          requestedOrientation = if (aktiv) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
          } else {
            ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
          }
        }
      }
      @JavascriptInterface fun walletAngefordertVerbrauchen(): Boolean {
        val war = walletAngefordert
        walletAngefordert = false
        return war
      }
      @JavascriptInterface fun vaultAngefordertVerbrauchen(): Boolean {
        val war = vaultAngefordert
        vaultAngefordert = false
        return war
      }
      @JavascriptInterface fun vaultAufnahmeUriVerbrauchen(): String? {
        val uri = vaultAufnahmeUri
        vaultAufnahmeUri = null
        return uri
      }
      @JavascriptInterface fun chatRouteAngefordertVerbrauchen(): String? {
        val ziel = chatRouteAngefordert
        chatRouteAngefordert = null
        return ziel
      }
      @JavascriptInterface fun kameraInstalliert(): Boolean = try {
        packageManager.getPackageInfo(kameraPaket(), 0)
        true
      } catch (_: Exception) {
        false
      }
      @JavascriptInterface fun kameraOeffnen() {
        runOnUiThread {
          val start = packageManager.getLaunchIntentForPackage(kameraPaket())
          if (start != null) startActivity(start)
          else Toast.makeText(this@MainActivity, "Kamera-App ist nicht installiert.", Toast.LENGTH_LONG).show()
        }
      }
      @JavascriptInterface fun kameraInstallieren() {
        runOnUiThread { installiereKamera() }
      }
    }, "MsmRand")
    // Nur lesen, kein eigener OnApplyWindowInsetsListener: der ersetzt den des
    // WebViews, und env(safe-area-inset-top) fiel auf 0, die Statusleiste lag
    // über der Kopfzeile.
    webView.addOnLayoutChangeListener { view, _, _, _, _, _, _, _, _ ->
      val insets = ViewCompat.getRootWindowInsets(view) ?: return@addOnLayoutChangeListener
      val d = view.resources.displayMetrics.density
      val leisten = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
      val neu = mapOf(
        "oben" to leisten.top / d,
        "links" to leisten.left / d,
        "rechts" to leisten.right / d,
        "unten" to insets.getInsets(WindowInsetsCompat.Type.navigationBars()).bottom / d,
      )
      if (neu == rand) return@addOnLayoutChangeListener
      rand = neu
      val skript = neu.entries.joinToString(";") { (seite, px) ->
        if (seite == "unten") "window.__msmGestenleiste?.($px)" else "window.__msmRand?.('$seite',$px)"
      }
      view.post { webView.evaluateJavascript(skript, null) }
    }
  }

  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge()
    requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
    super.onCreate(savedInstanceState)
    createNotificationChannels()
    registriereWalletShortcut()
    pruefeWalletIntent(intent)
    pruefeVaultIntent(intent)
    pruefeChatIntent(intent)
  }

  override fun onNewIntent(intent: Intent) {
    super.onNewIntent(intent)
    setIntent(intent)
    pruefeWalletIntent(intent)
    pruefeVaultIntent(intent)
    pruefeChatIntent(intent)
  }

  private fun baueErlaubteChatRoute(intent: Intent?): String? {
    val route = intent?.getStringExtra("chat_route")?.trim()
    if (!route.isNullOrEmpty()) {
      val gueltigeRoute = (route == "/chat" || route.startsWith("/chat?")) &&
        !route.contains("://") &&
        !route.contains('\\')
      if (gueltigeRoute) return route
    }
    val chatType = intent?.getStringExtra("chat_type")?.trim()
    if (chatType == "direct" || chatType == "group") {
      val chatId = intent.getIntExtra("chat_id", 0)
      return if (chatId > 0) "/chat?type=$chatType&id=$chatId" else "/chat"
    }
    return null
  }

  private fun pruefeChatIntent(intent: Intent?) {
    val zielRoute = baueErlaubteChatRoute(intent) ?: return
    chatRouteAngefordert = zielRoute
    val detail = org.json.JSONObject().apply {
      put("route", zielRoute)
    }.toString()
    hauptWebView?.post {
      hauptWebView?.evaluateJavascript(
        "window.dispatchEvent(new CustomEvent('msm:open-chat', { detail: $detail }))",
        null
      )
    }
  }

  private fun pruefeWalletIntent(intent: Intent?) {
    if (intent?.action == ACTION_OPEN_WALLET) {
      walletAngefordert = true
      hauptWebView?.post {
        hauptWebView?.evaluateJavascript("window.dispatchEvent(new Event('msm:open-wallet'))", null)
      }
    }
  }

  private fun pruefeVaultIntent(intent: Intent?) {
    if (intent?.action == ACTION_OPEN_VAULT) {
      vaultAngefordert = true
      vaultAufnahmeUri = intent.getStringExtra("aufnahmeUri")
      val uriJson = org.json.JSONObject.quote(vaultAufnahmeUri ?: "")
      hauptWebView?.post {
        hauptWebView?.evaluateJavascript(
          "window.dispatchEvent(new CustomEvent('msm:open-vault', { detail: { uri: $uriJson } }))",
          null
        )
      }
    }
  }

  /**
   * Reicht die mitgelieferte Kamera-APK an den Android-Installer weiter. Der
   * Nutzer bestaetigt dort selbst; MSS installiert nichts im Hintergrund.
   * Die APK liegt als Asset im MSS-Paket (CI baut und signiert sie vorher).
   */
  private fun installiereKamera() {
    try {
      val ziel = File(cacheDir, "msm-kamera.apk")
      assets.open("msm-kamera.apk").use { eingabe ->
        ziel.outputStream().use { ausgabe -> eingabe.copyTo(ausgabe) }
      }
      val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", ziel)
      startActivity(
        Intent(Intent.ACTION_VIEW).apply {
          setDataAndType(uri, "application/vnd.android.package-archive")
          addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
      )
    } catch (_: Exception) {
      Toast.makeText(this, "Kamera-APK ist in dieser Fassung nicht enthalten.", Toast.LENGTH_LONG).show()
    }
  }

  private fun registriereWalletShortcut() {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N_MR1) {
      try {
        val shortcutManager = getSystemService(ShortcutManager::class.java) ?: return
        val walletIntent = Intent(this, MainActivity::class.java).apply {
          action = ACTION_OPEN_WALLET
          flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val shortcut = ShortcutInfo.Builder(this, "smartcard_wallet")
          .setShortLabel("Smartcard-Wallet")
          .setLongLabel("Smartcard-Wallet öffnen")
          .setIcon(Icon.createWithResource(this, R.mipmap.ic_launcher))
          .setIntent(walletIntent)
          .build()
        shortcutManager.dynamicShortcuts = listOf(shortcut)
      } catch (_: Throwable) {
      }
    }
  }

  /** Statt einer weißen Seite: was fehlt und ein Weg dorthin (`WebviewPruefung`). */
  private fun zuAltZeigen(fassung: Int) {
    val rand = (32 * resources.displayMetrics.density).toInt()
    val hinweis = TextView(this).apply {
      text = getString(R.string.webview_zu_alt, fassung, WebviewPruefung.MINDEST)
      textSize = 17f
      setPadding(0, 0, 0, rand)
    }
    val knopf = Button(this).apply {
      text = getString(R.string.webview_aktualisieren)
      setOnClickListener { webviewAktualisieren() }
    }
    setContentView(LinearLayout(this).apply {
      orientation = LinearLayout.VERTICAL
      gravity = Gravity.CENTER
      setPadding(rand, rand, rand, rand)
      addView(hinweis)
      addView(knopf)
    })
  }

  private fun webviewAktualisieren() {
    val paket = "com.google.android.webview"
    try {
      startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$paket")))
    } catch (e: ActivityNotFoundException) {
      try {
        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$paket")))
      } catch (e: ActivityNotFoundException) {
        // Weder Store noch Browser: der Text sagt, was zu tun ist.
      }
    }
  }

  override fun onDestroy() {
    super.onDestroy()
    // Wird die Activity zerstört (Beenden, Wegwischen aus Recents), endet der
    // Prozess ganz: die Tauri/Rust-Umgebung startet beim nächsten Öffnen frisch
    // und ohne Deadlock. Geplante Erinnerungen hält Android selbst
    // (Erinnerungen.kt); ein Wecker startet dafür einen neuen Prozess.
    android.os.Process.killProcess(android.os.Process.myPid())
  }

  private fun createNotificationChannels() {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      val notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

      // Channel für Terminerinnerungen und Systemmeldungen (HIGH = Banner-Pop-up)
      val alertChannel = NotificationChannel(
        Erinnerungen.KANAL,
        "Benachrichtigungen & Alarme",
        NotificationManager.IMPORTANCE_HIGH
      ).apply {
        description = "Erinnerungen für Termine und Systemmeldungen"
        setShowBadge(true)
        enableVibration(true)
        enableLights(true)
        lockscreenVisibility = Notification.VISIBILITY_PUBLIC
      }

      // Default Channel für Tauri Standard-Plugins
      val defaultChannel = NotificationChannel(
        "default",
        "Allgemeine Benachrichtigungen",
        NotificationManager.IMPORTANCE_HIGH
      ).apply {
        description = "Allgemeine Benachrichtigungen und Pop-up-Hinweise"
        setShowBadge(true)
        enableVibration(true)
        enableLights(true)
        lockscreenVisibility = Notification.VISIBILITY_PUBLIC
      }

      // Kanal des früheren Hintergrunddienstes
      notificationManager.deleteNotificationChannel("mss_status")
      notificationManager.createNotificationChannel(alertChannel)
      notificationManager.createNotificationChannel(defaultChannel)
    }
  }
}
