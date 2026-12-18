import { newId } from './local_id.js';
import { pointTransaction } from './point_database.js';

const own = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
const empty = () => ({version:1, points:{}, pending:{}, outbox:{}, revision:0});
const put = (o,k,v) => Object.defineProperty(o,k,{value:v,enumerable:true,configurable:true,writable:true});
function point(p) {
    if (!p || typeof p !== 'object' || typeof p.id !== 'string' || !p.id || new TextEncoder().encode(p.id).length>255 || !Number.isFinite(p.lat) || !Number.isFinite(p.lng) || Math.abs(p.lat)>90 || Math.abs(p.lng)>180) throw new Error('Некорректные данные точки. Проверьте координаты.');
    for (const k of ['name','deep','filters','debit','comments']) if (p[k] != null && typeof p[k] !== 'string') throw new Error('Некорректные поля точки.');
    return p;
}
function validate(s) {
    if (!s || s.version!==1 || !s.points || Array.isArray(s.points) || !s.pending || Array.isArray(s.pending)) throw new Error('Локальные данные повреждены. Они не удалены; обратитесь к администратору.');
    for (const [id,p] of Object.entries(s.points)) { point(p); if (p.id!==id) throw new Error('Неверный идентификатор локальной точки.'); }
    s.outbox ||= {}; s.revision ||= 0;
    for (const table of [s.pending,s.outbox]) for (const [id,c] of Object.entries(table)) {
        if (!c || !c.id || c.point_id!==id || !own(c,'base') || !own(c,'point')) throw new Error('Локальная очередь повреждена. Данные не удалены.');
        for (const p of [c.base,c.point]) if (p!==null) { point(p); if (p.id!==id) throw new Error('Неверный идентификатор в очереди.'); }
    }
    return s;
}
function change(s,id,p,original) {
    const old = own(s.pending,id) ? s.pending[id] : null;
    const base = own(s.points,id) ? s.points[id] : null;
    put(s.pending,id,{id:newId(),point_id:id,base:old ? old.base : (original===undefined ? base : original),point:p,
        ...(old && own(old,'conflict') ? {conflict:old.conflict} : {})});
    if (p) put(s.points,id,p); else delete s.points[id];
}

