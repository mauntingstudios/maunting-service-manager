package com.mauntingstudios.smart_system.camera.scanner

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class QrCodeInhaltTest {

    @Test
    fun oeffnetHttpUndHttpsLinks() {
        assertEquals(
            "https://example.com/msm-qr",
            QrCodeInhalt.oeffnbarerLink("https://example.com/msm-qr")
        )
        assertEquals(
            "http://example.com/path?x=1#frag",
            QrCodeInhalt.oeffnbarerLink("  http://example.com/path?x=1#frag  ")
        )
        assertEquals(
            "HTTPS://EXAMPLE.COM",
            QrCodeInhalt.oeffnbarerLink("HTTPS://EXAMPLE.COM")
        )
    }

    @Test
    fun lehntAndereSchemataAb() {
        assertNull(QrCodeInhalt.oeffnbarerLink("javascript://alert(1)"))
        assertNull(QrCodeInhalt.oeffnbarerLink("file:///data/local/tmp/x"))
        assertNull(QrCodeInhalt.oeffnbarerLink("intent://scan/#Intent;scheme=zxing;end"))
        assertNull(QrCodeInhalt.oeffnbarerLink("mailto://maik@example.invalid"))
    }

    @Test
    fun lehntTextUndUnvollstaendigeLinksAb() {
        assertNull(QrCodeInhalt.oeffnbarerLink(""))
        assertNull(QrCodeInhalt.oeffnbarerLink("   "))
        assertNull(QrCodeInhalt.oeffnbarerLink("Hallo Maik"))
        assertNull(QrCodeInhalt.oeffnbarerLink("example.com"))
        assertNull(QrCodeInhalt.oeffnbarerLink("https://"))
        assertNull(QrCodeInhalt.oeffnbarerLink("https:///path"))
        assertNull(QrCodeInhalt.oeffnbarerLink("http://?x=1"))
        assertNull(QrCodeInhalt.oeffnbarerLink("http://:8080"))
    }
}
