// Disposable browsing cache. Downloaded offline areas use a separate database.
export const BROWSING_CACHE_BYTES = 200 * 1024 * 1024;
const WEEK = 7 * 24 * 60 * 60 * 1000;
// Different from Leaflet's emptyImageUrl, which means "cancelled" to TileLayer.
const TRANSPARENT_TILE = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';

function freshness(headers, now) {
    const control = headers.get('cache-control') || '';
    const age = Number(headers.get('age')) || 0;
    const maxAge = /(?:^|,)\s*max-age\s*=\s*"?(\d+)/i.exec(control);
    const expires = Date.parse(headers.get('expires'));
    const date = Date.parse(headers.get('date'));
    const lifetime = maxAge ? Number(maxAge[1]) * 1000 : Number.isFinite(expires)
        ? expires - (Number.isFinite(date) ? date : now) : WEEK;
    return {
        expiresAt: now + Math.max(0, lifetime - age * 1000),
        noStore: /(?:^|,)\s*no-store\b/i.test(control),
        revalidate: /(?:^|,)\s*no-cache\b/i.test(control),
        allowStale: !/(?:^|,)\s*(?:must-revalidate|no-cache)\b/i.test(control),
    };
}

async function validateImage(blob) {
    if (typeof createImageBitmap === 'function') {
        const bitmap = await createImageBitmap(blob);
        try { if (!bitmap.width || !bitmap.height) throw new Error('Empty tile'); }
        finally { bitmap.close(); }
    } else {
        await new Promise((resolve, reject) => {
            const image = new Image(), url = URL.createObjectURL(blob);
            image.onload = () => { URL.revokeObjectURL(url); resolve(); };
            image.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Invalid tile')); };
            image.src = url;
        });
    }
}

export class BrowsingTileCache {
    constructor({ factory = typeof indexedDB === 'undefined' ? null : indexedDB,
        limit = BROWSING_CACHE_BYTES, now = Date.now, fetchTile = (...args) => fetch(...args),
        validate = validateImage } = {}) {
        this.factory = factory; this.limit = limit; this.now = now;
        this.fetchTile = fetchTile; this.validate = validate;
        this.database = null;
    }

    open() {
        if (!this.factory) return Promise.reject(new Error('Cache unavailable'));
        if (!this.database) {
            this.database = new Promise((resolve, reject) => {
                const request = this.factory.open('intaract-browsing-tiles', 1);
                let blocked = false;
                request.onupgradeneeded = () => {
                    request.result.createObjectStore('tiles', { keyPath: 'url' }).createIndex('usedAt', 'usedAt');
                    request.result.createObjectStore('meta');
                };
                request.onsuccess = () => {
                    const db = request.result;
                    if (blocked) { db.close(); return; }
                    db.onversionchange = () => { db.close(); this.database = null; };
                    resolve(db);
                };
                request.onerror = () => reject(request.error);
                request.onblocked = () => { blocked = true; reject(new Error('Cache blocked')); };
            }).catch(error => { this.database = null; throw error; });
        }
        return this.database;
    }

    async transaction(mode, action) {
        const db = await this.open();
        return new Promise((resolve, reject) => {
            const tx = db.transaction(['tiles', 'meta'], mode);
            let result;
            tx.oncomplete = () => resolve(result);
            tx.onabort = () => reject(tx.error || new Error('Cache transaction failed'));
            tx.onerror = () => {};
            try { action({ tiles: tx.objectStore('tiles'), meta: tx.objectStore('meta'), result: value => { result = value; } }); }
            catch (error) { tx.abort(); reject(error); }
        });
    }

    get(url) {
        return this.transaction('readwrite', ({ tiles, result }) => {
            tiles.get(url).onsuccess = event => {
                const tile = event.target.result;
                if (tile) { tile.usedAt = this.now(); tiles.put(tile); }
                result(tile);
            };
        });
    }

    async put(url, blob, policy) {
        if (blob.size > this.limit) { await this.remove(url); return; }
        const write = () => this.transaction('readwrite', ({ tiles, meta }) => {
            tiles.get(url).onsuccess = old => {
                meta.get('bytes').onsuccess = event => {
                    let bytes = (event.target.result || 0) - (old.target.result?.bytes || 0) + blob.size;
                    const finish = () => {
                        tiles.put({ url, blob, bytes: blob.size, usedAt: this.now(), ...policy });
                        meta.put(bytes, 'bytes');
                    };
                    if (bytes <= this.limit) { finish(); return; }
                    tiles.index('usedAt').openCursor().onsuccess = cursorEvent => {
                        const cursor = cursorEvent.target.result;
                        if (!cursor || bytes <= this.limit) { finish(); return; }
                        if (cursor.value.url !== url) { bytes -= cursor.value.bytes; cursor.delete(); }
                        cursor.continue();
                    };
                };
            };
        });
        try { await write(); }
        catch (error) {
            if (error.name !== 'QuotaExceededError') throw error;
            // Free only disposable tiles. Points, attachments and saved areas are untouched.
            const info = await this.stats();
            await this.trim(Math.floor(info.bytes / 2));
            await write();
        }
    }

