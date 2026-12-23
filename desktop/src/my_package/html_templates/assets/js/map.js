// Функция для экранирования HTML (защита от XSS)
function escapeHtml(unsafe) {
    return String(unsafe || '')
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// Инициализация карты
var worldBounds = [[-85.05112878, -180], [85.05112878, 180]];
var map = L.map('map', {
    minZoom: 2, maxZoom: 18, preferCanvas: true,
    maxBounds: worldBounds, maxBoundsViscosity: 1, bounceAtZoomLimits: false
}).setView([59.93, 30.34], 12);
// The world must cover the viewport without wrapping or empty bands.
// Recalculate only on layout changes, never after panning or zooming.
function updateMapSize() {
    map.invalidateSize({ pan: false });
    const size = map.getSize();
    const minZoom = Math.max(0, Math.ceil(Math.log2(Math.max(size.x, size.y, 256) / 256)));
    if (map.getMinZoom() !== minZoom) map.setMinZoom(minZoom);
    map.panInsideBounds(worldBounds, { animate: false });
}
if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(function() { requestAnimationFrame(updateMapSize); }).observe(document.getElementById('map'));
}
requestAnimationFrame(updateMapSize);
map.attributionControl.setPrefix('<a href="https://leafletjs.com" title="A JavaScript library for interactive maps">Leaflet</a>');
var markerRenderer = L.canvas({ padding: 0.5, tolerance: 2 });
var markers = L.featureGroup().addTo(map);
var markerLabels = L.layerGroup().addTo(map);
var selectedMarkerIds = [];
var activePointId = null;
var pointViewToRestore = null;
var activePopup = null;
var markerData = [];
var selectedFilterColors = new Set();
const markerIndex = new Map();

let navTreeScheduled = false;
let selectedListScheduled = false;
let markerQueueHandle = null;
const markerQueue = [];
let markerQueueOffset = 0;
const MARKER_BATCH_SIZE = 400;
const POINT_LABEL_MIN_ZOOM = 15;
const DEFAULT_MARKER_COLOR = '#4361ee';
const pointFilterNames = {all:'Все точки', files:'С вложениями', hidden:'Скрытые на карте', selected:'Выбранные'};

function normalizeMarkerColor(color) {
    const normalized = String(color || '').trim();
    return /^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(normalized)
        ? normalized
        : DEFAULT_MARKER_COLOR;
}

function getMarkerById(id) {
    return markerIndex.get(id) || markerData.find(function(marker) { return marker.id === id; });
}

function getSelectedMarkerIds() {
    return selectedMarkerIds.slice();
}

function shouldShowPointLabels() {
    return map.getZoom() >= POINT_LABEL_MIN_ZOOM;
}

function createPointLabel(markerInfo) {
    if (!markerInfo || !markerInfo.name) {
        return null;
    }

    return L.marker([markerInfo.lat, markerInfo.lng], {
        icon: L.divIcon({
            className: 'point-name-label-icon',
            html: `<span class="point-name-label-text">${escapeHtml(String(markerInfo.name))}</span>`,
            iconSize: [0, 0],
            iconAnchor: [-10, 6]
        }),
        interactive: false,
        keyboard: false,
        zIndexOffset: 1000
    });
}

function updatePointLabelVisibility(markerInfo) {
    if (!markerInfo || !markerInfo.labelMarker) {
        return;
    }

    const visible = markerInfo.visible && matchesPointFilters(markerInfo) && shouldShowPointLabels();
    const labelIsVisible = markerLabels.hasLayer(markerInfo.labelMarker);

    if (visible && !labelIsVisible) {
        markerLabels.addLayer(markerInfo.labelMarker);
    } else if (!visible && labelIsVisible) {
        markerLabels.removeLayer(markerInfo.labelMarker);
    }
}

function refreshPointLabel(markerInfo) {
    if (!markerInfo) {
        return;
    }

    if (markerInfo.labelMarker) {
        markerLabels.removeLayer(markerInfo.labelMarker);
        markerInfo.labelMarker = null;
    }

    markerInfo.labelMarker = createPointLabel(markerInfo);
    updatePointLabelVisibility(markerInfo);
}

function updateAllPointLabels() {
    markerData.forEach(updatePointLabelVisibility);
}

var bridge = null;
var mapInitialized = false;
var colorChangeQueue = [];
var colorChangeTimer = null;
var currentLayer = null;
var currentMode = null;
var savedMapLayer = null;
var forcedOffline = false;
var addPointClickEnabled = false;
var connectivityState = {
    isOnline: false,
    lastChecked: 0
};
var webChannelInstance = null;

function setBridge(instance) {
    if (instance) {
        bridge = instance;
        window.bridge = instance;
    }
}

function getBridge() {
    return window.bridge || bridge;
}

function getTileFromBridge(url) {
    try {
        var activeBridge = getBridge();
        if (!activeBridge || typeof activeBridge.getTile !== 'function') {
            return Promise.resolve('');
        }

        return new Promise(function(resolve, reject) {
            // Qt WebChannel returns slot results through a callback.
            var result = activeBridge.getTile(url, resolve);
            if (result && typeof result.then === 'function') {
                result.then(resolve, reject);
            } else if (typeof result === 'string') {
                resolve(result);
            }
        });
    } catch (error) {
        console.error('Ошибка обращения к bridge.getTile:', error);
        return Promise.resolve('');
    }
}

// The desktop config chooses OSM by default or authenticated CARTO.
var onlineBasemap = window.onlineBasemap;

