package io.github.wiselink.relay

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Endpoint, scale app and relay token. The token is encrypted with an
 * AES-GCM key that lives in the Android Keystore and never leaves it.
 * Preferences are excluded from backup (data_extraction_rules.xml).
 */
class RelaySettings(context: Context) {
    companion object {
        const val DEFAULT_ORIGIN = "com.hualai" // the Wyze app
        private const val PREFS = "relay"
        private const val KEY_ALIAS = "wiselink_relay_token"

        fun validUrl(url: String) = Pairing.validUrl(url)

        fun validToken(token: String) = Pairing.validToken(token)
    }

    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    var endpoint: String
        get() = prefs.getString("endpoint", "") ?: ""
        set(v) = prefs.edit().putString("endpoint", v).apply()

    var origin: String
        get() = prefs.getString("origin", DEFAULT_ORIGIN) ?: DEFAULT_ORIGIN
        set(v) = prefs.edit().putString("origin", v).apply()

    var lastResult: String
        get() = prefs.getString("last_result", "Never run") ?: "Never run"
        set(v) = prefs.edit().putString("last_result", v).apply()

    /** Daily "tap to sync Wyze" notification (WyzeNudge). */
    var wyzeReminder: Boolean
        get() = prefs.getBoolean("wyze_reminder", true)
        set(v) = prefs.edit().putBoolean("wyze_reminder", v).apply()

    var lastNudgeDay: String
        get() = prefs.getString("last_nudge_day", "") ?: ""
        set(v) = prefs.edit().putString("last_nudge_day", v).apply()

    val hasToken: Boolean get() = prefs.contains("token_ct")

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    fun saveToken(token: String) {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        val ct = c.doFinal(token.toByteArray(Charsets.UTF_8))
        prefs.edit()
            .putString("token_iv", Base64.encodeToString(c.iv, Base64.NO_WRAP))
            .putString("token_ct", Base64.encodeToString(ct, Base64.NO_WRAP))
            .apply()
    }

    fun token(): String? {
        val iv = prefs.getString("token_iv", null) ?: return null
        val ct = prefs.getString("token_ct", null) ?: return null
        return try {
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
            String(c.doFinal(Base64.decode(ct, Base64.NO_WRAP)), Charsets.UTF_8)
        } catch (e: Exception) {
            null
        }
    }
}
