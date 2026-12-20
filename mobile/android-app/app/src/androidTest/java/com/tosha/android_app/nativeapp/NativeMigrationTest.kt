package com.tosha.android_app.nativeapp

import android.app.Application
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class NativeMigrationTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext

    @Test fun originalWebViewOriginExportsIndexedDbAndLocalStorageWithoutChangingThem() {
        val name = "test-webview-migration-${newId()}.db"; val db = NativeDatabase(context, name)
        val folder = File(context.cacheDir, "migration-test-${newId()}")
        val ready = CountDownLatch(1); val done = CountDownLatch(1)
        val sourceKey = "map.offline.points.v1:https://migration-proof.invalid"
        var source: WebView? = null
        var failure: String? = null
        try {
            InstrumentationRegistry.getInstrumentation().runOnMainSync {
                source = WebView(context).apply {
                    settings.javaScriptEnabled = true; settings.domStorageEnabled = true
                    addJavascriptInterface(object { @JavascriptInterface fun ready() { ready.countDown() } }, "Seed")
                    val html = """<script>
                        localStorage.setItem('intaract-migration-proof','original');
                        const r=indexedDB.open('intaract-point-documents',1);
                        r.onupgradeneeded=()=>r.result.createObjectStore('documents');
                        r.onsuccess=()=>{const d=r.result,t=d.transaction('documents','readwrite');
                          t.objectStore('documents').put({version:1,points:{p:{id:'p',lat:1,lng:2,name:'Offline input'}},pending:{p:{id:'original-receipt',point_id:'p',base:null,point:{id:'p',lat:1,lng:2,name:'Offline input'}}},outbox:{p:{id:'original-receipt',point_id:'p',base:null,point:{id:'p',lat:1,lng:2,name:'Offline input'}}},revision:1},'$sourceKey');
                          t.oncomplete=()=>{d.close();Seed.ready();};};
                        </script>"""
                    loadDataWithBaseURL("file:///android_asset/web/index.html", html, "text/html", "utf-8", null)
                }
            }
            assertTrue("Seed storage timed out", ready.await(30, TimeUnit.SECONDS))
            InstrumentationRegistry.getInstrumentation().runOnMainSync {
                source?.destroy(); source = null
                LegacyMigration(context, db, folder).start { error -> failure = error; done.countDown() }
            }
            assertTrue("Migration timed out", done.await(60, TimeUnit.SECONDS))
            assertNull(failure, failure)
            assertEquals("original", db.text("intaract-migration-proof"))
            val document = db.json("native.points:$sourceKey")
            assertEquals("Offline input", document.getJSONObject("points").getJSONObject("p").getString("name"))
            assertEquals("original-receipt", document.getJSONObject("outbox").getJSONObject("p").getString("id"))
            assertTrue(File(folder, "legacy-webview-recovery.ndjson").isFile)
        } finally {
            InstrumentationRegistry.getInstrumentation().runOnMainSync { source?.destroy() }
            db.close(); context.deleteDatabase(name); folder.deleteRecursively()
        }
    }

    @Test fun sqliteImportIsAtomicAndDoesNotLoseReceiptsOrDrafts() {
        val name = "test-migration-${newId()}.db"
        val db = NativeDatabase(context, name)
        val snapshot = File(context.cacheDir, "test-${newId()}.ndjson")
        try {
            val point = JSONObject("""{"id":"p","lat":1,"lng":2,"name":"Local"}""")
            val document = PointDocument.empty()
            PointDocument.change(document, "p", point, null)
            val sent = PointDocument.prepare(document, "p")!!
            val record = JSONObject().put("type", "point").put("key", "map.offline.points.v1:https://server").put("value", document)
            snapshot.writeText(record.toString() + "\n" + "{\"type\":\"invalid\"}\n")
            try { db.importLegacy(snapshot); fail("Incomplete migration accepted") } catch (_: Exception) {}
            assertNull(db.text("native.migrated"))
            assertNull(db.text(pointKey("https://server")))
            val draft = JSONObject().put("type", "local").put("key", mapKey("https://server")).put("value", """{"version":1,"values":{"point":{"name":"Draft","lat":"","lng":2},"base":null,"editorOpen":true}}""")
            snapshot.writeText(record.toString() + "\n" + draft.toString() + "\n")
            db.importLegacy(snapshot)
            val restored = db.json(pointKey("https://server"))
            assertEquals(sent.toString(), PointDocument.prepare(restored, "p")!!.toString())
            assertEquals("Draft", NativeRepository(context, db).draft(mapKey("https://server")).getJSONObject("point").getString("name"))
            assertNotNull(db.text("native.migrated"))
        } finally { db.close(); context.deleteDatabase(name); snapshot.delete() }
    }

    @Test fun sessionPasswordSurvivesClosingPanelWithoutBeingWrittenToDisk() {
        val name = "test-settings-${newId()}.db"; val db = NativeDatabase(context, name)
        try {
            db.put(SETTINGS, """{"serverUrl":"https://server","rememberKeys":false,"serverToken":""}""")
            val vm = NativeViewModel(context.applicationContext as Application, db)
            // Field mutations are independent of whether the Compose sheet is mounted.
            vm.updateConnection("serverUrl", "https://server")
            vm.updateConnection("serverToken", "test-session-password")
            assertEquals("test-session-password", vm.state.value.connection.getString("serverToken"))
            assertEquals("", NativeRepository(context, db).draft(CONNECTION_DRAFT).getString("serverToken"))
            vm.updateConnection("rememberKeys", true)
            assertEquals("test-session-password", NativeRepository(context, db).draft(CONNECTION_DRAFT).getString("serverToken"))
            vm.updateConnection("rememberKeys", false)
            assertEquals("", NativeRepository(context, db).draft(CONNECTION_DRAFT).getString("serverToken"))
        } finally { db.close(); context.deleteDatabase(name) }
    }
}
