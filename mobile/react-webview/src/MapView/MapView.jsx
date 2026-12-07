import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

const TILE_URL = "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png";

function makeId() {
    return crypto.randomUUID();
}
export default function MapView() {
    const mapElRef = useRef(null);

    const mapRef = useRef(null);
    const markerLayerRef = useRef(null);

    const pointsRef = useRef(new Map());
    const markersRef = useRef(new Map());

    const [activeId, setActiveId] = useState(null);
    const activeIdRef = useRef(null);


    useEffect(() => {

        activeIdRef.current = activeId;
        if (!mapElRef.current || mapRef.current) return;

        const map = L.map(mapElRef.current, {
            zoomControl: false,
            preferCanvas: true,
            minZoom: 0,
            maxZoom: 18,
        }).setView([59.93, 30.34], 12);

        mapRef.current = map;

        L.tileLayer(TILE_URL, { subdomains: "abcd", maxZoom: 19 }).addTo(map);

        map.doubleClickZoom.disable();

        const markerLayer = L.layerGroup().addTo(map);
        markerLayerRef.current = markerLayer;


        const onMarkerClick = (e) => {
            const id = e.target?.options?.pointId;
            if (!id) return;

            setActiveId(id);

            const point = pointsRef.current.get(id);

            console.log("Selected point:", point);
        };

        const createMarkerForPoint = (point) => {
            const marker = L.marker([point.lat, point.lng], { pointId: point.id });
            marker.on("click", onMarkerClick);
            marker.addTo(markerLayer);
            markersRef.current.set(point.id, marker);
        };

        const onDblClick = (e) => {
            const id = makeId();
            const point = {
                id,
                lat: e.latlng.lat,
                lng: e.latlng.lng,
                name: null,
                deep : null,
                filters : null,
                debit : null,
                comments : null,
                color : null,
                fileName : null
            };

            pointsRef.current.set(id, point);

            createMarkerForPoint(point);

            setActiveId(id);

            console.log("Points ref:", pointsRef);
            console.log("activeId:", activeId);
            console.log("markersRef:", markersRef);

        };

        map.on("dblclick", onDblClick);

        return () => {
            map.off("dblclick", onDblClick);

            for (const marker of markersRef.current.values()) {
                marker.off("click", onMarkerClick);
            }

            markersRef.current.clear();
            pointsRef.current.clear();

            markerLayer.clearLayers();
            map.remove();

            markerLayerRef.current = null;
            mapRef.current = null;
        };
    }, []);

    const updateActivePoint = (patch) => {
        const id = activeIdRef.current;
        if (!id) return;

        const old = pointsRef.current.get(id);
        if (!old) return;

        const next = { ...old, ...patch };
        pointsRef.current.set(id, next);

        if (patch.lat != null || patch.lng != null) {
            const marker = markersRef.current.get(id);
            if (marker) marker.setLatLng([next.lat, next.lng]);
        }
    };

    return (
        <div style={{ height: "100vh", position: "relative" }}>
            <div ref={mapElRef} style={{ height: "100%" }} />

            <div style={{ position: "absolute", zIndex:100000, top: 120, left: 120, padding: 8, background: "white" }}>
                <div>Active: {activeId || "—"}</div>

                <button
                    onClick={() => updateActivePoint({ depth: 10 })}
                    disabled={!activeId}
                >
                    set depth=10
                </button>
            </div>
        </div>
    );
}
