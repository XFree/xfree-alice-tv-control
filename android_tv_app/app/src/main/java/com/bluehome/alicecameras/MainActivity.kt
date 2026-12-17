package com.bluehome.alicecameras

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.app.UiModeManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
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
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.Executors

class MainActivity : Activity() {

    companion object {
        private const val TAG = "AliceCamWeb"
        private const val PREFS_NAME = "alice_cam_prefs"
        private const val KEY_HA_URL = "ha_url"
        private const val KEY_AREA = "area_id"
        private const val KEY_TOKEN = "token"
        private const val DEFAULT_HA_URL = ""
        private const val DEFAULT_AREA = ""
    }

    private lateinit var webView: WebView
    private lateinit var errorOverlay: LinearLayout
    private lateinit var errorText: TextView
    private var settingsDialog: AlertDialog? = null
    private var pairingDialog: AlertDialog? = null
    private var pageLoaded = false
    private var loadedBaseUrl = ""
    private var menuHandledLongPress = false
    private val mainHandler = Handler(Looper.getMainLooper())
    private val netExecutor = Executors.newSingleThreadExecutor()
    private var nsdManager: NsdManager? = null
    private var discoveryListener: NsdManager.DiscoveryListener? = null
    private var multicastLock: WifiManager.MulticastLock? = null
    private var pairPollRunnable: Runnable? = null
    private var activePairingId = 0

