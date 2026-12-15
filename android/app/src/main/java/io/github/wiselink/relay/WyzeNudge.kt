package io.github.wiselink.relay

import android.Manifest
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.util.concurrent.TimeUnit

/**
 * The Wyze app writes scale readings to Health Connect only when it is opened
 * (verified Dec 2026), so a morning weigh-in can sit in Wyze for hours. After
 * [REMIND_AFTER] local time, if Health Connect has no Wyze reading from today,
 * show one notification a day. Tapping it opens [OpenWyzeActivity], which opens
 * Wyze and asks the relay to sync a few minutes later.
 */
object WyzeNudge {
    private const val CHANNEL = "wyze_nudge"
    private const val NOTIFICATION_ID = 1001
    val REMIND_AFTER: LocalTime = LocalTime.of(6, 0)

    /** Called by each sync with the newest Wyze reading time (or null). */
    fun update(ctx: Context, settings: RelaySettings, latestWyze: Instant?, now: Instant = Instant.now()) {
        val zone = ZoneId.systemDefault()
        // atZone, not LocalDate.ofInstant: that one needs API 34 (minSdk is 29).
        val today: LocalDate = now.atZone(zone).toLocalDate()
        val hasToday = latestWyze != null && !latestWyze.atZone(zone).toLocalDate().isBefore(today)
        if (hasToday || !settings.wyzeReminder || settings.origin != RelaySettings.DEFAULT_ORIGIN) {
            cancel(ctx)
            return
        }
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        if (now.atZone(zone).toLocalTime().isBefore(REMIND_AFTER)) return
        if (settings.lastNudgeDay == today.toString()) return
        if (!canNotify(ctx)) return
        ensureChannel(nm)
        val open = PendingIntent.getActivity(
            ctx,
            0,
            Intent(ctx, OpenWyzeActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = android.app.Notification.Builder(ctx, CHANNEL)
            .setSmallIcon(R.drawable.ic_launcher_monochrome)
            .setContentTitle("Weighed in today?")
            .setContentText("Tap to open Wyze so your weigh-in reaches Garmin.")
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        nm.notify(NOTIFICATION_ID, n)
        settings.lastNudgeDay = today.toString()
    }

    fun cancel(ctx: Context) {
        ctx.getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID)
    }

    fun canNotify(ctx: Context): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun ensureChannel(nm: NotificationManager) {
        if (nm.getNotificationChannel(CHANNEL) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "Wyze sync reminder", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "Once a day, when no Wyze weigh-in has reached Health Connect yet"
            },
        )
    }

    /** Sync a couple of times after Wyze has had a chance to write to Health Connect. */
    fun scheduleFollowUps(ctx: Context) {
        val network = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
        val wm = WorkManager.getInstance(ctx)
        for ((name, minutes) in listOf("wiselink-after-wyze-1" to 2L, "wiselink-after-wyze-2" to 8L)) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>()
                .setInitialDelay(minutes, TimeUnit.MINUTES)
                .setConstraints(network)
                .build()
            wm.enqueueUniqueWork(name, ExistingWorkPolicy.REPLACE, req)
        }
    }
}

/** No UI: schedules follow-up syncs, opens the Wyze app, and closes. */
class OpenWyzeActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Only while the relay still reads Wyze; otherwise the reminder is stale.
        if (RelaySettings(this).origin == RelaySettings.DEFAULT_ORIGIN) {
            WyzeNudge.scheduleFollowUps(this)
            packageManager.getLaunchIntentForPackage(RelaySettings.DEFAULT_ORIGIN)?.let { startActivity(it) }
        } else {
            WyzeNudge.cancel(this)
        }
        finish()
    }
}