// Оптимизированный офлайн-слой
var OfflineTileLayer = L.TileLayer.extend({
    initialize: function(options) {
        L.TileLayer.prototype.initialize.call(this, '', options);
        this._tileCache = {};
    },

createTile: function (coords, done) {
    var tile = L.DomUtil.create('canvas', 'leaflet-tile');
    var ctx = tile.getContext('2d');
    var size = this.getTileSize();
    tile.width = size.x;
    tile.height = size.y;

    var url = this.getTileUrl(coords);

    // Проверяем кэш сначала
    if (this._tileCache[url]) {
        var img = new Image();
        img.onload = function() {
            ctx.drawImage(img, 0, 0);
            done(null, tile);
        };
        img.src = this._tileCache[url];
        return tile;
    }

    // Запрашиваем тайл через bridge
    if (getBridge()) {
        getTileFromBridge(url)
            .then(function(dataUrl) {
                if (dataUrl && dataUrl.startsWith('data:')) {
                    // Сохраняем в кэш
                    this._tileCache[url] = dataUrl;

                    var img = new Image();
                    img.onload = function() {
                        ctx.drawImage(img, 0, 0);
                        done(null, tile);
                    };
                    img.onerror = function() {
                        showOfflineTile(tile, done);
                    };
                    img.src = dataUrl;
                } else {
                    showOfflineTile(tile, done);
                }
            }.bind(this))
            .catch(function(error) {
                console.error('Ошибка при запросе тайла:', error);
                showOfflineTile(tile, done);
            });
    } else {
        showOfflineTile(tile, done);
    }

    return tile;
},

_update: function() {
    this._tileCache = {};
    L.TileLayer.prototype._update.call(this);
}
});

function showOfflineTile(tile, done) {
var ctx = tile.getContext('2d');
ctx.fillStyle = '#f8f9fa';
ctx.fillRect(0, 0, 256, 256);
ctx.fillStyle = '#6c757d';
ctx.font = '12px Arial';
ctx.textAlign = 'center';
ctx.fillText('Офлайн', 128, 128);
done(null, tile);
}

// Генерация URL для CartoDB Voyager
function getCartoDBTileUrl(coords) {
var zoom = coords.z;
var x = coords.x;
var y = coords.y;

// CartoDB Voyager URL pattern
var subdomain = 'abcd'[Math.abs(x + y) % 4];
return `https://${subdomain}.basemaps.cartocdn.com/rastertiles/voyager/${zoom}/${x}/${y}.png`;
}

// Функция для получения текущих границ карты
function getCurrentBounds() {
var bounds = map.getBounds();
return {
    north: bounds.getNorth(),
    south: bounds.getSouth(),
    east: bounds.getEast(),
    west: bounds.getWest()
};
}

// Функция для получения текущего zoom уровня
function getCurrentZoom() {
return map.getZoom();
}

function focusOnCoordinates(lat, lng, zoom) {
    if (!isFinite(lat) || !isFinite(lng)) {
        return;
    }

    var targetZoom = typeof zoom === 'number' ? zoom : map.getZoom();
    map.setView([lat, lng], targetZoom || 12);
}

// Отслеживание изменений карты для обновления границ
map.on('moveend', function() {
updateMapBounds();
});

map.on('zoomend', function() {
updateMapBounds();
updateAllPointLabels();
});

function updateMapBounds() {
var bounds = getCurrentBounds();
var zoom = getCurrentZoom();
// Можно отправить данные обратно в Python при необходимости
console.log("Границы обновлены:", bounds, "Zoom:", zoom);
}

// Инициализация начальных границ
updateMapBounds();

// Инициализация WebChannel
function bindBridge(channel) {
    webChannelInstance = channel;
    setBridge(channel.objects.bridge);
    console.log("WebChannel инициализирован");
    if (typeof window.onBridgeReady === 'function') {
        window.onBridgeReady();
    }
    initMap();
}

function ensureWebChannel() {
    if (webChannelInstance && webChannelInstance.objects && webChannelInstance.objects.bridge) {
        bindBridge(webChannelInstance);
        return;
    }

    if (typeof qt !== 'undefined' && qt.webChannelTransport) {
        new QWebChannel(qt.webChannelTransport, bindBridge);
    } else {
        console.error("WebChannel не доступен");
        initMap();
    }
}

ensureWebChannel();

function initMap() {
if (mapInitialized) {
    return;
}
mapInitialized = true;

// Online browsing starts immediately; saved areas remain as a fallback.
handleConnectivityChange();

// Инициализируем точки
initPoints();

// Запускаем мониторинг подключений
startConnectivityMonitoring();

// Инициализируем обработчики событий для файлов
initFileHandlers();
}

function initFileHandlers() {
    // Обработчики для открытия файлов и папок через делегирование
    document.addEventListener('click', function(event) {
        const target = event.target;

        // Обработка кнопки "Открыть"
        if (target.classList.contains('open-doc')) {
            const fileName = target.getAttribute('data-filename');
            if (fileName) {
                openFile(fileName);
            }
            event.preventDefault();
        }

        // Обработка кнопки "Показать в проводнике"
        if (target.classList.contains('open-folder')) {
            const fileName = target.getAttribute('data-filename');
            if (fileName) {
                openFileLocation(fileName);
            }
            event.preventDefault();
        }
    });
}

function startConnectivityMonitoring() {
window.addEventListener('online', handleConnectivityChange);
window.addEventListener('offline', handleConnectivityChange);
window.addEventListener('focus', function() {
    handleConnectivityChange();
    if (currentLayer) currentLayer.redraw();
});
}

function handleConnectivityChange() {
connectivityState.isOnline = navigator.onLine;
connectivityState.lastChecked = Date.now();
if (connectivityState.isOnline && !forcedOffline) switchToOnlineLayer(false);
else switchToOfflineLayer();
}

function refreshSavedMapLayer() {
if (savedMapLayer) { map.removeLayer(savedMapLayer); savedMapLayer = null; }
if (offlineVectorAvailable) {
    savedMapLayer = IntaractOffline.createOfflineLayer(function(key) {
        return new Promise(function(resolve) {
            var activeBridge = getBridge();
            if (activeBridge) activeBridge.getVectorTile(key, resolve);
            else resolve('');
        });
    });
    savedMapLayer.options.noWrap = true;
    savedMapLayer.options.bounds = worldBounds;
} else if (currentMode === 'offline') {
    // Preserve access to raster areas saved by older application versions.
    savedMapLayer = new OfflineTileLayer({ attribution: 'Карта на устройстве · © OpenStreetMap · CARTO', minZoom: 0, maxZoom: 18, zIndex: 1, noWrap: true, bounds: worldBounds });
    savedMapLayer.getTileUrl = function(coords) { return getCartoDBTileUrl(coords); };
}
if (savedMapLayer) savedMapLayer.addTo(map);
}

