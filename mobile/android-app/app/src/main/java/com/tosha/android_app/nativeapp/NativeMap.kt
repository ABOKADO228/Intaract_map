package com.tosha.android_app.nativeapp

import android.graphics.Color
import android.graphics.PointF
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ViewConfiguration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.json.JSONArray
import org.json.JSONObject
import org.maplibre.android.camera.CameraPosition
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.Style
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.PropertyFactory.*
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.Point

/** Native GPU map hosted by Compose; no HTML, JavaScript or WebView renderer. */
@Composable
@android.annotation.SuppressLint("ClickableViewAccessibility") // Observe gestures; MapLibre retains its own click/accessibility handling.
internal fun NativeMap(vm: NativeViewModel, state: NativeState, modifier: Modifier, onPoint: (JSONObject) -> Unit, onNew: () -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val view = remember(state.settings.optString("serverUrl")) { MapView(context).also { it.onCreate(null) } }
    var map by remember(view) { mutableStateOf<MapLibreMap?>(null) }
    val latestState by rememberUpdatedState(state)
    val latestPoint by rememberUpdatedState(onPoint)
    val latestNew by rememberUpdatedState(onNew)
    DisposableEffect(view, owner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> view.onStart()
                Lifecycle.Event.ON_RESUME -> view.onResume()
                Lifecycle.Event.ON_PAUSE -> view.onPause()
                Lifecycle.Event.ON_STOP -> view.onStop()
                Lifecycle.Event.ON_DESTROY -> Unit
                else -> Unit
            }
        }
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) view.onStart()
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) view.onResume()
        owner.lifecycle.addObserver(observer)
        view.getMapAsync { ready ->
            map = ready
            ready.setPrefetchZoomDelta(0)
            ready.setMaxZoomPreference(18.0)
            ready.uiSettings.isLogoEnabled = false
            ready.uiSettings.isAttributionEnabled = true
            ready.uiSettings.isCompassEnabled = true
            ready.cameraPosition = CameraPosition.Builder().target(LatLng(vm.centerLat, vm.centerLng)).zoom(vm.zoom).build()
            ready.addOnCameraIdleListener {
                val camera = ready.cameraPosition; val b = ready.projection.visibleRegion.latLngBounds
                camera.target?.let { vm.saveCamera(it.latitude, it.longitude, camera.zoom, JSONArray().put(b.latitudeSouth).put(b.longitudeWest).put(b.latitudeNorth).put(b.longitudeEast)) }
            }
            ready.addOnMapClickListener { location ->
                val hit = ready.queryRenderedFeatures(ready.projection.toScreenLocation(location), "wells").firstOrNull()
                val id = hit?.getStringProperty("pointId")
                val point = latestState.document.getJSONObject("points").optJSONObject(id ?: "")
                if (point != null) { latestPoint(point); true }
                else if (latestState.controls.optString("addPointGesture", "double_tap") == "tap") {
                    vm.centerLat = location.latitude; vm.centerLng = location.longitude; latestNew(); true
                } else false
            }
            ready.addOnMapLongClickListener { location ->
                if (latestState.controls.optString("addPointGesture", "double_tap") == "long_press") {
                    vm.centerLat = location.latitude; vm.centerLng = location.longitude; latestNew(); true
                } else false
            }
            val slop = ViewConfiguration.get(context).scaledTouchSlop
            var doubleTap = false
            var origin = PointF()
            val detector = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
                override fun onDown(event: MotionEvent) = true
                override fun onDoubleTap(event: MotionEvent): Boolean { doubleTap = true; origin = PointF(event.x, event.y); return true }
                override fun onDoubleTapEvent(event: MotionEvent): Boolean {
                    if (event.pointerCount > 1 || kotlin.math.abs(event.x - origin.x) > slop || kotlin.math.abs(event.y - origin.y) > slop) doubleTap = false
                    if (event.actionMasked == MotionEvent.ACTION_UP && doubleTap && latestState.controls.optString("addPointGesture", "double_tap") == "double_tap") {
                        doubleTap = false
                        val hit = ready.queryRenderedFeatures(PointF(event.x, event.y), "wells").firstOrNull()
                        if (hit == null) {
                            val location = ready.projection.fromScreenLocation(PointF(event.x, event.y))
                            vm.centerLat = location.latitude; vm.centerLng = location.longitude; latestNew()
                        }
                    }
                    return false
                }
            })
            detector.setIsLongpressEnabled(false)
            view.setOnTouchListener { _, event -> detector.onTouchEvent(event); false }
        }
        onDispose { owner.lifecycle.removeObserver(observer); view.setOnTouchListener(null); view.onPause(); view.onStop(); view.onDestroy() }
    }
    LaunchedEffect(map, state.controls.optString("addPointGesture", "double_tap")) {
        val addingWithDoubleTap = state.controls.optString("addPointGesture", "double_tap") == "double_tap"
        map?.uiSettings?.isDoubleTapGesturesEnabled = !addingWithDoubleTap
        map?.uiSettings?.isQuickZoomGesturesEnabled = !addingWithDoubleTap
    }
    val areaSignature = state.areas.joinToString { it.getString("id") }
    LaunchedEffect(map, areaSignature) {
        map?.setStyle(Style.Builder().fromJson(mapStyle(vm, state.areas))) { style ->
            style.addSource(GeoJsonSource("well-points", pointFeatures(latestState.document, latestState.highlightedIds)))
            style.addLayer(CircleLayer("wells", "well-points").withProperties(circleRadius(7f), circleColor(Expression.get("color")), circleStrokeWidth(2f), circleStrokeColor(Color.WHITE)))
            style.addLayer(
                CircleLayer("wells-highlight", "well-points")
                    .withFilter(Expression.eq(Expression.get("highlighted"), Expression.literal(true)))
                    .withProperties(circleRadius(12f), circleColor(Expression.get("color")), circleStrokeWidth(4f), circleStrokeColor(Color.parseColor("#f59e0b")))
            )
            style.addLayer(SymbolLayer("well-labels", "well-points").withProperties(
                textField(Expression.get("name")), textFont(arrayOf("Noto Sans Regular")), textSize(12f),
                textOffset(arrayOf(0f, 1.5f)), textColor(Color.rgb(36, 78, 60)), textHaloColor(Color.WHITE), textHaloWidth(1f)
            ).also { it.minZoom = 15f })
        }
    }
    LaunchedEffect(state.document.toString(), state.highlightedIds, map) {
        map?.style?.getSourceAs<GeoJsonSource>("well-points")?.setGeoJson(pointFeatures(state.document, state.highlightedIds))
    }
    LaunchedEffect(state.focus, map) {
        state.focus?.let { map?.animateCamera(CameraUpdateFactory.newLatLngZoom(LatLng(it[0], it[1]), it[2])) }
    }
    AndroidView(factory = { view }, modifier = modifier.semantics { contentDescription = "Карта" })
}

