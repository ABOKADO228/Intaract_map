package com.tosha.android_app.nativeapp

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONObject
import java.io.File

/** Transactional native storage; original WebView databases remain untouched for recovery. */
internal class NativeDatabase(context: Context, name: String = "intaract-native.db") : SQLiteOpenHelper(context, name, null, 1) {
    override fun onCreate(db: SQLiteDatabase) { db.execSQL("CREATE TABLE documents (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)") }
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = error("Unsupported database version")
    @Synchronized fun text(key: String): String? {
        val value = StringBuilder()
        var offset = 1
        while (true) {
            val part = readableDatabase.rawQuery("SELECT substr(value,?,?) FROM documents WHERE key=?", arrayOf(offset.toString(), "32768", key)).use {
                if (!it.moveToFirst()) return null
                it.getString(0)
            }
            value.append(part)
            val count = part.codePointCount(0, part.length)
            if (count < 32768) return value.toString()
            offset += count
        }
    }
    @Synchronized fun json(key: String, fallback: () -> JSONObject = { JSONObject() }) = text(key)?.let(::JSONObject) ?: fallback()
    @Synchronized fun put(key: String, value: String) { put(writableDatabase, key, value) }
    @Synchronized fun delete(key: String) { writableDatabase.delete("documents", "key=?", arrayOf(key)) }
    @Synchronized fun entries(prefix: String): List<Pair<String, String>> {
        val database = readableDatabase
        database.beginTransaction()
        try {
            val keys = database.rawQuery("SELECT key FROM documents WHERE substr(key,1,?)=? ORDER BY key", arrayOf(prefix.length.toString(), prefix)).use { c ->
                buildList { while (c.moveToNext()) add(c.getString(0)) }
            }
            val values = keys.mapNotNull { key -> text(key)?.let { key to it } }
            database.setTransactionSuccessful()
            return values
        } finally { database.endTransaction() }
    }
    @Synchronized fun mutate(key: String, fallback: () -> JSONObject = { JSONObject() }, change: (JSONObject) -> Unit): JSONObject {
        val db = writableDatabase
        db.beginTransaction()
        try { val value = json(key, fallback); change(value); put(db, key, value.toString()); db.setTransactionSuccessful(); return value }
        finally { db.endTransaction() }
    }
    @Synchronized fun importLegacy(snapshot: File) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            require(text("native.migrated") == null) { "Перенос уже выполнен" }
            var count = 0
            snapshot.bufferedReader().useLines { lines -> lines.forEach { line ->
                val r = JSONObject(line)
                when (r.getString("type")) {
                    "local" -> {
                        val key = r.getString("key")
                        if (key.startsWith("intaract-") || key.startsWith("map.offline.points.v1:")) put(db, key, r.getString("value"))
                    }
                    "point" -> {
                        val key = r.getString("key")
                        require(key.startsWith("map.offline.points.v1:"))
                        put(db, "native.points:$key", PointDocument.validate(r.getJSONObject("value")).toString())
                    }
                    "area" -> put(db, "native.area:" + r.getJSONObject("value").getString("id"), r.getJSONObject("value").toString())
                    "tile" -> {
                        val v = r.getJSONObject("value")
                        put(db, "native.tile:${v.getString("area")}:${v.getString("key")}", v.getString("data"))
                    }
                    else -> error("Неизвестная запись переноса")
                }
                count++
            } }
            put(db, "native.migrated", JSONObject().put("records", count).put("version", 1).toString())
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
    }
    private fun put(db: SQLiteDatabase, key: String, value: String) {
        val row = ContentValues().apply { put("key", key); put("value", value) }
        check(db.insertWithOnConflict("documents", null, row, SQLiteDatabase.CONFLICT_REPLACE) != -1L) { "Не удалось сохранить данные на устройстве" }
    }
}