function setBrowsingMode(mode) {
var changed = currentMode !== mode;
currentMode = mode;
if (!currentLayer) {
    refreshSavedMapLayer();
    currentLayer = IntaractOffline.createCachedTileLayer(L, onlineBasemap.url, Object.assign({}, onlineBasemap.options, { noWrap: true, bounds: worldBounds }), {
        cacheVersion: onlineBasemap.name === 'OpenStreetMap' ? 'native-identification-v1' : undefined,
        online: function() { return currentMode === 'online' && navigator.onLine; }
    });
    currentLayer.addTo(map);
} else if (changed) {
    refreshSavedMapLayer();
    currentLayer.redraw();
}
updateOnlineStatus();
}

function switchToOfflineLayer(manual) {
if (manual === true) forcedOffline = true;
setBrowsingMode('offline');
}

function switchToOnlineLayer(manual) {
if (manual !== false) forcedOffline = false;
setBrowsingMode(navigator.onLine && !forcedOffline ? 'online' : 'offline');
}

function updateOnlineStatus() {
var statusElement = document.getElementById('offline-status');
if (currentMode === 'online') {
    statusElement.textContent = onlineBasemap.name + ' · Подгрузка при просмотре';
    statusElement.className = 'offline-status online';
} else {
    statusElement.textContent = 'Кэш и скачанные карты · ' + (forcedOffline ? 'Выбран офлайн-режим' : 'Нет подключения');
    statusElement.className = 'offline-status offline';
}
}

function scheduleMarkerQueue() {
    if (markerQueueHandle) return;

    if (typeof requestIdleCallback === 'function') {
        markerQueueHandle = requestIdleCallback(processMarkerQueue, { timeout: 120 });
    } else {
        markerQueueHandle = setTimeout(processMarkerQueue, 16);
    }
}

function enqueueMarkers(points) {
    if (!points || !points.length) return;

    markerQueue.push(...points);
    scheduleMarkerQueue();
}

function processMarkerQueue(deadline) {
    markerQueueHandle = null;
    let processed = 0;
    let shouldYield = false;

    // Индекс вместо shift(): при тысячах точек это сохраняет очередь линейной.
    while (markerQueueOffset < markerQueue.length && !shouldYield) {
        const point = markerQueue[markerQueueOffset++];
        addMarker(
            point.lat,
            point.lng,
            point.name,
            point.id,
            point.deep,
            point.filters,
            point.debit,
            point.comments,
            point.color,
            point.fileName,
            point.fileNames || [],
            true
        );

        processed++;

        if (deadline && typeof deadline.timeRemaining === 'function') {
            shouldYield = deadline.timeRemaining() <= 1;
        } else {
            shouldYield = processed >= MARKER_BATCH_SIZE;
        }
    }

    if (markerQueueOffset < markerQueue.length) {
        scheduleMarkerQueue();
    } else {
        markerQueue.length = 0;
        markerQueueOffset = 0;
        if (pointViewToRestore) {
            selectedMarkerIds = pointViewToRestore.selected.filter(id => markerIndex.has(id));
            markerData.forEach(marker => {
                if (pointViewToRestore.visibility.has(marker.id)) marker.visible = pointViewToRestore.visibility.get(marker.id);
            });
            const active = getMarkerById(pointViewToRestore.active);
            const scrollTop = pointViewToRestore.scrollTop;
            pointViewToRestore = null;
            if (active) showPointInfo(active);
            requestAnimationFrame(() => { document.getElementById('nav-tree-content').scrollTop = scrollTop; });
        }
        updateNavTree();
        updateSelectedPointsList();
    }
}

// Инициализация точек
function initPoints() {
if (typeof initialMarkerData !== 'undefined' && initialMarkerData.length > 0) {
    enqueueMarkers(initialMarkerData);
    initialMarkerData = [];
}
}

// Добавление маркера
function addMarker(lat, lng, name, id, deep, filters, debit, comments, color, fileName, fileNames, skipUiUpdate) {
color = normalizeMarkerColor(color);
if (id && markerIndex.has(id)) {
    updateMarkerData({ id, lat, lng, name, deep, filters, debit, comments, color, fileName, fileNames });
    return getMarkerById(id).marker;
}

var marker = L.circleMarker([lat, lng], {
    radius: 6,
    color: '#ffffff',
    weight: 2,
    fillColor: color,
    fillOpacity: 1,
    renderer: markerRenderer
});

markers.addLayer(marker);

const tooltipParts = [];
if (name) {
    tooltipParts.push(`<strong>${escapeHtml(String(name))}</strong>`);
}
if (deep !== undefined && deep !== null && deep !== '') {
    tooltipParts.push(`Глубина: ${escapeHtml(String(deep))}`);
}
if (tooltipParts.length) {
    marker.bindTooltip(tooltipParts.join('<br>'), {
        direction: 'top',
        opacity: 0.95,
        sticky: true
    });
}

// Сохраняем данные маркера
var markerInfo = {
    id: id,
    lat: lat,
    lng: lng,
    name: name,
    marker: marker,
    deep: deep,
    filters: filters,
    debit: debit,
    comments: comments,
    color: color,
    fileName: fileName || null,
    fileNames: fileNames || [],
    labelMarker: null,
    visible: true
};

markerData.push(markerInfo);
markerIndex.set(id, markerInfo);
refreshPointLabel(markerInfo);

// Добавляем обработчик клика для показа информации
    marker.on('click', function(event) {
        const original = event && event.originalEvent;
        focusPoint(markerInfo, original && (original.ctrlKey || original.metaKey || original.shiftKey), false);
    });

    if (!skipUiUpdate) {
        updateNavTree();
        updateSelectedPointsList();
    }
    return marker;
}

