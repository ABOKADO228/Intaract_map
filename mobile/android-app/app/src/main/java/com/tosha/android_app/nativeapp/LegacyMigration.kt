package com.tosha.android_app.nativeapp

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.util.Base64
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors

/** WebView exists only during this import; it is never used to display the application. */
@SuppressLint("SetJavaScriptEnabled", "JavascriptInterface")
internal class LegacyMigration(private val context: Context, private val db: NativeDatabase, recoveryDir: File = context.filesDir) {
    private var web: WebView? = null
    private var stream: FileOutputStream? = null
    private var bytes = 0L
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val snapshot = File(recoveryDir, "legacy-webview-recovery.ndjson")
    private val staging = File(recoveryDir, "legacy-webview-recovery.partial")
    private var finished = false

    fun start(done: (String?) -> Unit) {
        staging.parentFile?.mkdirs()
        if (db.text("native.migrated") != null) { done(null); worker.shutdown(); return }
        fun complete(error: String?) { main.post {
            if (!finished) {
                finished = true; stream?.close(); stream = null
                web?.removeJavascriptInterface("Migration"); web?.destroy(); web = null
                worker.shutdown(); done(error)
            }
        } }
        if (!File(context.applicationInfo.dataDir, "app_webview").exists()) {
            worker.execute { runCatching { staging.writeText(""); db.importLegacy(staging) }.fold({ complete(null) }, { complete(it.message) }) }
            return
        }
        val bridge = object {
            @JavascriptInterface fun begin() { stream = FileOutputStream(staging); bytes = 0 }
            @JavascriptInterface fun write(chunk: String) {
                val data = Base64.decode(chunk, Base64.NO_WRAP)
                bytes += data.size
                check(bytes <= 1024L * 1024 * 1024) { "Слишком большой объём переноса" }
                checkNotNull(stream).write(data)
            }
            @JavascriptInterface fun failed(message: String) { complete("Перенос не завершён: $message. Исходные данные сохранены.") }
            @JavascriptInterface fun finish() {
                stream?.fd?.sync(); stream?.close(); stream = null
                worker.execute {
                    runCatching {
                        // Keep a full recovery snapshot before committing any native records.
                        check(staging.renameTo(snapshot)) { "Не удалось сохранить резервную копию" }
                        db.importLegacy(snapshot)
                    }.fold({ complete(null) }, { complete("Перенос не завершён: ${it.message}. Исходные данные сохранены.") })
                }
            }
        }
        web = WebView(context).apply {
            settings.javaScriptEnabled = true; settings.domStorageEnabled = true
            settings.allowFileAccess = false; settings.allowContentAccess = false
            settings.blockNetworkLoads = true
            addJavascriptInterface(bridge, "Migration")
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                    return if (request.url.toString() == "file:///android_asset/native-migration.html") null
                    else WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(), "".byteInputStream())
                }
                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: android.webkit.WebResourceError) {
                    if (request.isForMainFrame) complete("Не удалось прочитать прежние данные. Они не удалены.")
                }
            }
            loadUrl("file:///android_asset/native-migration.html")
        }
        main.postDelayed({ if (!finished) complete("Перенос занимает слишком много времени. Перезапустите приложение; исходные данные сохранены.") }, 180000)
    }
}
