const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeElement() {
  const attributes = new Map(), events = {};
  const element = {
    style: {}, className: '', children: [], value: '#4361ee', title: '', events,
    hidden: false, scrollTop: 0,
    bounds: { left: 100, top: 100, right: 140, bottom: 132, width: 240, height: 160 },
    getBoundingClientRect() { return this.bounds; },
    focus() {},
    appendChild(child) {
      if (child.isFragment) this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
    addEventListener(name, handler) {
      const previous = events[name];
      events[name] = previous ? function(...args) { previous.apply(this, args); handler.apply(this, args); } : handler;
    },
    setAttribute(name, value) { attributes.set(name, String(value)); },
    getAttribute(name) { return attributes.get(name) ?? null; },
    removeAttribute(name) { attributes.delete(name); },
    querySelector: () => makeElement(), querySelectorAll: () => [],
    closest: () => null, contains: () => false
  };
  element.classList = {
    contains: name => element.className.split(/\s+/).includes(name),
    add(...names) { element.className = [...new Set([...element.className.split(/\s+/).filter(Boolean), ...names])].join(' '); },
    remove(...names) { element.className = element.className.split(/\s+/).filter(name => !names.includes(name)).join(' '); },
    toggle(name) { const add = !this.contains(name); if (add) this.add(name); else this.remove(name); return add; }
  };
  for (const property of ['innerHTML', 'textContent']) {
    let value = '';
    Object.defineProperty(element, property, {
      get: () => value,
      set(next) { value = next; element.children = []; }
    });
  }
  return element;
}

const template = fs.readFileSync('src/my_package/html_templates/map_template.html', 'utf8');
const actualIds = new Set([...template.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]));
const elements = new Map(), selectors = new Map();
function getElement(id) {
  assert.ok(actualIds.has(id), `map.js references missing template element: ${id}`);
  if (!elements.has(id)) elements.set(id, makeElement());
  return elements.get(id);
}
getElement('point-card').hidden = true;
getElement('search-input').value = '';
getElement('point-filter').value = 'all';
['list-menu', 'point-menu', 'selection-colors'].forEach(id => { getElement(id).hidden = true; });
function querySelector(selector) {
  if (!selectors.has(selector)) selectors.set(selector, makeElement());
  return selectors.get(selector);
}

class LayerGroup {
  constructor() { this.layers = new Set(); }
  addTo() { return this; }
  addLayer(layer) { this.layers.add(layer); return this; }
  removeLayer(layer) { this.layers.delete(layer); return this; }
  hasLayer(layer) { return this.layers.has(layer); }
  clearLayers() { this.layers.clear(); }
}

class TestMarker {
  constructor(latlng, options) {
    this.latlng = latlng;
    this.options = options || {};
    this.events = {};
  }
  bindPopup(content) { this.popup = content; return this; }
  bindTooltip(content, options) { this.tooltip = { content, options }; return this; }
  unbindTooltip() { this.tooltip = null; return this; }
  on(event, handler) { this.events[event] = handler; return this; }
  setStyle(style) { this.style = style; return this; }
  setLatLng(latlng) { this.latlng = latlng; return this; }
  getLatLng() { return this.latlng; }
  openPopup() { return this; }
}

const mapObject = {
  attributionControl: { setPrefix(value) { this.prefix = value; } },
  zoom: 12,
  handlers: new Map(),
  setView(center, zoom) { this.center = center; this.zoom = zoom; return this; },
  getZoom() { return this.zoom; },
  minZoom: 2,
  size: {x: 960, y: 720},
  getSize() { return this.size; },
  getMinZoom() { return this.minZoom; },
  setMinZoom(value) { this.minZoom = value; this.zoom = Math.max(this.zoom, value); },
  panInsideBounds(bounds) { this.constrainedBounds = bounds; },
  getBounds() {
    return {
      getNorth: () => 1,
      getSouth: () => 0,
      getEast: () => 1,
      getWest: () => 0
    };
  },
  on(event, handler) {
    if (!this.handlers.has(event)) this.handlers.set(event, []);
    this.handlers.get(event).push(handler);
    return this;
  },
  off(event, handler) {
    if (!this.handlers.has(event)) return this;
    if (!handler) {
      this.handlers.delete(event);
      return this;
    }
    this.handlers.set(event, this.handlers.get(event).filter(item => item !== handler));
    return this;
  },
  fire(event, payload) {
    for (const handler of this.handlers.get(event) || []) handler(payload);
  },
  layers: new Set(),
  removeLayer(layer) { this.layers.delete(layer); },
  addLayer(layer) { this.layers.add(layer); },
  panTo(latlng) { this.lastPan = latlng; },
  panInside(latlng) { this.lastVisiblePoint = latlng; },
  invalidateSize() { this.invalidations = (this.invalidations || 0) + 1; }
};

