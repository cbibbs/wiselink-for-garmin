package io.github.wiselink.relay

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class PayloadTest {
    private val t = Instant.parse("2026-12-12T13:05:00Z")
    private val wyze = "com.hualai"
    private val w = Weight("rec-1", t, -18000, wyze, 81.65)

    @Test
    fun composition_within_window_from_same_app_is_attached() {
        val items = Payload.group(
            listOf(w),
            fat = listOf(Sample(t.plusSeconds(30), wyze, 22.5), Sample(t.plusSeconds(5), "other.app", 99.0)),
            water = listOf(Sample(t.plusSeconds(500), wyze, 45.0)),
            bone = listOf(Sample(t.minusSeconds(100), wyze, 3.1), Sample(t.minusSeconds(10), wyze, 3.2)),
            lean = emptyList(),
            bmr = listOf(Sample(t, wyze, 1800.0)),
        )
        val i = items.single()
        assertEquals(22.5, i.bodyFatPct!!, 0.0)
        assertNull(i.bodyWaterKg) // too far away
        assertEquals(3.2, i.boneKg!!, 0.0) // nearest wins
        assertNull(i.leanKg)
        assertEquals(1800.0, i.bmrKcalDay!!, 0.0)
    }

    @Test
    fun json_matches_the_ingest_contract() {
        val json = JSONObject(Payload.toJson(Payload.group(listOf(w), emptyList(), emptyList(), emptyList(), emptyList(), emptyList())))
        val o = json.getJSONArray("weighins").getJSONObject(0)
        assertEquals("rec-1", o.getString("id"))
        assertEquals("2026-12-12T13:05:00Z", o.getString("time"))
        assertEquals(-18000, o.getInt("zone_offset_seconds"))
        assertEquals(81.65, o.getDouble("weight_kg"), 0.0)
        assertTrue(o.isNull("body_fat_pct"))
        assertEquals("com.hualai", o.getString("origin"))
    }

    @Test
    fun empty_payload_is_a_heartbeat() {
        assertEquals("{\"weighins\":[]}", Payload.toJson(emptyList()))
    }

    @Test
    fun payload_is_capped_newest_first() {
        val many = (0 until 250).map { Weight("r$it", t.minusSeconds(it * 3600L), null, wyze, 80.0) }
        val items = Payload.group(many, emptyList(), emptyList(), emptyList(), emptyList(), emptyList())
        assertEquals(Payload.MAX_ITEMS, items.size)
        assertEquals("r0", items.first().weight.id)
    }

    @Test
    fun url_and_token_checks() {
        assertTrue(RelaySettings.validUrl("https://abcdefghijklmnop.supabase.co/functions/v1/wiselink-ingest"))
        assertTrue(!RelaySettings.validUrl("http://abcdefghijklmnop.supabase.co/functions/v1/wiselink-ingest"))
        assertTrue(!RelaySettings.validUrl("https://evil.example.com/functions/v1/wiselink-ingest"))
        assertTrue(RelaySettings.validToken("A".repeat(43)))
        assertTrue(!RelaySettings.validToken("short"))
    }
}
