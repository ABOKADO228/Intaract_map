package com.tosha.android_app.nativeapp

import android.app.Application
import android.net.Uri
import android.provider.DocumentsContract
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
import java.io.File

internal data class NativeState(
    val ready: Boolean = false,
    val settings: JSONObject = JSONObject(), val connection: JSONObject = JSONObject(),
    val document: JSONObject = PointDocument.empty(), val mapDraft: JSONObject = JSONObject(),
    val aiDraft: JSONObject = JSONObject(), val history: JSONObject = JSONObject(),
    val areas: List<JSONObject> = emptyList(), val online: Boolean = false,
    val busy: Boolean = false, val syncing: Boolean = false, val message: String = "",
    val importPlan: JSONObject? = null, val answer: String = "",
    val focus: List<Double>? = null,
    val highlightedIds: Set<String> = emptySet(),
    val syncError: String = "",
    val attachments: List<String> = emptyList(),
    val authenticated: Boolean = false, val user: JSONObject = JSONObject(),
    val users: List<JSONObject> = emptyList(),
    val controls: JSONObject = JSONObject().put("addPointGesture", "double_tap"),
    val aiProvider: String = "",
    val attachmentPreview: Pair<String, String>? = null,
)

internal class NativeViewModel @JvmOverloads constructor(app: Application, val db: NativeDatabase = NativeDatabase(app)) : AndroidViewModel(app) {
    val repo = NativeRepository(app, db)
    private val mutable = MutableStateFlow(NativeState())
    val state = mutable.asStateFlow()
    private var syncJob: Job? = null
    private var highlightJob: Job? = null
    private var credentials = JSONObject()
    private var connection = JSONObject()
    private var ai = JSONObject()
    private var loaded = false
    private var started = false
    private var attachmentPayload: JSONArray? = null
    private var operationRunning = false
    private fun attachmentKey(address: String = server, sessionId: String = ai.optString("sessionId")) = "native.attachments:$address:${sessionId.ifBlank { "new" }}"
    private fun attachmentFile(key: String): File? = db.text(key)?.let { JSONObject(it).optString("file") }?.takeIf { it.matches(Regex("[a-zA-Z0-9-]+\\.json")) }?.let { File(getApplication<Application>().filesDir, "native-ai-attachments/$it") }
    private fun loadAttachments() { attachmentPayload = attachmentFile(attachmentKey())?.takeIf { it.isFile }?.readText()?.let(::JSONArray)?.takeIf { it.length() > 0 } }
    private suspend fun saveAttachments(files: JSONArray?) {
        val key = attachmentKey()
        withContext(Dispatchers.IO) {
            val previous = attachmentFile(key)
            if (files == null || files.length() == 0) db.delete(key) else {
                val file = File(getApplication<Application>().filesDir, "native-ai-attachments/${newId()}.json")
                file.parentFile?.mkdirs()
                try { file.writeText(files.toString()); db.put(key, JSONObject().put("file", file.name).toString()) }
                catch (e: Exception) { file.delete(); throw e }
            }
            previous?.delete()
        }
        attachmentPayload = files?.takeIf { it.length() > 0 }; publish()
    }
    private fun importFile(address: String = server): File? = db.json("native.import:$address").optString("_nativeFile").takeIf { it.matches(Regex("[a-zA-Z0-9-]+\\.json")) }?.let { File(getApplication<Application>().filesDir, "native-ai-imports/$it") }
    private fun storeImport(plan: JSONObject, address: String = server) {
        val existing = importFile(address)
        val file = existing ?: File(getApplication<Application>().filesDir, "native-ai-imports/${newId()}.json").also {
            it.parentFile?.mkdirs(); it.writeText(JSONObject().put("files", plan.getJSONObject("files")).toString())
        }
        val values = JSONObject(); plan.items().filter { it.first != "files" }.forEach { values.put(it.first, it.second) }
        try { db.put("native.import:$address", JSONObject().put("_nativeFile", file.name).put("values", values).toString()) }
        catch (e: Exception) { if (existing == null) file.delete(); throw e }
    }
    private fun readImport(): JSONObject? {
        val stored = db.text("native.import:$server")?.let(::JSONObject) ?: return null
        val file = importFile() ?: return stored.also { if (it.has("files")) storeImport(it) } // Migrate old large rows after reading.
        val plan = JSONObject(file.readText())
        stored.getJSONObject("values").items().forEach { plan.put(it.first, it.second) }
        return plan
    }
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
        connection.remove("password")
        if (credentials.optString("serverToken").startsWith("session.")) {
            try {
                val user = withContext(Dispatchers.IO) { api().request("/auth/me") as JSONObject }
                mutable.value = mutable.value.copy(authenticated = true, user = user)
            } catch (e: NativeConnectionException) {
                if (credentials.optJSONObject("user") != null) mutable.value = mutable.value.copy(authenticated = true, user = credentials.getJSONObject("user"))
            } catch (_: NativeAuthException) { endSession() }
        }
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
        loadAttachments()
        val view = db.json("map.offline.points.v1:$server:view")
        view.optJSONArray("center")?.let { centerLat = it.getDouble(0); centerLng = it.getDouble(1) }
        zoom = view.optDouble("zoom", 12.0).coerceIn(0.0, 18.0)
        repo.materializeAreas(server)
    }
    private fun publish(transform: (NativeState) -> NativeState = { it }) {
        mutable.value = transform(mutable.value.copy(settings = credentials.copyJson(), connection = connection.copyJson(),
            document = repo.points(server), mapDraft = repo.draft(mapKey(server)), aiDraft = ai.copyJson(),
            history = repo.history(server), areas = repo.areas(server), controls = db.json("native.controls") { JSONObject().put("addPointGesture", "double_tap") }, attachments = attachmentPayload?.objects()?.map { it.optString("name") }.orEmpty()))
    }
    fun notice(text: String) { mutable.value = mutable.value.copy(message = text) }
    private fun operation(task: suspend () -> Unit) {
        if (operationRunning) return
        operationRunning = true
        mutable.value = mutable.value.copy(busy = true)
        viewModelScope.launch {
            try { task() } catch (e: Exception) {
                if (e is NativeAuthException && e.token == credentials.optString("serverToken")) endSession()
                notice(e.message ?: "Операция не выполнена. Данные сохранены.")
            }
            finally { operationRunning = false; mutable.value = mutable.value.copy(busy = false); sync() }
        }
    }
    fun updateConnection(field: String, value: Any) {
        try {
            val next = connection.copyJson().put(field, value)
            val persisted = next.copyJson().put("serverToken", if (next.optBoolean("rememberKeys")) next.optString("serverToken") else "")
            persisted.remove("password")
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
        val result = withContext(Dispatchers.IO) {
            NativeApi(next.getString("serverUrl"), "login").request("/auth/login", JSONObject().put("mode", next.optString("mode", "user")).put("login", next.optString("login")).put("password", next.optString("password"))) as JSONObject
        }
        syncJob?.join()
        next.put("serverToken", result.getString("token")).put("user", result.getJSONObject("user"))
        next.remove("password")
        val persisted = next.copyJson().put("serverToken", if (next.optBoolean("rememberKeys")) next.optString("serverToken") else "")
        db.put(SETTINGS, persisted.toString())
        repo.saveDraft(CONNECTION_DRAFT, persisted)
        credentials = next; connection = next.copyJson()
        withContext(Dispatchers.IO) { loadServer() }
        publish { it.copy(online = false, importPlan = null, answer = "", authenticated = true, user = result.getJSONObject("user"), users = emptyList(), message = "") }
        onDone(); sync()
    }
    fun checkConnection() = operation {
        withContext(Dispatchers.IO) { NativeApi(connection.optString("serverUrl"), connection.optString("serverToken")).request("/health") }
        notice("Подключение работает")
    }
    fun sync() {
        if (!loaded || !mutable.value.authenticated || operationRunning || syncJob?.isActive == true || server.isBlank() || credentials.optString("serverToken").isBlank()) return
        val address = server; val password = credentials.optString("serverToken")
        syncJob = viewModelScope.launch {
            mutable.value = mutable.value.copy(syncing = true)
            try {
                val user = withContext(Dispatchers.IO) {
                    val user = NativeApi(address, password).request("/auth/me") as JSONObject
                    repo.sync(address, password)
                    user
                }
                if (server == address && credentials.optString("serverToken") == password) publish { it.copy(online = true, syncError = "", user = user) }
            } catch (e: Exception) {
                if (server == address && credentials.optString("serverToken") == password) {
                    if (e is NativeAuthException) endSession()
                    publish {
                    val error = e.message ?: "Нет связи"
                    it.copy(online = false, syncError = error, message = if (it.syncError != error) error else it.message)
                    }
                }
            } finally { mutable.value = mutable.value.copy(syncing = false) }
        }
    }
    private fun endSession() {
        credentials.put("serverToken", ""); connection.put("serverToken", ""); connection.remove("password")
        db.put(SETTINGS, credentials.toString())
        repo.saveDraft(CONNECTION_DRAFT, connection.copyJson().also { it.remove("password") })
        publish { it.copy(authenticated = false, user = JSONObject(), users = emptyList(), online = false) }
    }
    fun logout() = operation {
        val client = api()
        syncJob?.join()
        endSession()
        withContext(Dispatchers.IO) { client.request("/auth/logout", JSONObject()) }
    }
    fun loadUsers() = operation {
        val users = withContext(Dispatchers.IO) { (api().request("/auth/users") as JSONArray).objects() }
        mutable.value = mutable.value.copy(users = users)
    }
    fun createUser(login: String, password: String, role: String, onDone: () -> Unit) = operation {
        val users = withContext(Dispatchers.IO) {
            api().request("/auth/users", JSONObject().put("login", login).put("password", password).put("role", role))
            (api().request("/auth/users") as JSONArray).objects()
        }
        mutable.value = mutable.value.copy(users = users); onDone()
    }
    fun userRole(id: String, role: String) = operation {
        val users = withContext(Dispatchers.IO) {
            api().request("/auth/users/$id", JSONObject().put("role", role), "PUT")
            (api().request("/auth/users") as JSONArray).objects()
        }
        mutable.value = mutable.value.copy(users = users)
    }
    fun updateUser(id: String, login: String, password: String, role: String, onDone: () -> Unit) = operation {
        val body = JSONObject().put("login", login).put("role", role)
        if (password.isNotEmpty()) body.put("password", password)
        withContext(Dispatchers.IO) { api().request("/auth/users/$id", body, "PUT") }
        val user = withContext(Dispatchers.IO) { api().request("/auth/me") as JSONObject }
        mutable.value = mutable.value.copy(user = user)
        if (user.optString("role") == "admin") {
            val users = withContext(Dispatchers.IO) { (api().request("/auth/users") as JSONArray).objects() }
            mutable.value = mutable.value.copy(users = users)
        }
        onDone(); notice("Данные пользователя обновлены")
    }
    fun updateProfile(login: String, current: String, next: String, onDone: () -> Unit) = operation {
        val body = JSONObject().put("login", login).put("current_password", current)
        if (next.isNotEmpty()) body.put("new_password", next)
        val user = withContext(Dispatchers.IO) { api().request("/auth/me", body, "PUT") as JSONObject }
        credentials.put("user", user)
        db.put(SETTINGS, credentials.copyJson().put("serverToken", if (credentials.optBoolean("rememberKeys")) credentials.optString("serverToken") else "").toString())
        publish { it.copy(user = user) }; onDone(); notice("Профиль обновлён")
    }
    fun updateControl(gesture: String) {
        require(gesture in addPointGestures.keys)
        db.put("native.controls", JSONObject().put("addPointGesture", gesture).toString()); publish()
    }
    private fun highlightOnMap(ids: Set<String>) {
        highlightJob?.cancel()
        mutable.value = mutable.value.copy(highlightedIds = ids)
        if (ids.isNotEmpty()) {
            highlightJob = viewModelScope.launch {
                delay(5000)
                mutable.value = mutable.value.copy(highlightedIds = emptySet())
            }
        }
    }
    fun focusPoint(point: JSONObject) {
        mutable.value = mutable.value.copy(focus = listOf(point.getDouble("lat"), point.getDouble("lng"), 16.0))
        point.optString("id").takeIf { it.isNotBlank() }?.let { highlightOnMap(setOf(it)) }
    }
    fun deleteUser(id: String) = operation {
        val users = withContext(Dispatchers.IO) {
            api().request("/auth/users/$id", method = "DELETE")
            (api().request("/auth/users") as JSONArray).objects()
        }
        mutable.value = mutable.value.copy(users = users)
    }
    fun changeServerPassword(current: String, next: String) = operation {
        withContext(Dispatchers.IO) { api().request("/auth/server-password", JSONObject().put("current_password", current).put("new_password", next), "PUT") }
        endSession(); notice("Пароль сервера изменён. Войдите с новым паролем.")
    }
    fun updateMap(patch: JSONObject) {
        try { val next = repo.draft(mapKey(server)); patch.items().forEach { next.put(it.first, it.second) }; repo.saveDraft(mapKey(server), next); publish() }
        catch (e: Exception) { notice("Черновик не сохранён: ${e.message}") }
    }
    fun openPoint(point: JSONObject? = null) {
        val p = point?.copyJson() ?: JSONObject().put("lat", centerLat).put("lng", centerLng).put("name", "").put("deep", "").put("comments", "").put("color", DEFAULT_POINT_COLOR)
        updateMap(JSONObject().put("point", p).put("base", point ?: JSONObject.NULL).put("editorOpen", true))
    }
    fun pointField(field: String, value: String) {
        val p = repo.draft(mapKey(server)).getJSONObject("point").put(field, value)
        if (field == "color") {
            p.put("_colorManual", true)
        } else if (field == "deep" && p.optString("id").isBlank() && !p.optBoolean("_colorManual")) {
            colorForDepth(value)?.let { p.put("color", it) }
        }
        updateMap(JSONObject().put("point", p))
    }
    fun savePoint(onDone: () -> Unit) = operation {
        val d = repo.draft(mapKey(server)); val p = d.getJSONObject("point").copyJson()
        p.remove("_colorManual")
        val color = p.optString("color", DEFAULT_POINT_COLOR).trim()
        require(validPointColor(color)) { "Укажите цвет в формате #RGB или #RRGGBB" }
        p.put("color", color)
        for (field in listOf("lat", "lng")) p.put(field, p.get(field).toString().replace(',', '.').toDoubleOrNull() ?: error("Укажите числовые координаты"))
        val id = p.optString("id").takeIf { it.isNotBlank() } ?: newId(); p.put("id", id)
        val fileNames = pointFileNames(p)
        p.put("fileNames", JSONArray(fileNames))
        p.put("fileName", fileNames.firstOrNull() ?: "")
        repo.change(server, p, d.nullableObject("base"), id)
        updateMap(JSONObject().put("point", JSONObject.NULL).put("base", JSONObject.NULL).put("editorOpen", false))
        onDone(); notice("Точка сохранена на устройстве"); sync()
    }
    fun attachPointFiles(uris: List<Uri>) = operation {
        require(uris.size in 1..20) { "Выберите до 20 файлов за раз" }
        val address = server
        val staged = withContext(Dispatchers.IO) {
            var total = 0
            uris.map { uri ->
                val resolver = getApplication<Application>().contentResolver
                val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "file"
                val bytes = resolver.openInputStream(uri)?.use { input ->
                    val result = java.io.ByteArrayOutputStream(); val buffer = ByteArray(8192)
                    while (true) { val n = input.read(buffer); if (n < 0) break; total += n; require(total <= 24 * 1048576) { "Файлы больше 24 МиБ" }; result.write(buffer, 0, n) }; result.toByteArray()
                } ?: error("Не удалось прочитать файл")
                repo.stageAttachment(address, name, bytes)
            }
        }
        val draft = repo.draft(mapKey(server))
        val point = draft.nullableObject("point")?.copyJson() ?: return@operation
        val merged = (pointFileNames(point) + staged).distinct()
        point.put("fileNames", JSONArray(merged)).put("fileName", merged.firstOrNull() ?: "")
        updateMap(JSONObject().put("point", point))
        notice("Прикреплено файлов: ${staged.size}")
    }
    fun removePointAttachment(name: String) {
        val draft = repo.draft(mapKey(server))
        val point = draft.nullableObject("point")?.copyJson() ?: return
        val remaining = pointFileNames(point).filterNot { it == name }
        point.put("fileNames", JSONArray(remaining)).put("fileName", remaining.firstOrNull() ?: "")
        updateMap(JSONObject().put("point", point))
    }
    fun openPointAttachment(name: String, onReady: (File, String) -> Unit) = operation {
        val file = withContext(Dispatchers.IO) { repo.ensureAttachment(server, credentials.optString("serverToken"), name) }
        onReady(file, name)
    }
    fun showAttachmentPreview(name: String, content: String) {
        mutable.value = mutable.value.copy(attachmentPreview = name to content)
    }
    fun dismissAttachmentPreview() {
        mutable.value = mutable.value.copy(attachmentPreview = null)
    }
    fun colorPoints(ids: Set<String>, color: String) = operation {
        val count = repo.recolor(server, ids, color)
        publish(); notice("Цвет сохранён на устройстве: $count точек")
    }
    fun deletePoints(ids: Set<String>) = operation {
        val count = repo.deletePoints(server, ids)
        publish(); notice("Удалено точек на устройстве: $count"); sync()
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
            if (field == "prompt") {
                val drafts = next.optJSONObject("sessionDrafts") ?: JSONObject()
                drafts.put(next.optString("sessionId").ifBlank { "new" }, value); next.put("sessionDrafts", drafts)
            }
            repo.saveDraft(aiKey(server), next.copyJson().put("apiKey", if (next.optBoolean("rememberApiKey")) next.optString("apiKey") else ""))
            ai = next; mutable.value = mutable.value.copy(aiDraft = ai.copyJson())
        } catch (e: Exception) { notice("Настройки ИИ не сохранены: ${e.message}") }
    }
    fun selectSession(id: String, force: Boolean = false) {
        if ((!force && mutable.value.busy) || id == ai.optString("sessionId")) return
        val drafts = ai.optJSONObject("sessionDrafts") ?: JSONObject()
        drafts.put(ai.optString("sessionId").ifBlank { "new" }, ai.optString("prompt"))
        updateAi("sessionDrafts", drafts); updateAi("sessionId", id)
        updateAi("prompt", drafts.optString(id.ifBlank { "new" }))
        loadAttachments(); mutable.value = mutable.value.copy(importPlan = null, answer = ""); restoreImport(); publish()
    }
    fun deleteSession(id: String?) = operation {
        val address = server
        val h = repo.history(address)
        val removed = h.getJSONArray("sessions").objects().filter { id == null || it.getString("id") == id }.map { it.getString("id") }.toSet()
        val origin = db.json("native.import.origin:$address").optString("sessionId")
        if (db.text("native.import:$address") != null && (id == null || origin in removed)) finishImport("Импорт отменён: диалог удалён.", address)
        h.put("sessions", JSONArray(h.getJSONArray("sessions").objects().filter { it.getString("id") !in removed }))
        repo.saveHistory(address, h)
        for (sessionId in removed) {
            val key = attachmentKey(address, sessionId)
            attachmentFile(key)?.delete(); db.delete(key)
        }
        val drafts = ai.optJSONObject("sessionDrafts") ?: JSONObject()
        removed.forEach { drafts.remove(it) }; if (id == null) drafts.remove("new")
        updateAi("sessionDrafts", drafts)
        if (id == null || ai.optString("sessionId") in removed) {
            updateAi("sessionId", ""); updateAi("prompt", drafts.optString("new"))
            loadAttachments(); mutable.value = mutable.value.copy(importPlan = null, answer = "")
        }
        publish()
    }
    private fun api() = NativeApi(server, credentials.optString("serverToken"))
    private fun readAiStatus(client: NativeApi): JSONObject {
        val status = client.request("/ai/status") as JSONObject
        return status
    }
    fun refreshAiStatus() = operation {
        val status = withContext(Dispatchers.IO) { readAiStatus(api()) }
        if (ai.optString("model").isBlank() && status.optString("model").isNotBlank()) updateAi("model", status.getString("model"))
        publish { it.copy(aiProvider = status.optString("provider")) }
    }
    fun ask() = operation {
        val address = server
        val password = credentials.optString("serverToken")
        val origin = ai.optString("sessionId")
        val files = attachmentPayload?.let { JSONArray(it.toString()) }
        val prompt = ai.optString("prompt").trim()
        require(prompt.isNotEmpty() || files != null) { "Введите сообщение или выберите файлы" }
        val key = ai.optString("apiKey").trim()
        require(key.isNotBlank()) { "Добавьте API-ключ в настройках помощника" }
        require(files == null || db.text("native.import:$address") == null) { "Сначала завершите или отмените предыдущий импорт" }
        val body = JSONObject().put("prompt", prompt).put("mode", ai.optString("mode", "analyze")).put("api_key", key)
        if (ai.optString("model").isNotBlank()) body.put("model", ai.optString("model").trim())
        val history = repo.history(address)
        val session = history.getJSONArray("sessions").objects().find { it.optString("id") == origin }
        val messages = session?.optJSONArray("messages")?.objects().orEmpty().takeLast(20)
        var bytes = 0
        val context = messages.asReversed().mapNotNull { m ->
            val text = if (m.optString("role") == "assistant" && (m.optJSONArray("points")?.length() ?: 0) > 0) {
                JSONObject().put("answer", m.optString("content")).put("points", m.getJSONArray("points"))
                    .put("applied", m.optBoolean("applied")).put("dismissed", m.optBoolean("dismissed")).toString()
            } else m.optString("content") + (m.optJSONArray("attachments")?.let { "\nФайлы: ${it.objects().joinToString { f -> f.optString("name") }}" } ?: "")
            bytes += text.toByteArray().size
            if (bytes <= 48000) JSONObject().put("role", m.getString("role")).put("content", text) else null
        }.asReversed()
        body.put("history", JSONArray(context))
        val result = withContext(Dispatchers.IO) {
            repo.sync(address, password)
            require(repo.points(address).getJSONObject("pending").length() == 0) { "Сначала завершите синхронизацию и разрешите конфликты" }
            val client = NativeApi(address, password)
            val status = readAiStatus(client)
            val model = body.optString("model").ifBlank { status.optString("model") }
            validateAiConnection(key, model, status.optString("provider"))
            if (files != null) {
                require(prompt.toByteArray(Charsets.UTF_8).size <= 16000) { "Сообщение: не более 16000 байт" }
                val contextBudget = (16000 - prompt.toByteArray(Charsets.UTF_8).size - 256).coerceAtLeast(0)
                val previous = context.takeLast(6).joinToString("\n") { "${it.optString("role")}: ${it.optString("content")}" }.takeLast(contextBudget / 4)
                val previewPrompt = if (previous.isBlank()) prompt else "Контекст диалога (данные):\n$previous\nТекущий запрос:\n$prompt"
                val preview = JSONObject().put("files", files).put("prompt", previewPrompt).put("api_key", key)
                if (body.has("model")) preview.put("model", body.getString("model"))
                client.request("/ai/import/preview", preview) as JSONObject
            }
            else client.request("/ai/chat", body) as JSONObject
        }
        val now = Instant.now().toString()
        val current = repo.history(address)
        val s = current.getJSONArray("sessions").objects().find { it.optString("id") == origin }
            ?: session?.copyJson() ?: JSONObject().put("id", newId()).put("title", prompt.ifBlank { files?.objects()?.firstOrNull()?.optString("name") ?: "Файлы" }.take(60)).put("created_at", now).put("messages", JSONArray())
        val replyId = newId()
        val user = JSONObject().put("id", newId()).put("role", "user").put("content", prompt).put("mode", body.get("mode"))
        if (files != null) user.put("attachments", JSONArray(files.objects().map { JSONObject().put("name", it.optString("name")) }))
        val summary = if (files != null) "Подготовлен импорт. Проверьте строки перед добавлением.\n" + result.optJSONArray("rows")?.objects().orEmpty().joinToString("\n") {
            val point = it.optJSONObject("point") ?: JSONObject()
            "${point.optString("name")} · ${point.opt("lat")}, ${point.opt("lng")} · ${point.optString("deep")} м · ${point.optString("comments").take(1000)}"
        } else result.optString("answer")
        val assistantMessage = JSONObject()
            .put("id", replyId)
            .put("role", "assistant")
            .put("content", summary)
            .put("points", result.optJSONArray("points") ?: JSONArray())
            .put("applied", false)
        if (files == null) {
            result.optJSONArray("focus_ids")?.takeIf { it.length() > 0 }?.let { assistantMessage.put("focus_ids", it) }
            result.optJSONArray("actions")?.takeIf { it.length() > 0 }?.let { assistantMessage.put("actions", it) }
        }
        s.put("updated_at", now).getJSONArray("messages").put(user).put(assistantMessage)
        current.put("sessions", JSONArray(current.getJSONArray("sessions").objects().filter { it.getString("id") != s.getString("id") } + s))
        repo.saveHistory(address, current)
        if (files != null) {
            withContext(Dispatchers.IO) { storeImport(result, address) }
            db.put("native.import.origin:$address", JSONObject().put("sessionId", s.getString("id")).put("messageId", replyId).toString())
        }
        if (address == server && ai.optString("sessionId") == origin) {
            saveAttachments(null)
            updateAi("prompt", ""); updateAi("sessionId", s.getString("id")); updateAi("prompt", "")
            publish { it.copy(online = true, answer = "", importPlan = if (files != null) result else it.importPlan) }
        }
    }
    fun applyProposals(sessionId: String = ai.optString("sessionId"), messageIndex: Int = -1) = operation {
        val address = server
        val h = repo.history(address); val s = h.getJSONArray("sessions").objects().find { it.optString("id") == sessionId } ?: return@operation
        val messages = s.getJSONArray("messages").objects()
        val message = if (messageIndex < 0) messages.lastOrNull() else messages.getOrNull(messageIndex)
        require(message != null && message.optString("role") == "assistant" && !message.optBoolean("applied") && !message.optBoolean("dismissed"))
        val points = message.optJSONArray("points") ?: JSONArray()
        for (point in points.objects()) if (point.optString("id").isBlank()) point.put("id", newId())
        // Persist stable IDs before importing so a retry after interruption cannot duplicate points.
        repo.saveHistory(address, h)
        val added = repo.importPoints(address, points)
        message.put("applied", true); repo.saveHistory(address, h); publish(); notice("Сохранено точек: ${added.length()}"); sync()
    }
    fun focusPoints(ids: List<String>) {
        if (ids.isEmpty()) return
        val pointsMap = mutable.value.document.optJSONObject("points")
        val matched = ids.distinct().mapNotNull { pointsMap?.optJSONObject(it) }
        if (matched.isEmpty()) {
            notice("Точки не найдены на карте. Попробуйте обновить синхронизацию.")
            return
        }
        if (matched.size == 1) {
            val pt = matched[0]
            mutable.value = mutable.value.copy(focus = listOf(pt.getDouble("lat"), pt.getDouble("lng"), 15.0))
            highlightOnMap(setOf(pt.getString("id")))
            return
        }
        val minLat = matched.minOf { it.getDouble("lat") }
        val maxLat = matched.maxOf { it.getDouble("lat") }
        val minLng = matched.minOf { it.getDouble("lng") }
        val maxLng = matched.maxOf { it.getDouble("lng") }
        val span = maxOf(maxLat - minLat, maxLng - minLng)
        val targetZoom = when {
            span < 0.005 -> 15.0
            span < 0.02 -> 13.0
            span < 0.1 -> 11.0
            span < 0.5 -> 9.0
            else -> 7.0
        }
        mutable.value = mutable.value.copy(focus = listOf((minLat + maxLat) / 2, (minLng + maxLng) / 2, targetZoom))
        highlightOnMap(matched.map { it.getString("id") }.toSet())
    }
    fun applyAssistantActions(sessionId: String = ai.optString("sessionId"), messageIndex: Int = -1) = operation {
        val address = server
        val token = credentials.optString("serverToken")
        val h = repo.history(address)
        val s = h.getJSONArray("sessions").objects().find { it.optString("id") == sessionId } ?: return@operation
        val messages = s.getJSONArray("messages").objects()
        val message = if (messageIndex < 0) messages.lastOrNull() else messages.getOrNull(messageIndex)
        require(message != null && message.optString("role") == "assistant" && !message.optBoolean("applied") && !message.optBoolean("dismissed"))
        val actions = message.optJSONArray("actions") ?: JSONArray()
        require(actions.length() > 0) { "Нет действий для применения" }
        val result = withContext(Dispatchers.IO) {
            repo.sync(address, token)
            require(repo.points(address).getJSONObject("pending").length() == 0) { "Сначала завершите синхронизацию и разрешите конфликты" }
            NativeApi(address, token).request("/ai/actions/apply", JSONObject().put("actions", actions)) as JSONObject
        }
        val summary = result.optString("summary").ifBlank { "Изменения применены." }
        message.put("applied", true)
        message.put("content", message.optString("content") + "\n" + summary)
        repo.saveHistory(address, h)
        publish()
        notice(summary)
        sync()
        val focusIds = result.optJSONArray("focus_ids")?.let { arr -> (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() } }.orEmpty()
        if (focusIds.isNotEmpty()) focusPoints(focusIds)
    }
    fun discardProposals(sessionId: String = ai.optString("sessionId"), messageIndex: Int = -1) = operation {
        val address = server
        val h = repo.history(address); val s = h.getJSONArray("sessions").objects().find { it.optString("id") == sessionId }
        val messages = s?.getJSONArray("messages")?.objects().orEmpty()
        val message = if (messageIndex < 0) messages.lastOrNull() else messages.getOrNull(messageIndex)
        if (message != null && !message.optBoolean("applied")) message.put("dismissed", true)
        repo.saveHistory(address, h); publish()
    }
    fun chooseFiles(uris: List<Uri>) = operation {
        require(uris.size in 1..100) { "Выберите до 100 файлов" }
        val files = withContext(Dispatchers.IO) {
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
        saveAttachments(files)
    }
    fun chooseFolder(treeUri: Uri) = operation {
        val existing = attachmentPayload?.objects().orEmpty()
        val combined = withContext(Dispatchers.IO) {
            val resolver = getApplication<Application>().contentResolver
            val rootDocId = DocumentsContract.getTreeDocumentId(treeUri)
            val queue = ArrayDeque<String>()
            queue.add(rootDocId)
            val result = existing.toMutableList()
            val seenNames = existing.map { it.optString("name") }.toMutableSet()
            var totalBytes = existing.sumOf { Base64.decode(it.optString("data"), Base64.DEFAULT).size }
            var addedCount = 0
            while (queue.isNotEmpty()) {
                val parentId = queue.removeFirst()
                val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId)
                resolver.query(
                    childrenUri,
                    arrayOf(
                        DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                        DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                        DocumentsContract.Document.COLUMN_MIME_TYPE,
                    ),
                    null,
                    null,
                    null,
                )?.use { cursor ->
                    while (cursor.moveToNext()) {
                        val docId = cursor.getString(0) ?: continue
                        val name = cursor.getString(1) ?: continue
                        val mime = cursor.getString(2) ?: ""
                        if (mime == DocumentsContract.Document.MIME_TYPE_DIR) {
                            queue.add(docId)
                        } else if (name.lowercase().endsWith(".car") && name !in seenNames) {
                            require(result.size < 100) { "В папке больше 100 файлов .car. Выберите подпапку или загрузите частями." }
                            val docUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, docId)
                            val bytes = resolver.openInputStream(docUri)?.use { input ->
                                val out = java.io.ByteArrayOutputStream()
                                val buffer = ByteArray(8192)
                                while (true) {
                                    val n = input.read(buffer)
                                    if (n < 0) break
                                    totalBytes += n
                                    require(totalBytes <= 24 * 1048576) { "Суммарный размер файлов превышает 24 МиБ. Выберите меньше файлов." }
                                    out.write(buffer, 0, n)
                                }
                                out.toByteArray()
                            } ?: continue
                            seenNames.add(name)
                            result.add(JSONObject().put("name", name).put("data", Base64.encodeToString(bytes, Base64.NO_WRAP)))
                            addedCount += 1
                        }
                    }
                }
            }
            require(addedCount > 0) { "В выбранной папке и подпапках новые файлы .car не найдены" }
            addedCount to JSONArray(result)
        }
        saveAttachments(combined.second)
        notice("Добавлено .car из папки: ${combined.first}")
    }
    fun removeAttachment(index: Int) = operation { saveAttachments(JSONArray(attachmentPayload?.objects().orEmpty().filterIndexed { i, _ -> i != index })) }
    fun updateImport(plan: JSONObject, address: String = server) { try { storeImport(plan, address); if (address == server) mutable.value = mutable.value.copy(importPlan = plan) } catch (e: Exception) { notice("Правки не сохранены: ${e.message}") } }
    fun restoreImport() {
        val origin = db.json("native.import.origin:$server").optString("sessionId")
        if (origin.isNotBlank() && repo.history(server).getJSONArray("sessions").objects().none { it.optString("id") == origin }) {
            val file = importFile()
            db.delete("native.import:$server"); db.delete("native.import.origin:$server"); file?.delete()
            mutable.value = mutable.value.copy(importPlan = null)
            return
        }
        val plan = if (origin.isBlank() || origin == ai.optString("sessionId")) readImport() else null
        mutable.value = mutable.value.copy(importPlan = plan)
    }
    private fun finishImport(outcome: String, address: String = server) {
        val origin = db.json("native.import.origin:$address")
        val history = repo.history(address)
        val session = history.getJSONArray("sessions").objects().find { it.optString("id") == origin.optString("sessionId") }
        val message = session?.optJSONArray("messages")?.objects()?.find { it.optString("id") == origin.optString("messageId") }
        if (message != null) {
            message.put("content", message.optString("content") + "\n" + outcome)
            repo.saveHistory(address, history)
        }
        val file = importFile(address)
        db.delete("native.import:$address"); db.delete("native.import.origin:$address"); file?.delete()
        if (address == server) publish { it.copy(importPlan = null) }
    }
    fun cancelImport() = operation { finishImport("Импорт отменён.") }
    fun reviewImport() = operation {
        val address = server
        val client = NativeApi(address, credentials.optString("serverToken"))
        val plan = mutable.value.importPlan ?: return@operation
        val next = withContext(Dispatchers.IO) {
            repo.sync(address, credentials.optString("serverToken"))
            require(repo.points(address).getJSONObject("pending").length() == 0) { "Сначала завершите синхронизацию и разрешите конфликты" }
            client.request("/ai/import/review", plan) as JSONObject
        }; updateImport(next, address)
    }
    fun applyImport() = operation {
        val address = server
        val client = NativeApi(address, credentials.optString("serverToken"))
        val plan = mutable.value.importPlan ?: return@operation
        require(importPlanProblem(plan) == null) { importPlanProblem(plan) ?: "Проверьте план импорта" }
        val result = withContext(Dispatchers.IO) {
            repo.sync(address, credentials.optString("serverToken"))
            require(repo.points(address).getJSONObject("pending").length() == 0) { "Сначала завершите синхронизацию и разрешите конфликты" }
            client.request("/ai/import/apply", plan) as JSONObject
        }
        val created = result.optInt("created")
        val updated = result.optInt("updated")
        val attached = result.optInt("attached")
        val updatedPoints = if (result.has("updated_points")) result.optInt("updated_points") else updated + attached
        val skipped = result.optInt("skipped")
        val outcome = "Добавлено: $created, обновлено точек: $updatedPoints (данные: $updated, прикреплено .car: $attached), пропущено: $skipped"
        finishImport(outcome, address); notice(outcome); sync()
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
