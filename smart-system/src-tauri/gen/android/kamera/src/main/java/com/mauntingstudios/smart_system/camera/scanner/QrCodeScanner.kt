package com.mauntingstudios.smart_system.camera.scanner

import android.os.SystemClock
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import com.google.zxing.BinaryBitmap
import com.google.zxing.NotFoundException
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader

/**
 * Erkennt QR-Codes im laufenden Kamerabild über ZXing (lokal, ohne Netz und Telemetrie).
 *
 * Läuft auf dem Analysis-Executor der CameraX-Pipeline. Nach einem Treffer
 * pausiert der Scanner, bis die Oberfläche den Inhalt geschlossen hat.
 */
class QrCodeScanner(
    private val onQrCode: (String) -> Unit,
) : ImageAnalysis.Analyzer {

    private val leser = QRCodeReader()

    @Volatile
    private var pausiert = false

    // Verhindert, dass derselbe Code nach dem Schließen sofort wieder erscheint,
    // solange er ununterbrochen im Bild bleibt.
    private var gesperrterInhalt: String? = null
    private var fehltSeitMs = 0L

    fun pausieren() {
        pausiert = true
    }

    fun fortsetzen() {
        pausiert = false
    }

    override fun analyze(image: ImageProxy) {
        try {
            if (pausiert) return
            val inhalt = decode(image) ?: return
            fehltSeitMs = 0L
            if (pausiert) return
            if (inhalt == gesperrterInhalt) return
            gesperrterInhalt = inhalt
            pausiert = true
            onQrCode(inhalt)
        } catch (_: NotFoundException) {
            // Ein kurz verpasster Frame hält die Sperre; erst nach ~800 ms ohne
            // Code darf derselbe Inhalt erneut erscheinen.
            if (pausiert) return
            val jetzt = SystemClock.elapsedRealtime()
            if (fehltSeitMs == 0L) {
                fehltSeitMs = jetzt
            } else if (jetzt - fehltSeitMs >= SPERRE_NACH_FEHLEN_MS) {
                gesperrterInhalt = null
                fehltSeitMs = 0L
            }
        } catch (_: Exception) {
            // Beschädigte Frames still überspringen, die Vorschau läuft weiter.
        } finally {
            image.close()
        }
    }

    private fun decode(image: ImageProxy): String? {
        val breite = image.width
        val hoehe = image.height
        if (breite <= 0 || hoehe <= 0) return null

        val yPlane = image.planes[0]
        val yPuffer = yPlane.buffer
        val zeilenAbstand = yPlane.rowStride
        if (zeilenAbstand < breite) return null

        val yBytes = ByteArray(breite * hoehe)
        yPuffer.rewind()
        if (zeilenAbstand == breite) {
            yPuffer.get(yBytes, 0, minOf(yPuffer.remaining(), yBytes.size))
        } else {
            val zeile = ByteArray(breite)
            for (zeileIndex in 0 until hoehe) {
                val start = zeileIndex * zeilenAbstand
                if (start + breite > yPuffer.limit()) return null
                yPuffer.position(start)
                yPuffer.get(zeile, 0, breite)
                System.arraycopy(zeile, 0, yBytes, zeileIndex * breite, breite)
            }
        }

        val rotation = ((image.imageInfo.rotationDegrees % 360) + 360) % 360
        val (gedreht, zielBreite, zielHoehe) = rotiereY(yBytes, breite, hoehe, rotation)
        val quelle = PlanarYUVLuminanceSource(
            gedreht,
            zielBreite,
            zielHoehe,
            0,
            0,
            zielBreite,
            zielHoehe,
            false
        )
        val bitmap = BinaryBitmap(HybridBinarizer(quelle))
        val ergebnis = leser.decode(bitmap)
        return ergebnis.text?.takeIf { it.isNotBlank() }
    }

    /**
     * Dreht die Y-Ebene im Uhrzeigersinn um [grad] (0, 90, 180, 270).
     */
    private fun rotiereY(
        quelle: ByteArray,
        breite: Int,
        hoehe: Int,
        grad: Int,
    ): Triple<ByteArray, Int, Int> {
        return when (grad) {
            90 -> {
                val ziel = ByteArray(quelle.size)
                val zielBreite = hoehe
                for (y in 0 until hoehe) {
                    for (x in 0 until breite) {
                        val zielX = hoehe - 1 - y
                        val zielY = x
                        ziel[zielY * zielBreite + zielX] = quelle[y * breite + x]
                    }
                }
                Triple(ziel, hoehe, breite)
            }
            180 -> {
                val ziel = ByteArray(quelle.size)
                for (i in quelle.indices) {
                    ziel[quelle.size - 1 - i] = quelle[i]
                }
                Triple(ziel, breite, hoehe)
            }
            270 -> {
                val ziel = ByteArray(quelle.size)
                val zielBreite = hoehe
                for (y in 0 until hoehe) {
                    for (x in 0 until breite) {
                        val zielX = y
                        val zielY = breite - 1 - x
                        ziel[zielY * zielBreite + zielX] = quelle[y * breite + x]
                    }
                }
                Triple(ziel, hoehe, breite)
            }
            else -> Triple(quelle, breite, hoehe)
        }
    }

    private companion object {
        const val SPERRE_NACH_FEHLEN_MS = 800L
    }
}
