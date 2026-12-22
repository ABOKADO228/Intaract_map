import test from 'node:test';
import assert from 'node:assert/strict';
import { IDBFactory, IDBObjectStore } from 'fake-indexeddb';
import { BrowsingTileCache, BROWSING_CACHE_BYTES, createCachedTileLayer } from '../src/cached_tiles.js';
import { saveArea, readAreas, readTile } from '../src/offline_maps.js';

const blob = (text = 'tile') => new Blob([text], { type: 'image/png' });
const response = (text = 'tile', headers = {}) => ({
    ok: true, headers: new Headers({ 'content-type': 'image/png', ...headers }), blob: async () => blob(text),
});
function fixture(options = {}) {
    let time = 100000;
    const calls = [];
    const factory = new IDBFactory();
    const cache = new BrowsingTileCache({ factory, now: () => time, validate: async () => {},
        fetchTile: async (url, init) => { calls.push({ url, init }); return response(); }, ...options });
    return { cache, calls, factory, advance: ms => { time += ms; } };
}
const policy = { expiresAt: 999999, revalidate: false, allowStale: true };

test('native OSM fix drops old provider tiles once, preserving other tiles and saved maps', async t => {
    const { cache, factory } = fixture();
    const previousFactory = globalThis.indexedDB;
    globalThis.indexedDB = factory;
    t.after(() => { globalThis.indexedDB = previousFactory; });
    await saveArea('server', 'Saved', { bounds: [1, 2, 3, 4], maxZoom: 14, tiles: { '0/0/0': 'c2F2ZWQ=' }, bytes: 5 });
    const prefix = 'https://tile.openstreetmap.org/';
    await cache.put(prefix + '12/1/2.png', blob('blocked'), policy);
    await cache.put('https://other.example/12/1/2.png', blob('other'), policy);
    await Promise.all([cache.invalidateProviderOnce(prefix, 'native-v1'), cache.invalidateProviderOnce(prefix, 'native-v1')]);
    assert.equal(await cache.get(prefix + '12/1/2.png'), undefined);
    assert.equal((await cache.stats()).bytes, 5);
    assert.equal(await (await cache.get('https://other.example/12/1/2.png')).blob.text(), 'other');
    await cache.put(prefix + '12/1/2.png', blob('map'), policy);
    const restarted = new BrowsingTileCache({ factory });
    await restarted.invalidateProviderOnce(prefix, 'native-v1');
    assert.equal(await (await restarted.get(prefix + '12/1/2.png')).blob.text(), 'map');
    assert.equal((await restarted.stats()).bytes, 8);
    const areas = await readAreas('server');
    assert.equal(areas.length, 1);
    assert.equal(await readTile(areas, '0/0/0'), 'c2F2ZWQ=');
});

test('only requested tiles load, persist across restart and obey HTTP freshness without credentials', async () => {
    const { cache, calls, factory } = fixture();
    assert.equal(BROWSING_CACHE_BYTES, 200 * 1048576);
    assert.equal((await cache.load('visible/12/1/2')).source, 'network');
    assert.equal((await cache.load('visible/12/1/2')).source, 'cache');
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, 'visible/12/1/2');
    assert.equal(calls[0].init.credentials, 'omit');
    assert.equal(calls[0].init.cache, undefined, 'normal browser HTTP caching remains enabled');
    const restarted = new BrowsingTileCache({ factory, fetchTile: () => { throw new Error('offline'); } });
    const cached = await restarted.load('visible/12/1/2', { online: false });
    assert.equal(cached.source, 'cache');
    assert.equal(await cached.blob.text(), 'tile');
    assert.equal((await restarted.load('unvisited', { online: false })).source, 'missing');
});

