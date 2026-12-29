package com.werdeil.lyriondashboard

import android.net.Uri
import android.util.Base64
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** Account of a Lyrion server that asks for one. */
data class Credentials(val username: String, val password: String)

/**
 * Tells a Lyrion Dashboard apart from any other web server by its `/health`
 * endpoint, whose JSON body carries `"status": "ok"` and [APP_ID] as `app`.
 */
object DashboardProbe {

    enum class Result { DASHBOARD, LOGIN_REQUIRED, NOT_DASHBOARD, UNREACHABLE }

    /** What answered, and the address it did at. */
    data class Finding(val result: Result, val url: String)

    private const val TIMEOUT_MS = 4000
    private const val MAX_BODY_BYTES = 4096
    private const val APP_ID = "lyrion-dashboard"
    private const val PLUGIN_PATH = "/dashboard/"
    private const val CONTAINER_PORT = 1111

    /** Prefixes `http://` when the user typed a bare host. */
    fun normalize(raw: String): String {
        val trimmed = raw.trim()
        return if (trimmed.contains("://")) trimmed else "http://$trimmed"
    }

    /** Where a dashboard may be for a Lyrion server at [host]: its plugin, then the container beside it. */
    fun addressesFor(host: String, lyrionPort: Int): List<String> =
        listOf("http://$host:$lyrionPort$PLUGIN_PATH", "http://$host:$CONTAINER_PORT")

    /**
     * Where a dashboard may be for an address the user gave: there, or in the
     * plugin when it is Lyrion's own or that of a container since removed.
     */
    fun addressesFor(raw: String): List<String> {
        val url = normalize(raw)
        val uri = Uri.parse(url)
        val host = uri.host
        if (host == null || uri.path.orEmpty().trim('/').isNotEmpty()) {
            return listOf(url)
        }
        val onLyrion = addressesFor(host, ServerDiscovery.DEFAULT_HTTP_PORT)
        return when {
            uri.port == CONTAINER_PORT -> listOf(url, onLyrion.first())
            uri.port == -1 && uri.scheme == "http" -> listOf(url) + onLyrion
            else -> listOf(url, uri.buildUpon().path(PLUGIN_PATH).build().toString())
        }
    }

    /**
     * The first dashboard among [urls], else the most telling answer.
     * Blocking call; run it off the main thread.
     */
    fun find(urls: List<String>, credentials: Credentials?): Finding {
        val findings = mutableListOf<Finding>()
        for (url in urls) {
            val finding = Finding(check(url, credentials), url)
            if (finding.result == Result.DASHBOARD) {
                return finding
            }
            findings += finding
        }
        return findings.minBy { it.result.ordinal }
    }

    /** Blocking call; run it off the main thread. [url] must be normalized. */
    fun check(url: String, credentials: Credentials?): Result {
        val connection = try {
            URL(healthUrl(url)).openConnection() as HttpURLConnection
        } catch (e: Exception) {
            return Result.NOT_DASHBOARD
        }
        return try {
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            credentials?.let { connection.setRequestProperty("Authorization", basicAuth(it)) }
            when {
                connection.responseCode == HttpURLConnection.HTTP_UNAUTHORIZED -> Result.LOGIN_REQUIRED
                connection.responseCode != HttpURLConnection.HTTP_OK -> Result.NOT_DASHBOARD
                isHealthBody(readBody(connection)) -> Result.DASHBOARD
                else -> Result.NOT_DASHBOARD
            }
        } catch (e: Exception) {
            Result.UNREACHABLE
        } finally {
            connection.disconnect()
        }
    }

    /** Whether [url] is a page of the dashboard at [dashboard], not of the Lyrion server that may host it. */
    fun isWithin(url: Uri, dashboard: Uri): Boolean {
        val base = dashboard.path.orEmpty().trimEnd('/')
        val path = url.path.orEmpty()
        return url.scheme == dashboard.scheme &&
            url.host == dashboard.host &&
            url.port == dashboard.port &&
            (path == base || path.startsWith("$base/"))
    }

    private fun basicAuth(credentials: Credentials): String {
        val pair = "${credentials.username}:${credentials.password}"
        return "Basic " + Base64.encodeToString(pair.toByteArray(Charsets.UTF_8), Base64.NO_WRAP)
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