function TileLayer() {}
TileLayer.prototype.initialize = function() {};
TileLayer.prototype._update = function() {};
TileLayer.extend = function(props) {
  function Extended(options) {
    Object.assign(this, props);
    if (this.initialize) this.initialize(options);
  }
  Extended.prototype = Object.assign(Object.create(TileLayer.prototype), props, {
    addTo() { return this; },
    getTileSize() { return { x: 256, y: 256 }; },
    getTileUrl() { return ''; }
  });
  return Extended;
};

const addedViaBridge = [];
const bridge = {
  addPoint: (lat, lng) => addedViaBridge.push([lat, lng]),
  addPointByDoubleClick: (lat, lng) => addedViaBridge.push([lat, lng]),
  switchToOfflineMode: () => {},
  switchToOnlineMode: () => {},
  changeColor: () => {}
};

const context = {
  console,
  Promise,
  Date,
  Image: function() {},
  createImageBitmap: async () => ({ width: 256, height: 256, close() {} }),
  AbortController: function() { this.signal = {}; this.abort = () => {}; },
  fetch: () => Promise.resolve({ ok: false }),
  setTimeout: (fn) => { if (typeof fn === 'function') fn(); return 0; },
  clearTimeout: () => {},
  setInterval: () => 0,
  requestAnimationFrame: (fn) => { fn(); return 1; },
  requestIdleCallback: (fn) => { fn({ timeRemaining: () => 50 }); return 0; },
  alert: () => {},
  navigator: { onLine: true },
  offlineVectorAvailable: false,
  window: {
    innerWidth: 1280, innerHeight: 800,
    addEventListener: () => {}, bridge,
    onlineBasemap: {
      name: 'OpenStreetMap',
      url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      options: { attribution: 'OpenStreetMap', minZoom: 0, maxZoom: 18 }
    }
  },
  document: {
    getElementById: getElement,
    querySelector,
    querySelectorAll: () => [],
    createElement: () => makeElement(),
    createDocumentFragment: () => Object.assign(makeElement(), { isFragment: true }),
    addEventListener: () => {},
    documentElement: { style: {} }
  },
  L: {
    map: (id, options) => { mapObject.options = options; return mapObject; },
    canvas: () => ({}),
    featureGroup: () => new LayerGroup(),
    layerGroup: () => new LayerGroup(),
    circleMarker: (latlng, options) => new TestMarker(latlng, options),
    marker: (latlng, options) => new TestMarker(latlng, options),
    divIcon: (options) => options,
    tileLayer: () => ({ addTo: () => {} }),
    TileLayer,
    DomUtil: {
      create: () => ({
        getContext: () => ({
          fillRect: () => {},
          fillText: () => {},
          drawImage: () => {}
        })
      })
    }
  }
};
const windowEvents = new Map();
const documentEvents = new Map();
context.document.addEventListener = (name, callback) => {
  const callbacks = documentEvents.get(name) || [];
  callbacks.push(callback);
  documentEvents.set(name, callbacks);
};
const cachedLayers = [];
let backgroundRequests = 0;
context.fetch = () => { backgroundRequests++; throw new Error('No background tile probes allowed'); };
context.window.addEventListener = (name, callback) => windowEvents.set(name, callback);
context.IntaractOffline = {
  createCachedTileLayer(L, url, options, settings) {
    assert.strictEqual(url, context.window.onlineBasemap.url);
    const layer = { options, settings, redraws: 0,
      addTo(map) { map.addLayer(this); return this; },
      redraw() { this.redraws++; }
    };
    cachedLayers.push(layer); return layer;
  },
  createOfflineLayer() { return { options: {}, addTo(map) { map.addLayer(this); return this; } }; }
};
context.window.window = context.window;
context.window.document = context.document;

vm.createContext(context);
vm.runInContext(fs.readFileSync('src/my_package/html_templates/assets/js/map.js', 'utf8'), context);