test('least recently used tiles are evicted and concurrent writes stay within the byte limit', async () => {
    const { cache, advance } = fixture({ limit: 8 });
    await cache.put('old', blob('1111'), policy); advance(1);
    await cache.put('recent', blob('2222'), policy); advance(1);
    await cache.get('old'); advance(1);
    await cache.put('new', blob('3333'), policy);
    assert.equal(await cache.get('recent'), undefined);
    assert.ok(await cache.get('old'));
    assert.deepEqual(await cache.stats(), { bytes: 8, limit: 8 });
    await cache.put('old', blob('x'), policy);
    assert.equal((await cache.stats()).bytes, 5, 'replacement adjusts size instead of double counting');
    await Promise.all(Array.from({ length: 20 }, (_, i) => cache.put(`tile-${i}`, blob('4444'), policy)));
    assert.equal((await cache.stats()).bytes, 8);
    await cache.put('too-big', blob('0123456789'), policy);
    assert.equal(await cache.get('too-big'), undefined);
    assert.equal((await cache.stats()).bytes, 8);
});

test('failed requests use stale visited tiles and leave unvisited tiles transparent', async () => {
    const { cache, advance } = fixture();
    await cache.load('visited'); advance(8 * 86400000);
    cache.fetchTile = async () => { throw new Error('network down'); };
    assert.equal((await cache.load('visited')).source, 'cache');
    assert.equal((await cache.load('new')).source, 'missing');
    cache.fetchTile = async () => response('html', { 'content-type': 'text/html' });
    assert.equal((await cache.load('visited')).source, 'cache');
    assert.equal((await cache.load('new')).source, 'missing');
    cache.fetchTile = async () => ({ ok: false });
    assert.equal((await cache.load('visited')).source, 'cache');
});

test('max-age, Age, Expires, no-store and revalidation directives are respected', async () => {
    const { cache, calls, advance } = fixture();
    cache.fetchTile = async () => { calls.push(1); return response('tile', { 'cache-control': 'max-age=20', age: '10' }); };
    await cache.load('short'); advance(9999);
    assert.equal((await cache.load('short')).source, 'cache'); advance(2);
    assert.equal((await cache.load('short')).source, 'network');
    assert.equal(calls.length, 2);
    cache.fetchTile = async () => response('tile', { date: 'Thu, 01 Jan 1970 00:00:00 GMT', expires: 'Thu, 01 Jan 1970 00:00:30 GMT', age: '5' });
    await cache.load('expires'); advance(24999);
    assert.equal((await cache.load('expires')).source, 'cache'); advance(2);
    assert.equal((await cache.load('expires')).source, 'network');
    cache.fetchTile = async () => response('private', { 'cache-control': 'no-store' });
    await cache.load('private');
    assert.equal(await cache.get('private'), undefined);
    await cache.put('previous', blob(), { ...policy, expiresAt: 0 });
    await cache.load('previous');
    assert.equal(await cache.get('previous'), undefined, 'no-store removes an older cached representation');
    cache.fetchTile = async () => response('check', { 'cache-control': 'no-cache, max-age=100' });
    await cache.load('check');
    assert.equal((await cache.load('check', { online: false })).source, 'missing');
    cache.fetchTile = async () => response('strict', { 'cache-control': 'max-age=0, must-revalidate' });
    await cache.load('strict'); advance(1);
    assert.equal((await cache.load('strict', { online: false })).source, 'missing');
});

test('unavailable storage and quota failures do not prevent online rendering or erase saved areas', async t => {
    const { cache, factory } = fixture();
    const originalFactory = globalThis.indexedDB;
    globalThis.indexedDB = factory;
    t.after(() => { globalThis.indexedDB = originalFactory; });
    await saveArea('server', 'Field', { bounds: [1, 2, 3, 4], maxZoom: 14, tiles: { '0/0/0': 'c2F2ZWQ=' }, bytes: 5 });
    await cache.put('temporary', blob(), policy);
    await cache.clear();
    const areas = await readAreas('server');
    assert.equal(areas.length, 1);
    assert.equal(await readTile(areas, '0/0/0'), 'c2F2ZWQ=');
    assert.equal((await cache.stats()).bytes, 0);
    const unavailable = new BrowsingTileCache({ factory: null, validate: async () => {}, fetchTile: async () => response() });
    assert.equal((await unavailable.load('tile')).source, 'network');
    t.mock.method(cache, 'put', async () => { throw new DOMException('Full', 'QuotaExceededError'); });
    assert.equal((await cache.load('tile')).source, 'network');
    assert.equal((await readAreas('server')).length, 1);
});