function updateMarkerData(updatedPoint) {
if (!updatedPoint || !updatedPoint.id) {
    return;
}

var marker = getMarkerById(updatedPoint.id);
if (!marker) {
    return;
}

marker.name = updatedPoint.name;
marker.deep = updatedPoint.deep;
marker.filters = updatedPoint.filters;
marker.debit = updatedPoint.debit;
marker.comments = updatedPoint.comments;
marker.color = normalizeMarkerColor(updatedPoint.color);
marker.fileNames = updatedPoint.fileNames || [];
marker.fileName = updatedPoint.fileName || null;
marker.lat = updatedPoint.lat !== undefined ? updatedPoint.lat : marker.lat;
marker.lng = updatedPoint.lng !== undefined ? updatedPoint.lng : marker.lng;

 marker.marker.setStyle({
     fillColor: marker.color,
     color: '#ffffff'
 });
marker.marker.setLatLng([marker.lat, marker.lng]);
refreshPointLabel(marker);

const tooltipParts = [];
if (marker.name) {
    tooltipParts.push(`<strong>${escapeHtml(String(marker.name))}</strong>`);
}
if (marker.deep !== undefined && marker.deep !== null && marker.deep !== '') {
    tooltipParts.push(`Глубина: ${escapeHtml(String(marker.deep))}`);
}
if (tooltipParts.length) {
    marker.marker.bindTooltip(tooltipParts.join('<br>'), {
        direction: 'top',
        opacity: 0.95,
        sticky: true
    });
} else {
    marker.marker.unbindTooltip();
}

updateNavTree();
updateSelectedPointsList();

if (activePointId === marker.id) {
    showPointInfo(marker);
}
}

function removeSelectedPoints() {
   selectedMarkerIds.slice().forEach(markerId => {
    const marker = getMarkerById(markerId);
    if (marker) {
        var activeBridge = getBridge();
        if (activeBridge) {
            activeBridge.removePoint(marker.id);
        }
    }
   });
}

function clearMarkers() {
pointViewToRestore = null;
markerQueue.length = 0;
markerQueueOffset = 0;
markers.clearLayers();
markerLabels.clearLayers();
markerData = [];
markerIndex.clear();
selectedMarkerIds = [];
updateNavTree();
updateSelectedPointsList();
closePointInfo();
}

function updateNavTree() {
    if (navTreeScheduled) return;
    navTreeScheduled = true;
    requestAnimationFrame(renderNavTree);
}

function pointFiles(marker) {
    return marker.fileNames && marker.fileNames.length ? marker.fileNames : (marker.fileName ? [marker.fileName] : []);
}

function hasPointValue(value) {
    return value !== undefined && value !== null && String(value).trim() !== '';
}

function pointCoordinates(marker, precision) {
    const lat = Number(marker.lat), lng = Number(marker.lng);
    return hasPointValue(marker.lat) && hasPointValue(marker.lng) && Number.isFinite(lat) && Number.isFinite(lng)
        ? `${lat.toFixed(precision)}, ${lng.toFixed(precision)}` : 'Координаты не указаны';
}

function pointSummary(marker) {
    const parts = [];
    if (hasPointValue(marker.deep)) parts.push(`Глубина ${marker.deep} м`);
    const files = pointFiles(marker);
    if (files.length) parts.push(`Файлов: ${files.length}`);
    return parts.length ? parts.join(' · ') : pointCoordinates(marker, 4);
}

function matchesPointFilters(marker) {
    const query = document.getElementById('search-input').value.toLowerCase().trim();
    const kind = document.getElementById('point-filter').value;
    if (selectedFilterColors.size && !selectedFilterColors.has(normalizeMarkerColor(marker.color).toLowerCase())) return false;
    if (kind === 'files' && !pointFiles(marker).length) return false;
    if (kind === 'hidden' && marker.visible) return false;
    if (kind === 'selected' && !selectedMarkerIds.includes(marker.id)) return false;
    return !query || [marker.name, marker.comments, marker.filters, marker.deep, marker.debit, ...pointFiles(marker)]
        .some(value => String(value == null ? '' : value).toLowerCase().includes(query));
}

function filteredPoints() { return markerData.filter(matchesPointFilters); }

function updatePointFilterControl() {
    const control = document.getElementById('point-filter');
    control.textContent = (pointFilterNames[control.value] || pointFilterNames.all) + ' ▾';
    Object.keys(pointFilterNames).forEach(value => {
        document.getElementById('filter-' + value).setAttribute('aria-selected', String(control.value === value));
    });
}

function refreshFilteredMarkers() {
    markerData.forEach(marker => {
        if (marker.visible && matchesPointFilters(marker)) {
            if (!markers.hasLayer(marker.marker)) markers.addLayer(marker.marker);
        } else if (markers.hasLayer(marker.marker)) markers.removeLayer(marker.marker);
        updatePointLabelVisibility(marker);
    });
}

function renderColorFilters() {
    const container = document.getElementById('color-filters');
    const focusedColor = document.activeElement && document.activeElement.getAttribute('data-filter-color');
    const counts = new Map();
    markerData.forEach(marker => {
        const color = normalizeMarkerColor(marker.color).toLowerCase();
        counts.set(color, (counts.get(color) || 0) + 1);
    });
    selectedFilterColors.forEach(color => { if (!counts.has(color)) counts.set(color, 0); });
    const names = {'#4361ee':'Синий', '#ff4757':'Красный', '#2ed573':'Зелёный', '#ffa502':'Оранжевый', '#a55eea':'Фиолетовый', '#00d2d3':'Бирюзовый'};
    container.innerHTML = '';
    function chip(color, count) {
        const button = document.createElement('button');
        button.className = 'filter-chip';
        button.setAttribute('data-filter-color', color);
        button.setAttribute('aria-pressed', String(color ? selectedFilterColors.has(color) : !selectedFilterColors.size));
        button.setAttribute('aria-label', color ? `${names[color] || color}: ${count}` : 'Все цвета');
        button.title = color ? (names[color] || color) : 'Все цвета';
        if (color) button.innerHTML = `<span class="marker-color" style="background:${color}"></span>${count}`;
        else button.textContent = 'Все';
        button.onclick = function() {
            if (!color) selectedFilterColors.clear();
            else if (selectedFilterColors.has(color)) selectedFilterColors.delete(color);
            else selectedFilterColors.add(color);
            updateNavTree();
        };
        container.appendChild(button);
        if (focusedColor === color) button.focus({preventScroll:true});
    }
    chip('', markerData.length);
    counts.forEach((count, color) => chip(color, count));
}

function focusPoint(marker, additive, panToPoint) {
    if (additive) toggleMarkerSelection(marker.id);
    setMarkerVisibility(marker.id, true);
    showPointInfo(marker);
    requestAnimationFrame(() => {
        if (panToPoint) map.panTo(marker.marker.getLatLng());
        else map.panInside(marker.marker.getLatLng(), { padding: [30, 30] });
    });
}

