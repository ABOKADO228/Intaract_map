import test from 'node:test';
import assert from 'node:assert/strict';
import { IDBFactory, IDBObjectStore } from 'fake-indexeddb';
import { OfflinePoints } from '../src/offline_points.js';

function fixture() {
    globalThis.indexedDB = new IDBFactory();
    const data = new Map(), points = new Map(), receipts = new Map();
    let available = true, lose = false, during;
    const storage = { getItem: k => data.get(k) || null, setItem: (k,v) => data.set(k,v) };
    const request = async (path, body) => {
        if (!available) throw new Error('Offline');
        if (path === '/health') return {};
        if (path === '/points') return structuredClone([...points.values()]);
        if (receipts.has(body.id)) return receipts.get(body.id);
        const current = points.get(body.point_id) || null;
        const matches = JSON.stringify(current) === JSON.stringify(body.base);
        const result = { status: matches ? 'applied' : 'conflict', current: matches ? body.point : current };
        if (matches) { if (body.point) points.set(body.point_id, body.point); else points.delete(body.point_id); }
        receipts.set(body.id, structuredClone(result));
        await during?.(); during = null;
        if (lose) { lose = false; throw new Error('Response lost'); }
        return structuredClone(result);
    };
    return { storage, points, request, offline: () => { available = false; }, online: () => { available = true; }, lose: () => { lose = true; }, during: callback => { during = callback; } };
}
test('create, edit, restart offline then replay lost response without duplicates', async () => {
    const f = fixture(); f.offline();
    let local = await open(f.storage, 'server-a');
    const p = await local.create({ lat: 1, lng: 2, name: 'Field well' });
    assert.equal(p.id, local.pending()[0].point_id);
    await local.save({ ...p, deep: '120' });
    await local.sync(f.request);
    local = await open(f.storage, 'server-a');
    assert.equal(local.points()[0].deep, '120');
    assert.equal(local.pending().length, 1);
    assert.equal((await open(f.storage, 'server-b')).points().length, 0);
    f.online(); f.lose(); await local.sync(f.request);
    assert.equal(local.pending().length, 1);
    local = await open(f.storage, 'server-a');
    await local.sync(f.request);
    assert.equal(f.points.size, 1); assert.equal(local.pending().length, 0);
});
test('remote edit versus offline deletion requires explicit resolution', async () => {
    const f = fixture(), local = await open(f.storage, 'server');
    const p = await local.create({ lat: 1, lng: 2, name: 'Well' }); await local.sync(f.request);
    await local.change(p.id, null); f.points.set(p.id, { ...p, deep: '200' });
    await local.sync(f.request);
    assert.equal(local.conflicts().length, 1); assert.equal(f.points.get(p.id).deep, '200');
    await local.resolve(p.id, false); assert.equal(local.points()[0].deep, '200');
    await local.save({ ...local.points()[0], deep: '300' }); f.points.delete(p.id);
    await local.sync(f.request); assert.equal(local.conflicts()[0].conflict, null);
    await local.resolve(p.id, true); await local.sync(f.request);
    assert.equal(f.points.get(p.id).deep, '300'); assert.equal(local.pending().length, 0);
});
test('edit made while syncing is rebased and sent on the next pass', async () => {
    const f = fixture(), local = await open(f.storage, 'server');
    const p = await local.create({ lat: 1, lng: 2, name: 'Well' });
    f.during(() => local.save({ ...p, deep: '42' }));
    await local.sync(f.request);
    assert.equal(local.points()[0].deep, '42'); assert.equal(local.pending().length, 1);
    await local.sync(f.request); assert.equal(f.points.get(p.id).deep, '42'); assert.equal(local.pending().length, 0);
});
test('transaction abort cannot claim a write succeeded or clear pending changes', async t => {
    const f = fixture(), local = await open(f.storage, 'server');
    const p = await local.create({ lat: 1, lng: 2 });
    t.mock.method(IDBObjectStore.prototype, 'put', () => { throw new Error('Quota'); });
    await assert.rejects(() => local.save({ ...p, deep: '9' }), /Quota/);
    assert.equal(local.points()[0].deep, undefined);
    await local.sync(f.request); assert.equal(local.pending().length, 1);
});
test('background refresh while editor is open does not discard an unseen remote edit', async () => {
    const f = fixture(), local = await open(f.storage, 'server');
    const original = await local.create({ lat: 1, lng: 2, deep: '10' }); await local.sync(f.request);
    f.points.set(original.id, { ...original, deep: '20' }); await local.sync(f.request);
    await local.save({ ...original, name: 'Edited while form was open' }, original);
    await local.sync(f.request);
    assert.equal(local.conflicts().length, 1);
    assert.equal(f.points.get(original.id).deep, '20');
});
test('two windows cannot overwrite each others offline queue', async () => {
    const f = fixture(), a = await open(f.storage, 'server'), b = await open(f.storage, 'server');
    await a.create({lat:1,lng:2,name:'A'});
    await b.create({lat:3,lng:4,name:'B'});
    const reopened = await open(f.storage, 'server');
    assert.equal(reopened.pending().length, 2);
});
test('lost response plus a newer local edit replays the original operation before the next edit', async () => {
    const f=fixture(), local=await open(f.storage,'server');
    const p=await local.create({lat:1,lng:2,name:'Well'});
    f.during(()=>local.save({...p,deep:'42'})); f.lose();
    await local.sync(f.request);
    const reopened=await open(f.storage,'server');
    await reopened.sync(f.request); await reopened.sync(f.request);
    assert.equal(reopened.conflicts().length,0);
    assert.equal(f.points.get(p.id).deep,'42');
});
test('parallel windows commit and synchronize the same queue without loss or duplicate writes', async()=>{
    const f=fixture(), a=await open(f.storage,'server'), b=await open(f.storage,'server');
    await Promise.all(Array.from({length:30},(_,i)=>(i%2?a:b).create({lat:1,lng:2,name:`Well ${i}`})));
    await Promise.all([a.sync(f.request),b.sync(f.request)]);
    await a.refresh();
    assert.equal(f.points.size,30); assert.equal(a.pending().length,0); assert.equal(a.points().length,30);
});
test('legacy migration preserves an untouched recovery copy and imports pending changes', async()=>{
    const f=fixture(), p={id:'legacy',lat:1,lng:2};
    const original=JSON.stringify({version:1,points:{legacy:p},pending:{legacy:{id:'old-op',point_id:'legacy',base:null,point:p}}});
    f.storage.setItem('map.offline.points.v1:server',original);
    const store=await open(f.storage,'server');
    assert.equal(store.pending().length,1); assert.equal(f.storage.getItem(store.key),original);
    await store.sync(f.request); assert.equal(f.points.get('legacy').id,'legacy');
    assert.equal(f.storage.getItem(store.key),original);
});
test('bad server response does not acknowledge the durable request', async()=>{
    const f=fixture(), store=await open(f.storage,'server');
    await store.create({lat:1,lng:2});
    await store.sync(async path=>path==='/health'?{}:{status:'unknown',current:null});
    assert.equal(store.pending().length,1); assert.equal(Object.keys(store.state.outbox).length,1);
});

async function open(storage, server) { const store = new OfflinePoints(storage, server); await store.ready; return store; }
