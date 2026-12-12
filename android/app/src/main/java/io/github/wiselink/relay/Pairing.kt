package io.github.wiselink.relay

import java.net.URI
import java.net.URISyntaxException

/**
 * Ingest URL + relay token in one line, made by `wiselink relay-token`:
 * `wiselink-pair v1 <ingest URL> <token>`. It arrives only by paste (for
 * example after scanning the QR code with the camera). It is deliberately not
 * a link: another app could claim a link scheme and receive the token.
 */
data class Pairing(val endpoint: String, val token: String) {
    /** The Supabase project ref, shown so the user can recognise their own project. */
    val projectRef: String get() = refOf(endpoint)

    override fun toString() = "Pairing($endpoint, token=…)" // never log the token

    companion object {
        const val PREFIX = "wiselink-pair"
        private const val VERSION = "v1"
        private val URL_RE =
            Regex("^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?\\.supabase\\.co/functions/v1/[a-z0-9-]+$")
        private val TOKEN_RE = Regex("^[A-Za-z0-9_-]{32,128}$")

        /** Also requires a parsable host, so a saved URL can always be shown. */
        fun validUrl(url: String) = URL_RE.matches(url) && hostOf(url) != null

        fun validToken(token: String) = TOKEN_RE.matches(token)

        fun refOf(url: String) = hostOf(url)?.substringBefore('.') ?: "?"

        private fun hostOf(url: String): String? = try {
            URI(url).host
        } catch (e: URISyntaxException) {
            null
        }

        /** True if the text is meant as a pairing code, even a damaged one. */
        fun looksLikePairing(text: String) = text.trim().startsWith(PREFIX, ignoreCase = true)

        fun parse(text: String): Pairing? {
            val parts = text.trim().split(Regex("\\s+"))
            if (parts.size != 4 || !parts[0].equals(PREFIX, ignoreCase = true) || parts[1] != VERSION) return null
            val (url, token) = parts[2] to parts[3]
            if (!validUrl(url) || !validToken(token)) return null
            return Pairing(url, token)
        }
    }
}
