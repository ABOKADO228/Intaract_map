package com.tosha.android_app.nativeapp

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PointDocumentTest {
    private fun point(id: String = "p", name: String = "Field") = JSONObject().put("id", id).put("lat", 59.93).put("lng", 30.34).put("name", name)
    private fun reply(status: String, current: JSONObject?) = JSONObject().put("status", status).put("current", current ?: JSONObject.NULL)

    @Test fun createRestartAndLostResponseReusesDurableReceipt() {
        val d = PointDocument.empty()
        PointDocument.change(d, "p", point(), null)
        val sent = PointDocument.prepare(d, "p")!!
        val restarted = PointDocument.validate(JSONObject(d.toString()))
        assertEquals(sent.toString(), PointDocument.prepare(restarted, "p")!!.toString())
        PointDocument.acknowledge(restarted, sent, reply("applied", point()))
        assertEquals(0, restarted.getJSONObject("pending").length())
        assertEquals(0, restarted.getJSONObject("outbox").length())
        assertEquals("Field", restarted.getJSONObject("points").getJSONObject("p").getString("name"))
    }
    @Test fun editsDuringSyncRetainNewerInputAndRebaseAfterAcknowledgement() {
        val d = PointDocument.empty()
        PointDocument.change(d, "p", point(), null)
        val sent = PointDocument.prepare(d, "p")!!
        PointDocument.change(d, "p", point(name = "New edit"), point())
        PointDocument.acknowledge(d, sent, reply("applied", point()))
        assertEquals("New edit", d.getJSONObject("points").getJSONObject("p").getString("name"))
        val next = PointDocument.prepare(d, "p")!!
        assertNotEquals(sent.getString("id"), next.getString("id"))
        assertEquals("Field", next.getJSONObject("base").getString("name"))
        assertEquals("New edit", next.getJSONObject("point").getString("name"))
    }
    @Test fun deletionConflictRequiresExplicitChoice() {
        val d = PointDocument.empty()
        PointDocument.change(d, "p", null, point())
        val sent = PointDocument.prepare(d, "p")!!
        val remote = point(name = "Changed remotely")
        PointDocument.acknowledge(d, sent, reply("conflict", remote))
        assertNull(PointDocument.prepare(d, "p"))
        PointDocument.resolve(d, "p", false)
        assertEquals("Changed remotely", d.getJSONObject("points").getJSONObject("p").getString("name"))
        assertEquals(0, d.getJSONObject("pending").length())
    }
    @Test fun keepLocalUsesCurrentServerVersionAsBaseline() {
        val d = PointDocument.empty()
        PointDocument.change(d, "p", point(name = "Mine"), point())
        val sent = PointDocument.prepare(d, "p")!!
        PointDocument.acknowledge(d, sent, reply("conflict", point(name = "Theirs")))
        PointDocument.resolve(d, "p", true)
        val retried = PointDocument.prepare(d, "p")!!
        assertEquals("Theirs", retried.getJSONObject("base").getString("name"))
        assertEquals("Mine", retried.getJSONObject("point").getString("name"))
        assertNotEquals(sent.getString("id"), retried.getString("id"))
    }
    @Test fun refreshPreservesPendingEditsAndDeletions() {
        val d = PointDocument.empty()
        PointDocument.change(d, "p", point(name = "Unsynced"), null)
        PointDocument.change(d, "deleted", null, point("deleted"))
        PointDocument.mergeRemote(d, JSONArray().put(point()).put(point("deleted")).put(point("other")))
        assertEquals("Unsynced", d.getJSONObject("points").getJSONObject("p").getString("name"))
        assertFalse(d.getJSONObject("points").has("deleted"))
        assertTrue(d.getJSONObject("points").has("other"))
    }
    @Test fun malformedAcknowledgementCannotRemoveOutboxOrPendingChanges() {
        for (result in listOf(JSONObject().put("status", "applied"), reply("unknown", point()), reply("applied", point("wrong")))) {
            val d = PointDocument.empty(); PointDocument.change(d, "p", point(), null)
            val sent = PointDocument.prepare(d, "p")!!
            try { PointDocument.acknowledge(d, sent, result); fail("Invalid response accepted") } catch (_: IllegalArgumentException) {}
            assertEquals(1, d.getJSONObject("pending").length())
            assertEquals(1, d.getJSONObject("outbox").length())
        }
    }
    @Test fun legacyDocumentFormatAndUnknownPointFieldsSurviveRoundTrip() {
        val p = point().put("fileName", "sample.las").put("fileNames", JSONArray().put("sample.las")).put("filters", "12-24")
        val d = PointDocument.empty(); PointDocument.change(d, "p", p, null)
        val receipt = PointDocument.prepare(d, "p")!!
        d.put("legacy", "recovery-copy")
        val imported = PointDocument.validate(JSONObject(d.toString()))
        assertEquals("sample.las", imported.getJSONObject("points").getJSONObject("p").getJSONArray("fileNames").getString(0))
        assertEquals(receipt.toString(), PointDocument.prepare(imported, "p")!!.toString())
        assertEquals("recovery-copy", imported.getString("legacy"))
    }
    @Test fun invalidCoordinatesAndCredentialUrlsAreRejected() {
        for (latitude in listOf(91, -91)) {
            try { PointDocument.validatePoint(point().put("lat", latitude)); fail("Invalid latitude accepted") } catch (_: IllegalArgumentException) {}
        }
        for (url in listOf("file:///tmp", "https://user:password@server", "https://server/?secret=x")) {
            try { normalizeServer(url); fail("Invalid URL accepted") } catch (_: IllegalArgumentException) {}
        }
        assertEquals("https://map.example", normalizeServer(" https://map.example/ "))
    }
    @Test fun recoloringPreservesFieldsBaselineAndInFlightReceipt() {
        val original = point().put("color", "#4361ee").put("fileNames", JSONArray().put("sample.las"))
        val other = point("other").put("color", "#2ed573")
        val d = PointDocument.empty()
        PointDocument.mergeRemote(d, JSONArray().put(original).put(other))
        PointDocument.change(d, "p", original.copyJson().put("comments", "Unsynced"), original)
        val sent = PointDocument.prepare(d, "p")!!
        assertEquals(1, PointDocument.recolor(d, setOf("p", "deleted"), " #ff4757 "))
        assertEquals(sent.toString(), PointDocument.prepare(d, "p")!!.toString())
        val restarted = PointDocument.validate(JSONObject(d.toString()))
        val pending = restarted.getJSONObject("pending").getJSONObject("p")
        assertEquals(original.toString(), pending.getJSONObject("base").toString())
        val updated = restarted.getJSONObject("points").getJSONObject("p")
        assertEquals("#ff4757", updated.getString("color"))
        assertEquals("Unsynced", updated.getString("comments"))
        assertEquals("sample.las", updated.getJSONArray("fileNames").getString(0))
        assertEquals(other.toString(), restarted.getJSONObject("points").getJSONObject("other").toString())
        PointDocument.acknowledge(restarted, sent, reply("applied", sent.getJSONObject("point")))
        val next = PointDocument.prepare(restarted, "p")!!
        assertEquals("#ff4757", next.getJSONObject("point").getString("color"))
        assertEquals("#4361ee", next.getJSONObject("base").getString("color"))
    }
    @Test fun colorValidationAndRepeatedSelectionDoNotEnqueueInvalidOrRedundantEdits() {
        for (color in listOf("#f57", "#Ff4757", " #abc ")) assertTrue(validPointColor(color))
        assertEquals("#aabbcc", expandedPointColor(" #abc "))
        assertEquals(DEFAULT_POINT_COLOR, expandedPointColor("invalid"))
        val d = PointDocument.empty()
        PointDocument.mergeRemote(d, JSONArray().put(point().put("color", "#ff4757")))
        val before = d.toString()
        for (color in listOf("", "red", "#abcd", "#ff475700", "#ggg")) {
            assertFalse(validPointColor(color))
            try { PointDocument.recolor(d, setOf("p"), color); fail("Invalid color accepted") } catch (_: IllegalArgumentException) {}
            assertEquals(before, d.toString())
        }
        assertEquals(0, PointDocument.recolor(d, setOf("p"), "#ff4757"))
        assertEquals(before, d.toString())
    }
}
