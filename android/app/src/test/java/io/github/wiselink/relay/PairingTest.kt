package io.github.wiselink.relay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingTest {
    private val url = "https://ghjbcovcnovpakjqamyx.supabase.co/functions/v1/wiselink-ingest"
    private val enc = "https%3A%2F%2Fghjbcovcnovpakjqamyx.supabase.co%2Ffunctions%2Fv1%2Fwiselink-ingest"
    private val token = "Ab_c-".repeat(8) + "xyz" // shape of a relay token, not a real one

    @Test
    fun parses_link_from_cli() {
        val p = Pairing.parse("  wiselink-relay://pair?u=$enc&t=$token\n")!!
        assertEquals(url, p.endpoint)
        assertEquals(token, p.token)
        assertEquals("ghjbcovcnovpakjqamyx", p.projectRef)
        assertFalse(p.toString().contains(token))
    }

    @Test
    fun parameter_order_does_not_matter() {
        assertEquals(url, Pairing.parse("wiselink-relay://pair?t=$token&u=$enc")!!.endpoint)
    }

    @Test
    fun rejects_other_hosts_and_bad_values() {
        assertNull(Pairing.parse("https://example.com/pair?u=$enc&t=$token"))
        assertNull(Pairing.parse("wiselink-relay://other?u=$enc&t=$token"))
        assertNull(Pairing.parse("wiselink-relay://pair?u=https%3A%2F%2Fevil.example.com%2Fx&t=$token"))
        assertNull(Pairing.parse("wiselink-relay://pair?u=$enc&t=short"))
        assertNull(Pairing.parse("wiselink-relay://pair?u=$enc"))
        assertNull(Pairing.parse("wiselink-relay://pair?u=%zz&t=$token"))
        assertNull(Pairing.parse("not a link"))
    }

    @Test
    fun recognises_damaged_codes() {
        assertTrue(Pairing.looksLikePairing("wiselink-relay://pair?u=broken"))
        assertFalse(Pairing.looksLikePairing(token))
    }
}
