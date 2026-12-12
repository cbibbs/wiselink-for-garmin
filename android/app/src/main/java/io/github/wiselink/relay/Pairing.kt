package io.github.wiselink.relay

import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder

/**
 * Ingest URL + relay token in one string, made by `wiselink relay-token`:
 * `wiselink-relay://pair?u=<url-encoded ingest URL>&t=<token>`. Arrives by
 * paste (after a camera QR scan) or as a link the app asks about before use.
 */
data class Pairing(val endpoint: String, val token: String) {
    /** The Supabase project ref, shown so the user can recognise their own project. */
    val projectRef: String get() = URI(endpoint).host.substringBefore('.')

    override fun toString() = "Pairing($endpoint, token=…)" // never log the token

    companion object {
        const val SCHEME = "wiselink-relay"
        private val URL_RE = Regex("^https://[a-z0-9-]+\\.supabase\\.co/functions/v1/[a-z0-9-]+$")
        private val TOKEN_RE = Regex("^[A-Za-z0-9_-]{32,128}$")

        fun validUrl(url: String) = URL_RE.matches(url)

        fun validToken(token: String) = TOKEN_RE.matches(token)

        /** True if the text is meant as a pairing code, even a damaged one. */
        fun looksLikePairing(text: String) = text.trim().startsWith("$SCHEME:", ignoreCase = true)

        fun parse(text: String): Pairing? {
            val uri = try {
                URI(text.trim())
            } catch (e: URISyntaxException) {
                return null
            }
            if (!SCHEME.equals(uri.scheme, ignoreCase = true) || uri.host != "pair") return null
            val params = (uri.rawQuery ?: return null).split('&').mapNotNull { kv ->
                val i = kv.indexOf('=')
                if (i <= 0) {
                    null
                } else {
                    try {
                        kv.substring(0, i) to URLDecoder.decode(kv.substring(i + 1), "UTF-8")
                    } catch (e: IllegalArgumentException) {
                        null
                    }
                }
            }.toMap()
            val url = params["u"] ?: return null
            val token = params["t"] ?: return null
            if (!validUrl(url) || !validToken(token)) return null
            return Pairing(url, token)
        }
    }
}