private fun pointFeatures(document: JSONObject, highlightedIds: Set<String> = emptySet()): FeatureCollection = FeatureCollection.fromFeatures(
    document.getJSONObject("points").items().map { (_, raw) ->
        val p = raw as JSONObject
        val id = p.getString("id")
        Feature.fromGeometry(Point.fromLngLat(p.getDouble("lng"), p.getDouble("lat"))).also {
            it.addStringProperty("pointId", id); it.addStringProperty("name", p.textValue("name"))
            it.addStringProperty("color", expandedPointColor(p.optString("color")))
            it.addBooleanProperty("highlighted", id in highlightedIds)
        }
    }
)

internal fun mapStyle(vm: NativeViewModel, areas: List<JSONObject>): String {
    val sources = JSONObject(); val layers = JSONArray()
    layers.put(JSONObject("""{"id":"background","type":"background","paint":{"background-color":"#f5f2e9"}}"""))
    for (area in areas) {
        val id = area.getString("id"); val source = "area-$id"
        val tiles = android.net.Uri.fromFile(vm.repo.areaDirectory(id)).toString().trimEnd('/') + "/{z}/{x}/{y}.pbf"
        sources.put(source, JSONObject().put("type", "vector").put("tiles", JSONArray().put(tiles)).put("maxzoom", area.optInt("maxZoom", 14)).put("bounds", JSONArray().put(area.getJSONArray("bounds").getDouble(1)).put(area.getJSONArray("bounds").getDouble(0)).put(area.getJSONArray("bounds").getDouble(3)).put(area.getJSONArray("bounds").getDouble(2))))
        for ((dataLayer, type, paint) in listOf(
            Triple("landcover", "fill", """{"fill-color":"#e0ead5"}"""),
            Triple("landuse", "fill", """{"fill-color":"#e8e4d9"}"""),
            Triple("water", "fill", """{"fill-color":"#aad4df"}"""),
            Triple("building", "fill", """{"fill-color":"#d3c9b9","fill-outline-color":"#c4b8a5"}"""),
            Triple("waterway", "line", """{"line-color":"#91c4d2","line-width":1}"""),
            Triple("transportation", "line", """{"line-color":"#fffaf0","line-width":2}"""),
            Triple("boundary", "line", """{"line-color":"#ad9cac","line-width":0.7}""")
        )) layers.put(JSONObject().put("id", "$source-$dataLayer").put("source", source).put("source-layer", dataLayer).put("type", type).put("paint", JSONObject(paint)))
        for (label in listOf("place", "transportation_name")) layers.put(JSONObject().put("id", "$source-label-$label").put("source", source).put("source-layer", label).put("type", "symbol")
            .put("layout", JSONObject("""{"text-field":["coalesce",["get","name:ru"],["get","name"],""],"text-font":["Noto Sans Regular"],"text-size":12,"symbol-placement":"${if (label == "place") "point" else "line"}"}"""))
            .put("paint", JSONObject("""{"text-color":"#43564b","text-halo-color":"#ffffff","text-halo-width":1}""")))
    }
    sources.put("online", JSONObject("""{"type":"raster","tiles":["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],"tileSize":256,"maxzoom":18,"attribution":"© OpenStreetMap contributors · OpenFreeMap"}"""))
    layers.put(JSONObject("""{"id":"online","type":"raster","source":"online"}"""))
    return JSONObject().put("version", 8).put("glyphs", "asset://fonts/{fontstack}/{range}.pbf").put("sources", sources).put("layers", layers).toString()
}
