import test from 'node:test';
import assert from 'node:assert/strict';
import { importProblem, importSummary, encodeFiles, MAX_IMPORT_BYTES } from '../src/Assistant/import_files.js';
import { createApi } from '../src/api.js';

const row = (changes = {}) => ({ action: 'create', point: { lat: 0, lng: 30 }, target: '', ...changes });
test('file review blocks unresolved duplicates and missing coordinates but permits skip or attach', () => {
    assert.equal(importProblem({ rows: [row()] }), '');
    assert.match(importProblem({ rows: [row({ action: '' })] }), /действие/);
    assert.match(importProblem({ rows: [row({ point: { lat: null, lng: 30 } })] }), /координаты/);
    assert.match(importProblem({ rows: [row({ point: { lat: 91, lng: 30 } })] }), /координаты/);
    assert.equal(importProblem({ rows: [row({ action: 'skip', point: {} })] }), '');
    assert.equal(importProblem({ rows: [row({ action: 'attach', target: 'existing', point: {} })] }), '');
    assert.match(importProblem({ rows: [row({ action: 'update' })] }), /выберите/);
});
test('merging within an archive requires a preceding non-skipped target', () => {
    assert.equal(importProblem({ rows: [row(), row({ action: 'attach', target: 'row:0' })] }), '');
    assert.match(importProblem({ rows: [row({ action: 'skip' }), row({ action: 'attach', target: 'row:0' })] }), /пропущена/);
    assert.match(importProblem({ rows: [row({ action: 'attach', target: 'row:1' }), row()] }), /пропущена/);
    assert.match(importSummary({ created: 1, updated: 2, attached: 3, skipped: 4 }), /Создано: 1.*Обновлено: 2.*3.*4/);
});
test('file selection enforces limits before reading data', async () => {
    await assert.rejects(encodeFiles([]), /100 файлов/);
    await assert.rejects(encodeFiles([{ name: 'big.zip', size: MAX_IMPORT_BYTES + 1 }]), /24 MiB/);
});
test('preview and apply send attachments and decisions without leaking the provider key', async () => {
    const calls = [];
    const api = createApi('https://map.example', 'map-password', async (url, options) => {
        calls.push({ url, body: JSON.parse(options.body) });
        return { ok: true, json: async () => ({ points: [] }) };
    });
    await api('/ai/import/preview', { files: [{ name: 'a.car', data: 'YWJj' }], api_key: 'user-key', model: 'test' });
    const plan = { id: 'batch', rows: [row()], files: { a: { name: 'a.car', data: 'YWJj' } } };
    await api('/ai/import/apply', plan);
    await api('/ai/import/apply', plan);
    assert.equal(calls[0].body.api_key, 'user-key');
    assert.equal(calls[1].body.api_key, undefined);
    assert.deepEqual(calls[1], calls[2]);
});
