import { newId } from './local_id.js';

// Metadata is small; tiles are read on demand instead of loading every map into RAM.
function database() {
    return new Promise((resolve,reject)=>{
        const request=indexedDB.open('intaract-offline-maps',2);
        request.onupgradeneeded=()=>{
            const db=request.result, tx=request.transaction;
            const areas=db.objectStoreNames.contains('areas') ? tx.objectStore('areas') : db.createObjectStore('areas',{keyPath:'id'});
            if (!areas.indexNames.contains('server')) areas.createIndex('server','server');
            const tiles=db.createObjectStore('tiles',{keyPath:['area','key']});
            tiles.createIndex('area','area');
            // Version 1 records remain recoverable if this transaction is aborted.
            areas.openCursor().onsuccess=event=>{
                const cursor=event.target.result;
                if (!cursor) return;
                const area=cursor.value;
                if (!Array.isArray(area.tiles)) {
                    for (const [key,data] of Object.entries(area.tiles)) tiles.put({area:area.id,key,data});
                    area.tiles=Object.keys(area.tiles); cursor.update(area);
                }
                cursor.continue();
            };
        };
        request.onsuccess=()=>{request.result.onversionchange=()=>request.result.close();resolve(request.result);};
        request.onerror=()=>reject(new Error('Не удалось открыть хранилище карт. Данные не удалены.'));
        request.onblocked=()=>reject(new Error('Закройте другие окна приложения для обновления хранилища карт.'));
    });
}
async function transaction(stores,mode,action) {
    const db=await database();
    return new Promise((resolve,reject)=>{
        const tx=db.transaction(stores,mode);
        let result;
        try { result=action(tx); } catch(error) { tx.abort(); db.close(); reject(error); return; }
        tx.oncomplete=()=>{db.close();resolve(result?.result);};
        tx.onabort=()=>{db.close();reject(new Error('Карта не сохранена. Проверьте свободное место. Скачанные карты не удалены.'));};
        tx.onerror=()=>{};
    });
}
export function readAreas(server) {
    return transaction(['areas'],'readonly',tx=>tx.objectStore('areas').index('server').getAll(server)).then(areas=>areas.sort((a,b)=>a.savedAt-b.savedAt));
}
export async function saveArea(server,name,data) {
    if (!data || !Array.isArray(data.bounds) || data.bounds.length!==4 || !data.bounds.every(Number.isFinite) || data.maxZoom!==14 || !data.tiles || Object.keys(data.tiles).length>128 || !Number.isFinite(data.bytes) || data.bytes>15*1048576) throw new Error('Сервер вернул некорректную карту. Прежние области сохранены.');
    const area={...data,id:newId(),server,name,savedAt:Date.now(),tiles:Object.keys(data.tiles)};
    await transaction(['areas','tiles'],'readwrite',tx=>{
        for (const [key,value] of Object.entries(data.tiles)) tx.objectStore('tiles').put({area:area.id,key,data:value});
        return tx.objectStore('areas').put(area);
    });
    return area;
}
export function readTile(areas,key) {
    const candidates=[...areas].reverse().filter(a=>a.tiles.includes(key));
    if (!candidates.length) return Promise.resolve('');
    return transaction(['tiles'],'readonly',tx=>tx.objectStore('tiles').get([candidates[0].id,key])).then(tile=>tile?.data||'');
}
export function deleteArea(id) {
    return transaction(['areas','tiles'],'readwrite',tx=>{
        tx.objectStore('tiles').index('area').openCursor(IDBKeyRange.only(id)).onsuccess=event=>{
            const cursor=event.target.result;
            if (cursor) { cursor.delete(); cursor.continue(); }
        };
        return tx.objectStore('areas').delete(id);
    });
}
