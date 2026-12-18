import { useEffect, useMemo, useReducer, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import Assistant from '../Assistant/Assistant';
import MapSettings from '../MapSettings';
import { basemapOptions, normalizeServerUrl, readMapSettings, saveMapSettings } from '../map_preferences';
import { createApi } from '../api';
import { OfflinePoints } from '../offline_points';
import { readAreas, saveArea, deleteArea, readTile } from '../offline_maps';
import { createOfflineLayer } from '../offline_layer';
import './offline.css';

export default function MapView() {
    const mapElRef = useRef(null), mapRef = useRef(null), pointLayer = useRef(null);
    const editorBase = useRef(null);
    const [initialSettings] = useState(() => {
        const defaultUrl = import.meta.env.VITE_MAP_API_URL || (location.protocol === 'file:' ? 'http://10.0.2.2:8080' : 'http://127.0.0.1:8080');
        try { return { values: readMapSettings(localStorage, defaultUrl), error: '' }; }
        catch { return { values: { serverUrl: defaultUrl, serverToken: '', rememberKeys: false }, error: 'Сохранённые настройки не прочитаны. Сохраните их заново.' }; }
    });
    const [settings, setSettings] = useState(initialSettings.values);
    const [settingsOpen, setSettingsOpen] = useState(false), [offlineOpen, setOfflineOpen] = useState(false);
    const [assistantBusy, setAssistantBusy] = useState(false), [downloading, setDownloading] = useState(false);
    const [editing, setEditing] = useState(null), [areas, setAreas] = useState([]);
    const [saving, setSaving] = useState(false);
    const [areaName, setAreaName] = useState('Моя область');
    const [message, setMessage] = useState(initialSettings.error || 'Добавьте точку кнопкой или двойным нажатием на карту.');
    const [, refresh] = useReducer(v => v + 1, 0);
    const store = useMemo(() => new OfflinePoints(localStorage, settings.serverUrl), [settings.serverUrl]);
    const remote = useMemo(() => settings.serverToken.trim() ? createApi(normalizeServerUrl(settings.serverUrl), settings.serverToken) : null, [settings.serverUrl, settings.serverToken]);
    const points = store.points();
    useEffect(() => {
        store.changed = refresh;
        let mounted = true;
        const sync = () => { if (remote) void store.sync(remote); };
        const externalChange = event => {
            if (event.key === `${store.key}:changed`) store.refresh().catch(e=>setMessage(e.message));
        };
        window.addEventListener('storage', externalChange);
        store.ready.then(refresh).catch(e=>setMessage(e.message));
        const timer = setInterval(sync, 15000);
        window.addEventListener('online', sync); window.addEventListener('focus', sync);
        document.addEventListener('visibilitychange', sync);
        sync();
        readAreas(settings.serverUrl).then(saved => { if (mounted) setAreas(saved); }).catch(e => { if (mounted) setMessage(e.message); });
        return () => { mounted = false; store.changed = () => {}; clearInterval(timer); window.removeEventListener('storage', externalChange); window.removeEventListener('online', sync); window.removeEventListener('focus', sync); document.removeEventListener('visibilitychange', sync); };
    }, [store, remote, settings.serverUrl]);
    useEffect(() => {
        const first = store.points()[0];
        let restored = false, moved = false, alive = true;
        let view = { center: first ? [first.lat, first.lng] : [59.93, 30.34], zoom: 12 };
        try {
            const saved = JSON.parse(localStorage.getItem(`${store.key}:view`));
            if (saved && Array.isArray(saved.center) && saved.center.length === 2 && saved.center.every(Number.isFinite) && Math.abs(saved.center[0]) <= 90 && Math.abs(saved.center[1]) <= 180 && Number.isFinite(saved.zoom)) { view = saved; restored = true; }
        } catch { /* View position is optional; the point store is left intact. */ }
        const map = L.map(mapElRef.current, { zoomControl: false, minZoom: 0, maxZoom: 18 }).setView(view.center, Math.max(0, Math.min(18, view.zoom)));
        mapRef.current = map; pointLayer.current = L.layerGroup().addTo(map);
        map.doubleClickZoom.disable();
        map.on('movestart',()=>{moved=true;});
        store.ready.then(()=>{
            const p=store.points()[0];
            if (alive && !restored && !moved && p) map.setView([p.lat,p.lng],12);
        }).catch(()=>{});
        map.on('dblclick', event => setEditing({ lat: event.latlng.lat, lng: event.latlng.lng, name: '', deep: '', comments: '' }));
        map.on('moveend', () => {
            const c = map.getCenter();
            try { localStorage.setItem(`${store.key}:view`, JSON.stringify({ center: [c.lat, c.lng], zoom: map.getZoom() })); } catch { /* Optional view state. */ }
        });
        return () => { alive=false; map.remove(); pointLayer.current = null; mapRef.current = null; };
    }, [store]);
    useEffect(() => {
        const map = mapRef.current, base = basemapOptions();
        const onlineLayer = L.tileLayer(base.url, base.options);
        const currentAreas = areas.filter(a => a.server === settings.serverUrl);
        const offlineLayer = createOfflineLayer(key => readTile(currentAreas,key));
        const choose = () => {
            const c = map.getCenter();
            const savedHere = currentAreas.some(a => c.lat >= a.bounds[0] && c.lat <= a.bounds[2] && c.lng >= a.bounds[1] && c.lng <= a.bounds[3]);
            const selected = savedHere || !navigator.onLine ? offlineLayer : onlineLayer;
            const other = selected === offlineLayer ? onlineLayer : offlineLayer;
            if (map.hasLayer(other)) map.removeLayer(other);
            if (!map.hasLayer(selected)) selected.addTo(map);
        };
        choose(); map.on('moveend', choose);
        window.addEventListener('online', choose); window.addEventListener('offline', choose);
        return () => { map.off('moveend', choose); window.removeEventListener('online', choose); window.removeEventListener('offline', choose); onlineLayer.remove(); offlineLayer.remove(); };
    }, [areas, store, settings.serverUrl]);
    useEffect(() => {
        const layer = pointLayer.current;
        if (!layer) return;
        layer.clearLayers();
        for (const point of points) {
            const popup = document.createElement('div'), title = document.createElement('p');
            title.textContent = `${point.name || 'Без названия'} · Глубина: ${point.deep || '—'} · ${point.lat}, ${point.lng}`;
            popup.append(title);
            const edit = document.createElement('button'); edit.textContent = 'Открыть и изменить';
            edit.onclick = () => { editorBase.current = structuredClone(point); setEditing({ ...point }); }; popup.append(edit);
            L.circleMarker([point.lat, point.lng], { radius: 7, color: point.color || '#4361ee' }).bindPopup(popup).addTo(layer);
        }
    }, [points]);
    function syncNow() {
        if (!remote) return;
        void store.sync(remote);
    }
    async function connectServer() {
        if (!remote) { setSettingsOpen(true); throw new Error('Укажите адрес и пароль сервера.'); }
        await store.sync(remote);
        if (!store.online) throw new Error(store.error);
        return remote('/ai/status');
    }
    async function applySettings(values) {
        const request = createApi(values.serverUrl, values.serverToken);
        await request('/health');
        const nextStore = values.serverUrl === settings.serverUrl ? store : new OfflinePoints(localStorage, values.serverUrl);
        await nextStore.sync(request);
        if (!nextStore.online) throw new Error(nextStore.error);
        saveMapSettings(localStorage, values); setSettings(values);
    }
    const api = async (path, body) => {
        if (path === '/points/import') { const added = await store.import(body); syncNow(); return { points: added }; }
        if (!remote) throw new Error('Для ИИ подключите сервер в настройках карты.');
        if (path === '/ai/chat' || path.startsWith('/ai/import/')) {
            await store.sync(remote);
            if (!store.online) throw new Error('Для новых ответов ИИ нужно подключение. История доступна на устройстве.');
            if (store.pending().length) throw new Error('Сначала завершите синхронизацию и выберите версии конфликтующих точек.');
        }
        const result = await remote(path, body);
        if (path === '/ai/import/apply') await store.sync(remote);
        return result;
    };
    async function download() {
        if (!remote) { setOfflineOpen(false); setSettingsOpen(true); return; }
        setDownloading(true);
        try {
            try { await navigator.storage?.persist?.(); } catch { /* Optional on Android/file origins. */ }
            const b = mapRef.current.getBounds();
            const data = await remote('/offline/package', { bounds: [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()], max_zoom: 14 });
            await saveArea(settings.serverUrl, areaName.trim() || 'Моя область', data);
            setAreas(await readAreas(settings.serverUrl)); setMessage('Область сохранена на устройстве. Она доступна без интернета.');
        } catch (e) { setMessage(e.message); }
        finally { setDownloading(false); }
    }
    const status = `${!store.loaded ? 'Открываем локальные данные' : store.online ? 'На связи' : 'Офлайн'} · Точек: ${points.length} · ${store.pending().length ? `Ждут отправки: ${store.pending().length}` : 'Изменения сохранены'}`;
    return <div style={{ height: '100dvh', position: 'relative' }}>
        <div ref={mapElRef} style={{ height: '100%' }} />
        <div className="map-brand"><span className="map-brand-symbol" aria-hidden="true">⌖</span><div><strong>Карта скважин</strong><small>{status}</small></div></div>
        <div className="offline-tools"><button disabled={assistantBusy} onClick={() => setSettingsOpen(true)}>Настройки</button><button onClick={() => setOfflineOpen(true)}>Офлайн и синхронизация{store.conflicts().length ? ` · ${store.conflicts().length}` : ''}</button><button disabled={!store.loaded} onClick={() => { const c = mapRef.current.getCenter(); setEditing({ lat: c.lat, lng: c.lng, name: '', deep: '', comments: '' }); }}>＋ Точка</button></div>
        <Assistant key={settings.serverUrl} api={api} online={store.online} onConnect={connectServer} onImported={added => {
            setMessage(`На устройстве сохранено точек: ${added.length}. Изменения отправятся при подключении.`);
            if (added.length) mapRef.current.fitBounds(L.latLngBounds(added.map(p => [p.lat, p.lng])), { maxZoom: 14 });
        }} onRequestMapSettings={() => { if (!assistantBusy) setSettingsOpen(true); }} onBusyChange={setAssistantBusy} />
        {settingsOpen && <MapSettings settings={settings} onSave={applySettings} onClose={() => setSettingsOpen(false)} />}
        {editing && <div className="map-settings-backdrop"><section className="map-settings-panel" role="dialog" aria-modal="true" aria-label="Точка на карте">
            <header><h2>{editing.id ? 'Изменить точку' : 'Новая точка'}</h2><button disabled={saving} aria-label="Закрыть точку" onClick={() => setEditing(null)}>×</button></header>
            <form onSubmit={async event => { event.preventDefault(); setSaving(true); try { await store.save(editing, editing.id ? editorBase.current : null); setEditing(null); setMessage('Точка сохранена на устройстве.'); syncNow(); } catch (e) { setMessage(e.message); } finally { setSaving(false); } }}><fieldset disabled={saving}>
                <label>Название<input autoFocus value={editing.name || ''} onChange={e => setEditing({ ...editing, name: e.target.value })} /></label>
                <label>Широта<input type="number" step="any" min="-90" max="90" required value={editing.lat} onChange={e => setEditing({ ...editing, lat: e.target.value === '' ? '' : Number(e.target.value) })} /></label>
                <label>Долгота<input type="number" step="any" min="-180" max="180" required value={editing.lng} onChange={e => setEditing({ ...editing, lng: e.target.value === '' ? '' : Number(e.target.value) })} /></label>
                <label>Глубина, м<input value={editing.deep || ''} onChange={e => setEditing({ ...editing, deep: e.target.value })} /></label>
                <label>Комментарий<input value={editing.comments || ''} onChange={e => setEditing({ ...editing, comments: e.target.value })} /></label>
            </fieldset><footer>{editing.id && <button disabled={saving} type="button" onClick={async () => { if (window.confirm('Удалить эту точку?')) { setSaving(true); try { await store.change(editing.id, null, editorBase.current); setEditing(null); syncNow(); } catch (e) { setMessage(e.message); } finally { setSaving(false); } } }}>Удалить</button>}<button disabled={saving} type="button" onClick={() => setEditing(null)}>Отмена</button><button disabled={saving} type="submit" className="map-settings-save">{saving ? 'Сохраняем…' : 'Сохранить'}</button></footer></form>
        </section></div>}
        {offlineOpen && <div className="map-settings-backdrop"><section className="map-settings-panel offline-panel" role="dialog" aria-modal="true" aria-label="Офлайн и синхронизация">
            <header><h2>Работа без интернета</h2><button disabled={downloading} aria-label="Закрыть офлайн" onClick={() => setOfflineOpen(false)}>×</button></header>
            <p>{status}</p><p>Точки и изменения сохраняются на этом устройстве. При восстановлении связи приложение отправит изменения автоматически.</p>
            {store.error && <p role="status">{store.error}</p>}<button disabled={Boolean(store.running)} onClick={() => { if (!remote) { setOfflineOpen(false); setSettingsOpen(true); } else syncNow(); }}>{store.running ? 'Синхронизация…' : 'Синхронизировать сейчас'}</button>
            {store.conflicts().map(c => <article className="offline-card" key={c.point_id}><h3>Точку изменили на другом устройстве</h3><p>На устройстве: {describe(c.point)}</p><p>На сервере: {describe(c.conflict)}</p><details><summary>Сравнить все поля</summary><pre>{JSON.stringify({ 'На устройстве': c.point, 'На сервере': c.conflict }, null, 2)}</pre></details><button onClick={async () => { try { await store.resolve(c.point_id, true); syncNow(); } catch (e) { setMessage(e.message); } }}>Оставить мою версию</button><button onClick={async () => { try { await store.resolve(c.point_id, false); } catch (e) { setMessage(e.message); } }}>Принять с сервера</button></article>)}
            <h3>Карты на устройстве</h3><p>Приблизьте нужный участок карты и скачайте видимую область. Сохраняются улицы, здания и подписи. До завершения загрузки не закрывайте приложение.</p>
            <label>Название области<input value={areaName} onChange={e => setAreaName(e.target.value)} maxLength={100} /></label><button disabled={downloading} onClick={download}>{downloading ? 'Скачиваем область…' : 'Скачать видимую область'}</button>
            {!areas.length && <p>Пока нет скачанных карт.</p>}
            {areas.map(a => <article className="offline-card" key={a.id}><strong>{a.name}</strong><p>{(a.bytes / 1048576).toFixed(1)} МБ · {new Date(a.savedAt).toLocaleDateString('ru-RU')}</p><button onClick={() => { mapRef.current.fitBounds([[a.bounds[0], a.bounds[1]], [a.bounds[2], a.bounds[3]]]); setOfflineOpen(false); }}>Показать</button><button disabled={downloading} onClick={async () => { if (window.confirm(`Удалить карту «${a.name}» с устройства?`)) { try { await deleteArea(a.id); setAreas(await readAreas(settings.serverUrl)); } catch (e) { setMessage(e.message); } } }}>Удалить</button></article>)}
            <p className="map-settings-help">Очистка данных приложения или сайта удалит локальные копии и ещё не отправленные изменения.</p><p role="status">{message}</p>
        </section></div>}
        <div className="map-status" role="status">{message}</div>
    </div>;
}
function describe(point) { return point ? `${point.name || 'Без названия'} · ${point.lat}, ${point.lng} · глубина ${point.deep || '—'}` : 'Точка удалена'; }
