package io.github.wiselink.relay

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

class UploadException(message: String, val retryable: Boolean) : Exception(message)

/** POSTs the payload to the ingest function. Logs nothing about the token or data. */
object Uploader {
    fun post(endpoint: String, token: String, json: String): Int {
        val conn = URL(endpoint).openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 20_000
            conn.readTimeout = 30_000
            conn.doOutput = true
            conn.instanceFollowRedirects = false
            conn.setRequestProperty("Authorization", "Bearer $token")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            return when {
                code in 200..299 -> code
                code == 401 -> throw UploadException("Server rejected the relay token (401)", false)
                code == 400 || code == 413 -> throw UploadException("Server rejected the data ($code)", false)
                else -> throw UploadException("Server error ($code)", true)
            }
        } catch (e: IOException) {
            throw UploadException("Network error: ${e.javaClass.simpleName}", true)
        } finally {
            conn.disconnect()
        }
    }
}
