package com.werdeil.lyriondashboard

import android.app.Activity
import android.view.View
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat

/**
 * Draws edge-to-edge on every Android version (15+ enforces it anyway) and
 * pads [root] by the top/side system bar and display cutout insets so the
 * page is not covered by the status bar. The bottom is padded only by a
 * tappable navigation bar (three-button), so the page still extends behind
 * the gesture bar.
 */
fun Activity.applySystemBarInsets(root: View) {
    WindowCompat.setDecorFitsSystemWindows(window, false)
    ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
        val bars = insets.getInsets(
            WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
        )
        val tappable = insets.getInsets(WindowInsetsCompat.Type.tappableElement())
        view.setPadding(bars.left, bars.top, bars.right, tappable.bottom)
        WindowInsetsCompat.CONSUMED
    }
}
