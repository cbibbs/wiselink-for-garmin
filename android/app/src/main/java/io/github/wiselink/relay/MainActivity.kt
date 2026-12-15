package io.github.wiselink.relay

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import androidx.work.WorkInfo
import androidx.work.WorkManager
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

/**
 * A setup checklist: connect (pairing code), Health Connect access, Wyze is
 * actually sharing weigh-ins, background sync allowed; then sync status.
 */
class MainActivity : ComponentActivity() {
    companion object {
        /** Warn when the scale app's newest weigh-in in Health Connect is older than this. */
        const val STALE_DAYS = 3L
        private const val LOOK_DAYS = 30L
        private val whenFmt = DateTimeFormatter.ofPattern("EEE MMM d, h:mm a").withZone(ZoneId.systemDefault())
    }

    private enum class State { TODO, OK, WARN }

    private inner class Step(number: Int, title: String) {
        val badge = TextView(this@MainActivity)
        val number = number.toString()
        val detail = TextView(this@MainActivity)
        val actions = LinearLayout(this@MainActivity)
        val card: LinearLayout

        init {
            val head = LinearLayout(this@MainActivity).apply {
                gravity = Gravity.CENTER_VERTICAL
                badge.apply {
                    gravity = Gravity.CENTER
                    textSize = 14f
                    typeface = Typeface.DEFAULT_BOLD
                }
                addView(badge, LinearLayout.LayoutParams(dp(28), dp(28)))
                addView(
                    TextView(this@MainActivity).apply {
                        text = title
                        textSize = 17f
                        typeface = Typeface.DEFAULT_BOLD
                        setTextColor(color(R.color.text))
                        setPadding(dp(12), 0, 0, 0)
                    },
                )
            }
            detail.apply {
                textSize = 14f
                setTextColor(color(R.color.muted))
                setLineSpacing(0f, 1.15f)
                setPadding(dp(40), dp(6), 0, 0)
            }
            actions.apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(dp(40), 0, 0, 0)
            }
            card = card().apply {
                addView(head)
                addView(detail)
                addView(actions)
            }
        }

