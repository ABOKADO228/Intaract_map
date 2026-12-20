package com.tosha.android_app.nativeapp

import android.app.Application
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Base64
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant

internal data class NativeState(
    val ready: Boolean = false,
    val settings: JSONObject = JSONObject(), val connection: JSONObject = JSONObject(),
    val document: JSONObject = PointDocument.empty(), val mapDraft: JSONObject = JSONObject(),
    val aiDraft: JSONObject = JSONObject(), val history: JSONObject = JSONObject(),
    val areas: List<JSONObject> = emptyList(), val online: Boolean = false,
    val busy: Boolean = false, val syncing: Boolean = false, val message: String = "",
    val importPlan: JSONObject? = null, val answer: String = "",
    val focus: List<Double>? = null,
    val syncError: String = "",
)

internal class NativeViewModel @JvmOverloads constructor(app: Application, val db: NativeDatabase = NativeDatabase(app)) : AndroidViewModel(app) {
    val repo = NativeRepository(app, db)
    private val mutable = MutableStateFlow(NativeState())
    val state = mutable.asStateFlow()
    private var syncJob: Job? = null
    private var credentials = JSONObject()
    private var connection = JSONObject()
    private var ai = JSONObject()
    private var loaded = false
    private var started = false
    private var attachmentPayload: JSONArray? = null
    var centerLat = 59.93; var centerLng = 30.34; var zoom = 12.0
    var bounds = JSONArray().put(59.90).put(30.30).put(59.96).put(30.38)
    val server get() = credentials.optString("serverUrl")

    fun start(retry: Boolean = false) {
        if (started && !retry) return
        started = true
        mutable.value = mutable.value.copy(busy = true, message = "Переносим локальные данные. Исходная копия сохранится.")
        LegacyMigration(getApplication(), db).start { error ->
            if (error != null) mutable.value = mutable.value.copy(busy = false, message = error)
            else initialize()
        }
    }

