package io.github.wiselink.relay

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import kotlin.math.abs

/** One Health Connect measurement, reduced to what the relay needs. */
data class Sample(val time: Instant, val origin: String, val value: Double)

/** A weight record plus the composition values the scale wrote with it. */
data class Weight(val id: String, val time: Instant, val zoneOffsetSeconds: Int?, val origin: String, val kg: Double)

data class WeighIn(
    val weight: Weight,
    val bodyFatPct: Double?,
    val bodyWaterKg: Double?,
    val boneKg: Double?,
    val leanKg: Double?,
    val bmrKcalDay: Double?,
)

object Payload {
    /** Composition records count as part of a weigh-in when written within this window. */
    const val MATCH_SECONDS = 120L
    const val MAX_ITEMS = 200

    /** Pick the sample from the same app that is closest in time to the weight, if close enough. */
    fun nearest(weight: Weight, samples: List<Sample>): Double? =
        samples
            .filter { it.origin == weight.origin }
            .map { it to abs(it.time.epochSecond - weight.time.epochSecond) }
            .filter { it.second <= MATCH_SECONDS }
            .minByOrNull { it.second }
            ?.first
            ?.value

    fun group(
        weights: List<Weight>,
        fat: List<Sample>,
        water: List<Sample>,
        bone: List<Sample>,
        lean: List<Sample>,
        bmr: List<Sample>,
    ): List<WeighIn> =
        weights
            .sortedByDescending { it.time }
            .take(MAX_ITEMS)
            .map { w ->
                WeighIn(w, nearest(w, fat), nearest(w, water), nearest(w, bone), nearest(w, lean), nearest(w, bmr))
            }

    fun toJson(items: List<WeighIn>): String {
        val arr = JSONArray()
        for (i in items) {
            val o = JSONObject()
            o.put("id", i.weight.id)
            o.put("time", i.weight.time.toString())
            o.put("zone_offset_seconds", i.weight.zoneOffsetSeconds ?: JSONObject.NULL)
            o.put("weight_kg", i.weight.kg)
            o.put("body_fat_pct", i.bodyFatPct ?: JSONObject.NULL)
            o.put("body_water_kg", i.bodyWaterKg ?: JSONObject.NULL)
            o.put("bone_kg", i.boneKg ?: JSONObject.NULL)
            o.put("lean_kg", i.leanKg ?: JSONObject.NULL)
            o.put("bmr_kcal_day", i.bmrKcalDay ?: JSONObject.NULL)
            o.put("origin", i.weight.origin)
            arr.put(o)
        }
        return JSONObject().put("weighins", arr).toString()
    }
}
