package com.tosha.android_app.nativeapp

import android.net.Uri
import android.content.Context
import android.util.Base64
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

internal const val SETTINGS = "intaract-map.connection.v1"
internal const val CONNECTION_DRAFT = "intaract-map.connection-draft.v1"
internal const val HISTORY = "intaract-map.ai-history.v1"
internal fun mapKey(server: String) = "intaract-map.map-draft.v1:$server"
internal fun aiKey(server: String) = "intaract-map.ai-draft.v1:$server"
internal fun historyKey(server: String) = "$HISTORY:${Uri.encode(server.trim().trimEnd('/'), "!'()*")}"
internal fun pointKey(server: String) = "native.points:map.offline.points.v1:$server"

internal class NativeRepository(val context: Context, val db: NativeDatabase) {
    private companion object {
        val historyLock = Any()
        const val LEGACY_HISTORY_OWNER = "$HISTORY.legacy-owner"
    }
    fun settings(): JSONObject = db.json(SETTINGS) { JSONObject().put("serverUrl", "").put("serverToken", "").put("rememberKeys", false) }.also {
        if (!it.optBoolean("rememberKeys")) it.put("serverToken", "")
    }
    fun draft(key: String) = db.json(key).optJSONObject("values") ?: JSONObject()
    fun saveDraft(key: String, data: JSONObject) { db.put(key, JSONObject().put("version", 1).put("values", data).toString()) }
    fun points(server: String): JSONObject {
        val key = pointKey(server)
        if (db.text(key) == null) {
            val legacy = db.text("map.offline.points.v1:$server")
            db.put(key, PointDocument.validate(legacy?.let(::JSONObject) ?: PointDocument.empty()).toString())
        }
        return PointDocument.validate(db.json(key))
    }
    fun change(server: String, point: JSONObject?, base: JSONObject?, id: String = point?.optString("id")?.takeIf { it.isNotBlank() } ?: newId()) {
        val value = point?.copyJson()?.put("id", id)
        db.mutate(pointKey(server), PointDocument::empty) { PointDocument.change(it, id, value, base) }
    }
    fun recolor(server: String, ids: Set<String>, color: String): Int {
        var count = 0
        db.mutate(pointKey(server), PointDocument::empty) { count = PointDocument.recolor(it, ids, color) }
        return count
    }
    @Synchronized fun sync(server: String, password: String) {
        val api = NativeApi(server, password)
        api.request("/health")
        val d = points(server)
        val ids = (d.getJSONObject("pending").keys().asSequence() + d.getJSONObject("outbox").keys().asSequence()).toSet()
        for (id in ids) {
            var sent: JSONObject? = null
            db.mutate(pointKey(server), PointDocument::empty) { sent = PointDocument.prepare(it, id) }
            val change = sent ?: continue
            val result = api.request("/sync", change) as JSONObject
            db.mutate(pointKey(server)) { PointDocument.acknowledge(it, change, result) }
        }
        val remote = api.request("/points") as JSONArray
        db.mutate(pointKey(server)) { PointDocument.mergeRemote(it, remote) }
    }
    fun importPoints(server: String, values: JSONArray): JSONArray {
        val added = JSONArray()
        db.mutate(pointKey(server), PointDocument::empty) { document ->
            for (p in values.objects()) {
                val value = p.copyJson()
                if (value.optString("id").isBlank()) value.put("id", newId())
                PointDocument.validatePoint(value)
                val duplicate = document.getJSONObject("points").items().any { (_, v) ->
                    val old = v as JSONObject
                    old.getString("id") == value.getString("id") ||
                        old.getDouble("lat") == value.getDouble("lat") && old.getDouble("lng") == value.getDouble("lng") && old.optString("name").trim().equals(value.optString("name").trim(), true)
                }
                if (!duplicate) { PointDocument.change(document, value.getString("id"), value, null); added.put(value) }
            }
        }
        return added
    }
    private fun emptyHistory() = JSONObject().put("version", 1).put("sessions", JSONArray())
    private fun historyRow(key: String) = db.text(key)
    private fun historyFile(stored: JSONObject): AtomicFile? = stored.optString("_nativeFile")
        .takeIf { it.matches(Regex("[a-zA-Z0-9-]+\\.json")) }
        ?.let { AtomicFile(File(context.filesDir, "native-ai-history/$it")) }
    private fun decodeHistory(raw: String): JSONObject {
        val stored = JSONObject(raw)
        return historyFile(stored)?.openRead()?.bufferedReader(Charsets.UTF_8)?.use { JSONObject(it.readText()) } ?: stored
    }
    /** Recovery-only legacy view; server histories never write or clear this original copy. */
    fun history(): JSONObject = synchronized(historyLock) { historyRow(HISTORY)?.let(::decodeHistory) ?: emptyHistory() }
    fun history(server: String): JSONObject = synchronized(historyLock) {
        if (server.isBlank()) return@synchronized emptyHistory()
        historyRow(historyKey(server))?.let { return@synchronized decodeHistory(it) }
        val nativePrevious = historyRow("$HISTORY:$server")?.let(::decodeHistory)
        val owner = db.text(LEGACY_HISTORY_OWNER) ?: db.text("native.ai-history.legacy-owner.v1")
        val unclaimed = owner == null
        val owned = owner == historyKey(server) || owner == server
        val initial = nativePrevious ?: if (unclaimed || owned) history() else emptyHistory()
        writeHistory(server, initial, claimLegacy = unclaimed)
        initial
    }
    fun saveHistory(server: String, history: JSONObject) = synchronized(historyLock) {
        require(server.isNotBlank()) { "Укажите сервер для сохранения диалога" }
        history.getJSONArray("sessions")
        // Establish ownership even when the first operation is a save or scoped clear.
        if (historyRow(historyKey(server)) == null) this.history(server)
        writeHistory(server, history)
    }
    private fun writeHistory(server: String, history: JSONObject, claimLegacy: Boolean = false) {
        val key = historyKey(server)
        val previous = historyRow(key)?.let(::JSONObject)?.let(::historyFile)
        val directory = File(context.filesDir, "native-ai-history").also { check(it.isDirectory || it.mkdirs()) { "Не удалось сохранить историю" } }
        val file = File(directory, "${newId()}.json")
        val atomic = AtomicFile(file)
        val stream = atomic.startWrite()
        try { stream.write(history.toString().toByteArray(Charsets.UTF_8)); atomic.finishWrite(stream) }
        catch (e: Exception) { atomic.failWrite(stream); throw e }
        val database = db.writableDatabase
        var committed = false
        try {
            database.beginTransaction()
            try {
                db.put(key, JSONObject().put("version", 1).put("_nativeFile", file.name).toString())
                if (claimLegacy && db.text(LEGACY_HISTORY_OWNER) == null) db.put(LEGACY_HISTORY_OWNER, historyKey(server))
                database.setTransactionSuccessful()
            } finally { database.endTransaction() }
            committed = true
        } finally { if (!committed) atomic.delete() }
        previous?.delete()
    }
    fun areas(server: String): List<JSONObject> = db.entries("native.area:").map { JSONObject(it.second) }.filter { it.optString("server") == server }.sortedBy { it.optLong("savedAt") }
    fun areaDirectory(id: String): File {
        val name = MessageDigest.getInstance("SHA-256").digest(id.toByteArray()).joinToString("") { "%02x".format(it) }
        return File(context.filesDir, "native-areas/$name")
    }
    fun materializeAreas(server: String) {
        for (area in areas(server)) {
            val id = area.getString("id")
            val tiles = area.opt("tiles")
            val entries = if (tiles is JSONObject) tiles.items().map { it.first to it.second.toString() }
                else db.entries("native.tile:$id:").map { it.first.removePrefix("native.tile:$id:") to it.second }
            for ((key, data) in entries) {
                require(Regex("\\d{1,2}/\\d{1,7}/\\d{1,7}").matches(key)) { "Некорректный адрес офлайн-тайла" }
                val target = File(areaDirectory(id), "$key.pbf")
                if (!target.isFile) {
                    target.parentFile?.mkdirs()
                    val temp = File(target.parentFile, target.name + ".tmp")
                    temp.writeBytes(Base64.decode(data, Base64.DEFAULT))
                    check(temp.renameTo(target)) { "Не удалось сохранить офлайн-тайл" }
                }
            }
        }
    }
    fun downloadArea(server: String, password: String, name: String, bounds: JSONArray) {
        val data = NativeApi(server, password).request("/offline/package", JSONObject().put("bounds", bounds).put("max_zoom", 14)) as JSONObject
        require(data.getInt("maxZoom") == 14 && data.getJSONObject("tiles").length() <= 128 && data.getLong("bytes") <= 15 * 1048576) { "Некорректный пакет карты" }
        val id = newId()
        val tiles = data.getJSONObject("tiles")
        data.put("id", id).put("server", server).put("name", name.ifBlank { "Моя область" }).put("savedAt", System.currentTimeMillis())
        // A complete package is committed in one SQLite transaction.
        db.put("native.area:$id", data.toString())
        try { materializeAreas(server) } catch (e: Exception) { db.delete("native.area:$id"); throw e }
    }
    fun removeArea(id: String) {
        db.delete("native.area:$id")
        db.entries("native.tile:$id:").forEach { db.delete(it.first) }
        // Hash-based directory is always inside app-private native-areas.
        areaDirectory(id).deleteRecursively()
    }
}
