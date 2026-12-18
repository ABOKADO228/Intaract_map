// Every working-copy mutation runs in a read/write transaction, shared by all tabs.
export function pointTransaction(key, update, factory = globalThis.indexedDB) {
    return new Promise((resolve, reject) => {
        if (!factory) { reject(new Error('На устройстве недоступно локальное хранилище точек.')); return; }
        const open = factory.open('intaract-point-documents', 1);
        open.onupgradeneeded = () => open.result.createObjectStore('documents');
        open.onerror = () => reject(new Error('Не удалось открыть хранилище точек. Данные не удалены.'));
        open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction('documents', update ? 'readwrite' : 'readonly');
            const store = tx.objectStore('documents');
            const read = store.get(key);
            let result, failure;
            read.onsuccess = () => {
                try {
                    result = update ? update(read.result) : read.result;
                    if (update) store.put(result, key);
                } catch (error) { failure = error; tx.abort(); }
            };
            tx.oncomplete = () => { db.close(); resolve(result); };
            tx.onabort = () => { db.close(); reject(failure || new Error('Точки не сохранены. Проверьте свободное место. Предыдущие данные и очередь сохранены.')); };
            tx.onerror = () => {}; // onabort owns reporting and closes the connection.
        };
    });
}