function renderNavTree() {
    navTreeScheduled = false;
    const navTree = document.getElementById('nav-tree');
    const scrollContainer = document.getElementById('nav-tree-content');
    const scrollTop = scrollContainer.scrollTop;
    const focused = document.activeElement;
    const focusedRow = focused && focused.closest('#nav-tree li[data-point-id]');
    const focusedId = focusedRow && focusedRow.getAttribute('data-point-id');
    const focusedControl = focusedRow ? Array.prototype.indexOf.call(focusedRow.children, focused) : -1;
    let restoreFocus = null;
    navTree.innerHTML = '';
    document.getElementById('points-count').textContent = String(markerData.length);
    updatePointFilterControl();
    renderColorFilters();
    refreshFilteredMarkers();
    const filtered = filteredPoints();
    const filtering = selectedFilterColors.size > 0 || document.getElementById('point-filter').value !== 'all' || !!document.getElementById('search-input').value.trim();
    document.getElementById('filter-summary').textContent = `В списке: ${filtered.length} из ${markerData.length}`;
    document.getElementById('reset-filters').hidden = !filtering;
    document.getElementById('select-all-btn').textContent = filtering ? 'Выбрать найденные' : 'Выбрать все';
    ['select-all-btn', 'fit-points-btn', 'show-all-btn', 'hide-all-btn'].forEach(id => { document.getElementById(id).disabled = !filtered.length; });
    if (!filtered.length) {
        const emptyItem = document.createElement('li');
        emptyItem.className = 'empty';
        emptyItem.textContent = markerData.length ? 'По выбранным условиям точек не найдено. Измените или сбросьте фильтры.' : 'Пока нет точек. Добавьте первую двойным щелчком по карте или по координатам.';
        navTree.appendChild(emptyItem);
        return;
    }
    const fragment = document.createDocumentFragment();
    filtered.forEach(marker => {
        const row = document.createElement('li');
        row.setAttribute('data-point-id', String(marker.id));
        if (selectedMarkerIds.includes(marker.id)) row.classList.add('selected');
        if (activePointId === marker.id) row.classList.add('active');
        if (!marker.visible) row.classList.add('is-hidden');

        const name = String(marker.name || 'Без названия');
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'point-check';
        checkbox.checked = selectedMarkerIds.includes(marker.id);
        checkbox.setAttribute('aria-label', `Выбрать точку «${name}»`);
        checkbox.onchange = () => toggleMarkerSelection(marker.id);

        const info = document.createElement('button');
        info.className = 'marker-info';
        info.setAttribute('aria-label', `Открыть карточку «${name}»`);
        info.innerHTML = `<span class="marker-color" style="background:${normalizeMarkerColor(marker.color)}"></span>
            <span class="marker-text"><span class="point-name">${escapeHtml(name)}</span>
            <span class="point-meta">${escapeHtml(pointSummary(marker))}</span></span>`;
        info.onclick = event => focusPoint(marker, event.ctrlKey || event.metaKey || event.shiftKey, true);

        const visibility = document.createElement('button');
        visibility.className = 'point-visibility' + (marker.visible ? '' : ' is-hidden');
        visibility.title = marker.visible ? 'Скрыть точку на карте' : 'Показать точку на карте';
        visibility.setAttribute('aria-label', visibility.title + ': ' + name);
        visibility.setAttribute('aria-pressed', String(marker.visible));
        visibility.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>' + (marker.visible ? '' : '<path d="m3 3 18 18"/>') + '</svg>';
        visibility.onclick = () => toggleMarkerVisibility(marker.id);

        row.appendChild(checkbox);
        row.appendChild(info);
        row.appendChild(visibility);
        if (String(marker.id) === focusedId) restoreFocus = row.children[focusedControl];
        fragment.appendChild(row);
    });
    navTree.appendChild(fragment);
    scrollContainer.scrollTop = scrollTop;
    if (restoreFocus) restoreFocus.focus({ preventScroll: true });
}

function updateSelectedPointsList() {
    if (selectedListScheduled) return;
    selectedListScheduled = true;
    requestAnimationFrame(renderSelectedPointsList);
}

function closePopup(restoreFocus) {
    if (!activePopup) return;
    const popup = activePopup;
    activePopup = null;
    popup.panel.hidden = true;
    popup.trigger.setAttribute('aria-expanded', 'false');
    if (restoreFocus) popup.trigger.focus({ preventScroll: true });
}

function positionPopup() {
    if (!activePopup) return;
    const panel = activePopup.panel;
    const anchor = activePopup.trigger.getBoundingClientRect();
    const margin = 12, gap = 8;
    const maxWidth = Math.max(0, window.innerWidth - margin * 2);
    const maxHeight = Math.max(0, window.innerHeight - margin * 2);
    panel.style.maxWidth = maxWidth + 'px';
    panel.style.maxHeight = maxHeight + 'px';
    const bounds = panel.getBoundingClientRect();
    const width = Math.min(bounds.width, maxWidth);
    const height = Math.min(bounds.height, maxHeight);
    const below = window.innerHeight - anchor.bottom - margin - gap;
    const above = anchor.top - margin - gap;
    const preferredTop = height <= below || below >= above ? anchor.bottom + gap : anchor.top - gap - height;
    panel.style.left = Math.max(margin, Math.min(anchor.right - width, window.innerWidth - margin - width)) + 'px';
    panel.style.top = Math.max(margin, Math.min(preferredTop, window.innerHeight - margin - height)) + 'px';
}

function togglePopup(panelId, buttonId) {
    const closing = activePopup && activePopup.panelId === panelId;
    closePopup();
    if (closing) return;
    const panel = document.getElementById(panelId);
    const trigger = document.getElementById(buttonId);
    document.getElementById('search-results').style.display = 'none';
    panel.hidden = false;
    activePopup = { panelId, panel, trigger };
    trigger.setAttribute('aria-expanded', 'true');
    positionPopup();
    const first = panel.querySelector('button:not([hidden]):not(:disabled)');
    if (first) first.focus({ preventScroll: true });
}

function closeSelectionTools() {
    if (activePopup && activePopup.panelId === 'selection-colors') closePopup();
    document.getElementById('selection-colors').hidden = true;
    document.getElementById('selection-color-toggle').setAttribute('aria-expanded', 'false');
}

