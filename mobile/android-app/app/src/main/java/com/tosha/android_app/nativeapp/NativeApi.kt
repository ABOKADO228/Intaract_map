package com.tosha.android_app.nativeapp

import org.json.JSONTokener
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.util.Base64

internal fun normalizeServer(value: String): String {
    val text = value.trim().trimEnd('/')
    val uri = URI(text)
    require(uri.scheme in listOf("http", "https") && !uri.host.isNullOrBlank() && uri.userInfo == null && uri.query == null && uri.fragment == null) { "Укажите HTTP/HTTPS-адрес сервера без пароля и параметров" }
    return text
}

internal class NativeApi(server: String, password: String) {
    private val base = normalizeServer(server)
    private val credentials: String
    init {
        require(password.isNotBlank() && password.toByteArray().size <= 4096 && password.none { it.code < 32 || it.code == 127 }) { "Укажите корректный пароль сервера" }
        credentials = "Basic " + Base64.getEncoder().encodeToString("map:${password.trim()}".toByteArray(Charsets.UTF_8))
    }
    fun request(path: String, body: JSONObject? = null): Any {
        if (!body?.optString("api_key").isNullOrBlank()) {
            val uri = URI(base)
            require(uri.scheme == "https" || uri.host in listOf("localhost", "127.0.0.1", "::1", "[::1]", "10.0.2.2")) { "Для передачи API-ключа нужен HTTPS" }
        }
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 8000; c.readTimeout = if (path == "/health") 10000 else 180000
        c.setRequestProperty("Authorization", credentials)
        c.setRequestProperty("User-Agent", "IntaractMap/2.0 (+https://github.com/ABOKADO228/Intaract_map)")
        c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        try {
            if (body != null) { c.requestMethod = "POST"; c.doOutput = true; c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) } }
            val status = c.responseCode
            if (status == 401) error("Неверный пароль сервера")
            require(status !in 300..399) { "Сервер перенаправляет запрос. Укажите конечный HTTPS-адрес." }
            val data = (if (status in 200..299) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: "{}"
            if (status !in 200..299) error(runCatching { JSONObject(data).optString("error") }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Сервер: HTTP $status")
            return JSONTokener(data).nextValue()
        } catch (e: java.net.SocketTimeoutException) { error("Превышено время ожидания сервера") }
        catch (e: java.io.IOException) { error("Сервер недоступен. Проверьте адрес, сеть и HTTPS-сертификат.") }
        finally { c.disconnect() }
    }
}