for (const key of ['Tab', 'ArrowDown']) {
  for (const event of ['pointerdown', 'mousedown']) {
    documentEvents.get('keydown').forEach(callback => callback({ key }));
    for (const id of ['web-content', 'menu-layer']) {
      assert.ok(getElement(id).classList.contains('keyboard-navigation'), `${id} exposes keyboard focus for ${key}`);
    }
    documentEvents.get(event).forEach(callback => callback({}));
    for (const id of ['web-content', 'menu-layer']) {
      assert.ok(!getElement(id).classList.contains('keyboard-navigation'), `${event} clears keyboard focus in ${id}`);
    }
  }
}
assert.ok(mapObject.attributionControl.prefix.includes('Leaflet</a>'));
assert.ok(!mapObject.attributionControl.prefix.includes('<svg'));

assert.strictEqual(cachedLayers[0].options.noWrap, true, 'world copies are disabled');
assert.strictEqual(mapObject.options.maxBoundsViscosity, 1, 'panning stays within world bounds');
mapObject.zoom = 0;
mapObject.minZoom = 0;
context.updateMapSize();
assert.strictEqual(mapObject.zoom, 2, 'zooming out cannot expose blank viewport bands');
mapObject.size = {x: 2400, y: 720};
context.updateMapSize();
assert.strictEqual(mapObject.minZoom, 4, 'minimum zoom follows the actual map width');
mapObject.size = {x: 600, y: 500};
context.updateMapSize();
assert.strictEqual(mapObject.minZoom, 2, 'shrinking the viewport lowers the limit');
for (let i=0;i<5;i++) context.updateMapSize();
assert.strictEqual(mapObject.zoom, 4, 'repeated resizing does not keep increasing zoom');
mapObject.zoom = 12;

assert.strictEqual(context.currentMode, 'online', 'desktop starts with online browsing immediately');
assert.strictEqual(cachedLayers.length, 1);
assert.strictEqual(backgroundRequests, 0, 'startup must not probe unrelated world tiles');
context.clearMarkers();
context.addMarker(59.93, 30.34, 'Fresh <A>', 'p1', '', '', '', '', '#4361ee', '', [], true);
context.addMarker(59.94, 30.35, 'Fresh B', 'p2', '', '', '', '', '#ff4757', '', [], true);
context.addMarker(59.95, 30.36, 'Fresh C', 'p3', '', '', '', '', 'invalid', '', [], true);
assert.strictEqual(context.markerData.length, 3, 'direct addMarker must keep all fresh points');
assert.strictEqual(context.markers.layers.size, 3, 'all fresh markers must be visible');
assert.strictEqual(context.markerData[2].color, '#4361ee', 'invalid colors must be sanitized');
context.updateNavTree();

assert.strictEqual(getElement('points-count').textContent, '3');
assert.strictEqual(getElement('nav-tree').children.length, 3, 'one row per point, without color groups');
getElement('nav-tree').children[0].children[1].onclick({});
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), [], 'opening a card does not start bulk selection');
assert.strictEqual(getElement('selection-panel').hidden, true);
assert.strictEqual(getElement('point-card').hidden, false);
assert.ok(getElement('point-info').innerHTML.includes('Fresh &lt;A&gt;'));
assert.ok(!getElement('point-info').innerHTML.includes('Цвет маркера'));
assert.ok(!getElement('point-info').innerHTML.includes('Фильтры'));
context.markerData[1].marker.events.click({});
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), [], 'clicking a map marker only opens its card');
getElement('nav-tree').children[1].children[0].onchange();
getElement('nav-tree').children[0].children[0].onchange();
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), ['p2', 'p1'], 'checkbox adds to the bulk selection');
assert.strictEqual(getElement('selection-count').textContent, '2');
assert.strictEqual(getElement('edit-selected-btn').disabled, true, 'editing is only available for one point');
getElement('selection-color-toggle').events.click();
assert.strictEqual(getElement('selection-colors').hidden, false, 'palette opens separately');
assert.strictEqual(getElement('selection-color-toggle').getAttribute('aria-expanded'), 'true');
getElement('list-menu-toggle').events.click();
assert.strictEqual(getElement('selection-colors').hidden, true, 'map tools close the palette');
assert.strictEqual(getElement('list-menu').hidden, false);
getElement('point-menu-toggle').bounds = {left: 1260, top: 760, right: 1290, bottom: 790, width: 30, height: 30};
getElement('point-menu-toggle').events.click();
assert.strictEqual(getElement('list-menu').hidden, true, 'point actions share the same popup layer');
const popupLeft = parseFloat(getElement('point-menu').style.left);
const popupTop = parseFloat(getElement('point-menu').style.top);
assert.ok(popupLeft >= 12 && popupLeft + 240 <= 1268, 'popup stays inside the right edge');
assert.ok(popupTop >= 12 && popupTop + 160 < 760, 'footer menu opens above its trigger');
windowEvents.get('resize')();
assert.strictEqual(getElement('point-menu').hidden, true, 'resizing closes a popup with an outdated position');
context.focusPoint(context.markerData[2], false, false);
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), ['p2', 'p1'], 'viewing another card keeps the checkbox selection');
context.deselectAllMarkers();
assert.strictEqual(getElement('selection-panel').hidden, true);
assert.strictEqual(getElement('selection-colors').hidden, true);
context.closePointInfo();
assert.strictEqual(getElement('point-card').hidden, true);