function closePointMenu() {
    if (activePopup && activePopup.panelId === 'point-menu') closePopup();
}

function toggleSelectionTool(panelId, buttonId) {
    if (selectedMarkerIds.length) togglePopup(panelId, buttonId);
    else closeSelectionTools();
}

function renderSelectedPointsList() {
    selectedListScheduled = false;
    if (pointViewToRestore) return;
    const count = selectedMarkerIds.length;
    document.getElementById('selection-panel').hidden = count === 0;
    document.getElementById('selection-count').textContent = String(count);
    document.getElementById('edit-selected-btn').hidden = count !== 1;
    document.getElementById('edit-selected-btn').disabled = count !== 1;
    if (!count) closeSelectionTools();
    else if (activePopup) positionPopup();
}

function closePointInfo() {
    activePointId = null;
    document.getElementById('point-card').hidden = true;
    document.getElementById('point-info').innerHTML = '';
    closePointMenu();
    requestAnimationFrame(updateMapSize);
    updateNavTree();
}

function showPointInfo(marker) {
    activePointId = marker.id;
    const card = document.getElementById('point-card');
    const wasHidden = card.hidden;
    card.hidden = false;
    const fields = [];
    if (hasPointValue(marker.deep)) fields.push(`<div><span>Глубина</span><b>${escapeHtml(String(marker.deep))} <small>м</small></b></div>`);
    if (hasPointValue(marker.debit)) fields.push(`<div><span>Дебит</span><b>${escapeHtml(String(marker.debit))}</b></div>`);
    const sections = [];
    if (hasPointValue(marker.filters)) sections.push(`<section class="info-section"><h3>Фильтры</h3><p>${escapeHtml(String(marker.filters))}</p></section>`);
    if (hasPointValue(marker.comments)) sections.push(`<section class="info-section"><h3>Комментарий</h3><p>${escapeHtml(String(marker.comments))}</p></section>`);
    const files = pointFiles(marker);
    if (files.length) {
        const items = files.map(fileName => {
            const safeName = escapeHtml(String(fileName));
            return `<div class="file-item"><span class="file-name" title="${safeName}">${safeName}</span>
                <div class="file-actions"><button class="file-action open-doc" data-filename="${safeName}">Открыть</button>
                <button class="file-action open-folder" data-filename="${safeName}">В проводнике</button></div></div>`;
        }).join('');
        sections.push(`<section class="info-section"><h3>Вложения <span class="file-count">${files.length}</span></h3><div class="files-list">${items}</div></section>`);
    }
    document.getElementById('point-info').innerHTML = `
        <h2 class="info-title"><span class="marker-color" style="background:${normalizeMarkerColor(marker.color)}"></span><span>${escapeHtml(String(marker.name || 'Без названия'))}</span></h2>
        <p class="info-coords">${pointCoordinates(marker, 6)}</p>
        ${fields.length ? `<div class="info-grid">${fields.join('')}</div>` : ''}
        ${sections.join('')}
        ${!fields.length && !sections.length ? '<p class="info-empty">Дополнительные данные пока не заполнены.</p>' : ''}`;
    closePointMenu();
    if (wasHidden) requestAnimationFrame(updateMapSize);
    updateNavTree();
}

function openFile(fileName) {
const activeBridgeForOpen = getBridge();
if (activeBridgeForOpen && typeof activeBridgeForOpen.openFileInWord === 'function') {
    activeBridgeForOpen.openFileInWord(fileName);
} else {
    console.error("Функция открытия файла недоступна");
    alert("Не удалось открыть файл. Функция недоступна.");
}
}

function openFileLocation(fileName) {
const activeBridgeForReveal = getBridge();
if (activeBridgeForReveal && typeof activeBridgeForReveal.openFileLocation === 'function') {
    activeBridgeForReveal.openFileLocation(fileName);
} else {
    console.error("Функция открытия каталога недоступна");
    alert("Не удалось открыть расположение файла. Функция недоступна.");
}
}

// Убраны глобальные экспорты функций, так как теперь используем делегирование событий
// window.openFile = openFile;
// window.openFileLocation = openFileLocation;

function toggleMarkerSelection(markerId) {
const index = selectedMarkerIds.indexOf(markerId);
if (index === -1) {
    selectedMarkerIds.push(markerId);
} else {
    selectedMarkerIds.splice(index, 1);
}
updateNavTree();
updateSelectedPointsList();
}

function selectAllMarkers() {
selectedMarkerIds = Array.from(new Set(selectedMarkerIds.concat(filteredPoints().map(marker => marker.id))));
updateNavTree();
updateSelectedPointsList();
}

function deselectAllMarkers() {
selectedMarkerIds = [];
updateNavTree();
updateSelectedPointsList();
}

function setMarkerVisibility(markerId, visible) {
const markerInfo = getMarkerById(markerId);
if (!markerInfo) {
    return;
}

markerInfo.visible = visible;
if (visible && matchesPointFilters(markerInfo)) {
    if (!markers.hasLayer(markerInfo.marker)) {
        markers.addLayer(markerInfo.marker);
    }
} else {
    if (markers.hasLayer(markerInfo.marker)) {
        markers.removeLayer(markerInfo.marker);
    }
}
updatePointLabelVisibility(markerInfo);
}

function toggleMarkerVisibility(markerId) {
const markerInfo = getMarkerById(markerId);
if (markerInfo) {
    setMarkerVisibility(markerId, !markerInfo.visible);
    updateNavTree();
}
}

function hideAllMarkers() {
filteredPoints().forEach(marker => {
    setMarkerVisibility(marker.id, false);
});
updateNavTree();
}

function showAllMarkers() {
filteredPoints().forEach(marker => {
    setMarkerVisibility(marker.id, true);
});
updateNavTree();
}