    remove(url) {
        return this.transaction('readwrite', ({ tiles, meta }) => {
            tiles.get(url).onsuccess = old => {
                if (!old.target.result) return;
                meta.get('bytes').onsuccess = event => {
                    tiles.delete(url);
                    meta.put(Math.max(0, (event.target.result || 0) - old.target.result.bytes), 'bytes');
                };
            };
        });
    }

    trim(target = 0) {
        return this.transaction('readwrite', ({ tiles, meta }) => {
            meta.get('bytes').onsuccess = event => {
                let bytes = event.target.result || 0;
                tiles.index('usedAt').openCursor().onsuccess = cursorEvent => {
                    const cursor = cursorEvent.target.result;
                    if (!cursor || bytes <= target) { meta.put(bytes, 'bytes'); return; }
                    bytes -= cursor.value.bytes; cursor.delete(); cursor.continue();
                };
            };
        });
    }

    clear() {
        return this.transaction('readwrite', ({ tiles, meta }) => { tiles.clear(); meta.put(0, 'bytes'); });
    }

    // OSM can return a block image with HTTP 200. Remove the old provider's
    // entries once after fixing native identification, preserving other tiles.
    invalidateProviderOnce(prefix, version) {
        return this.transaction('readwrite', ({ tiles, meta }) => {
            const key = 'provider-version:' + prefix;
            meta.get(key).onsuccess = event => {
                if (event.target.result === version) return;
                meta.get('bytes').onsuccess = size => {
                    let bytes = size.target.result || 0;
                    tiles.openCursor().onsuccess = next => {
                        const cursor = next.target.result;
                        if (!cursor) { meta.put(Math.max(0, bytes), 'bytes'); meta.put(version, key); return; }
                        if (cursor.value.url.startsWith(prefix)) { bytes -= cursor.value.bytes; cursor.delete(); }
                        cursor.continue();
                    };
                };
            };
        });
    }

    stats() {
        return this.transaction('readonly', ({ meta, result }) => {
            meta.get('bytes').onsuccess = event => result({ bytes: event.target.result || 0, limit: this.limit });
        });
    }

    async load(url, { online = true, signal } = {}) {
        const cached = await this.get(url).catch(() => null);
        if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
        if ((!online || (!cached?.revalidate && cached?.expiresAt > this.now())) && cached) {
            if (online || cached.allowStale || (!cached.revalidate && cached.expiresAt > this.now())) return { blob: cached.blob, source: 'cache' };
        }
        if (!online) return { blob: null, source: 'missing' };
        const controller = new AbortController();
        const abort = () => controller.abort();
        signal?.addEventListener('abort', abort);
        const timeout = setTimeout(abort, 8000);
        try {
            const response = await this.fetchTile(url, { signal: controller.signal, credentials: 'omit' });
            if (!response.ok || !/^image\//i.test(response.headers.get('content-type') || '')) throw new Error('Tile unavailable');
            const blob = await response.blob();
            await this.validate(blob);
            if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
            const policy = freshness(response.headers, this.now());
            if (policy.noStore) await this.remove(url).catch(() => {});
            else await this.put(url, blob, policy).catch(() => {});
            return { blob, source: 'network' };
        } catch (error) {
            if (signal?.aborted) throw error;
            return cached && (cached.allowStale || (!cached.revalidate && cached.expiresAt > this.now()))
                ? { blob: cached.blob, source: 'cache' } : { blob: null, source: 'missing' };
        } finally {
            clearTimeout(timeout); signal?.removeEventListener('abort', abort);
        }
    }
}

export const browsingTileCache = new BrowsingTileCache();

// Only Leaflet's visible tiles are requested. Unloaded tiles cancel pending work.
export function createCachedTileLayer(L, url, options, { cache = browsingTileCache,
    online = () => navigator.onLine, onStatus = () => {}, cacheVersion } = {}) {
    const cacheReady = cacheVersion
        ? cache.invalidateProviderOnce(new URL(url).origin + '/', cacheVersion).catch(() => {}) : null;
    const CachedLayer = L.TileLayer.extend({
        createTile(coords, done) {
            const tile = document.createElement('img'), controller = new AbortController();
            tile.alt = ''; tile.setAttribute('role', 'presentation');
            let objectUrl;
            tile.release = () => {
                controller.abort(); tile.onload = null; tile.onerror = null;
                if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
            };
            const load = () => cache.load(this.getTileUrl(coords), { online: online(), signal: controller.signal });
            (cacheReady ? cacheReady.then(load) : load()).then(result => {
                if (controller.signal.aborted) return;
                onStatus(result.source);
                tile.onload = () => {
                    if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
                    done(null, tile);
                };
                tile.onerror = () => { tile.release(); done(new Error('Invalid tile'), tile); };
                objectUrl = result.blob ? URL.createObjectURL(result.blob) : null;
                tile.src = objectUrl || TRANSPARENT_TILE;
            }).catch(error => { if (!controller.signal.aborted) done(error, tile); });
            return tile;
        },
    });
    const layer = new CachedLayer(url, { ...options, keepBuffer: 0, updateWhenIdle: true, zIndex: 2 });
    layer.on('tileunload tileabort', event => event.tile.release?.());
    return layer;
}
