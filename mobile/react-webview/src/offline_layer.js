import * as p from 'protomaps-leaflet';
export { createCachedTileLayer, browsingTileCache } from './cached_tiles.js';

// OpenMapTiles layers, Canvas rendering and system fonts: no online fonts/sprites.
export function createOfflineLayer(getTile, maxZoom = 14) {
    const layer = p.leafletLayer({
        url: 'https://offline.invalid/{z}/{x}/{y}.pbf', levelDiff: 0, maxDataZoom: maxZoom,
        zIndex: 1,
        attribution: '© OpenStreetMap contributors · <a href="https://openfreemap.org">OpenFreeMap</a>',
        backgroundColor: '#f5f2e9',
        paintRules: [
            { dataLayer: 'landcover', symbolizer: new p.PolygonSymbolizer({ fill: '#e0ead5' }) },
            { dataLayer: 'landuse', symbolizer: new p.PolygonSymbolizer({ fill: '#e8e4d9' }) },
            { dataLayer: 'water', symbolizer: new p.PolygonSymbolizer({ fill: '#aad4df' }) },
            { dataLayer: 'waterway', symbolizer: new p.LineSymbolizer({ color: '#91c4d2', width: 1 }) },
            { dataLayer: 'building', symbolizer: new p.PolygonSymbolizer({ fill: '#d3c9b9', stroke: '#c4b8a5', width: 0.4 }) },
            { dataLayer: 'transportation', symbolizer: new p.LineSymbolizer({ color: '#d6c6a9', width: z => z > 12 ? 3 : 1.5 }) },
            { dataLayer: 'transportation', symbolizer: new p.LineSymbolizer({ color: '#fffaf0', width: z => z > 12 ? 1.8 : 0.7 }) },
            { dataLayer: 'boundary', symbolizer: new p.LineSymbolizer({ color: '#ad9cac', width: 0.7 }) },
        ],
        labelRules: [
            { dataLayer: 'place', symbolizer: new p.CenteredTextSymbolizer({ labelProps: ['name:ru', 'name'], font: '13px sans-serif', fill: '#43564b', stroke: '#ffffff', width: 2 }) },
            { dataLayer: 'transportation_name', minzoom: 13, symbolizer: new p.LineLabelSymbolizer({ labelProps: ['name:ru', 'name'], font: '11px sans-serif', fill: '#6f695c', stroke: '#ffffff', width: 1 }) },
        ],
    });
    const source = { async get(coords, size) {
        const data = await getTile(`${coords.z}/${coords.x}/${coords.y}`);
        if (!data) return new Map();
        // ZxySource also decodes data URLs; no network request is made.
        return new p.ZxySource(`data:application/x-protobuf;base64,${data}`, false).get(coords, size);
    } };
    layer.views.set('', new p.View(new p.TileCache(source, 256), maxZoom, 0));
    return layer;
}
