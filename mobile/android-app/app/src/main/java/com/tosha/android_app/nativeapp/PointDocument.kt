package com.tosha.android_app.nativeapp

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal fun JSONObject.copyJson() = JSONObject(toString())
internal fun JSONObject.items(): List<Pair<String, Any>> = keys().asSequence().map { it to get(it) }.toList()
internal fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
internal fun newId() = UUID.randomUUID().toString()

internal val YANDEX_AI_HOSTS = setOf("ai.api.cloud.yandex.net", "llm.api.cloud.yandex.net")

internal fun validateAiConnection(apiKey: String, model: String, providerUrl: String) {
    val trimmedKey = apiKey.trim()
    require(trimmedKey.isNotBlank()) { "Добавьте API-ключ в настройках помощника" }
    require(!trimmedKey.startsWith("gpt://")) { "В поле API-ключ вставлен адрес модели gpt://… Перенесите его в поле «Модель»." }
    val trimmedModel = model.trim()
    val providerHost = runCatching { java.net.URI(providerUrl).host?.lowercase() }.getOrNull()
    if (trimmedModel.startsWith("gpt://")) {
        require(providerHost in YANDEX_AI_HOSTS) { "Модель Яндекса требует провайдера Yandex AI Studio. Ключ не отправлен." }
    } else if (providerHost in YANDEX_AI_HOSTS && trimmedModel.isNotEmpty()) {
        require(trimmedModel.startsWith("gpt://")) { "Для Yandex AI Studio укажите модель в формате gpt://<Folder ID>/<модель>. Ключ не отправлен." }
    }
}

internal fun pointFileNames(point: JSONObject): List<String> {
    val result = LinkedHashSet<String>()
    val primary = point.optString("fileName").trim()
    if (primary.isNotEmpty() && primary.lowercase() !in setOf("null", "none", "nan")) result.add(primary)
    val array = point.optJSONArray("fileNames")
    if (array != null) {
        for (i in 0 until array.length()) {
            val value = array.optString(i).trim()
            if (value.isNotEmpty() && value.lowercase() !in setOf("null", "none", "nan")) result.add(value)
        }
    }
    return result.toList()
}

internal fun importPlanProblem(plan: JSONObject): String? {
    val rows = plan.optJSONArray("rows")?.objects().orEmpty()
    if (rows.isEmpty()) return "Нет точек для импорта"
    for ((index, row) in rows.withIndex()) {
        val action = row.optString("action")
        if (action == "skip") continue
        if (action !in listOf("create", "update", "attach")) return "Выберите действие для каждой точки"
        if (action in listOf("update", "attach")) {
            val target = row.optString("target")
            if (target.startsWith("row:")) {
                val previous = target.substringAfter(':').toIntOrNull()
                if (previous == null || previous !in 0 until index || rows[previous].optString("action") == "skip") return "Целевая точка пропущена или недоступна"
                val allowed = row.optJSONArray("previous") ?: JSONArray()
                if ((0 until allowed.length()).none { allowed.optString(it) == target }) return "Повторно проверьте дубли"
            } else if (target.isBlank() || row.optJSONArray("matches")?.objects().orEmpty().none { it.optString("id") == target }) return "Выберите целевую точку"
        }
        if (action != "attach") {
            val point = row.optJSONObject("point") ?: return "Проверьте поля точки"
            if (point.opt("lat") !is Number || point.opt("lng") !is Number || !point.optDouble("lat").isFinite() || !point.optDouble("lng").isFinite() || point.optDouble("lat") !in -90.0..90.0 || point.optDouble("lng") !in -180.0..180.0) return "Укажите координаты WGS84"
        }
    }
    return null
}

private val FIRST_NUMBER_REGEX = Regex("""\d+(?:[.,]\d+)?""")

internal fun colorForDepth(deep: String?): String? {
    val raw = deep?.trim().orEmpty()
    if (raw.isEmpty()) return null
    val num = FIRST_NUMBER_REGEX.find(raw)?.value?.replace(',', '.')?.toDoubleOrNull() ?: return null
    if (!num.isFinite() || num < 0.0 || num >= 20_000.0) return null
    return when {
        num <= 50.0 -> "#2ed573"
        num <= 80.0 -> "#4361ee"
        num <= 110.0 -> "#a55eea"
        else -> "#ffa502"
    }
}

private fun hasValidCoords(point: JSONObject?): Boolean {
    if (point == null) return false
    if (point.opt("lat") !is Number || point.opt("lng") !is Number) return false
    val lat = point.optDouble("lat")
    val lng = point.optDouble("lng")
    return lat.isFinite() && lng.isFinite() && lat in -90.0..90.0 && lng in -180.0..180.0
}

