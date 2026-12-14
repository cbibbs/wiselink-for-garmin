package io.github.wiselink.relay

import android.os.Bundle
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity

/** Shown by Health Connect when the user asks why the app wants access. */
class PrivacyActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (16 * resources.displayMetrics.density).toInt()
        setContentView(
            ScrollView(this).apply {
                fitsSystemWindows = true
                addView(
                    TextView(this@PrivacyActivity).apply {
                        setPadding(pad, pad, pad, pad)
                        text = listOf(
                            "WiseLink Relay privacy",
                            "This app reads weight and body composition (body fat, body water, bone mass, lean " +
                                "mass and basal metabolic rate) that your scale's app wrote to Health Connect. Once " +
                                "an hour it sends the last 7 days of those readings to the WiseLink server you set " +
                                "up (your own Supabase project), which uploads them to your Garmin Connect account.",
                            "It sends nothing anywhere else, has no analytics, and never writes to Health Connect. " +
                                "Background access lets the hourly sync read while the app is closed.",
                            "WiseLink is unofficial and not affiliated with Wyze or Garmin.",
                        ).joinToString("\n\n")
                    },
                )
            },
        )
    }
}