function showImportedPoints(markerIds, attempt) {
attempt = attempt || 0;
const ids = (markerIds || []).filter(Boolean);
if (ids.length === 0) {
    return;
}

const importedMarkers = ids
    .map(id => getMarkerById(id))
    .filter(Boolean);

if (importedMarkers.length < ids.length && attempt < 20) {
    setTimeout(() => showImportedPoints(ids, attempt + 1), 150);
    return;
}

if (importedMarkers.length === 0) {
    return;
}

resetPointFilters();
showAllMarkers();
selectedMarkerIds = importedMarkers.map(marker => marker.id);
updateNavTree();
updateSelectedPointsList();

const leafletMarkers = importedMarkers.map(marker => marker.marker);
const group = L.featureGroup(leafletMarkers);
if (leafletMarkers.length === 1) {
    map.setView(leafletMarkers[0].getLatLng(), Math.max(map.getZoom(), 15));
} else {
    map.fitBounds(group.getBounds().pad(0.2), { maxZoom: 15 });
}

importedMarkers.forEach(marker => {
    marker.marker.setRadius(10);
    marker.marker.setStyle({
        weight: 4,
        color: '#f59e0b',
        fillOpacity: 1
    });
});

setTimeout(() => {
    importedMarkers.forEach(marker => {
        marker.marker.setRadius(6);
        marker.marker.setStyle({
            weight: 2,
            color: '#ffffff',
            fillOpacity: 1
        });
    });
}, 4500);

showPointInfo(importedMarkers[0]);
}

function hideSelectedMarkers() {
selectedMarkerIds.forEach(id => {
    const markerInfo = getMarkerById(id);
    if (markerInfo) {
        setMarkerVisibility(id, false);
    }
});
updateNavTree();
}

function showSelectedMarkers() {
selectedMarkerIds.forEach(id => {
    const markerInfo = getMarkerById(id);
    if (markerInfo) {
        setMarkerVisibility(id, true);
    }
});
updateNavTree();
}

function changeMarkerColor(color) {
color = normalizeMarkerColor(color);
if (selectedMarkerIds.length === 0) {
    alert('Сначала выберите точки флажками в списке');
    return;
}

// Обновляем только выбранные маркеры
selectedMarkerIds.forEach(function(markerId) {
    const markerInfo = getMarkerById(markerId);
    if (markerInfo) {
        markerInfo.color = color;

        markerInfo.marker.setStyle({ fillColor: color });
    }
});

// Добавляем в очередь обновлений
colorChangeQueue.push({color: color, markerIds: [...selectedMarkerIds]});

// Запускаем таймер для отправки изменений (дебаунсинг)
if (colorChangeTimer) clearTimeout(colorChangeTimer);
colorChangeTimer = setTimeout(sendColorUpdates, 1000);

updateNavTree();
if (selectedMarkerIds.includes(activePointId)) showPointInfo(getMarkerById(activePointId));
}

function sendColorUpdates() {
var activeBridgeForColor = getBridge();
if (colorChangeQueue.length === 0 || !activeBridgeForColor) return;

// Создаем карту последних цветов для каждого маркера
const latestColors = {};
colorChangeQueue.forEach(change => {
    change.markerIds.forEach(id => {
        latestColors[id] = normalizeMarkerColor(change.color);
    });
});

// Обновляем данные маркеров
markerData.forEach(marker => {
    if (latestColors[marker.id]) {
        marker.color = latestColors[marker.id];
    }
});

const dataToSend = Object.keys(latestColors).map(id => ({
    id: id,
    color: latestColors[id]
}));

activeBridgeForColor.changeColor(JSON.stringify(dataToSend));
colorChangeQueue = [];
}

function removeMarker(id) {
const index = markerData.findIndex(m => m.id === id);
if (index !== -1) {
    if (markerData[index].labelMarker) {
        markerLabels.removeLayer(markerData[index].labelMarker);
    }
    markers.removeLayer(markerData[index].marker);
    markerData.splice(index, 1);
    markerIndex.delete(id);

    // Удаляем из выбранных, если есть
    const selectedIndex = selectedMarkerIds.indexOf(id);
    if (selectedIndex !== -1) {
        selectedMarkerIds.splice(selectedIndex, 1);
    }

    updateNavTree();
    updateSelectedPointsList();
    if (activePointId === id) closePointInfo();
}
}

function handleAddPointClick(e) {
    var activeBridge = getBridge();
    if (activeBridge) {
        activeBridge.addPoint(e.latlng.lat, e.latlng.lng);
    }
}

if (map.doubleClickZoom) map.doubleClickZoom.disable();
map.on('dblclick', function(e) {
    var activeBridge = getBridge();
    if (activeBridge && activeBridge.addPointByDoubleClick) activeBridge.addPointByDoubleClick(e.latlng.lat, e.latlng.lng);
});

function enableClickHandler() {
if (addPointClickEnabled) {
    return;
}



map.on('click', handleAddPointClick);
addPointClickEnabled = true;
}

function disableClickHandler() {
if (!addPointClickEnabled) {
    return;
}

map.off('click', handleAddPointClick);
addPointClickEnabled = false;
}

function searchPoints() {
    document.getElementById('search-results').style.display = 'none';
    updateNavTree();
}

function resetPointFilters() {
    selectedFilterColors.clear();
    document.getElementById('search-input').value = '';
    document.getElementById('point-filter').value = 'all';
    searchPoints();
}

function fitFilteredPoints() {
    const points = filteredPoints();
    if (!points.length) return;
    const bounds = L.featureGroup(points.map(point => point.marker)).getBounds();
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15 });
    closePopup();
}

// Обработчики событий для элементов управления цветом
document.getElementById('apply-color').addEventListener('click', function() {
const color = document.getElementById('marker-color').value;
changeMarkerColor(color);
closeSelectionTools();
});

// Делегирование событий для цветовых опций
document.querySelector('.color-options').addEventListener('click', function(e) {
const colorOption = e.target.closest('.color-option');
if (colorOption) {
    const color = colorOption.getAttribute('data-color');
    document.getElementById('marker-color').value = color;

    // Обновляем визуальное выделение
    document.querySelectorAll('.color-option').forEach(function(opt) {
        opt.classList.remove('selected');
        opt.setAttribute('aria-pressed', 'false');
    });
    colorOption.classList.add('selected');
    colorOption.setAttribute('aria-pressed', 'true');
}
});