export class OfflinePoints {
    constructor(storage, server, changed = () => {}) {
        this.storage=storage; this.key=`map.offline.points.v1:${server}`;
        this.factory=globalThis.indexedDB;
        this.state=empty(); this.changed=changed; this.running=null; this.online=false; this.error=''; this.loaded=false;
        this.ready=this.initialize();
        // The UI can attach its handler after construction without an unhandled rejection.
        this.ready.catch(error => { this.error=error.message; this.changed(); });
    }
    async initialize() {
        const legacy=this.storage.getItem(this.key);
        this.state=await pointTransaction(this.key, existing => {
            if (existing) {
                validate(existing);
                if (legacy && existing.legacy!==legacy) throw new Error('Предыдущая версия приложения изменила данные. Закройте старые окна и обратитесь к администратору. Обе копии сохранены.');
                return existing;
            }
            const migrated=validate(legacy ? JSON.parse(legacy) : empty());
            // The old localStorage copy is kept unchanged as a rollback/recovery copy.
            migrated.legacy=legacy;
            return migrated;
        },this.factory);
        this.loaded=true; this.changed();
    }
    async mutate(update) {
        await this.ready;
        this.state=await pointTransaction(this.key, state => {
            validate(state);
            if (this.storage.getItem(this.key)!==state.legacy) throw new Error('Старая версия приложения изменила данные. Закройте старые окна. Обе копии сохранены.');
            if (update(state)!==false) state.revision++;
            return state;
        },this.factory);
        this.changed();
        try { this.storage.setItem(`${this.key}:changed`,newId()); } catch { /* Notification only; the transaction is already durable. */ }
    }
    async refresh() {
        await this.ready;
        this.state=validate(await pointTransaction(this.key,null,this.factory));
        this.changed();
    }
    points() { return structuredClone(Object.values(this.state.points)); }
    pending() { return Object.values(this.state.pending); }
    conflicts() { return this.pending().filter(c => own(c,'conflict')); }
    async change(id,p,original) {
        if (p!==null) point(p);
        await this.mutate(s=>change(s,id,p,original));
        return p;
    }
    save(p,original) {
        const id=p.id || newId(); return this.change(id,{...p,id},original);
    }
    create(p) { return this.save(p); }
    async import(points) {
        const added=[];
        const prepared=points.map(p=>point({...p,id:p.id||newId()}));
        await this.mutate(s=>{
            for (const p of prepared) {
                if (Object.values(s.points).some(old=>old.id===p.id || (old.lat===p.lat && old.lng===p.lng && (old.name||'').trim().toLowerCase()===(p.name||'').trim().toLowerCase()))) continue;
                change(s,p.id,p); added.push(p);
            }
        });
        return added;
    }
    async resolve(id,keepLocal) {
        await this.mutate(s=>{
            const c=s.pending[id];
            if (!c || !own(c,'conflict') || own(s.outbox,id)) throw new Error('Версия точки изменилась. Обновите список конфликтов.');
            if (keepLocal) { c.base=c.conflict; c.id=newId(); delete c.conflict; }
            else { if (c.conflict) put(s.points,id,c.conflict); else delete s.points[id]; delete s.pending[id]; }
        });
    }
    sync(request) {
        if (this.running) return this.request===request ? this.running : this.running.then(()=>this.sync(request));
        this.request=request;
        this.running=this.performSync(request).finally(()=>{this.running=null;this.changed();});
        this.changed(); return this.running;
    }
    async performSync(request) {
        try {
            await this.ready; await request('/health'); await this.refresh();
            const ids=[...new Set([...Object.keys(this.state.outbox),...Object.keys(this.state.pending)])];
            for (const id of ids) {
                let sent;
                await this.mutate(s=>{
                    if (own(s.outbox,id)) { sent=structuredClone(s.outbox[id]); return false; }
                    else if (own(s.pending,id) && !own(s.pending[id],'conflict')) {
                        const c=s.pending[id];
                        sent=structuredClone({id:c.id,point_id:id,base:c.base,point:c.point});
                        put(s.outbox,id,sent);
                    } else return false;
                });
                if (!sent) continue;
                const result=await request('/sync',sent);
                if (!['applied','conflict'].includes(result?.status) || !own(result,'current')) throw new Error('Некорректный ответ синхронизации. Очередь сохранена.');
                if (result.current!==null && point(result.current).id!==id) throw new Error('Сервер вернул другую точку. Очередь сохранена.');
                await this.mutate(s=>{
                    // Another tab may already have acknowledged this exact receipt.
                    if (!own(s.outbox,id) || s.outbox[id].id!==sent.id) return false;
                    delete s.outbox[id];
                    const c=s.pending[id];
                    if (!c) return;
                    if (result.status==='conflict') c.conflict=result.current;
                    else if (c.id===sent.id) {
                        delete s.pending[id];
                        if (result.current) put(s.points,id,result.current); else delete s.points[id];
                    } else { c.base=result.current; c.id=newId(); }
                });
            }
            await this.refresh();
            const revision=this.state.revision, remote=await request('/points');
            if (!Array.isArray(remote) || new Set(remote.map(p=>point(p).id)).size!==remote.length) throw new Error('Некорректный список точек. Локальная копия сохранена.');
            await this.mutate(s=>{
                // A response taken before another tab committed must not roll its state back.
                if (s.revision!==revision) return false;
                s.points=Object.fromEntries(remote.filter(p=>!own(s.pending,p.id)).map(p=>[p.id,p]));
                for (const c of Object.values(s.pending)) if (c.point) put(s.points,c.point_id,c.point);
            });
            this.online=true; this.error='';
        } catch (error) { this.online=false; this.error=error.message; }
    }
}
