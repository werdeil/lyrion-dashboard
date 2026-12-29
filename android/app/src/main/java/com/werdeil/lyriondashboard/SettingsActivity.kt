package com.werdeil.lyriondashboard

import android.os.Bundle
import android.text.InputType
import android.widget.EditText
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.Toolbar
import androidx.preference.EditTextPreference
import androidx.preference.Preference
import androidx.preference.PreferenceFragmentCompat
import java.util.concurrent.Executors

class SettingsActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        applySystemBarInsets(findViewById(R.id.root))

        setSupportActionBar(findViewById<Toolbar>(R.id.toolbar))
        supportActionBar?.setDisplayHomeAsUpEnabled(true)

        if (savedInstanceState == null) {
            supportFragmentManager
                .beginTransaction()
                .replace(R.id.settings_container, SettingsFragment())
                .commit()
        }
    }

    override fun onSupportNavigateUp(): Boolean {
        finish()
        return true
    }

    class SettingsFragment : PreferenceFragmentCompat() {

        private val executor = Executors.newSingleThreadExecutor()

        override fun onCreatePreferences(savedInstanceState: Bundle?, rootKey: String?) {
            setPreferencesFromResource(R.xml.preferences, rootKey)

            findPreference<EditTextPreference>(MainActivity.PREF_SERVER_URL)?.apply {
                setOnBindEditTextListener { editText ->
                    editText.inputType = InputType.TYPE_TEXT_VARIATION_URI
                    editText.hint = getString(R.string.pref_server_url_hint)
                }
                // Saved by verifyAndSave once the probe passes; setText skips this listener.
                setOnPreferenceChangeListener { _, newValue ->
                    val raw = (newValue as String).trim()
                    if (raw.isEmpty()) {
                        true
                    } else {
                        verifyAndSave(DashboardProbe.addressesFor(raw), onNotDashboard = R.string.error_not_dashboard)
                        false
                    }
                }
            }

            findPreference<Preference>(PREF_DISCOVER)?.setOnPreferenceClickListener {
                discoverServers()
                true
            }

            // Reload finishes back to the dashboard and forces a page reload;
            // quit tears down the whole task.
            findPreference<Preference>(PREF_RELOAD)?.setOnPreferenceClickListener {
                MainActivity.pendingReload = true
                activity?.finish()
                true
            }

            findPreference<Preference>(PREF_QUIT)?.setOnPreferenceClickListener {
                activity?.finishAffinity()
                true
            }
        }

        override fun onDestroy() {
            super.onDestroy()
            executor.shutdownNow()
        }

        private fun discoverServers() {
            val progress = AlertDialog.Builder(requireContext())
                .setMessage(R.string.discover_in_progress)
                .setCancelable(false)
                .show()

            executor.execute {
                val servers = try {
                    ServerDiscovery.discover()
                } catch (e: Exception) {
                    emptyList()
                }
                activity?.runOnUiThread {
                    if (!isAdded) {
                        return@runOnUiThread
                    }
                    progress.dismiss()
                    if (servers.isEmpty()) {
                        Toast.makeText(
                            requireContext(),
                            R.string.discover_no_server,
                            Toast.LENGTH_LONG
                        ).show()
                    } else {
                        showServerChoice(servers)
                    }
                }
            }
        }

        private fun showServerChoice(servers: List<ServerDiscovery.Server>) {
            val labels = servers
                .map { "${it.name} (${it.host})" }
                .toTypedArray()
            AlertDialog.Builder(requireContext())
                .setTitle(R.string.discover_choose_server)
                .setItems(labels) { _, which ->
                    val server = servers[which]
                    verifyAndSave(
                        DashboardProbe.addressesFor(server.host, server.httpPort),
                        onNotDashboard = R.string.discover_no_dashboard
                    )
                }
                .setNegativeButton(android.R.string.cancel, null)
                .show()
        }

        /**
         * Stores the first of [urls] where a Lyrion Dashboard answers, with the
         * account it took; otherwise explains why in a dialog and keeps the old value.
         */
        private fun verifyAndSave(urls: List<String>, onNotDashboard: Int, credentials: Credentials? = null) {
            val progress = AlertDialog.Builder(requireContext())
                .setMessage(R.string.check_in_progress)
                .setCancelable(false)
                .show()

            executor.execute {
                val finding = DashboardProbe.find(urls, credentials)
                activity?.runOnUiThread {
                    if (!isAdded) {
                        return@runOnUiThread
                    }
                    progress.dismiss()
                    when (finding.result) {
                        DashboardProbe.Result.DASHBOARD -> {
                            findPreference<EditTextPreference>(MainActivity.PREF_SERVER_URL)?.text = finding.url
                            MainActivity.saveCredentials(requireContext(), credentials)
                            MainActivity.pendingReload = true
                            val message = getString(R.string.discover_url_set, finding.url)
                            Toast.makeText(requireContext(), message, Toast.LENGTH_LONG).show()
                        }
                        DashboardProbe.Result.LOGIN_REQUIRED -> askCredentials(refused = credentials != null) {
                            verifyAndSave(urls, onNotDashboard, it)
                        }
                        DashboardProbe.Result.NOT_DASHBOARD -> showRefusal(onNotDashboard)
                        DashboardProbe.Result.UNREACHABLE -> showRefusal(R.string.error_cannot_connect)
                    }
                }
            }
        }

        private fun askCredentials(refused: Boolean, onEntered: (Credentials) -> Unit) {
            val view = layoutInflater.inflate(R.layout.dialog_login, null)
            val username = view.findViewById<EditText>(R.id.login_username)
            val password = view.findViewById<EditText>(R.id.login_password)
            AlertDialog.Builder(requireContext())
                .setTitle(R.string.login_title)
                .setMessage(if (refused) R.string.login_refused else R.string.login_message)
                .setView(view)
                .setPositiveButton(android.R.string.ok) { _, _ ->
                    onEntered(Credentials(username.text.toString(), password.text.toString()))
                }
                .setNegativeButton(android.R.string.cancel, null)
                .show()
        }

        private fun showRefusal(messageRes: Int) {
            AlertDialog.Builder(requireContext())
                .setTitle(R.string.check_refused_title)
                .setMessage(messageRes)
                .setPositiveButton(android.R.string.ok, null)
                .show()
        }

        companion object {
            private const val PREF_DISCOVER = "discover"
            private const val PREF_RELOAD = "reload"
            private const val PREF_QUIT = "quit"
        }
    }
}