document.getElementById('marker-color').addEventListener('change', function() {
const color = this.value;

// Обновляем визуальное выделение
document.querySelectorAll('.color-option').forEach(function(opt) {
    opt.classList.remove('selected');
    opt.setAttribute('aria-pressed', 'false');
    if (opt.getAttribute('data-color') === color) {
        opt.classList.add('selected');
        opt.setAttribute('aria-pressed', 'true');
    }
});
});

// Обработчики событий для поиска
document.getElementById('search-btn').addEventListener('click', searchPoints);
document.getElementById('search-input').addEventListener('input', searchPoints);
document.getElementById('point-filter').addEventListener('change', searchPoints);
document.getElementById('point-filter').addEventListener('click', function() { togglePopup('filter-menu', 'point-filter'); });
Object.keys(pointFilterNames).forEach(value => {
    document.getElementById('filter-' + value).addEventListener('click', function() {
        document.getElementById('point-filter').value = value;
        closePopup(true);
        searchPoints();
    });
});
document.getElementById('reset-filters').addEventListener('click', resetPointFilters);
document.getElementById('fit-points-btn').addEventListener('click', fitFilteredPoints);

document.getElementById('search-input').addEventListener('keypress', function(e) {
if (e.key === 'Enter') {
    searchPoints();
}
});

// Обработчики для управления видимостью
document.getElementById('hide-all-btn').addEventListener('click', hideAllMarkers);
document.getElementById('show-all-btn').addEventListener('click', showAllMarkers);
document.getElementById('hide-selected-btn').addEventListener('click', hideSelectedMarkers);
document.getElementById('show-selected-btn').addEventListener('click', showSelectedMarkers);

document.getElementById('selection-color-toggle').addEventListener('click', function() {
    toggleSelectionTool('selection-colors', 'selection-color-toggle');
});
document.getElementById('list-menu-toggle').addEventListener('click', function() {
    togglePopup('list-menu', 'list-menu-toggle');
});
document.getElementById('point-menu-toggle').addEventListener('click', function() {
    if (activePointId !== null) togglePopup('point-menu', 'point-menu-toggle');
});
window.addEventListener('resize', function() { closePopup(); updateMapSize(); });
window.addEventListener('blur', function() { closePopup(); });
// Qt's browser may not support :focus-visible. Include the separate popup layer
// so all map controls distinguish keyboard navigation from mouse interaction.
function setPointListKeyboardMode(enabled) {
    ['web-content', 'menu-layer'].forEach(function(id) {
        const content = document.getElementById(id);
        if (enabled) content.classList.add('keyboard-navigation');
        else content.classList.remove('keyboard-navigation');
    });
}
document.addEventListener('pointerdown', function() { setPointListKeyboardMode(false); }, true);
document.addEventListener('mousedown', function() { setPointListKeyboardMode(false); }, true);
document.addEventListener('keydown', function(event) {
    if (['Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) setPointListKeyboardMode(true);
    if (!activePopup) return;
    if (event.key === 'Escape') {
        event.preventDefault();
        closePopup(true);
    } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && activePopup.panel.classList.contains('tools-menu')) {
        const buttons = Array.from(activePopup.panel.querySelectorAll('button')).filter(button => !button.hidden && !button.disabled);
        if (!buttons.length) return;
        event.preventDefault();
        const index = buttons.indexOf(document.activeElement);
        const next = index < 0 ? (event.key === 'ArrowDown' ? 0 : buttons.length - 1) : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
        buttons[next].focus();
    }
});
['edit-selected-btn', 'hide-selected-btn', 'show-selected-btn', 'delete-selected-btn'].forEach(function(id) {
    document.getElementById(id).addEventListener('click', closeSelectionTools);
});

// Обработчики для управления выделением
document.getElementById('select-all-btn').addEventListener('click', selectAllMarkers);
document.getElementById('deselect-all-btn').addEventListener('click', deselectAllMarkers);

document.getElementById('edit-selected-btn').addEventListener('click', function() {
    const activeBridge = getBridge();
    if (selectedMarkerIds.length === 1 && activeBridge) activeBridge.editPoint(selectedMarkerIds[0]);
});
document.getElementById('delete-selected-btn').addEventListener('click', removeSelectedPoints);
document.getElementById('close-point-info').addEventListener('click', closePointInfo);
document.getElementById('edit-point-btn').addEventListener('click', function() {
    const activeBridge = getBridge();
    if (activePointId !== null && activeBridge) activeBridge.editPoint(activePointId);
});
document.getElementById('locate-point-btn').addEventListener('click', function() {
    const marker = getMarkerById(activePointId);
    if (marker) {
        setMarkerVisibility(marker.id, true);
        map.panTo(marker.marker.getLatLng());
        updateNavTree();
    }
    closePointMenu();
});
document.getElementById('delete-point-btn').addEventListener('click', function() {
    const activeBridge = getBridge();
    if (activePointId !== null && activeBridge) activeBridge.removePoint(activePointId);
});
document.getElementById('toggle-panel').addEventListener('click', function() {
    const content = document.getElementById('web-content');
    closePopup();
    const collapsed = content.classList.toggle('panel-hidden');
    this.setAttribute('aria-expanded', String(!collapsed));
    this.setAttribute('aria-label', collapsed ? 'Показать список точек' : 'Скрыть список точек');
    this.title = collapsed ? 'Показать список точек' : 'Скрыть список точек';
    updateMapSize();
});

// Скрываем результаты поиска при клике вне области поиска
document.addEventListener('click', function(e) {
const searchContainer = document.querySelector('.search-container');
const searchResults = document.getElementById('search-results');

if (!searchContainer.contains(e.target)) {
    searchResults.style.display = 'none';
}
if (activePopup) {
    if (activePopup.panel.contains(e.target)) {
        if (activePopup.panel.classList.contains('tools-menu') && e.target.closest('button')) closePopup();
    } else if (!activePopup.trigger.contains(e.target)) {
        closePopup();
    }
}
});

// Инициализация карты
initPoints();
updateNavTree();
updateSelectedPointsList();

function updatePoints(points) {
    const view = { active: activePointId, selected: selectedMarkerIds.slice(), visibility: new Map(markerData.map(marker => [marker.id, marker.visible])), scrollTop: document.getElementById('nav-tree-content').scrollTop };
    clearMarkers();
    if (points && points.length) {
        pointViewToRestore = view;
        enqueueMarkers(points);
    }
}