internal fun acceptAllImportRows(plan: JSONObject): JSONObject {
    val next = plan.copyJson()
    val rows = next.optJSONArray("rows")?.objects().orEmpty()
    for ((index, row) in rows.withIndex()) {
        val hasCoords = hasValidCoords(row.optJSONObject("point"))
        val matches = row.optJSONArray("matches")?.objects().orEmpty().filter { it.optString("id").isNotBlank() }
        val matchId = matches.firstOrNull()?.optString("id").orEmpty()
        val prevArray = row.optJSONArray("previous") ?: JSONArray()
        val prevKeys = (0 until prevArray.length()).map { prevArray.optString(it) }
        val prevId = prevKeys.firstOrNull { key ->
            key.startsWith("row:") && key.substringAfter(':').toIntOrNull()?.let { t ->
                t in 0 until index && rows[t].optString("action") != "skip"
            } == true
        }.orEmpty()
        val hasFiles = (row.optJSONArray("files")?.length() ?: 0) > 0
        val action = row.optString("action")
        if (action !in listOf("skip", "create", "update", "attach")) {
            when {
                matchId.isNotBlank() -> {
                    if (hasFiles) row.put("action", "attach").put("target", matchId)
                    else if (hasCoords) row.put("action", "update").put("target", matchId)
                    else row.put("action", "skip").put("target", "")
                }
                prevId.isNotBlank() -> {
                    if (hasFiles) row.put("action", "attach").put("target", prevId)
                    else if (hasCoords) row.put("action", "create").put("target", "")
                    else row.put("action", "skip").put("target", "")
                }
                hasCoords -> row.put("action", "create").put("target", "")
                else -> row.put("action", "skip").put("target", "")
            }
        } else if (action in listOf("update", "attach")) {
            val targetId = row.optString("target")
            val validTarget = if (targetId.startsWith("row:")) {
                val t = targetId.substringAfter(':').toIntOrNull()
                t != null && t in 0 until index && rows[t].optString("action") != "skip" && targetId in prevKeys
            } else {
                targetId.isNotBlank() && matches.any { it.optString("id") == targetId }
            }
            if (!validTarget) {
                val fallback = matchId.ifBlank { prevId }
                if (fallback.isNotBlank() && (action == "attach" || hasCoords)) row.put("target", fallback)
                else if (hasCoords) row.put("action", "create").put("target", "")
                else row.put("action", "skip").put("target", "")
            }
        } else if (action == "create" && !hasCoords) {
            row.put("action", "skip").put("target", "")
        }
    }
    return next
}
internal fun JSONObject.nullableObject(key: String) = opt(key).let { if (it is JSONObject) it else null }