        fun show(state: State, text: CharSequence, vararg buttons: Button) {
            val (bg, label) = when (state) {
                State.OK -> R.color.ok to "✓"
                State.WARN -> R.color.warn to "!"
                State.TODO -> R.color.todo to number
            }
            badge.text = label
            badge.setTextColor(
                when (state) {
                    State.OK -> color(R.color.on_accent)
                    State.WARN -> color(R.color.card)
                    State.TODO -> 0xFFFFFFFF.toInt()
                },
            )
            badge.background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(color(bg))
            }
            detail.text = text
            actions.removeAllViews()
            buttons.forEachIndexed { i, b ->
                actions.addView(
                    b,
                    LinearLayout.LayoutParams(WRAP_CONTENT, dp(40)).apply {
                        topMargin = dp(12)
                        if (i > 0) marginStart = dp(8)
                    },
                )
            }
            actions.visibility = if (buttons.isEmpty()) View.GONE else View.VISIBLE
        }
    }

    private lateinit var settings: RelaySettings
    private lateinit var summary: TextView
    private lateinit var notice: TextView
    private lateinit var connect: Step
    private lateinit var access: Step
    private lateinit var wyze: Step
    private lateinit var battery: Step
    private lateinit var manual: LinearLayout
    private lateinit var endpoint: EditText
    private lateinit var token: EditText
    private lateinit var origin: EditText
    private lateinit var lastSync: TextView
    private var syncing = false

    private val requestPermissions =
        registerForActivityResult(PermissionController.createRequestPermissionResultContract()) { refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = RelaySettings(this)
        askForReminderNotifications()
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(20), dp(16), dp(24))
        }

        // Header: icon, name, one-line summary of where setup stands.
        col.addView(
            LinearLayout(this).apply {
                gravity = Gravity.CENTER_VERTICAL
                addView(
                    ImageView(this@MainActivity).apply { setImageResource(R.mipmap.ic_launcher) },
                    LinearLayout.LayoutParams(dp(56), dp(56)),
                )
                addView(
                    LinearLayout(this@MainActivity).apply {
                        orientation = LinearLayout.VERTICAL
                        setPadding(dp(14), 0, 0, 0)
                        addView(
                            TextView(this@MainActivity).apply {
                                text = getString(R.string.app_name)
                                textSize = 24f
                                typeface = Typeface.DEFAULT_BOLD
                                setTextColor(color(R.color.text))
                            },
                        )
                        summary = TextView(this@MainActivity).apply {
                            textSize = 14f
                            setTextColor(color(R.color.muted))
                        }
                        addView(summary)
                    },
                )
            },
        )
        notice = TextView(this).apply {
            textSize = 14f
            setTextColor(color(R.color.text))
            setPadding(dp(14), dp(10), dp(14), dp(10))
            background = rounded(color(R.color.code_bg), 12)
            visibility = View.GONE
        }
        col.addView(notice, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(14) })

        connect = Step(1, "Connect to your WiseLink server")
        manual = buildManualPanel()
        connect.card.addView(manual)
        access = Step(2, "Allow Health Connect access")
        wyze = Step(3, "Wyze is sharing weigh-ins")
        battery = Step(4, "Keep syncing in the background")
        for (s in listOf(connect, access, wyze, battery)) col.addView(s.card, cardParams())

        // Sync status.
        lastSync = TextView(this).apply {
            textSize = 14f
            setTextColor(color(R.color.muted))
            setPadding(0, dp(4), 0, 0)
        }
        col.addView(
            card().apply {
                addView(
                    TextView(this@MainActivity).apply {
                        text = "Sync"
                        textSize = 17f
                        typeface = Typeface.DEFAULT_BOLD
                        setTextColor(color(R.color.text))
                    },
                )
                addView(lastSync)
                addView(
                    primary("Sync now") { syncNow() },
                    LinearLayout.LayoutParams(MATCH_PARENT, dp(44)).apply { topMargin = dp(12) },
                )
            },
            cardParams(),
        )

        col.addView(
            TextView(this).apply {
                text = "Unofficial; not affiliated with Wyze or Garmin. Privacy"
                textSize = 12f
                setTextColor(color(R.color.muted))
                gravity = Gravity.CENTER
                setPadding(0, dp(18), 0, 0)
                setOnClickListener { startActivity(Intent(this@MainActivity, PrivacyActivity::class.java)) }
            },
        )

        // targetSdk 35+ draws edge to edge: keep content clear of the status and nav bars.
        setContentView(
            ScrollView(this).apply {
                fitsSystemWindows = true
                addView(col)
            },
        )
        WorkManager.getInstance(this).getWorkInfosForUniqueWorkLiveData(SyncWorker.NOW)
            .observe(this) { infos ->
                val running = infos.any { it.state == WorkInfo.State.RUNNING || it.state == WorkInfo.State.ENQUEUED }
                if (running != syncing || !running) {
                    syncing = running
                    refresh()
                }
            }
    }

    // Android 13+: the daily "tap to sync Wyze" reminder needs this. Ask once;
    // it can be turned off later in the app's notification settings.
    private fun askForReminderNotifications() {
        val prefs = getSharedPreferences("relay_ui", MODE_PRIVATE)
        if (android.os.Build.VERSION.SDK_INT < 33 || WyzeNudge.canNotify(this) || prefs.getBoolean("asked_notify", false)) {
            return
        }
        prefs.edit().putBoolean("asked_notify", true).apply()
        requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 7)
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    // ---- Step 1: pairing ----------------------------------------------------

    private fun buildManualPanel(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(40), dp(8), 0, 0)
        visibility = View.GONE
        fun label(t: String) = addView(
            TextView(this@MainActivity).apply {
                text = t
                textSize = 13f
                setTextColor(color(R.color.muted))
                setPadding(0, dp(10), 0, 0)
            },
        )
        label("Ingest URL")
        endpoint = EditText(this@MainActivity).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            hint = "https://<project-ref>.supabase.co/functions/v1/wiselink-ingest"
            textSize = 14f
        }
        addView(endpoint)
        label("Relay token")
        token = EditText(this@MainActivity).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            textSize = 14f
        }
        addView(token)
        label("Scale app package (Wyze is com.hualai)")
        origin = EditText(this@MainActivity).apply {
            inputType = InputType.TYPE_CLASS_TEXT
            textSize = 14f
        }
        addView(origin)
        addView(
            LinearLayout(this@MainActivity).apply {
                addView(primary("Save") { saveManual() }, LinearLayout.LayoutParams(WRAP_CONTENT, dp(40)))
                addView(
                    secondary("Find scale app") { findOrigins() },
                    LinearLayout.LayoutParams(WRAP_CONTENT, dp(40)).apply { marginStart = dp(8) },
                )
            },
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(12) },
        )
    }

    private fun toggleManual() {
        val show = manual.visibility != View.VISIBLE
        if (show) {
            endpoint.setText(settings.endpoint)
            origin.setText(settings.origin)
            token.setText("")
            token.hint = if (settings.hasToken) "Token saved (paste a new one only to replace it)" else "Paste the relay token"
        }
        manual.visibility = if (show) View.VISIBLE else View.GONE
    }

    private fun pasteCode() {
        val cm = getSystemService(ClipboardManager::class.java)
        val text = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
        val pairing = Pairing.parse(text)
        when {
            pairing != null -> {
                applyPairing(pairing)
                // The code holds the token; don't leave it on the clipboard.
                cm?.clearPrimaryClip()
            }
            Pairing.looksLikePairing(text) ->
                say("That pairing code is incomplete. Copy the whole wiselink-pair line and try again.")
            else ->
                say(
                    "Nothing to paste yet. Run wiselink relay-token on your computer, scan its QR code with " +
                        "your phone's camera and tap Copy, then tap Paste pairing code.",
                )
        }
    }

    // Nothing is saved or scheduled until the user confirms the destination,
    // so pasted text from someone else cannot silently redirect health data
    // to their project (audit A2-5).
    private fun applyPairing(p: Pairing) {
        android.app.AlertDialog.Builder(this)
            .setTitle("Send weigh-ins to this project?")
            .setMessage(
                "Supabase project: ${p.projectRef}\n\nOnly continue if this is the project ID that " +
                    "wiselink relay-token printed on your own computer.",
            )
            .setPositiveButton("Connect") { _, _ -> savePairing(p) }
            .setNegativeButton("Cancel") { _, _ -> say("Pairing cancelled. Nothing was saved.") }
            .show()
    }

    private fun savePairing(p: Pairing) {
        settings.endpoint = p.endpoint
        settings.saveToken(p.token)
        SyncWorker.schedule(this)
        manual.visibility = View.GONE
        say("Connected to project ${p.projectRef}.")
        refresh()
    }

    private fun saveManual() {
        val url = endpoint.text.toString().trim()
        val tok = token.text.toString().trim()
        val pkg = origin.text.toString().trim()
        Pairing.parse(tok)?.let { // someone pasted the whole pairing code into the token box
            applyPairing(it)
            return
        }
        when {
            !RelaySettings.validUrl(url) -> return say("That URL doesn't look like a Supabase function URL.")
            tok.isNotEmpty() && !RelaySettings.validToken(tok) ->
                return say("That token doesn't look right. Paste it exactly as printed.")
            tok.isEmpty() && !settings.hasToken -> return say("Paste the relay token.")
        }
        settings.endpoint = url
        settings.origin = pkg.ifEmpty { RelaySettings.DEFAULT_ORIGIN }
        if (settings.origin != RelaySettings.DEFAULT_ORIGIN) WyzeNudge.cancel(this)
        if (tok.isNotEmpty()) settings.saveToken(tok)
        token.setText("")
        token.hint = "Token saved (paste a new one only to replace it)"
        SyncWorker.schedule(this)
        say("Saved.")
        refresh()
    }

    private fun findOrigins() {
        if (!healthAvailable()) return
        lifecycleScope.launch {
            val msg = try {
                val origins = HealthReader(HealthConnectClient.getOrCreate(this@MainActivity))
                    .weightOrigins(Instant.now().minus(90, ChronoUnit.DAYS))
                if (origins.isEmpty()) {
                    "No weight records in Health Connect in the last 90 days."
                } else {
                    "Apps that wrote weights (last 90 days):\n" +
                        origins.entries.joinToString("\n") { "${it.key}: ${it.value}" }
                }
            } catch (e: SecurityException) {
                "Allow Health Connect access first (step 2)."
            }
            say(msg)
        }
    }

    // ---- Steps 2-4 ----------------------------------------------------------

    private fun healthAvailable(): Boolean {
        val s = HealthConnectClient.getSdkStatus(this)
        if (s == HealthConnectClient.SDK_AVAILABLE) return true
        say(
            if (s == HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED) {
                "Install or update Health Connect from the Play Store, then come back."
            } else {
                "Health Connect isn't available on this phone."
            },
        )
        return false
    }

    private fun grant() {
        if (healthAvailable()) requestPermissions.launch(HealthReader.ALL_PERMISSIONS)
    }

    private fun openScaleApp() {
        val launch = packageManager.getLaunchIntentForPackage(settings.origin)
        if (launch != null) return startActivity(launch)
        say(
            if (settings.origin == RelaySettings.DEFAULT_ORIGIN) {
                "The Wyze app isn't installed on this phone."
            } else {
                "Open ${settings.origin} yourself and check its Health Connect sharing."
            },
        )
    }

    private fun batteryExempt(): Boolean =
        getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(packageName) == true

    /** The hourly sync is the app's whole job, so it asks to be exempt from battery optimization. */
    @SuppressLint("BatteryLife")
    private fun askBattery() {
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (e: ActivityNotFoundException) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    private fun syncNow() {
        if (!(settings.hasToken && RelaySettings.validUrl(settings.endpoint))) {
            say("Finish step 1 first.")
            return
        }
        SyncWorker.runNow(this)
        syncing = true
        refresh()
    }

    // ---- Rendering ----------------------------------------------------------

    private fun refresh() {
        val paired = settings.hasToken && RelaySettings.validUrl(settings.endpoint)
        if (paired) {
            val ref = Pairing.refOf(settings.endpoint)
            connect.show(
                State.OK,
                "Connected to Supabase project $ref.",
                secondary("Paste new code") { pasteCode() },
                secondary("Edit") { toggleManual() },
            )
        } else {
            connect.show(
                State.TODO,
                "On your computer run  wiselink relay-token . Scan its QR code with your phone's camera and " +
                    "tap Copy text (or send yourself the code), then:",
                primary("Paste pairing code") { pasteCode() },
                secondary("Enter manually") { toggleManual() },
            )
        }
        lastSync.text = if (syncing) "Syncing…" else "Last sync: ${settings.lastResult}"
        val exempt = batteryExempt()
        if (exempt) {
            battery.show(State.OK, "Android won't pause the hourly sync to save battery.")
        } else {
            battery.show(
                State.TODO,
                "Recommended. Without this, Android may delay or skip the hourly sync when the phone is idle.",
                primary("Allow") { askBattery() },
            )
        }

        if (HealthConnectClient.getSdkStatus(this) != HealthConnectClient.SDK_AVAILABLE) {
            access.show(State.WARN, "Health Connect isn't installed or needs an update. Get it from the Play Store.")
            wyze.show(State.TODO, "Waiting for Health Connect.")
            summarize(paired, false, false, exempt)
            return
        }
        lifecycleScope.launch {
            val reader = HealthReader(HealthConnectClient.getOrCreate(this@MainActivity))
            val granted = try {
                withTimeout(10_000) { reader.granted() }
            } catch (e: Exception) {
                null
            }
            val dataOk = granted?.containsAll(HealthReader.DATA_PERMISSIONS) == true
            val bgOk = granted?.contains(HealthReader.BACKGROUND_PERMISSION) == true
            when {
                granted == null -> access.show(State.WARN, "Couldn't check Health Connect. Try again in a moment.")
                dataOk && bgOk -> access.show(State.OK, "Weight, body composition and background access allowed.")
                dataOk -> access.show(
                    State.WARN,
                    "Background access is off, so the hourly sync can't read while the app is closed.",
                    primary("Allow background access") { grant() },
                )
                else -> access.show(
                    State.TODO,
                    "Lets the app read the weigh-ins Wyze saves to Health Connect. Allow all items, " +
                        "including Access data in the background.",
                    primary("Allow access") { grant() },
                )
            }
            val fresh = if (dataOk) renderWyze(reader) else {
                wyze.show(State.TODO, "Checked after step 2.")
                false
            }
            summarize(paired, dataOk && bgOk, fresh, exempt)
        }
    }

    /** Detects Wyze silently no longer writing to Health Connect, and says how to fix it. */
    private suspend fun renderWyze(reader: HealthReader): Boolean {
        val latest = try {
            withTimeout(10_000) {
                reader.latestWeightTime(Instant.now().minus(LOOK_DAYS, ChronoUnit.DAYS), settings.origin)
            }
        } catch (e: Exception) {
            wyze.show(State.WARN, "Couldn't read Health Connect (${e.javaClass.simpleName}).", secondary("Check again") { refresh() })
            return false
        }
        val fix = "\n\nTo fix: in the Wyze app open your scale, then Settings > Authorize 3rd Party Apps > " +
            "Health Connect, and turn sharing on (if it already looks on, turn it off and on again). " +
            "Then step on the scale and tap Check again."
        val buttons = arrayOf(primary("Open Wyze app") { openScaleApp() }, secondary("Check again") { refresh() })
        if (latest == null) {
            wyze.show(State.WARN, "No weigh-ins from the Wyze app in Health Connect in the last $LOOK_DAYS days.$fix", *buttons)
            return false
        }
        val days = Duration.between(latest, Instant.now()).toDays()
        if (days >= STALE_DAYS) {
            wyze.show(
                State.WARN,
                "Latest Wyze weigh-in: ${whenFmt.format(latest)} ($days days ago). If you've weighed in " +
                    "since then, Wyze has stopped sharing with Health Connect.$fix",
                *buttons,
            )
            return false
        }
        wyze.show(State.OK, "Latest Wyze weigh-in: ${whenFmt.format(latest)}.")
        return true
    }

    private fun summarize(paired: Boolean, access: Boolean, wyzeFresh: Boolean, battery: Boolean) {
        val left = listOf(paired, access, wyzeFresh, battery).count { !it }
        summary.text = when {
            left == 0 -> "All set. Syncing every hour."
            paired && access && !wyzeFresh -> "Check step 3: Wyze may have stopped sharing."
            left == 1 -> "1 step left"
            else -> "$left steps left"
        }
        summary.setTextColor(color(if (left == 0) R.color.ok else R.color.muted))
    }

    private fun say(text: String) {
        notice.text = text
        notice.visibility = View.VISIBLE
    }

    // ---- Small view helpers -------------------------------------------------

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun color(id: Int) = getColor(id)

    private fun rounded(fill: Int, radiusDp: Int, stroke: Int? = null) = GradientDrawable().apply {
        cornerRadius = dp(radiusDp).toFloat()
        setColor(fill)
        if (stroke != null) setStroke(dp(1), stroke)
    }

    private fun card() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(16), dp(16), dp(16))
        background = rounded(color(R.color.card), 20)
        elevation = dp(1).toFloat()
    }

    private fun cardParams() = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(14) }

    private fun button(text: String, fill: Int, textColor: Int, stroke: Int?, onClick: () -> Unit) =
        Button(this).apply {
            this.text = text
            isAllCaps = false
            textSize = 14f
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(textColor)
            minHeight = 0
            minimumHeight = 0
            setPadding(dp(16), 0, dp(16), 0)
            stateListAnimator = null
            background = RippleDrawable(
                ColorStateList.valueOf(color(R.color.todo)),
                rounded(fill, 20, stroke),
                rounded(0xFFFFFFFF.toInt(), 20),
            )
            setOnClickListener { onClick() }
        }

    private fun primary(text: String, onClick: () -> Unit) =
        button(text, color(R.color.accent), color(R.color.on_accent), null, onClick)

    private fun secondary(text: String, onClick: () -> Unit) =
        button(text, color(R.color.card), color(R.color.text), color(R.color.todo), onClick)
}
