import test from 'node:test';
import assert from 'node:assert/strict';
import { IDBFactory, IDBKeyRange, IDBObjectStore } from 'fake-indexeddb';
import { readAreas, readTile, saveArea, deleteArea } from '../src/offline_maps.js';

function initialize() { globalThis.indexedDB=new IDBFactory(); globalThis.IDBKeyRange=IDBKeyRange; }
const data={bounds:[1,2,3,4],maxZoom:14,tiles:{'0/0/0':'dGVzdA=='},bytes:4};
test('maps are stored atomically, read lazily, isolated per server and fully removed',async()=>{
    initialize();
    const a=await saveArea('a','Field',data);
    assert.deepEqual(a.tiles,['0/0/0']);
    assert.equal((await readAreas('b')).length,0);
    const areas=await readAreas('a');
    assert.equal(await readTile(areas,'0/0/0'),'dGVzdA==');
    await deleteArea(a.id);
    assert.equal((await readAreas('a')).length,0);
    assert.equal(await readTile(areas,'0/0/0'),'');
});
test('version 1 map blobs migrate to lazy tiles without losing an existing download',async()=>{
    initialize();
    await new Promise((resolve,reject)=>{
        const request=indexedDB.open('intaract-offline-maps',1);
        request.onupgradeneeded=()=>request.result.createObjectStore('areas',{keyPath:'id'});
        request.onsuccess=()=>{
            const db=request.result, tx=db.transaction('areas','readwrite');
            tx.objectStore('areas').put({...data,id:'old',server:'a',name:'Old',savedAt:1});
            tx.oncomplete=()=>{db.close();resolve();}; tx.onabort=reject;
        };
    });
    const areas=await readAreas('a');
    assert.deepEqual(areas[0].tiles,['0/0/0']);
    assert.equal(await readTile(areas,'0/0/0'),'dGVzdA==');
});
test('failed download commit does not publish an incomplete map or remove older maps',async t=>{
    initialize(); await saveArea('a','Old',data);
    t.mock.method(IDBObjectStore.prototype,'put',()=>{throw new Error('Quota');});
    await assert.rejects(saveArea('a','New',data),/Quota/);
    assert.equal((await readAreas('a')).length,1);
});
