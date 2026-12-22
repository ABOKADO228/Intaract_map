import test from 'node:test';
import assert from 'node:assert/strict';
import { SETTINGS_KEY, normalizeServerUrl, readMapSettings, saveMapSettings, basemapOptions } from '../src/map_preferences.js';

test('only remembered sessions retain the identity for offline resume, never the login password', () => {
    const data = new Map();
    const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
    const user = { id: 'u', login: 'employee', role: 'worker', internal: false };
    const settings = { serverUrl: 'https://map.example', serverToken: 'session.saved', rememberKeys: true, user, password: 'never persist' };
    saveMapSettings(storage, settings);
    assert.deepEqual(readMapSettings(storage).user, user);
    assert.ok(!data.get(SETTINGS_KEY).includes('never persist'));
    saveMapSettings(storage, { ...settings, rememberKeys: false });
    assert.equal(readMapSettings(storage).serverToken, '');
    assert.equal(readMapSettings(storage).user, undefined);
});

test('address survives reload; keys are saved only with opt-in and removed when unchecked', () => {
    const data = new Map();
    const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
    const settings = { serverUrl: 'https://map.example/', serverToken: 'server-secret', cartoKey: 'map-secret', rememberKeys: false, api_key: 'never-save-ai-key' };
    saveMapSettings(storage, settings);
    assert.equal(readMapSettings(storage).serverUrl, 'https://map.example');
    assert.ok(!('cartoKey' in readMapSettings(storage)));
    assert.ok(!data.get(SETTINGS_KEY).includes('secret'));
    saveMapSettings(storage, { ...settings, rememberKeys: true });
    assert.ok(!data.get(SETTINGS_KEY).includes('cartoKey'));
    assert.equal(readMapSettings(storage).serverToken, 'server-secret');
    assert.ok(!data.get(SETTINGS_KEY).includes('api_key'));
    saveMapSettings(storage, settings);
    assert.ok(!data.get(SETTINGS_KEY).includes('secret'));
});

test('invalid addresses are rejected before saving', () => {
    for (const url of ['file:///tmp', 'bad url', 'https://user:password@map.example', 'https://map.example/?secret=key']) {
        assert.throws(() => normalizeServerUrl(url));
    }
    assert.equal(normalizeServerUrl(' http://127.0.0.1:8080/ '), 'http://127.0.0.1:8080');
});

test('map always uses OSM and ignores a previously saved map key', () => {
    const storage = { getItem: () => JSON.stringify({ serverUrl: 'https://map.example', rememberKeys: true, serverToken: 'password', cartoKey: 'old-key' }) };
    assert.ok(!('cartoKey' in readMapSettings(storage)));
    assert.equal(basemapOptions().url, 'https://tile.openstreetmap.org/{z}/{x}/{y}.png');
    assert.ok(!basemapOptions().url.includes('key='));
});

test('storage errors surface instead of claiming settings were saved', () => {
    assert.throws(() => saveMapSettings({ setItem() { throw new Error('quota'); } }, {
        serverUrl: 'https://map.example', serverToken: '', cartoKey: '', rememberKeys: false,
    }), /сохранить настройки/);
});
