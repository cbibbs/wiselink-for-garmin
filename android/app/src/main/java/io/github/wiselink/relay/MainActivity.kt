package io.github.wiselink.relay

import android.os.Bundle
import android.text.InputType
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import androidx.work.WorkManager
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import java.time.Instant
import java.time.temporal.ChronoUnit

/** One plain screen: set up, grant access, check status, sync now. */
class MainActivity : ComponentActivity() {
    private lateinit var settings: RelaySettings
    private lateinit var status: TextView
    private lateinit var endpoint: EditText
    private lateinit var token: EditText
    private lateinit var origin: EditText

    private val requestPermissions =
        registerForActivityResult(PermissionController.createRequestPermissionResultContract()) { refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = RelaySettings(this)
        val pad = (16 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        fun label(text: String) = TextView(this).apply {
            this.text = text
            setPadding(0, pad, 0, 0)
        }.also { col.addView(it) }
        fun button(text: String, onClick: () -> Unit) = Button(this).apply {
            this.text = text
            setOnClickListener { onClick() }
        }.also { col.addView(it, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)) }

        col.addView(TextView(this).apply {
            text = getString(R.string.app_name)
            textSize = 24f
        })
        status = TextView(this).apply {
            textSize = 16f
            setPadding(0, pad / 2, 0, 0)
        }
        col.addView(status)

        label("Ingest URL (https://<project-ref>.supabase.co/functions/v1/wiselink-ingest)")
        endpoint = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(settings.endpoint)
        }
        col.addView(endpoint)

        label("Relay token (from `wiselink relay-token`)")
        token = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        updateTokenHint()
        col.addView(token)

        label("Scale app package (Wyze is com.hualai)")
        origin = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT
            setText(settings.origin)
        }
        col.addView(origin)

        button("Save") { save() }
        button("Grant Health Connect access") { grant() }
        button("Find scale app") { findOrigins() }
        button("Sync now") {
            SyncWorker.runNow(this)
            status.text = "Sync queued. It runs when the phone is online."
        }

        // targetSdk 35+ draws edge to edge: keep content clear of the status and nav bars.
        setContentView(ScrollView(this).apply {
            fitsSystemWindows = true
            addView(col)
        })
        WorkManager.getInstance(this).getWorkInfosForUniqueWorkLiveData("wiselink-relay-now")
            .observe(this) { infos -> if (infos.any { it.state.isFinished }) refresh() }
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun save() {
        val url = endpoint.text.toString().trim()
        val tok = token.text.toString().trim()
        val pkg = origin.text.toString().trim()
        if (!RelaySettings.validUrl(url)) {
            status.text = "That URL doesn't look like a Supabase function URL."
            return
        }
        if (tok.isNotEmpty() && !RelaySettings.validToken(tok)) {
            status.text = "That token doesn't look right. Paste it exactly as printed."
            return
        }
        if (tok.isEmpty() && !settings.hasToken) {
            status.text = "Paste the relay token."
            return
        }
        settings.endpoint = url
        settings.origin = pkg.ifEmpty { RelaySettings.DEFAULT_ORIGIN }
        if (tok.isNotEmpty()) settings.saveToken(tok)
        token.setText("")
        updateTokenHint()
        SyncWorker.schedule(this)
        refresh()
    }

    /** The saved token is never shown; say that one is stored. */
    private fun updateTokenHint() {
        token.hint = if (settings.hasToken) "Token saved (paste a new one only to replace it)" else "Paste the relay token"
    }

    private fun healthAvailable(): Boolean {
        val s = HealthConnectClient.getSdkStatus(this)
        if (s == HealthConnectClient.SDK_AVAILABLE) return true
        status.text = if (s == HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED) {
            "Install or update Health Connect from the Play Store, then come back."
        } else {
            "Health Connect isn't available on this phone."
        }
        return false
    }

    private fun grant() {
        if (healthAvailable()) requestPermissions.launch(HealthReader.ALL_PERMISSIONS)
    }

    private fun findOrigins() {
        if (!healthAvailable()) return
        lifecycleScope.launch {
            status.text = try {
                val origins = HealthReader(HealthConnectClient.getOrCreate(this@MainActivity))
                    .weightOrigins(Instant.now().minus(90, ChronoUnit.DAYS))
                if (origins.isEmpty()) {
                    "No weight records in Health Connect in the last 90 days."
                } else {
                    "Apps that wrote weights (last 90 days):\n" +
                        origins.entries.joinToString("\n") { "${it.key}: ${it.value}" }
                }
            } catch (e: SecurityException) {
                "Grant Health Connect access first."
            }
        }
    }

    private fun refresh() {
        val base = mutableListOf(
            if (settings.hasToken && RelaySettings.validUrl(settings.endpoint)) "Set up: yes" else "Set up: no",
            "Last sync: ${settings.lastResult}",
        )
        status.text = base.joinToString("\n")
        if (HealthConnectClient.getSdkStatus(this) != HealthConnectClient.SDK_AVAILABLE) {
            status.text = (base + "Health Connect: not available").joinToString("\n")
            return
        }
        lifecycleScope.launch {
            val extra = try {
                val granted = withTimeout(10_000) {
                    HealthReader(HealthConnectClient.getOrCreate(this@MainActivity)).granted()
                }
                listOf(
                    "Health data access: " +
                        if (granted.containsAll(HealthReader.DATA_PERMISSIONS)) "granted" else "not granted",
                    "Background access: " +
                        if (HealthReader.BACKGROUND_PERMISSION in granted) "granted" else "not granted",
                )
            } catch (e: Exception) {
                listOf("Health Connect status unavailable (${e.javaClass.simpleName})")
            }
            status.text = (base + extra).joinToString("\n")
        }
    }
}
