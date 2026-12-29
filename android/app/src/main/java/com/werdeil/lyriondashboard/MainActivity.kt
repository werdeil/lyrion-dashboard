package com.werdeil.lyriondashboard

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.webkit.HttpAuthHandler
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.edit
import androidx.preference.PreferenceManager
import java.util.concurrent.Executors

/**
 * Full screen WebView wrapping the Lyrion Dashboard app, following
 * the same principle as lms-material-app: the whole UI lives in the web page,
 * the app only provides the shell (settings, reload, keep-screen-on).
 */
class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var errorView: View
    private lateinit var errorMessage: TextView
    private val probeExecutor = Executors.newSingleThreadExecutor()
    private var loadedUrl: String? = null
    private var mainFrameFailed = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        applySystemBarInsets(findViewById(R.id.root))

        webView = findViewById(R.id.webview)
        errorView = findViewById(R.id.error_view)
        errorMessage = findViewById(R.id.error_message)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
        }
        // Lets the dashboard show its own menu button in the page header
        // (only the dashboard origin ever loads in this WebView).
        webView.addJavascriptInterface(AppBridge(), "LyrionApp")
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView?,
                request: WebResourceRequest?
            ): Boolean {
                val url = request?.url ?: return false
                // Only the dashboard itself stays in the WebView; anything
                // else (the Lyrion Material link, intent:// deep links to
                // lms-material-app, ...) is handed to the system.
                if ((url.scheme == "http" || url.scheme == "https") && isDashboardUrl(url)) {
                    return false
                }
                openExternal(url.toString())
                return true
            }

            override fun onReceivedHttpAuthRequest(
                view: WebView?,
                handler: HttpAuthHandler?,
                host: String?,
                realm: String?
            ) {
                val credentials = savedCredentials(this@MainActivity)
                val dashboardHost = serverUrl()?.let { Uri.parse(it).host }
                // False once the server has refused them.
                val untried = handler?.useHttpAuthUsernamePassword() == true
                if (untried && credentials != null && host == dashboardHost) {
                    handler?.proceed(credentials.username, credentials.password)
                } else {
                    handler?.cancel()
                }
            }

            override fun onPageStarted(view: WebView?, url: String?, favicon: Bitmap?) {
                if (url == BLANK_URL) {
                    return
                }
                mainFrameFailed = false
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                if (url != BLANK_URL && !mainFrameFailed) {
                    showWebView()
                }
            }

            override fun onReceivedError(
                view: WebView?,
                request: WebResourceRequest?,
                error: WebResourceError?
            ) {
                if (request?.isForMainFrame == true) {
                    mainFrameFailed = true
                    showError(R.string.error_cannot_connect)
                }
            }
        }

        findViewById<View>(R.id.button_retry).setOnClickListener { reload() }
        findViewById<View>(R.id.button_settings).setOnClickListener { openSettings() }

        // No back handling: the dashboard is a single page (external links
        // leave the WebView), so back always just exits the app.
    }

    override fun onResume() {
        super.onResume()
        // Paired with onPause(): un-throttles the WebView's JS timers and fires
        // the page's visibilitychange handler so it refreshes on return instead
        // of staying on a stale track for up to ~1 min.
        webView.onResume()
        applyKeepScreenOn()

        val url = serverUrl()
        if (url == null) {
            openSettings()
        } else if (pendingReload || url != loadedUrl || mainFrameFailed) {
            pendingReload = false
            loadDashboard(url)
        }
    }

    override fun onDestroy() {
        probeExecutor.shutdownNow()
        super.onDestroy()
    }

    override fun onPause() {
        // Mark the WebView backgrounded so the transition reaches the page.
        webView.onPause()
        super.onPause()
    }

    private fun serverUrl(): String? {
        val prefs = PreferenceManager.getDefaultSharedPreferences(this)
        val raw = prefs.getString(PREF_SERVER_URL, null)?.trim().orEmpty()
        if (raw.isEmpty()) {
            return null
        }
        return DashboardProbe.normalize(raw)
    }

    /** Loads the dashboard at [url], or where it moved to, only once its /health shows it is one. */
    private fun loadDashboard(url: String) {
        loadedUrl = url
        probeExecutor.execute {
            val finding = DashboardProbe.find(DashboardProbe.addressesFor(url), savedCredentials(this))
            runOnUiThread {
                if (isDestroyed || url != loadedUrl) {
                    return@runOnUiThread
                }
                when (finding.result) {
                    DashboardProbe.Result.DASHBOARD -> {
                        if (finding.url != url) {
                            saveServerUrl(finding.url)
                        }
                        loadedUrl = finding.url
                        webView.loadUrl(finding.url)
                    }
                    DashboardProbe.Result.LOGIN_REQUIRED -> blockLoad(R.string.error_login)
                    DashboardProbe.Result.NOT_DASHBOARD -> blockLoad(R.string.error_not_dashboard)
                    DashboardProbe.Result.UNREACHABLE -> blockLoad(R.string.error_cannot_connect)
                }
            }
        }
    }

    private fun saveServerUrl(url: String) {
        PreferenceManager.getDefaultSharedPreferences(this).edit { putString(PREF_SERVER_URL, url) }
    }

    private fun blockLoad(messageRes: Int) {
        mainFrameFailed = true
        webView.loadUrl(BLANK_URL)
        showError(messageRes)
    }

    private fun applyKeepScreenOn() {
        val prefs = PreferenceManager.getDefaultSharedPreferences(this)
        if (prefs.getBoolean(PREF_KEEP_SCREEN_ON, true)) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    private fun reload() {
        val url = serverUrl()
        if (url == null) {
            openSettings()
            return
        }
        loadDashboard(url)
    }

    private fun showWebView() {
        errorView.visibility = View.GONE
        webView.visibility = View.VISIBLE
    }

    private fun showError(messageRes: Int) {
        errorMessage.setText(messageRes)
        webView.visibility = View.GONE
        errorView.visibility = View.VISIBLE
    }

    private fun openSettings() {
        startActivity(Intent(this, SettingsActivity::class.java))
    }

    private inner class AppBridge {
        // The header menu button opens the settings screen directly; it now
        // carries the former pop-up shortcuts (reload, quit) as its own rows.
        @JavascriptInterface
        fun openMenu() {
            runOnUiThread { this@MainActivity.openSettings() }
        }

        // Kept for dashboards older than the openMenu bridge.
        @JavascriptInterface
        fun openSettings() {
            runOnUiThread { this@MainActivity.openSettings() }
        }

        @JavascriptInterface
        fun appName(): String = getString(R.string.app_name)

        @JavascriptInterface
        fun reload() {
            runOnUiThread { this@MainActivity.reload() }
        }
    }

    private fun isDashboardUrl(url: Uri): Boolean {
        val dashboard = Uri.parse(serverUrl() ?: return false)
        return DashboardProbe.isWithin(url, dashboard)
    }

    /**
     * Opens a link outside the WebView. intent:// URLs (used by the page to
     * deep-link into lms-material-app) fall back to their embedded
     * browser_fallback_url when the target app is not installed.
     */
    private fun openExternal(url: String) {
        try {
            if (url.startsWith("intent:")) {
                val intent = Intent.parseUri(url, Intent.URI_INTENT_SCHEME)
                intent.addCategory(Intent.CATEGORY_BROWSABLE)
                intent.component = null
                intent.selector = null
                try {
                    startActivity(intent)
                } catch (e: ActivityNotFoundException) {
                    val fallback = intent.getStringExtra("browser_fallback_url")
                    if (fallback != null) {
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(fallback)))
                    }
                }
            } else {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
            }
        } catch (e: Exception) {
            // No app can handle the link; ignore rather than crash.
        }
    }

    companion object {
        const val PREF_SERVER_URL = "server_url"
        const val PREF_KEEP_SCREEN_ON = "keep_screen_on"

        /** Named in the backup rules, which leave it out. */
        private const val LOGIN_FILE = "login"
        private const val PREF_USERNAME = "username"
        private const val PREF_PASSWORD = "password"
        private const val BLANK_URL = "about:blank"

        /** Set by the settings screen's reload action to force a page reload. */
        var pendingReload = false

        fun savedCredentials(context: Context): Credentials? {
            val prefs = context.getSharedPreferences(LOGIN_FILE, Context.MODE_PRIVATE)
            val username = prefs.getString(PREF_USERNAME, null) ?: return null
            return Credentials(username, prefs.getString(PREF_PASSWORD, null).orEmpty())
        }

        /** Replaces the saved account, or forgets it when [credentials] is null. */
        fun saveCredentials(context: Context, credentials: Credentials?) {
            context.getSharedPreferences(LOGIN_FILE, Context.MODE_PRIVATE).edit {
                putString(PREF_USERNAME, credentials?.username)
                putString(PREF_PASSWORD, credentials?.password)
            }
        }
    }
}