    private fun isTelevisionDevice(): Boolean {
        if (packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)) {
            return true
        }
        val uiMode = getSystemService(Context.UI_MODE_SERVICE) as? UiModeManager
        return uiMode?.currentModeType == Configuration.UI_MODE_TYPE_TELEVISION
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestedOrientation = if (isTelevisionDevice()) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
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
        if (savedHaUrl().isEmpty()) {
            showSettingsDialog(firstRun = true)
            return
        }
        loadConfiguredPage(null, null)
    }

    private fun normalizeHaUrl(raw: String): String {
        var valUrl = raw.trim().trimEnd('/')
        if (valUrl.isNotEmpty() && !valUrl.startsWith("http://") && !valUrl.startsWith("https://")) {
            valUrl = "http://$valUrl"
        }
        return valUrl
    }

    private fun handleDeepLinkUri(uri: Uri) {
        if (uri.host == "pair") {
            val rawUrl = uri.getQueryParameter("ha_url")?.trim().orEmpty()
            val haUrl = normalizeHaUrl(rawUrl)
            val code = uri.getQueryParameter("code")?.trim().orEmpty()
            val area = uri.getQueryParameter("area")?.trim().orEmpty()
            if (haUrl.isNotEmpty() && code.isNotEmpty()) {
                exchangePairingCode(haUrl, code, area)
            } else {
                showSettingsDialog(firstRun = true)
            }
            return
        }

        val haUrl = normalizeHaUrl(uri.getQueryParameter("ha_url")?.trim().orEmpty())
        val area = uri.getQueryParameter("area")?.trim()
        val token = uri.getQueryParameter("token")?.trim()
        val camera = uri.getQueryParameter("camera")?.trim()
        val mode = uri.getQueryParameter("mode")?.trim()

        val editor = prefs().edit()
        if (haUrl.isNotEmpty()) editor.putString(KEY_HA_URL, haUrl)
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

    private fun exchangePairingCode(haUrl: String, code: String, areaHint: String) {
        netExecutor.execute {
            try {
                val payload = JSONObject().apply {
                    put("code", code)
                    put("device_name", Build.MODEL ?: "Android TV")
                }.toString()
                val conn = (URL("$haUrl/api/alice_tv_control/pair/exchange").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 5000
                    readTimeout = 5000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                }
                conn.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
                val status = conn.responseCode
                val body = (if (status in 200..299) conn.inputStream else conn.errorStream)
                    ?.bufferedReader()?.readText().orEmpty()
                conn.disconnect()
                if (status in 200..299 && body.isNotEmpty()) {
                    val json = JSONObject(body)
                    val tok = json.optString("token", "")
                    val assignedArea = json.optString("area_id", "").ifEmpty { areaHint }
                    if (tok.isNotEmpty()) {
                        mainHandler.post {
                            val ed = prefs().edit()
                                .putString(KEY_HA_URL, haUrl)
                                .putString(KEY_TOKEN, tok)
                            if (assignedArea.isNotEmpty()) ed.putString(KEY_AREA, assignedArea)
                            ed.apply()
                            loadConfiguredPage(null, null)
                        }
                        return@execute
                    }
                }
                mainHandler.post { showErrorOverlay("Не удалось привязать экран (код $status)") }
            } catch (e: Exception) {
                Log.w(TAG, "pair/exchange failed", e)
                mainHandler.post { showErrorOverlay("Ошибка привязки к Home Assistant: ${e.message}") }
            }
        }
    }

    private fun loadConfiguredPage(camera: String?, mode: String?) {
        val base = savedHaUrl()
        if (base.isEmpty()) {
            showSettingsDialog(firstRun = true)
            return
        }
        val area = savedArea()
        val token = savedToken()
        loadedBaseUrl = base
        pageLoaded = false
        errorOverlay.visibility = View.GONE

        val builder = Uri.parse("$base/api/alice_tv_control/tv").buildUpon()
        if (area.isNotEmpty()) builder.appendQueryParameter("area", area)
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

    private fun startMdnsDiscovery(onFound: (String, String) -> Unit) {
        stopMdnsDiscovery()
        try {
            val wifi = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            multicastLock = wifi?.createMulticastLock("AliceCamMdns")?.apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {
        }

        val mgr = (getSystemService(Context.NSD_SERVICE) as? NsdManager) ?: return
        nsdManager = mgr
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(regType: String) {}
            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                stopMdnsDiscovery()
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                try {
                    @Suppress("DEPRECATION")
                    mgr.resolveService(serviceInfo, object : NsdManager.ResolveListener {
                        override fun onResolveFailed(si: NsdServiceInfo, errorCode: Int) {}
                        override fun onServiceResolved(resolved: NsdServiceInfo) {
                            @Suppress("DEPRECATION")
                            val hostObj = resolved.host ?: return
                            val hostAddr = (hostObj as? Inet4Address)?.hostAddress
                                ?: hostObj.hostAddress ?: return
                            val port = if (resolved.port > 0) resolved.port else 8123
                            val url = "http://$hostAddr:$port"
                            val label = resolved.serviceName.orEmpty().ifEmpty { hostAddr }
                            mainHandler.post { onFound(url, label) }
                        }
                    })
                } catch (_: Exception) {
                }
            }
        }
        discoveryListener = listener
        try {
            mgr.discoverServices("_home-assistant._tcp.", NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (e: Exception) {
            Log.w(TAG, "mDNS discover failed", e)
            stopMdnsDiscovery()
        }
    }

    private fun stopMdnsDiscovery() {
        val listener = discoveryListener
        discoveryListener = null
        if (listener != null) {
            try {
                nsdManager?.stopServiceDiscovery(listener)
            } catch (_: Exception) {
            }
        }
        try {
            if (multicastLock?.isHeld == true) multicastLock?.release()
        } catch (_: Exception) {
        }
        multicastLock = null
    }

    private fun stopPairingPoll() {
        pairPollRunnable?.let { mainHandler.removeCallbacks(it) }
        pairPollRunnable = null
        activePairingId++
    }

    private fun startTvPairing(haUrl: String, areaHint: String = "") {
        stopMdnsDiscovery()
        stopPairingPoll()
        settingsDialog?.dismiss()
        pairingDialog?.dismiss()
        val pairId = ++activePairingId

        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(48, 32, 48, 24)
        }
        val statusView = TextView(this).apply {
            text = "Запрос одноразового кода у Home Assistant..."
            textSize = 16f
            gravity = Gravity.CENTER
            setPadding(0, 0, 0, 16)
        }
        val codeView = TextView(this).apply {
            text = "•••-•••"
            textSize = 36f
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#38BDF8"))
            setPadding(0, 8, 0, 16)
        }
        val hintView = TextView(this).apply {
            text = "В Home Assistant откройте:\nНастройки → Устройства и службы → Alice TV Control → Настроить → Подключённые экраны → Подтвердить код с ТВ"
            textSize = 13f
            gravity = Gravity.CENTER
        }
        wrap.addView(statusView)
        wrap.addView(codeView)
        wrap.addView(hintView)

        val scroll = ScrollView(this).apply { addView(wrap) }
        val dlg = AlertDialog.Builder(this)
            .setTitle("Привязка экрана ($haUrl)")
            .setView(scroll)
            .setNegativeButton("Отмена") { _, _ -> stopPairingPoll() }
            .create()
        dlg.setOnDismissListener { stopPairingPoll() }
        pairingDialog = dlg
        dlg.show()

        netExecutor.execute {
            try {
                val payload = JSONObject().apply {
                    put("device_name", Build.MODEL ?: "Android TV")
                    if (areaHint.isNotEmpty()) put("area_id", areaHint)
                }.toString()
                val conn = (URL("$haUrl/api/alice_tv_control/pair/start").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 5000
                    readTimeout = 5000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                }
                conn.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
                val status = conn.responseCode
                val body = (if (status in 200..299) conn.inputStream else conn.errorStream)
                    ?.bufferedReader()?.readText().orEmpty()
                conn.disconnect()
                if (status !in 200..299 || body.isEmpty()) {
                    mainHandler.post {
                        if (activePairingId == pairId) {
                            statusView.text = "Сервер отклонил запрос ($status). Проверьте URL HA."
                        }
                    }
                    return@execute
                }
                val json = JSONObject(body)
                val code = json.optString("code", "")
                val secret = json.optString("secret", "")
                mainHandler.post {
                    if (activePairingId != pairId) return@post
                    statusView.text = "Введите или подтвердите этот код в Home Assistant:"
                    codeView.text = code
                    schedulePairingPoll(pairId, haUrl, code, secret, areaHint, statusView)
                }
            } catch (e: Exception) {
                mainHandler.post {
                    if (activePairingId == pairId) {
                        statusView.text = "Ошибка связи: ${e.message}"
                    }
                }
            }
        }
    }

    private fun schedulePairingPoll(
        pairId: Int,
        haUrl: String,
        code: String,
        secret: String,
        areaHint: String,
        statusView: TextView,
    ) {
        val task = object : Runnable {
            override fun run() {
                if (activePairingId != pairId) return
                netExecutor.execute {
                    try {
                        val qCode = URLEncoder.encode(code, "UTF-8")
                        val qSec = URLEncoder.encode(secret, "UTF-8")
                        val conn = (URL("$haUrl/api/alice_tv_control/pair/status?code=$qCode&secret=$qSec").openConnection() as HttpURLConnection).apply {
                            requestMethod = "GET"
                            connectTimeout = 4000
                            readTimeout = 4000
                        }
                        val status = conn.responseCode
                        val body = (if (status in 200..299) conn.inputStream else conn.errorStream)
                            ?.bufferedReader()?.readText().orEmpty()
                        conn.disconnect()
                        if (status in 200..299 && body.isNotEmpty()) {
                            val res = JSONObject(body)
                            val st = res.optString("status", "")
                            if (st == "approved") {
                                val tok = res.optString("token", "")
                                val area = res.optString("area_id", "").ifEmpty { areaHint }
                                if (tok.isNotEmpty()) {
                                    mainHandler.post {
                                        if (activePairingId != pairId) return@post
                                        stopPairingPoll()
                                        pairingDialog?.dismiss()
                                        val ed = prefs().edit()
                                            .putString(KEY_HA_URL, haUrl)
                                            .putString(KEY_TOKEN, tok)
                                        if (area.isNotEmpty()) ed.putString(KEY_AREA, area)
                                        ed.apply()
                                        loadConfiguredPage(null, null)
                                    }
                                    return@execute
                                }
                            } else if (st == "expired" || st == "invalid") {
                                mainHandler.post {
                                    if (activePairingId == pairId) {
                                        stopPairingPoll()
                                        statusView.text = "Код истёк или отклонён."
                                    }
                                }
                                return@execute
                            }
                        }
                    } catch (_: Exception) {
                    }
                    if (activePairingId == pairId) {
                        mainHandler.postDelayed(this, 2000L)
                    }
                }
            }
        }
        pairPollRunnable = task
        mainHandler.postDelayed(task, 2000L)
    }

    private fun showSettingsDialog(firstRun: Boolean = false) {
        settingsDialog?.dismiss()
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 24, 40, 12)
        }
        if (firstRun) {
            val intro = TextView(this).apply {
                text = "Поиск Home Assistant в локальной сети (mDNS)... Выберите найденный сервер или укажите адрес вручную и нажмите «Привязать по коду»."
                textSize = 14f
                setPadding(0, 0, 0, 12)
            }
            wrap.addView(intro)
        }
        val discoveredBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, 8)
        }
        wrap.addView(discoveredBox)

        val haInput = EditText(this).apply {
            hint = "http://homeassistant.local:8123"
            setText(savedHaUrl())
            setSingleLine(true)
        }
        val areaInput = EditText(this).apply {
            hint = "ID комнаты (area_id, опционально)"
            setText(savedArea())
            setSingleLine(true)
        }
        val tokenInput = EditText(this).apply {
            hint = "Токен устройства (заполняется при привязке)"
            setText(savedToken())
            setSingleLine(true)
        }
        wrap.addView(haInput)
        wrap.addView(areaInput)
        wrap.addView(tokenInput)

        val seenUrls = HashSet<String>()
        startMdnsDiscovery { foundUrl, label ->
            if (!seenUrls.add(foundUrl)) return@startMdnsDiscovery
            if (haInput.text.isNullOrBlank()) haInput.setText(foundUrl)
            val btn = Button(this).apply {
                text = "Найден $label ($foundUrl) — Привязать"
                setOnClickListener {
                    startTvPairing(foundUrl, areaInput.text.toString().trim())
                }
            }
            discoveredBox.addView(btn)
        }

        val scroll = ScrollView(this).apply { addView(wrap) }
        val dlg = AlertDialog.Builder(this)
            .setTitle("Настройки Alice TV Камеры")
            .setView(scroll)
            .setPositiveButton("Сохранить") { _, _ ->
                val haUrlVal = normalizeHaUrl(haInput.text.toString())
                prefs().edit()
                    .putString(KEY_HA_URL, haUrlVal)
                    .putString(KEY_AREA, areaInput.text.toString().trim())
                    .putString(KEY_TOKEN, tokenInput.text.toString().trim())
                    .apply()
                loadConfiguredPage(null, null)
            }
            .setNeutralButton("Привязать по коду") { _, _ ->
                val targetUrl = normalizeHaUrl(haInput.text.toString())
                if (targetUrl.isNotEmpty()) {
                    startTvPairing(targetUrl, areaInput.text.toString().trim())
                }
            }
            .setNegativeButton("Отмена", null)
            .create()
        dlg.setOnDismissListener { stopMdnsDiscovery() }
        settingsDialog = dlg
        dlg.show()
    }

    override fun onDestroy() {
        stopMdnsDiscovery()
        stopPairingPoll()
        settingsDialog?.dismiss()
        pairingDialog?.dismiss()
        netExecutor.shutdownNow()
        super.onDestroy()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (
            settingsDialog?.isShowing == true
            || pairingDialog?.isShowing == true
            || errorOverlay.visibility == View.VISIBLE
        ) {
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
            val isRepeat = event.action == KeyEvent.ACTION_DOWN && event.repeatCount > 0
            webView.evaluateJavascript(
                "window.__onTvKey && window.__onTvKey('$mapped', '$actionStr', $isRepeat);",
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
        KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
        KeyEvent.KEYCODE_MEDIA_PLAY,
        KeyEvent.KEYCODE_MEDIA_PAUSE -> "MediaPlayPause"
        KeyEvent.KEYCODE_PROG_YELLOW -> "ColorF2Yellow"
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
        fun isTelevision(): Boolean = isTelevisionDevice()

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
