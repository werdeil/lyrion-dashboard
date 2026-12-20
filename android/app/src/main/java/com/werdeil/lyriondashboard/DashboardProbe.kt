package com.werdeil.lyriondashboard

import android.net.Uri
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Tells a Lyrion Dashboard apart from any other web server by its `/health`
 * endpoint, whose JSON body carries `"status": "ok"` and [APP_ID] as `app`.
 */
object DashboardProbe {

    enum class Result { DASHBOARD, NOT_DASHBOARD, UNREACHABLE }

    private const val TIMEOUT_MS = 4000
    private const val MAX_BODY_BYTES = 4096
    private const val APP_ID = "lyrion-dashboard"

    /** Prefixes `http://` when the user typed a bare host. */
    fun normalize(raw: String): String {
        val trimmed = raw.trim()
        return if (trimmed.contains("://")) trimmed else "http://$trimmed"
    }

    /** Blocking call; run it off the main thread. [url] must be normalized. */
    fun check(url: String): Result {
        val connection = try {
            URL(healthUrl(url)).openConnection() as HttpURLConnection
        } catch (e: Exception) {
            return Result.NOT_DASHBOARD
        }
        return try {
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            if (connection.responseCode != HttpURLConnection.HTTP_OK) {
                Result.NOT_DASHBOARD
            } else if (isHealthBody(readBody(connection))) {
                Result.DASHBOARD
            } else {
                Result.NOT_DASHBOARD
            }
        } catch (e: Exception) {
            Result.UNREACHABLE
        } finally {
            connection.disconnect()
        }
    }

    private fun healthUrl(url: String): String {
        val base = Uri.parse(url)
        val path = base.path.orEmpty().trimEnd('/') + "/health"
        return base.buildUpon().path(path).query(null).fragment(null).build().toString()
    }

    private fun readBody(connection: HttpURLConnection): String =
        connection.inputStream.use { stream ->
            String(stream.readAtMost(MAX_BODY_BYTES), Charsets.UTF_8)
        }

    private fun java.io.InputStream.readAtMost(limit: Int): ByteArray {
        val buffer = ByteArray(limit)
        var total = 0
        while (total < limit) {
            val read = read(buffer, total, limit - total)
            if (read < 0) break
            total += read
        }
        return buffer.copyOf(total)
    }

    private fun isHealthBody(body: String): Boolean = try {
        val json = JSONObject(body)
        json.optString("status") == "ok" && json.optString("app") == APP_ID
    } catch (e: Exception) {
        false
    }
}