mapObject.zoom = 15;
context.updateAllPointLabels();
assert.strictEqual(context.markerLabels.layers.size, 3, 'labels must appear at zoom 15');
assert.ok([...context.markerLabels.layers][0].options.icon.html.includes('Fresh &lt;A&gt;'));

context.hideAllMarkers();
assert.strictEqual(context.markers.layers.size, 0, 'hide all must remove marker layers');
assert.strictEqual(context.markerLabels.layers.size, 0, 'hide all must remove labels');

context.showAllMarkers();
assert.strictEqual(context.markers.layers.size, 3, 'show all must restore all marker layers');

context.clearMarkers();
context.enqueueMarkers([
  { id: 'q1', lat: 1, lng: 1, name: 'Queued 1', color: '#4361ee' },
  { id: 'q2', lat: 2, lng: 2, name: 'Queued 2', color: '#2ed573' },
  { id: 'q3', lat: 3, lng: 3, name: 'Queued 3', color: '#ff4757' }
]);
assert.strictEqual(context.markerData.length, 3, 'enqueueMarkers must render every queued point');

const openedForEdit = [];
bridge.editPoint = id => openedForEdit.push(id);
context.updateMarkerData({id: 'q1', name: 'Zero <depth>', deep: 0, debit: 0,
  comments: '<script>unsafe</script>', fileName: 'a"<b>.doc', color: '#4361ee'});
context.focusPoint(context.markerData[0], false, false);
context.toggleMarkerSelection('q1');
const card = getElement('point-info').innerHTML;
assert.ok(card.includes('<b>0 <small>м</small>'), 'zero depth is real data');
assert.ok(card.includes('<b>0</b>'), 'zero debit is real data');
assert.ok(card.includes('&lt;script&gt;unsafe&lt;/script&gt;'));
assert.ok(card.includes('data-filename="a&quot;&lt;b&gt;.doc"'), 'attachment names must be escaped');
getElement('edit-point-btn').events.click();
assert.deepStrictEqual(openedForEdit, ['q1'], 'card edits its own point');
context.updateMarkerData({id: 'q2', name: 'Other point', color: '#2ed573'});
assert.strictEqual(getElement('point-info').innerHTML, card, 'an unrelated edit must not replace the open card');
context.updatePoints(context.markerData.map(marker => ({id: marker.id, name: marker.name,
  lat: marker.lat, lng: marker.lng, deep: marker.deep, color: marker.color})));
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), ['q1'], 'refresh preserves selection');
assert.strictEqual(getElement('point-card').hidden, false, 'refresh preserves the open card');
assert.ok(getElement('point-info').innerHTML.includes('Zero &lt;depth&gt;'));
context.removeMarker('q3');
assert.strictEqual(getElement('point-card').hidden, false, 'deleting another point does not close the card');
context.removeMarker('q1');
assert.strictEqual(getElement('point-card').hidden, true, 'deleting the displayed point closes its card');
assert.strictEqual(getElement('selection-panel').hidden, true);
context.clearMarkers();
assert.strictEqual(getElement('points-count').textContent, '0');
assert.strictEqual(getElement('nav-tree').children.length, 1, 'empty list has one useful empty state');
context.enqueueMarkers([
  {id: 'q1', lat: 1, lng: 1, name: 'Queued 1', color: '#4361ee'},
  {id: 'q2', lat: 2, lng: 2, name: 'Queued 2', color: '#2ed573'},
  {id: 'q3', lat: 3, lng: 3, name: 'Queued 3', color: '#ff4757'}
]);