/** Same durable change/receipt format as the web and desktop clients. */
internal object PointDocument {
    fun empty() = JSONObject("""{"version":1,"points":{},"pending":{},"outbox":{},"uploads":[],"revision":0}""")
    fun validateFileName(name: String): String {
        require(
            name.isNotEmpty() &&
                name.toByteArray(Charsets.UTF_8).size <= 255 &&
                name != "." && name != ".." &&
                name.none { it.isISOControl() || it == '/' || it == '\\' || it == ':' }
        ) { "Некорректное имя вложения" }
        return name
    }
    fun validatePoint(p: JSONObject) {
        require(p.optString("id").isNotBlank() && p.getString("id").toByteArray(Charsets.UTF_8).size <= 255) { "Некорректный ID точки" }
        require(p.opt("lat") is Number && p.opt("lng") is Number && p.getDouble("lat").isFinite() && p.getDouble("lng").isFinite() && p.getDouble("lat") in -90.0..90.0 && p.getDouble("lng") in -180.0..180.0) { "Проверьте координаты WGS84" }
        for (field in listOf("name", "deep", "filters", "debit", "comments")) require(p.isNull(field) || p.get(field) is String) { "Некорректное поле $field" }
        for (name in pointFileNames(p)) validateFileName(name)
    }
    fun validate(d: JSONObject): JSONObject {
        require(d.getInt("version") == 1) { "Неизвестная версия данных. Исходная копия сохранена." }
        for ((id, p) in d.getJSONObject("points").items()) { validatePoint(p as JSONObject); require(p.getString("id") == id) }
        if (!d.has("outbox")) d.put("outbox", JSONObject())
        if (!d.has("uploads")) d.put("uploads", JSONArray())
        for (table in listOf("pending", "outbox")) for ((id, value) in d.getJSONObject(table).items()) {
            val c = value as JSONObject
            require(c.getString("point_id") == id && c.getString("id").isNotEmpty() && c.has("base") && c.has("point"))
            for (field in listOf("base", "point")) c.nullableObject(field)?.let { validatePoint(it); require(it.getString("id") == id) }
        }
        return d
    }
    fun pendingUploads(d: JSONObject): List<String> {
        val uploads = d.optJSONArray("uploads") ?: return emptyList()
        return (0 until uploads.length()).mapNotNull { uploads.optString(it).takeIf { s -> s.isNotEmpty() } }
    }
    fun queueUpload(d: JSONObject, name: String) {
        validateFileName(name)
        val uploads = d.optJSONArray("uploads") ?: JSONArray().also { d.put("uploads", it) }
        if ((0 until uploads.length()).none { uploads.optString(it) == name }) uploads.put(name)
    }
    fun completeUpload(d: JSONObject, name: String) {
        val uploads = d.optJSONArray("uploads") ?: return
        val next = JSONArray()
        for (i in 0 until uploads.length()) {
            val item = uploads.optString(i)
            if (item != name) next.put(item)
        }
        d.put("uploads", next)
    }
    fun deleteAll(d: JSONObject, ids: Set<String>): Int {
        var count = 0
        for (id in ids) {
            val current = d.getJSONObject("points").optJSONObject(id) ?: continue
            change(d, id, null, current.copyJson())
            count++
        }
        return count
    }
    fun change(d: JSONObject, id: String, point: JSONObject?, base: JSONObject?) {
        point?.let(::validatePoint)
        val pending = d.getJSONObject("pending")
        val previous = pending.optJSONObject(id)
        val c = JSONObject().put("id", newId()).put("point_id", id)
            .put("base", previous?.opt("base") ?: base ?: JSONObject.NULL).put("point", point ?: JSONObject.NULL)
        if (previous?.has("conflict") == true) c.put("conflict", previous.get("conflict"))
        pending.put(id, c)
        if (point == null) d.getJSONObject("points").remove(id) else d.getJSONObject("points").put(id, point)
    }
    fun recolor(d: JSONObject, ids: Set<String>, color: String): Int {
        require(validPointColor(color)) { "Укажите цвет в формате #RGB или #RRGGBB" }
        var count = 0
        for (id in ids) {
            val current = d.getJSONObject("points").optJSONObject(id) ?: continue
            if (current.optString("color") == color.trim()) continue
            change(d, id, current.copyJson().put("color", color.trim()), current.copyJson())
            count++
        }
        return count
    }
    fun prepare(d: JSONObject, id: String): JSONObject? {
        d.getJSONObject("outbox").optJSONObject(id)?.let { return it.copyJson() }
        val c = d.getJSONObject("pending").optJSONObject(id) ?: return null
        if (c.has("conflict")) return null
        val sent = JSONObject().put("id", c.get("id")).put("point_id", id).put("base", c.get("base")).put("point", c.get("point"))
        d.getJSONObject("outbox").put(id, sent)
        return sent.copyJson()
    }
    fun acknowledge(d: JSONObject, sent: JSONObject, result: JSONObject) {
        require(result.optString("status") in listOf("applied", "conflict") && result.has("current")) { "Некорректный ответ синхронизации. Очередь сохранена." }
        val id = sent.getString("point_id")
        result.nullableObject("current")?.let { validatePoint(it); require(it.getString("id") == id) }
        val outbox = d.getJSONObject("outbox")
        if (outbox.optJSONObject(id)?.optString("id") != sent.getString("id")) return
        outbox.remove(id)
        val c = d.getJSONObject("pending").optJSONObject(id) ?: return
        when {
            result.getString("status") == "conflict" -> c.put("conflict", result.get("current"))
            c.getString("id") == sent.getString("id") -> {
                d.getJSONObject("pending").remove(id)
                if (result.isNull("current")) d.getJSONObject("points").remove(id) else d.getJSONObject("points").put(id, result.get("current"))
            }
            else -> c.put("base", result.get("current")).put("id", newId())
        }
    }
    fun mergeRemote(d: JSONObject, points: JSONArray) {
        val next = JSONObject()
        for (p in points.objects()) {
            validatePoint(p)
            val id = p.getString("id")
            require(!next.has(id)) { "Сервер вернул повторяющиеся точки" }
            next.put(id, p)
        }
        for ((id, raw) in d.getJSONObject("pending").items()) {
            val c = raw as JSONObject
            if (c.isNull("point")) next.remove(id) else next.put(id, c.get("point"))
        }
        d.put("points", next)
    }
    fun resolve(d: JSONObject, id: String, local: Boolean) {
        val c = d.getJSONObject("pending").getJSONObject(id)
        require(c.has("conflict") && !d.getJSONObject("outbox").has(id)) { "Обновите конфликт" }
        if (local) { c.put("base", c.get("conflict")).put("id", newId()); c.remove("conflict") }
        else {
            if (c.isNull("conflict")) d.getJSONObject("points").remove(id) else d.getJSONObject("points").put(id, c.get("conflict"))
            d.getJSONObject("pending").remove(id)
        }
    }
}
