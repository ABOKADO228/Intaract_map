package com.tosha.android_app.nativeapp

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal fun JSONObject.copyJson() = JSONObject(toString())
internal fun JSONObject.items(): List<Pair<String, Any>> = keys().asSequence().map { it to get(it) }.toList()
internal fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
internal fun newId() = UUID.randomUUID().toString()
internal fun JSONObject.nullableObject(key: String) = opt(key).let { if (it is JSONObject) it else null }

/** Same durable change/receipt format as the web and desktop clients. */
internal object PointDocument {
    fun empty() = JSONObject("""{"version":1,"points":{},"pending":{},"outbox":{},"revision":0}""")
    fun validatePoint(p: JSONObject) {
        require(p.optString("id").isNotBlank() && p.getString("id").toByteArray().size <= 255) { "Некорректный ID точки" }
        require(p.opt("lat") is Number && p.opt("lng") is Number && p.getDouble("lat").isFinite() && p.getDouble("lng").isFinite() && p.getDouble("lat") in -90.0..90.0 && p.getDouble("lng") in -180.0..180.0) { "Проверьте координаты WGS84" }
        for (field in listOf("name", "deep", "filters", "debit", "comments")) require(p.isNull(field) || p.get(field) is String) { "Некорректное поле $field" }
    }
    fun validate(d: JSONObject): JSONObject {
        require(d.getInt("version") == 1) { "Неизвестная версия данных. Исходная копия сохранена." }
        for ((id, p) in d.getJSONObject("points").items()) { validatePoint(p as JSONObject); require(p.getString("id") == id) }
        if (!d.has("outbox")) d.put("outbox", JSONObject())
        for (table in listOf("pending", "outbox")) for ((id, value) in d.getJSONObject(table).items()) {
            val c = value as JSONObject
            require(c.getString("point_id") == id && c.getString("id").isNotEmpty() && c.has("base") && c.has("point"))
            for (field in listOf("base", "point")) c.nullableObject(field)?.let { validatePoint(it); require(it.getString("id") == id) }
        }
        return d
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