test('storage quota recovery evicts disposable entries and retries the transaction', async t => {
    const { cache } = fixture();
    await cache.put('old', blob('1234'), policy);
    const original = IDBObjectStore.prototype.put;
    let failed = false;
    t.mock.method(IDBObjectStore.prototype, 'put', function(...args) {
        if (this.name === 'tiles' && args[0].url === 'new' && !failed) {
            failed = true;
            // An asynchronous quota error aborts the transaction as a browser would.
            const request = original.apply(this, args);
            request.addEventListener('success', () => {
                Object.defineProperty(this.transaction, 'error', { value: new DOMException('Full', 'QuotaExceededError') });
                this.transaction.abort();
            });
            return request;
        }
        return original.apply(this, args);
    });
    await cache.put('new', blob('5678'), policy);
    assert.equal(failed, true);
    assert.equal(await cache.get('old'), undefined);
    assert.ok(await cache.get('new'));
    assert.equal((await cache.stats()).bytes, 4);
});

test('corrupt images never enter the cache; cancelled tiles do not start a request', async () => {
    const { cache, calls } = fixture({ validate: async () => { throw new Error('Invalid PNG'); } });
    assert.equal((await cache.load('corrupt')).source, 'missing');
    assert.equal(await cache.get('corrupt'), undefined);
    const controller = new AbortController(); controller.abort();
    await assert.rejects(cache.load('cancelled', { signal: controller.signal }), { name: 'AbortError' });
    assert.equal(calls.length, 1);
});

test('Leaflet layer draws missing tiles transparently and cancels unloaded or aborted tiles', async t => {
    const created = [], events = {}, requests = [];
    const previousDocument = globalThis.document;
    globalThis.document = { createElement: () => { const tile = { setAttribute() {} }; created.push(tile); return tile; } };
    t.after(() => { globalThis.document = previousDocument; });
    const L = { TileLayer: { extend: props => class {
        constructor(url, options) { this.url = url; this.options = options; Object.assign(this, props); }
        on(names, callback) { for (const name of names.split(' ')) events[name] = callback; }
        getTileUrl(coords) { return `${this.url}/${coords.z}/${coords.x}/${coords.y}`; }
    } } };
    const layer = createCachedTileLayer(L, 'tiles', {}, { online: () => false, cache: {
        load: async (url, init) => { requests.push({ url, init }); return { blob: null, source: 'missing' }; },
    } });
    assert.equal(layer.options.keepBuffer, 0);
    let completed = 0;
    const tile = layer.createTile({ z: 12, x: 1, y: 2 }, error => { assert.equal(error, null); completed++; });
    await new Promise(resolve => setTimeout(resolve, 0));
    assert.equal(requests[0].url, 'tiles/12/1/2');
    assert.equal(requests[0].init.online, false);
    assert.ok(tile.src.startsWith('data:image/'));
    assert.notEqual(tile.src, 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=');
    tile.onload();
    assert.equal(completed, 1);
    events.tileunload({ tile });
    assert.equal(requests[0].init.signal.aborted, true);
    const removed = layer.createTile({ z: 13, x: 3, y: 4 }, () => { throw new Error('Removed tile must not finish'); });
    events.tileabort({ tile: removed });
    await new Promise(resolve => setTimeout(resolve, 0));
    assert.equal(removed.src, undefined, 'late completion cannot revive a removed tile');
    assert.equal(created.length, 2);
});
