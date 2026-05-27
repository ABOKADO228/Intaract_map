const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeElement() {
  return {
    style: {},
    className: '',
    innerHTML: '',
    textContent: '',
    children: [],
    value: '#4361ee',
    title: '',
    classList: {
      contains: () => false,
      add: () => {},
      remove: () => {}
    },
    appendChild(child) { this.children.push(child); return child; },
    addEventListener: () => {},
    setAttribute: () => {},
    getAttribute: () => null,
    querySelector: () => makeElement(),
    querySelectorAll: () => [],
    closest: () => null,
    contains: () => false
  };
}

const elements = new Map();
function getElement(id) {
  if (!elements.has(id)) elements.set(id, makeElement());
  return elements.get(id);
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
  zoom: 12,
  handlers: new Map(),
  setView(center, zoom) { this.center = center; this.zoom = zoom; return this; },
  getZoom() { return this.zoom; },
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
  removeLayer: () => {},
  addLayer: () => {},
  panTo: () => {}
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
  switchToOfflineMode: () => {},
  switchToOnlineMode: () => {},
  changeColor: () => {}
};

const context = {
  console,
  Promise,
  Date,
  Image: function() {},
  AbortController: function() { this.signal = {}; this.abort = () => {}; },
  fetch: () => Promise.resolve({ ok: false }),
  setTimeout: (fn) => { if (typeof fn === 'function') fn(); return 0; },
  clearTimeout: () => {},
  setInterval: () => 0,
  requestAnimationFrame: (fn) => { fn(); return 1; },
  requestIdleCallback: (fn) => { fn({ timeRemaining: () => 50 }); return 1; },
  alert: () => {},
  navigator: { onLine: false },
  window: { addEventListener: () => {}, bridge },
  document: {
    getElementById: getElement,
    querySelector: () => makeElement(),
    querySelectorAll: () => [],
    createElement: () => makeElement(),
    createDocumentFragment: () => makeElement(),
    addEventListener: () => {},
    documentElement: { style: {} }
  },
  L: {
    map: () => mapObject,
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
context.window.window = context.window;
context.window.document = context.document;

vm.createContext(context);
vm.runInContext(fs.readFileSync('src/my_package/html_templates/assets/js/map.js', 'utf8'), context);

context.clearMarkers();
context.addMarker(59.93, 30.34, 'Fresh <A>', 'p1', '', '', '', '', '#4361ee', '', [], true);
context.addMarker(59.94, 30.35, 'Fresh B', 'p2', '', '', '', '', '#ff4757', '', [], true);
context.addMarker(59.95, 30.36, 'Fresh C', 'p3', '', '', '', '', 'invalid', '', [], true);
assert.strictEqual(context.markerData.length, 3, 'direct addMarker must keep all fresh points');
assert.strictEqual(context.markers.layers.size, 3, 'all fresh markers must be visible');
assert.strictEqual(context.markerData[2].color, '#4361ee', 'invalid colors must be sanitized');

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

context.enableClickHandler();
context.enableClickHandler();
mapObject.fire('click', { latlng: { lat: 10, lng: 20 } });
assert.deepStrictEqual(addedViaBridge, [[10, 20]], 'add click handler must not duplicate');
context.disableClickHandler();
mapObject.fire('click', { latlng: { lat: 11, lng: 21 } });
assert.deepStrictEqual(addedViaBridge, [[10, 20]], 'disableClickHandler must remove add handler');

context.removeMarker('q2');
assert.strictEqual(context.markerData.length, 2, 'removeMarker must remove only selected point');

context.switchToOfflineLayer();
assert.strictEqual(context.currentMode, 'offline', 'offline layer must be active');

console.log('map js smoke ok');