context.updateMarkerData({id:'q1', name:'Well north', comments:'Sand layer', color:'#4361ee', fileNames:['report.pdf']});
context.updateMarkerData({id:'q2', name:'Well south', color:'#2ed573'});
context.updateMarkerData({id:'q3', name:'Well east', color:'#ff4757'});
context.hideAllMarkers();
context.showAllMarkers();
context.setMarkerVisibility('q3', false);
getElement('color-filters').children.find(button => button.getAttribute('data-filter-color') === '#4361ee').onclick();
assert.strictEqual(getElement('nav-tree').children.length, 1);
assert.strictEqual(context.markers.layers.size, 1, 'color filter also applies to the map');
getElement('color-filters').children.find(button => button.getAttribute('data-filter-color') === '#2ed573').onclick();
assert.strictEqual(context.markers.layers.size, 2, 'multiple colors can be combined');
getElement('point-filter').events.click();
assert.strictEqual(getElement('filter-menu').hidden, false, 'filter opens the shared styled popup');
getElement('filter-files').events.click();
assert.strictEqual(getElement('point-filter').value, 'files');
assert.strictEqual(getElement('filter-menu').hidden, true, 'choosing a filter closes the popup');
assert.strictEqual(context.markers.layers.size, 1, 'attachment filter intersects selected colors');
getElement('search-input').value = 'sand';
getElement('search-input').events.input();
assert.strictEqual(getElement('filter-summary').textContent, 'В списке: 1 из 3', 'search also covers point information');
context.selectAllMarkers();
assert.deepStrictEqual(Array.from(context.getSelectedMarkerIds()), ['q1'], 'select all acts on the filtered result');
context.resetPointFilters();
assert.strictEqual(context.markers.layers.size, 2, 'reset does not unhide manually hidden points');
getElement('point-filter').value = 'hidden';
context.searchPoints();
assert.strictEqual(getElement('nav-tree').children.length, 1);
assert.strictEqual(context.markers.layers.size, 0, 'hidden points stay hidden while inspecting their list');
context.showAllMarkers();
context.resetPointFilters();
assert.strictEqual(context.markers.layers.size, 3, 'show filtered points restores the hidden point');
context.deselectAllMarkers();
context.setMarkerVisibility('q2', false);
context.updatePoints(context.markerData.map(marker => ({id:marker.id, name:marker.name, lat:marker.lat,lng:marker.lng,color:marker.color})));
assert.strictEqual(context.getMarkerById('q2').visible, false, 'sync preserves manual visibility');
context.showAllMarkers();

context.enableClickHandler();
context.enableClickHandler();
mapObject.fire('click', { latlng: { lat: 10, lng: 20 } });
assert.deepStrictEqual(addedViaBridge, [[10, 20]], 'add click handler must not duplicate');
context.disableClickHandler();
mapObject.fire('click', { latlng: { lat: 11, lng: 21 } });
assert.deepStrictEqual(addedViaBridge, [[10, 20]], 'disableClickHandler must remove add handler');

mapObject.fire('dblclick', { latlng: { lat: 12, lng: 22 } });
assert.deepStrictEqual(addedViaBridge, [[10, 20], [12, 22]], 'double click must add a point outside manual add mode');

context.removeMarker('q2');
assert.strictEqual(context.markerData.length, 2, 'removeMarker must remove only selected point');

context.switchToOfflineLayer();
assert.strictEqual(context.currentMode, 'offline', 'offline layer must be active');

console.log('map js smoke ok');

async function checkBrowsingModes() {
  bridge.getTile = (url, callback) => callback('data:image/png;base64,dGVzdA==');
  assert.strictEqual(await context.getTileFromBridge('cached-tile'), 'data:image/png;base64,dGVzdA==', 'legacy tiles still use the Qt WebChannel callback');
  context.navigator.onLine = false;
  windowEvents.get('offline')();
  assert.strictEqual(context.currentMode, 'offline');
  assert.strictEqual(cachedLayers[0].settings.online(), false, 'offline browsing never requests tiles');
  context.navigator.onLine = true;
  windowEvents.get('online')();
  assert.strictEqual(context.currentMode, 'online');
  assert.strictEqual(cachedLayers[0].settings.online(), true);
  assert.strictEqual(cachedLayers.length, 1, 'reconnect reuses the same cache layer');
  context.offlineVectorAvailable = true;
  context.refreshSavedMapLayer();
  assert.ok(mapObject.layers.has(context.savedMapLayer), 'saved areas remain below the browsing layer');
  assert.strictEqual(context.currentMode, 'online', 'saved areas do not force offline mode');
  context.switchToOfflineLayer(true);
  windowEvents.get('online')();
  assert.strictEqual(context.currentMode, 'offline', 'explicit offline choice is retained');
  context.switchToOnlineLayer();
  assert.strictEqual(context.currentMode, 'online');
  assert.strictEqual(backgroundRequests, 0, 'mode changes must not probe unrelated world tiles');
  console.log('map browsing regression ok');
}

checkBrowsingModes().catch(error => { console.error(error); process.exitCode = 1; });
