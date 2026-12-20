import test from 'node:test';
import assert from 'node:assert/strict';
import { readFormDraft, writeFormDraft, CONNECTION_DRAFT_KEY, mapDraftKey, assistantDraftKey,
    connectionFieldsToStore, assistantFieldsToStore, pointDraftNeedsConfirmation } from '../src/form_drafts.js';
import { saveMapSettings, readMapSettings } from '../src/map_preferences.js';

function storage() {
    const data = new Map();
    return { data, getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key) };
}
const assistantDefaults = { model: '', mode: 'analyze', prompt: '', sessionId: '', apiKey: '', rememberApiKey: false };

test('opening another point protects an existing draft; reopening the same point resumes it', () => {
    assert.equal(pointDraftNeedsConfirmation(null, { lat: 1, lng: 2 }), false);
    assert.equal(pointDraftNeedsConfirmation({ name: 'Unfinished' }, { lat: 1, lng: 2 }), true);
    assert.equal(pointDraftNeedsConfirmation({ id: 'a', name: 'Unsaved edits' }, { id: 'b' }), true);
    assert.equal(pointDraftNeedsConfirmation({ id: 'a', name: 'Unsaved edits' }, { lat: 1, lng: 2 }), true);
    assert.equal(pointDraftNeedsConfirmation({ id: 'a', name: 'Unsaved edits' }, { id: 'a', name: 'Original' }), false);
});

test('model, mode, prompt and selected conversation survive reload and stay isolated per server', () => {
    const local = storage(), key = assistantDraftKey('a');
    const values = { ...assistantDefaults, model: 'my-model', mode: 'create', prompt: 'Незаконченный запрос', sessionId: 'session' };
    writeFormDraft(local, key, assistantFieldsToStore(values));
    assert.deepEqual(readFormDraft(local, key, assistantDefaults), values);
    assert.deepEqual(readFormDraft(local, assistantDraftKey('b'), assistantDefaults), assistantDefaults);
});

test('AI key is remembered only on opt-in and removed on opt-out without removing other fields', () => {
    const local = storage(), key = assistantDraftKey('a');
    const values = { ...assistantDefaults, model: 'my-model', apiKey: 'secret' };
    writeFormDraft(local, key, assistantFieldsToStore(values));
    assert.ok(!local.data.get(key).includes('secret'));
    writeFormDraft(local, key, assistantFieldsToStore({ ...values, rememberApiKey: true }));
    assert.equal(readFormDraft(local, key, assistantDefaults).apiKey, 'secret');
    writeFormDraft(local, key, assistantFieldsToStore(values));
    assert.equal(readFormDraft(local, key, assistantDefaults).apiKey, '');
    assert.equal(readFormDraft(local, key, assistantDefaults).model, 'my-model');
});

test('incomplete connection input survives reload independently from applied connection settings', () => {
    const local = storage(), saved = { serverUrl: 'https://old.example', serverToken: 'secret', rememberKeys: true };
    saveMapSettings(local, saved);
    const draft = { ...saved, serverUrl: 'https://new.', rememberKeys: false };
    writeFormDraft(local, CONNECTION_DRAFT_KEY, connectionFieldsToStore(draft));
    assert.equal(readMapSettings(local).serverUrl, saved.serverUrl);
    assert.equal(readFormDraft(local, CONNECTION_DRAFT_KEY, saved).serverUrl, 'https://new.');
    assert.equal(readFormDraft(local, CONNECTION_DRAFT_KEY, saved).serverToken, '');
    saveMapSettings(local, { ...saved, rememberKeys: false });
    assert.ok(![...local.data.values()].some(value => value.includes('secret')));
});

test('point drafts retain partial coordinates and original conflict baseline without committing points', () => {
    const local = storage(), key = mapDraftKey('a');
    const defaults = { point: null, base: null, editorOpen: false, areaName: 'Моя область' };
    const base = { id: 'existing', lat: 1, lng: 2, name: 'Original', fileNames: ['sample.las'] };
    const values = { point: { ...base, lat: '', name: 'Unsaved edit' }, base, editorOpen: true, areaName: 'Участок 3' };
    writeFormDraft(local, key, values);
    assert.deepEqual(readFormDraft(local, key, defaults), values);
    writeFormDraft(local, key, { ...values, editorOpen: false });
    assert.equal(readFormDraft(local, key, defaults).point.name, 'Unsaved edit');
    assert.deepEqual(readFormDraft(local, mapDraftKey('b'), defaults), defaults);
    assert.equal(local.data.size, 1, 'draft storage must not write a point queue or a connection');
});

test('broken storage surfaces errors and invalid fields do not replace typed defaults', () => {
    const local = storage();
    local.setItem('bad', '{broken');
    assert.throws(() => readFormDraft(local, 'bad', assistantDefaults), /прочитать черновик/);
    assert.equal(local.getItem('bad'), '{broken');
    writeFormDraft(local, 'partial', { prompt: 123, mode: 'create', unexpected: 'ignored' });
    assert.deepEqual(readFormDraft(local, 'partial', assistantDefaults), { ...assistantDefaults, mode: 'create' });
    assert.throws(() => writeFormDraft({ setItem() { throw new Error('quota'); } }, 'x', {}), /сохранить введённые значения/);
});
