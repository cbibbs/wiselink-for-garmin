package io.github.wiselink.relay

import android.content.Context
import androidx.health.connect.client.HealthConnectClient
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.concurrent.TimeUnit

/** Hourly: read recent weigh-ins and post them (an empty post is the heartbeat). */
class SyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    companion object {
        const val LOOKBACK_DAYS = 7L
        private const val PERIODIC = "wiselink-relay-hourly"
        const val NOW = "wiselink-relay-now"
        private val network = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedule(ctx: Context) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(1, TimeUnit.HOURS)
                .setConstraints(network)
                .build()
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.UPDATE, req)
        }

        fun runNow(ctx: Context) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(network).build()
            WorkManager.getInstance(ctx).enqueueUniqueWork(NOW, ExistingWorkPolicy.REPLACE, req)
        }

        private val stamp = DateTimeFormatter.ofPattern("MMM d, h:mm a").withZone(ZoneId.systemDefault())
    }

    override suspend fun doWork(): Result {
        val settings = RelaySettings(applicationContext)
        val now = stamp.format(Instant.now())
        val token = settings.token()
        if (!RelaySettings.validUrl(settings.endpoint) || token == null) {
            settings.lastResult = "$now: not set up (endpoint or token missing)"
            return Result.failure()
        }
        if (HealthConnectClient.getSdkStatus(applicationContext) != HealthConnectClient.SDK_AVAILABLE) {
            settings.lastResult = "$now: Health Connect is not available"
            return Result.failure()
        }
        return try {
            val reader = HealthReader(HealthConnectClient.getOrCreate(applicationContext))
            val granted = reader.granted()
            if (!granted.containsAll(HealthReader.DATA_PERMISSIONS)) {
                settings.lastResult = "$now: Health Connect permissions missing"
                return Result.failure()
            }
            // Without background access Health Connect hides other apps' records from
            // this worker, so an upload would be an empty "healthy" heartbeat. Send
            // nothing instead; the server then raises relay_stale (Devin audit 1).
            if (HealthReader.BACKGROUND_PERMISSION !in granted) {
                settings.lastResult = "$now: background access not granted, nothing sent"
                return Result.failure()
            }
            val since = Instant.now().minus(LOOKBACK_DAYS, ChronoUnit.DAYS)
            val items = reader.weighIns(since, settings.origin)
            Uploader.post(settings.endpoint, token, Payload.toJson(items))
            settings.lastResult = "$now: sent ${items.size} weigh-in(s) from the last $LOOKBACK_DAYS days"
            try { // the reminder must never fail an upload that already succeeded
                WyzeNudge.update(applicationContext, settings, items.maxOfOrNull { it.weight.time })
            } catch (t: Throwable) {
                settings.lastResult += " (reminder skipped: ${t.javaClass.simpleName})"
            }
            Result.success()
        } catch (e: UploadException) {
            settings.lastResult = "$now: ${e.message}"
            if (e.retryable && runAttemptCount < 3) Result.retry() else Result.failure()
        } catch (e: SecurityException) {
            settings.lastResult = "$now: Health Connect permission denied"
            Result.failure()
        } catch (e: Exception) {
            settings.lastResult = "$now: failed (${e.javaClass.simpleName})"
            if (runAttemptCount < 3) Result.retry() else Result.failure()
        }
    }
}
