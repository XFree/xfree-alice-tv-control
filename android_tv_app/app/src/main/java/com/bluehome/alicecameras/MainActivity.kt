package com.bluehome.alicecameras

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

class MainActivity : Activity() {

    companion object {
        private const val TAG = "AliceCamWeb"
        private const val PREFS_NAME = "alice_cam_prefs"
        private const val KEY_HA_URL = "ha_url"
        private const val KEY_AREA = "area_id"
        private const val KEY_TOKEN = "token"
        private const val DEFAULT_HA_URL = "http://192.168.31.30:8123"
        private const val DEFAULT_AREA = "gostinaia"
    }

    private lateinit var webView: WebView
    private lateinit var errorOverlay: LinearLayout
    private lateinit var errorText: TextView
    private var settingsDialog: AlertDialog? = null
    private var pageLoaded = false
    private var loadedBaseUrl = ""
    private var menuHandledLongPress = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0B1018"))
        }

        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0B1018"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            settings.cacheMode = WebSettings.LOAD_DEFAULT
            settings.userAgentString = "${settings.userAgentString} AliceTvCamerasApp/1.0"
            isFocusable = false
            isFocusableInTouchMode = false
        }

        webView.addJavascriptInterface(TvBridge(), "AliceTvCamerasApp")
        webView.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) {
                request.grant(request.resources)
            }

            override fun onConsoleMessage(msg: ConsoleMessage): Boolean {
                Log.d(TAG, "${msg.messageLevel()}: ${msg.message()} (${msg.lineNumber()})")
                return true
            }
        }
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView,
                request: WebResourceRequest
            ): Boolean {
                val uri = request.url
                if (uri.scheme == "alicecam") {
                    handleDeepLinkUri(uri)
                    return true
                }
                return false
            }

            override fun onPageFinished(view: WebView, url: String) {
                pageLoaded = true
                errorOverlay.visibility = View.GONE
            }

            override fun onReceivedError(
                view: WebView,
                request: WebResourceRequest,
                error: WebResourceError
            ) {
                if (request.isForMainFrame) {
                    showErrorOverlay("Нет связи с Home Assistant: ${error.description}")
                }
            }
        }

        errorOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#E60B1018"))
            setPadding(48, 48, 48, 48)
            visibility = View.GONE
        }
        errorText = TextView(this).apply {
            textSize = 20f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            setPadding(0, 0, 0, 28)
        }
        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
        }
        val retryBtn = Button(this).apply {
            text = "Повторить"
            setOnClickListener { loadConfiguredPage(null, null) }
        }
        val cfgBtn = Button(this).apply {
            text = "Настройки"
            setOnClickListener { showSettingsDialog() }
        }
        btnRow.addView(retryBtn)
        btnRow.addView(cfgBtn)
        errorOverlay.addView(errorText)
        errorOverlay.addView(btnRow)

        root.addView(
            webView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        root.addView(
            errorOverlay,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        setContentView(root)
        applyImmersiveFullscreen()
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) applyImmersiveFullscreen()
    }

    private fun applyImmersiveFullscreen() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.insetsController?.let { ctrl ->
                ctrl.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                ctrl.systemBarsBehavior =
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    or View.SYSTEM_UI_FLAG_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                    or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                )
        }
    }

    private fun prefs() = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private fun savedHaUrl(): String =
        (prefs().getString(KEY_HA_URL, DEFAULT_HA_URL) ?: DEFAULT_HA_URL).trimEnd('/')

    private fun savedArea(): String =
        prefs().getString(KEY_AREA, DEFAULT_AREA) ?: DEFAULT_AREA

    private fun savedToken(): String =
        prefs().getString(KEY_TOKEN, "") ?: ""

    private fun handleIntent(intent: Intent?) {
        val uri = intent?.data
        if (uri != null && uri.scheme == "alicecam") {
            handleDeepLinkUri(uri)
            return
        }
        loadConfiguredPage(null, null)
    }

    private fun handleDeepLinkUri(uri: Uri) {
        val haUrl = uri.getQueryParameter("ha_url")?.trim()?.trimEnd('/')
        val area = uri.getQueryParameter("area")?.trim()
        val token = uri.getQueryParameter("token")?.trim()
        val camera = uri.getQueryParameter("camera")?.trim()
        val mode = uri.getQueryParameter("mode")?.trim()

        val editor = prefs().edit()
        if (!haUrl.isNullOrEmpty()) editor.putString(KEY_HA_URL, haUrl)
        if (!area.isNullOrEmpty()) editor.putString(KEY_AREA, area)
        if (!token.isNullOrEmpty()) editor.putString(KEY_TOKEN, token)
        editor.apply()

        if (uri.host == "configure") {
            showSettingsDialog()
            return
        }

        val targetBase = savedHaUrl()
        val targetArea = savedArea()
        if (pageLoaded && loadedBaseUrl == targetBase && errorOverlay.visibility != View.VISIBLE) {
            val payload = JSONObject().apply {
                put("area", targetArea)
                if (!camera.isNullOrEmpty()) put("camera", camera)
                if (!mode.isNullOrEmpty()) put("mode", mode)
            }
            webView.evaluateJavascript("window.__onDeepLink && window.__onDeepLink($payload);", null)
            return
        }
        loadConfiguredPage(camera, mode)
    }

    private fun loadConfiguredPage(camera: String?, mode: String?) {
        val base = savedHaUrl()
        val area = savedArea()
        val token = savedToken()
        loadedBaseUrl = base
        pageLoaded = false
        errorOverlay.visibility = View.GONE

        val builder = Uri.parse("$base/api/alice_tv_control/tv").buildUpon()
            .appendQueryParameter("area", area)
        if (!camera.isNullOrEmpty()) builder.appendQueryParameter("camera", camera)
        if (!mode.isNullOrEmpty()) builder.appendQueryParameter("mode", mode)
        if (token.isNotEmpty()) builder.appendQueryParameter("token", token)

        webView.loadUrl(builder.build().toString())
    }

    private fun showErrorOverlay(message: String) {
        errorText.text = message
        errorOverlay.visibility = View.VISIBLE
        errorOverlay.requestFocus()
    }

    private fun showSettingsDialog() {
        settingsDialog?.dismiss()
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 24, 40, 12)
        }
        val haInput = EditText(this).apply {
            hint = "URL Home Assistant"
            setText(savedHaUrl())
            setSingleLine(true)
        }
        val areaInput = EditText(this).apply {
            hint = "ID комнаты (area_id)"
            setText(savedArea())
            setSingleLine(true)
        }
        val tokenInput = EditText(this).apply {
            hint = "Токен доступа (опционально)"
            setText(savedToken())
            setSingleLine(true)
        }
        wrap.addView(haInput)
        wrap.addView(areaInput)
        wrap.addView(tokenInput)

        settingsDialog = AlertDialog.Builder(this)
            .setTitle("Настройки BlueHome Камеры")
            .setView(wrap)
            .setPositiveButton("Сохранить") { _, _ ->
                prefs().edit()
                    .putString(KEY_HA_URL, haInput.text.toString().trim().trimEnd('/'))
                    .putString(KEY_AREA, areaInput.text.toString().trim())
                    .putString(KEY_TOKEN, tokenInput.text.toString().trim())
                    .apply()
                loadConfiguredPage(null, null)
            }
            .setNegativeButton("Отмена", null)
            .show()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (settingsDialog?.isShowing == true || errorOverlay.visibility == View.VISIBLE) {
            return super.dispatchKeyEvent(event)
        }

        if (event.keyCode == KeyEvent.KEYCODE_MENU) {
            if (event.action == KeyEvent.ACTION_DOWN && event.isLongPress) {
                menuHandledLongPress = true
                showSettingsDialog()
                return true
            }
            if (event.action == KeyEvent.ACTION_UP && menuHandledLongPress) {
                menuHandledLongPress = false
                return true
            }
        }

        val mapped = mapKeyCode(event.keyCode) ?: return super.dispatchKeyEvent(event)
        val actionStr = when (event.action) {
            KeyEvent.ACTION_DOWN -> "down"
            KeyEvent.ACTION_UP -> "up"
            else -> return super.dispatchKeyEvent(event)
        }
        if (pageLoaded) {
            webView.evaluateJavascript(
                "window.__onTvKey && window.__onTvKey('$mapped', '$actionStr');",
                null
            )
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun mapKeyCode(keyCode: Int): String? = when (keyCode) {
        KeyEvent.KEYCODE_DPAD_LEFT -> "ArrowLeft"
        KeyEvent.KEYCODE_DPAD_RIGHT -> "ArrowRight"
        KeyEvent.KEYCODE_DPAD_UP -> "ArrowUp"
        KeyEvent.KEYCODE_DPAD_DOWN -> "ArrowDown"
        KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER -> "Enter"
        KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_ESCAPE -> "Back"
        KeyEvent.KEYCODE_CHANNEL_UP -> "ChannelUp"
        KeyEvent.KEYCODE_CHANNEL_DOWN -> "ChannelDown"
        KeyEvent.KEYCODE_MEDIA_NEXT -> "ArrowRight"
        KeyEvent.KEYCODE_MEDIA_PREVIOUS -> "ArrowLeft"
        KeyEvent.KEYCODE_MENU -> "Menu"
        in KeyEvent.KEYCODE_0..KeyEvent.KEYCODE_9 -> (keyCode - KeyEvent.KEYCODE_0).toString()
        else -> null
    }

    inner class TvBridge {
        @JavascriptInterface
        fun isNativeApp(): Boolean = true

        @JavascriptInterface
        fun closeApp() {
            runOnUiThread { moveTaskToBack(true) }
        }

        @JavascriptInterface
        fun openSettings() {
            runOnUiThread { showSettingsDialog() }
        }

        @JavascriptInterface
        fun getConfigJson(): String {
            return JSONObject().apply {
                put("ha_url", savedHaUrl())
                put("area", savedArea())
                put("has_token", savedToken().isNotEmpty())
            }.toString()
        }
    }
}
