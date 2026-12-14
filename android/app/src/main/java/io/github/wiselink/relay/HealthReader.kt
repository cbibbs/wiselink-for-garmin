package io.github.wiselink.relay

import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.BasalMetabolicRateRecord
import androidx.health.connect.client.records.BodyFatRecord
import androidx.health.connect.client.records.BodyWaterMassRecord
import androidx.health.connect.client.records.BoneMassRecord
import androidx.health.connect.client.records.LeanBodyMassRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.records.metadata.DataOrigin
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import java.time.Instant
import kotlin.reflect.KClass

/** Reads body measurements from Health Connect. Read-only; never writes. */
class HealthReader(private val client: HealthConnectClient) {
    companion object {
        val DATA_PERMISSIONS: Set<String> = setOf(
            HealthPermission.getReadPermission(WeightRecord::class),
            HealthPermission.getReadPermission(BodyFatRecord::class),
            HealthPermission.getReadPermission(BodyWaterMassRecord::class),
            HealthPermission.getReadPermission(BoneMassRecord::class),
            HealthPermission.getReadPermission(LeanBodyMassRecord::class),
            HealthPermission.getReadPermission(BasalMetabolicRateRecord::class),
        )
        val BACKGROUND_PERMISSION: String = HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND
        val ALL_PERMISSIONS: Set<String> = DATA_PERMISSIONS + BACKGROUND_PERMISSION
    }

    suspend fun granted(): Set<String> = client.permissionController.getGrantedPermissions()

    private suspend fun <T : Record> readAll(type: KClass<T>, since: Instant, origin: String?): List<T> {
        val out = ArrayList<T>()
        var page: String? = null
        do {
            val resp = client.readRecords(
                ReadRecordsRequest(
                    recordType = type,
                    timeRangeFilter = TimeRangeFilter.after(since),
                    dataOriginFilter = if (origin == null) emptySet() else setOf(DataOrigin(origin)),
                    pageToken = page,
                ),
            )
            out.addAll(resp.records)
            page = resp.pageToken
        } while (page != null && out.size < 5000)
        return out
    }

    /** Apps that wrote weight records recently, so the user can pick the scale's app. */
    suspend fun weightOrigins(since: Instant): Map<String, Int> =
        readAll(WeightRecord::class, since, null)
            .groupingBy { it.metadata.dataOrigin.packageName }
            .eachCount()

    /** Time of the newest weight record from [origin] since [since], or null if there is none. */
    suspend fun latestWeightTime(since: Instant, origin: String): Instant? =
        client.readRecords(
            ReadRecordsRequest(
                recordType = WeightRecord::class,
                timeRangeFilter = TimeRangeFilter.after(since),
                dataOriginFilter = setOf(DataOrigin(origin)),
                ascendingOrder = false,
                pageSize = 1,
            ),
        ).records.firstOrNull()?.time

    suspend fun weighIns(since: Instant, origin: String): List<WeighIn> {
        val weights = readAll(WeightRecord::class, since, origin).map {
            Weight(
                id = it.metadata.id,
                time = it.time,
                zoneOffsetSeconds = it.zoneOffset?.totalSeconds,
                origin = it.metadata.dataOrigin.packageName,
                kg = it.weight.inKilograms,
            )
        }
        val fat = readAll(BodyFatRecord::class, since, origin)
            .map { Sample(it.time, it.metadata.dataOrigin.packageName, it.percentage.value) }
        val water = readAll(BodyWaterMassRecord::class, since, origin)
            .map { Sample(it.time, it.metadata.dataOrigin.packageName, it.mass.inKilograms) }
        val bone = readAll(BoneMassRecord::class, since, origin)
            .map { Sample(it.time, it.metadata.dataOrigin.packageName, it.mass.inKilograms) }
        val lean = readAll(LeanBodyMassRecord::class, since, origin)
            .map { Sample(it.time, it.metadata.dataOrigin.packageName, it.mass.inKilograms) }
        val bmr = readAll(BasalMetabolicRateRecord::class, since, origin)
            .map { Sample(it.time, it.metadata.dataOrigin.packageName, it.basalMetabolicRate.inKilocaloriesPerDay) }
        return Payload.group(weights, fat, water, bone, lean, bmr)
    }
}