    fun initialize() = operation {
        credentials = repo.settings()
        connection = repo.draft(CONNECTION_DRAFT).takeIf { it.length() > 0 } ?: credentials.copyJson()
        if (!connection.optBoolean("rememberKeys")) connection.put("serverToken", "")
        withContext(Dispatchers.IO) { loadServer() }
        loaded = true
        publish { it.copy(ready = true, message = "") }
        sync()
        viewModelScope.launch { while (true) { delay(15000); sync() } }
    }
    private fun loadServer() {
        repo.points(server)
        ai = repo.draft(aiKey(server))
        if (!ai.optBoolean("rememberApiKey")) ai.put("apiKey", "")
        val view = db.json("map.offline.points.v1:$server:view")
        view.optJSONArray("center")?.let { centerLat = it.getDouble(0); centerLng = it.getDouble(1) }
        zoom = view.optDouble("zoom", 12.0).coerceIn(0.0, 18.0)
        repo.materializeAreas(server)
    }
    private fun publish(transform: (NativeState) -> NativeState = { it }) {
        mutable.value = transform(mutable.value.copy(settings = credentials.copyJson(), connection = connection.copyJson(),
            document = repo.points(server), mapDraft = repo.draft(mapKey(server)), aiDraft = ai.copyJson(),
            history = repo.history(), areas = repo.areas(server)))
    }
    fun notice(text: String) { mutable.value = mutable.value.copy(message = text) }
    private fun operation(task: suspend () -> Unit) {
        viewModelScope.launch {
            mutable.value = mutable.value.copy(busy = true)
            try { task() } catch (e: Exception) { notice(e.message ?: "Операция не выполнена. Данные сохранены.") }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }
    fun updateConnection(field: String, value: Any) {
        try {
            val next = connection.copyJson().put(field, value)
            val persisted = next.copyJson().put("serverToken", if (next.optBoolean("rememberKeys")) next.optString("serverToken") else "")
            repo.saveDraft(CONNECTION_DRAFT, persisted)
            if (field == "rememberKeys" && value == false) {
                val settings = repo.settings().put("rememberKeys", false).put("serverToken", "")
                db.put(SETTINGS, settings.toString())
                credentials.put("rememberKeys", false)
            }
            connection = next; publish()
        } catch (e: Exception) { notice("Поля не сохранены: ${e.message}") }
    }
    fun applyConnection(onDone: () -> Unit) = operation {
        val next = connection.copyJson().put("serverUrl", normalizeServer(connection.optString("serverUrl")))
        NativeApi(next.getString("serverUrl"), next.optString("serverToken"))
        val persisted = next.copyJson().put("serverToken", if (next.optBoolean("rememberKeys")) next.optString("serverToken") else "")
        db.put(SETTINGS, persisted.toString())
        credentials = next; connection = next.copyJson()
        withContext(Dispatchers.IO) { loadServer() }
        publish { it.copy(online = false, importPlan = null, answer = "") }
        attachmentPayload = null
        onDone(); sync()
    }
    fun checkConnection() = operation {
        withContext(Dispatchers.IO) { NativeApi(connection.optString("serverUrl"), connection.optString("serverToken")).request("/health") }
        notice("Подключение работает")
    }
    fun sync() {
        if (!loaded || syncJob?.isActive == true || server.isBlank() || credentials.optString("serverToken").isBlank()) return
        val address = server; val password = credentials.optString("serverToken")
        syncJob = viewModelScope.launch {
            mutable.value = mutable.value.copy(syncing = true)
            try {
                withContext(Dispatchers.IO) { repo.sync(address, password) }
                if (server == address) publish { it.copy(online = true, syncError = "") }
            } catch (e: Exception) {
                if (server == address) publish {
                    val error = e.message ?: "Нет связи"
                    it.copy(online = false, syncError = error, message = if (it.syncError != error) error else it.message)
                }
            } finally { mutable.value = mutable.value.copy(syncing = false) }
        }
    }
    fun updateMap(patch: JSONObject) {
        try { val next = repo.draft(mapKey(server)); patch.items().forEach { next.put(it.first, it.second) }; repo.saveDraft(mapKey(server), next); publish() }
        catch (e: Exception) { notice("Черновик не сохранён: ${e.message}") }
    }
    fun openPoint(point: JSONObject? = null) {
        val p = point?.copyJson() ?: JSONObject().put("lat", centerLat).put("lng", centerLng).put("name", "").put("deep", "").put("comments", "").put("color", "#4361ee")
        updateMap(JSONObject().put("point", p).put("base", point ?: JSONObject.NULL).put("editorOpen", true))
    }
    fun pointField(field: String, value: String) {
        val p = repo.draft(mapKey(server)).getJSONObject("point").put(field, value)
        updateMap(JSONObject().put("point", p))
    }
    fun savePoint(onDone: () -> Unit) = operation {
        val d = repo.draft(mapKey(server)); val p = d.getJSONObject("point").copyJson()
        for (field in listOf("lat", "lng")) p.put(field, p.get(field).toString().replace(',', '.').toDoubleOrNull() ?: error("Укажите числовые координаты"))
        val id = p.optString("id").takeIf { it.isNotBlank() } ?: newId(); p.put("id", id)
        repo.change(server, p, d.nullableObject("base"), id)
        updateMap(JSONObject().put("point", JSONObject.NULL).put("base", JSONObject.NULL).put("editorOpen", false))
        onDone(); notice("Точка сохранена на устройстве"); sync()
    }
    fun deletePoint(onDone: () -> Unit) = operation {
        val d = repo.draft(mapKey(server)); val p = d.getJSONObject("point")
        repo.change(server, null, d.nullableObject("base"), p.getString("id"))
        updateMap(JSONObject().put("point", JSONObject.NULL).put("base", JSONObject.NULL).put("editorOpen", false))
        onDone(); sync()
    }
    fun resolve(id: String, local: Boolean) = operation { db.mutate(pointKey(server)) { PointDocument.resolve(it, id, local) }; publish(); sync() }
    fun updateAi(field: String, value: Any) {
        try {
            val next = ai.copyJson().put(field, value)
            repo.saveDraft(aiKey(server), next.copyJson().put("apiKey", if (next.optBoolean("rememberApiKey")) next.optString("apiKey") else ""))
            ai = next; publish()
        } catch (e: Exception) { notice("Настройки ИИ не сохранены: ${e.message}") }
    }
    fun selectSession(id: String) { updateAi("sessionId", id); updateAi("prompt", ""); mutable.value = mutable.value.copy(importPlan = null, answer = ""); attachmentPayload = null }
    fun deleteSession(id: String?) = operation {
        val h = repo.history()
        h.put("sessions", JSONArray(h.getJSONArray("sessions").objects().filter { id != null && it.getString("id") != id }))
        db.put(HISTORY, h.toString())
        if (id == null || ai.optString("sessionId") == id) selectSession("")
        publish()
    }
    private fun api() = NativeApi(server, credentials.optString("serverToken"))
    fun ask() = operation {
        val address = server
        val prompt = ai.optString("prompt").trim()
        require(prompt.isNotEmpty() || attachmentPayload != null) { "Введите сообщение или выберите файлы" }
        val key = ai.optString("apiKey").trim()
        require(key.isBlank() || ai.optString("model").isNotBlank()) { "Укажите модель ИИ" }
        val body = JSONObject().put("prompt", prompt).put("mode", ai.optString("mode", "analyze"))
        if (key.isNotBlank()) body.put("api_key", key).put("model", ai.optString("model"))
        val history = repo.history()
        val session = history.getJSONArray("sessions").objects().find { it.optString("id") == ai.optString("sessionId") }
        val messages = session?.optJSONArray("messages")?.objects().orEmpty().takeLast(20)
        var bytes = 0
        val context = messages.asReversed().mapNotNull { m ->
            val text = if (m.optString("role") == "assistant" && (m.optJSONArray("points")?.length() ?: 0) > 0) {
                JSONObject().put("answer", m.optString("content")).put("points", m.getJSONArray("points"))
                    .put("applied", m.optBoolean("applied")).put("dismissed", m.optBoolean("dismissed")).toString()
            } else m.optString("content")
            bytes += text.toByteArray().size
            if (bytes <= 48000) JSONObject().put("role", m.getString("role")).put("content", text) else null
        }.asReversed()
        body.put("history", JSONArray(context))
        val result = withContext(Dispatchers.IO) {
            repo.sync(address, credentials.optString("serverToken"))
            require(repo.points(address).getJSONObject("pending").length() == 0) { "Сначала завершите синхронизацию и разрешите конфликты" }
            if (attachmentPayload != null) api().request("/ai/import/preview", body.put("files", attachmentPayload)) as JSONObject
            else api().request("/ai/chat", body) as JSONObject
        }
        if (address != server) return@operation
        if (attachmentPayload != null) {
            db.put("native.import:$server", result.toString())
            mutable.value = mutable.value.copy(importPlan = result, answer = "Проверьте строки перед импортом")
        } else {
            val now = Instant.now().toString()
            val s = session?.copyJson() ?: JSONObject().put("id", newId()).put("title", prompt.take(60)).put("created_at", now).put("messages", JSONArray())
            s.put("updated_at", now)
            s.getJSONArray("messages").put(JSONObject().put("role", "user").put("content", prompt).put("mode", body.get("mode")))
                .put(JSONObject().put("role", "assistant").put("content", result.optString("answer")).put("points", result.optJSONArray("points") ?: JSONArray()).put("applied", false).put("demo", result.optBoolean("demo")))
            history.put("sessions", JSONArray(history.getJSONArray("sessions").objects().filter { it.getString("id") != s.getString("id") } + s))
            db.put(HISTORY, history.toString()); updateAi("sessionId", s.getString("id")); updateAi("prompt", "")
            publish { it.copy(online = true, answer = "") }
        }
    }
    fun applyProposals() = operation {
        val h = repo.history(); val s = h.getJSONArray("sessions").objects().find { it.optString("id") == ai.optString("sessionId") } ?: return@operation
        val message = s.getJSONArray("messages").objects().lastOrNull() ?: return@operation
        require(!message.optBoolean("applied") && !message.optBoolean("dismissed"))
        val added = repo.importPoints(server, message.optJSONArray("points") ?: JSONArray())
        message.put("applied", true); db.put(HISTORY, h.toString()); publish(); notice("Сохранено точек: ${added.length()}"); sync()
    }
    fun discardProposals() = operation {
        val h = repo.history(); val s = h.getJSONArray("sessions").objects().find { it.optString("id") == ai.optString("sessionId") }
        s?.getJSONArray("messages")?.objects()?.lastOrNull()?.put("dismissed", true)
        db.put(HISTORY, h.toString()); publish()
    }
    fun chooseFiles(uris: List<Uri>) = operation {
        require(uris.size in 1..100) { "Выберите до 100 файлов" }
        attachmentPayload = withContext(Dispatchers.IO) {
            var total = 0
            JSONArray(uris.map { uri ->
                val resolver = getApplication<Application>().contentResolver
                val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "file"
                val bytes = resolver.openInputStream(uri)?.use { input ->
                    val result = java.io.ByteArrayOutputStream(); val buffer = ByteArray(8192)
                    while (true) { val n = input.read(buffer); if (n < 0) break; total += n; require(total <= 24 * 1048576) { "Файлы больше 24 МиБ" }; result.write(buffer, 0, n) }; result.toByteArray()
                } ?: error("Не удалось прочитать файл")
                JSONObject().put("name", name).put("data", Base64.encodeToString(bytes, Base64.NO_WRAP))
            })
        }
        notice("Прикреплено файлов: ${uris.size}")
    }
    fun updateImport(plan: JSONObject) { try { db.put("native.import:$server", plan.toString()); mutable.value = mutable.value.copy(importPlan = plan) } catch (e: Exception) { notice("Правки не сохранены: ${e.message}") } }
    fun restoreImport() { db.text("native.import:$server")?.let { mutable.value = mutable.value.copy(importPlan = JSONObject(it)) } }
    fun cancelImport() { db.delete("native.import:$server"); attachmentPayload = null; mutable.value = mutable.value.copy(importPlan = null) }
    fun reviewImport() = operation {
        val plan = mutable.value.importPlan ?: return@operation
        val next = withContext(Dispatchers.IO) { api().request("/ai/import/review", plan) as JSONObject }; updateImport(next)
    }
    fun applyImport() = operation {
        val plan = mutable.value.importPlan ?: return@operation
        val result = withContext(Dispatchers.IO) { api().request("/ai/import/apply", plan) as JSONObject }
        cancelImport(); notice("Создано: ${result.optInt("created")}, обновлено: ${result.optInt("updated")}, прикреплено: ${result.optInt("attached")}"); sync()
    }
    fun downloadArea() = operation {
        val address = server; val name = repo.draft(mapKey(server)).optString("areaName", "Моя область"); val b = JSONArray(bounds.toString())
        withContext(Dispatchers.IO) { repo.downloadArea(address, credentials.optString("serverToken"), name, b) }
        publish(); notice("Участок сохранён для работы без связи")
    }
    fun removeArea(id: String) = operation { withContext(Dispatchers.IO) { repo.removeArea(id) }; publish() }
    fun focusArea(area: JSONObject) {
        val b = area.getJSONArray("bounds")
        mutable.value = mutable.value.copy(focus = listOf((b.getDouble(0) + b.getDouble(2)) / 2, (b.getDouble(1) + b.getDouble(3)) / 2, 13.0))
    }
    fun clearMapCache() {
        org.maplibre.android.offline.OfflineManager.getInstance(getApplication()).clearAmbientCache(object : org.maplibre.android.offline.OfflineManager.FileSourceCallback {
            override fun onSuccess() { notice("Временный кэш очищен. Скачанные участки и точки сохранены.") }
            override fun onError(message: String) { notice("Не удалось очистить кэш: $message") }
        })
    }
    fun saveCamera(lat: Double, lng: Double, z: Double, b: JSONArray) {
        centerLat = lat; centerLng = lng; zoom = z; bounds = b
        runCatching { db.put("map.offline.points.v1:$server:view", JSONObject().put("center", JSONArray().put(lat).put(lng)).put("zoom", z).toString()) }
    }
}
