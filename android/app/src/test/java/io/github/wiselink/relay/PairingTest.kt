package io.github.wiselink.relay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingTest {
    private val url = "https://ghjbcovcnovpakjqamyx.supabase.co/functions/v1/wiselink-ingest"
    private val token = "Ab_c-".repeat(8) + "xyz" // shape of a relay token, not a real one

    @Test
    fun parses_code_from_cli() {
        val p = Pairing.parse("  wiselink-pair v1 $url $token\n")!!
        assertEquals(url, p.endpoint)
        assertEquals(token, p.token)
        assertEquals("ghjbcovcnovpakjqamyx", p.projectRef)
        assertFalse(p.toString().contains(token))
    }

    @Test
    fun rejects_bad_codes() {
        assertNull(Pairing.parse("wiselink-pair v2 $url $token"))
        assertNull(Pairing.parse("wiselink-pair v1 https://evil.example.com/x $token"))
        assertNull(Pairing.parse("wiselink-pair v1 $url/ $token"))
        assertNull(Pairing.parse("wiselink-pair v1 $url short"))
        assertNull(Pairing.parse("wiselink-pair v1 $url"))
        assertNull(Pairing.parse("not a code"))
    }

    @Test
    fun urls_need_a_real_host() {
        assertTrue(Pairing.validUrl(url))
        assertFalse(Pairing.validUrl("https://-abc.supabase.co/functions/v1/wiselink-ingest"))
        assertFalse(Pairing.validUrl("https://abc-.supabase.co/functions/v1/wiselink-ingest"))
        assertEquals("?", Pairing.refOf("https://-abc.supabase.co/x"))
    }

    @Test
    fun recognises_damaged_codes() {
        assertTrue(Pairing.looksLikePairing("wiselink-pair v1 broken"))
        assertFalse(Pairing.looksLikePairing(token))
    }
}
