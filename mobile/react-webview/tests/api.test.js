import test from 'node:test';
import assert from 'node:assert/strict';
import { createApi } from '../src/api.js';

test('session tokens use Bearer for role changes and deletion; revoked session is identified', async () => {
    const calls = [];
    const api = createApi('https://map.example', 'session.example', async (url, options) => {
        calls.push({ url, ...options });
        return { ok: true, json: async () => ({ ok: true }) };
    });
    await api('/auth/users/u', { role: 'admin' }, 'PUT');
    await api('/auth/users/u', undefined, 'DELETE');
    assert.equal(calls[0].headers.Authorization, 'Bearer session.example');
    assert.equal(calls[0].method, 'PUT');
    assert.equal(calls[1].method, 'DELETE');
    assert.equal(calls[1].body, undefined);
    const revoked = createApi('https://map.example', 'session.example', async () => ({ status: 401 }));
    await assert.rejects(revoked('/auth/me'), e => e.status === 401 && /Сессия завершена/.test(e.message));
});

test('assistant request uses map server token and expected payload', async () => {
    const calls = [];
    const request = createApi('https://map.example/api/', 'map-token', async (...args) => {
        calls.push(args);
        return { ok: true, json: async () => ({ demo: true, answer: 'ok', points: [] }) };
    });
    assert.equal((await request('/ai/chat', { prompt: 'Анализ', mode: 'analyze' })).demo, true);
    assert.equal(calls[0][0], 'https://map.example/api/ai/chat');
    assert.equal(calls[0][1].headers.Authorization, 'Basic ' + btoa('map:map-token'));
    assert.equal(calls[0][1].method, 'POST');
    assert.deepEqual(JSON.parse(calls[0][1].body), { prompt: 'Анализ', mode: 'analyze' });
});

test('saving proposals uses existing transactional import and exposes errors', async () => {
    let payload;
    const request = createApi('http://localhost:8080', 'test-password', async (url, options) => {
        assert.equal(url, 'http://localhost:8080/points/import');
        payload = JSON.parse(options.body);
        return { ok: false, status: 400, json: async () => ({ error: 'Invalid coordinates' }) };
    });
    await assert.rejects(request('/points/import', [{ lat: 91, lng: 0 }]), /Invalid coordinates/);
    assert.equal(payload[0].lat, 91);
});

test('network failure and unsupported URLs produce explicit errors', async () => {
    assert.throws(() => createApi('file:///server'), /HTTP/);
    assert.throws(() => createApi('https://user:password@example.com'), /HTTP/);
    const request = createApi('http://localhost:8080', 'test-password', async () => { throw new TypeError('fetch failed'); });
    await assert.rejects(request('/points'), /Сервер недоступен/);
});

test('user key is request-scoped and is not included in subsequent map requests', async () => {
    const calls = [];
    const request = createApi('https://map.example', 'map-token', async (...args) => {
        calls.push(args);
        return { ok: true, json: async () => ({}) };
    });
    await request('/ai/chat', { prompt: 'Анализ', mode: 'analyze', api_key: 'user-key', model: 'user-model' });
    assert.equal(JSON.parse(calls[0][1].body).api_key, 'user-key');
    assert.equal(calls[0][1].redirect, 'error');
    assert.equal(calls[0][1].headers.Authorization, 'Basic ' + btoa('map:map-token'));
    await request('/points');
    assert.equal(calls[1][1].body, undefined);
    assert.ok(!JSON.stringify(calls[1]).includes('user-key'));
});

test('remote cleartext server is rejected before sending a user key; demo remains available', async () => {
    let count = 0;
    const request = createApi('http://map.example', 'test-password', async () => {
        count++;
        return { ok: true, json: async () => ({ demo: true }) };
    });
    await assert.rejects(request('/ai/chat', { api_key: 'user-key' }), /HTTPS/);
    assert.equal(count, 0);
    assert.equal((await request('/ai/chat', { prompt: 'Анализ', mode: 'analyze' })).demo, true);
});

test('server password is mandatory and unicode is sent as Basic UTF-8 credentials', async () => {
    assert.throws(() => createApi('https://map.example', ' '), /пароль сервера/);
    let authorization;
    const request = createApi('https://map.example', 'пароль: с пробелами 🔑', async (url, options) => {
        authorization = options.headers.Authorization;
        return { ok: true, json: async () => ({}) };
    });
    await request('/health');
    const encoded = authorization.slice('Basic '.length);
    assert.equal(new TextDecoder().decode(Uint8Array.from(atob(encoded), c => c.charCodeAt(0))), 'map:пароль: с пробелами 🔑');
});

test('wrong password produces explicit authentication error before reading response body', async () => {
    const request = createApi('https://map.example', 'wrong', async () => ({ status: 401 }));
    await assert.rejects(request('/health'), /Неверный пароль сервера/);
});
