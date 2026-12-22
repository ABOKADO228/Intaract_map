import test from 'node:test';
import assert from 'node:assert/strict';
import { HISTORY_KEY, readHistory, writeHistory, clearHistory, appendExchange, markApplied, dismissProposal, contextMessages } from '../src/Assistant/history.js';

function storage() {
    const data = new Map();
    return { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key) };
}
const reply = { answer: 'Ответ', points: [{ id: 'draft', lat: 1, lng: 2 }], demo: true, api_key: 'never-save-this' };

test('sessions survive reload, stay separate and can be individually deleted or completely cleared', () => {
    const disk = storage();
    let first = appendExchange([], null, 'Первый вопрос', 'create', reply);
    writeHistory(disk, first.sessions);
    const second = appendExchange(readHistory(disk), null, 'Другая сессия', 'analyze', reply);
    writeHistory(disk, second.sessions);
    first = appendExchange(readHistory(disk), first.sessionId, 'Продолжение', 'analyze', reply);
    writeHistory(disk, first.sessions);
    assert.equal(readHistory(disk).find(s => s.id === first.sessionId).messages.length, 4);
    assert.ok(!disk.getItem(HISTORY_KEY).includes('never-save-this'));
    assert.ok(!disk.getItem(HISTORY_KEY).includes('api_key'));
    writeHistory(disk, readHistory(disk).filter(s => s.id !== first.sessionId));
    assert.deepEqual(readHistory(disk).map(s => s.id), [second.sessionId]);
    clearHistory(disk);
    assert.deepEqual(readHistory(disk), []);
    assert.equal(disk.getItem(HISTORY_KEY), null);
});

test('context restores conversation and proposal status; full transcript is kept beyond context limit', () => {
    let result = appendExchange([], null, 'Начало', 'create', reply);
    result.sessions = markApplied(result.sessions, result.sessionId, 1);
    assert.equal(JSON.parse(contextMessages(result.sessions[0])[1].content).applied, true);
    for (let i = 0; i < 15; i++) result = appendExchange(result.sessions, result.sessionId, 'я'.repeat(2000), 'analyze', reply);
    const session = result.sessions.find(s => s.id === result.sessionId);
    const context = contextMessages(session);
    assert.equal(session.messages.length, 32);
    assert.ok(context.length <= 20);
    assert.ok(context.reduce((size, m) => size + new TextEncoder().encode(m.content).length, 0) <= 48000);
    const dismissed = dismissProposal(result.sessions, result.sessionId);
    assert.equal(dismissed[0].messages.at(-1).dismissed, true);
});

test('corrupted or unavailable storage produces explicit errors without overwriting data', () => {
    const disk = storage();
    disk.setItem(HISTORY_KEY, 'damaged history');
    assert.throws(() => readHistory(disk), /прочитать историю/);
    assert.equal(disk.getItem(HISTORY_KEY), 'damaged history');
    assert.throws(() => writeHistory({ setItem() { throw new Error('quota'); } }, []), /сохранить историю/);
    clearHistory(disk);
    assert.deepEqual(readHistory(disk), []);
});


test('server histories are isolated and legacy history belongs only to its first server', () => {
    const disk = storage();
    const legacy = appendExchange([], null, 'Старая переписка', 'create', reply);
    writeHistory(disk, legacy.sessions);
    assert.equal(readHistory(disk, 'https://one.example/').length, 1);
    assert.deepEqual(readHistory(disk, 'https://two.example'), []);
    writeHistory(disk, legacy.sessions, 'https://one.example');
    const second = appendExchange([], null, 'Второй сервер', 'analyze', reply);
    writeHistory(disk, second.sessions, 'https://two.example');
    clearHistory(disk, 'https://one.example');
    assert.deepEqual(readHistory(disk, 'https://one.example'), []);
    assert.equal(readHistory(disk, 'https://two.example')[0].title, 'Второй сервер');
    assert.equal(readHistory(disk)[0].title, 'Старая переписка');
});

test('applying or dismissing an earlier proposal changes only that exact message', () => {
    let result = appendExchange([], null, 'Первое предложение', 'create', reply);
    result = appendExchange(result.sessions, result.sessionId, 'Уточнение', 'analyze', { answer: 'Уточняю', points: [], demo: false });
    const applied = markApplied(result.sessions, result.sessionId, 1, 1);
    assert.equal(applied[0].messages[1].applied, true);
    assert.equal(applied[0].messages[3].applied, false);
    const dismissed = dismissProposal(result.sessions, result.sessionId, 1);
    assert.equal(dismissed[0].messages[1].dismissed, true);
    assert.equal(dismissed[0].messages[3].dismissed, undefined);
});
