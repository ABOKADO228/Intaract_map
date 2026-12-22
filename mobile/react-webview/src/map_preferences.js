export const SETTINGS_KEY = 'intaract-map.connection.v1';

export function normalizeServerUrl(value) {
    const text = value.trim().replace(/\/+$/, '');
    let url;
    try { url = new URL(text); }
    catch { throw new Error('Проверьте адрес сервера, например https://map.example.ru.'); }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
        throw new Error('Укажите HTTP/HTTPS-адрес без пароля и параметров.');
    }
    return text;
}

export function readMapSettings(storage, serverUrl) {
    const defaults = { serverUrl, serverToken: '', rememberKeys: false };
    const raw = storage.getItem(SETTINGS_KEY);
    if (!raw) return defaults;
    const saved = JSON.parse(raw);
    return { serverUrl: normalizeServerUrl(saved.serverUrl), rememberKeys: saved.rememberKeys === true,
        serverToken: saved.rememberKeys === true && typeof saved.serverToken === 'string' ? saved.serverToken : '',
        ...(saved.rememberKeys === true && saved.serverToken?.startsWith('session.') && saved.user ? { user: saved.user } : {}) };
}

export function saveMapSettings(storage, settings) {
    const remembered = Boolean(settings.rememberKeys);
    const data = { serverUrl: normalizeServerUrl(settings.serverUrl), rememberKeys: remembered,
        serverToken: remembered ? settings.serverToken.trim() : '',
        ...(remembered && settings.serverToken?.startsWith('session.') && settings.user ? { user: settings.user } : {}) };
    try { storage.setItem(SETTINGS_KEY, JSON.stringify(data)); }
    catch { throw new Error('Не удалось сохранить настройки на устройстве. Проверьте доступность хранилища.'); }
}

export function basemapOptions() {
    return { url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', options: { maxZoom: 18, attribution: '&copy; OpenStreetMap contributors' } };
}
