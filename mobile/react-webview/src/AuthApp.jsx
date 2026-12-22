import { useCallback, useEffect, useState } from 'react';
import MapView from './MapView/MapView';
import { createApi } from './api';
import { normalizeServerUrl, readMapSettings, saveMapSettings } from './map_preferences';
import './MapSettings.css';
import './auth.css';

export default function AuthApp() {
    const [saved, setSaved] = useState(() => {
        const fallback = import.meta.env.VITE_MAP_API_URL || 'http://127.0.0.1:8080';
        try { return readMapSettings(localStorage, fallback); } catch { return { serverUrl: fallback }; }
    });
    const [session, setSession] = useState(null);
    const [server, setServer] = useState(saved.serverUrl);
    const [mode, setMode] = useState('user'), [login, setLogin] = useState(''), [password, setPassword] = useState('');
    const [remember, setRemember] = useState(Boolean(saved.rememberKeys));
    const [busy, setBusy] = useState(false), [error, setError] = useState(''), [tab, setTab] = useState('map');
    const sessionServer = session?.serverUrl, sessionToken = session?.serverToken;
    const clearSession = useCallback((serverUrl, message = '') => {
        setSession(null); setTab('map'); setError(message);
        const cleared = { serverUrl, serverToken: '', rememberKeys: false };
        setSaved(cleared);
        try { saveMapSettings(localStorage, cleared); } catch (e) { setError(e.message); }
    }, []);
    useEffect(() => {
        if (!sessionToken) return;
        const api = createApi(sessionServer, sessionToken);
        let active = true;
        const expire = event => { if (event.detail === sessionToken) clearSession(sessionServer, 'Сессия завершена. Войдите снова.'); };
        const check = async () => {
            try {
                const user = await api('/auth/me');
                if (active) { setSession(previous => previous?.serverToken === sessionToken ? { ...previous, user } : previous); if (user.role !== 'admin') setTab('map'); }
            } catch (e) { if (active && e.status === 401) clearSession(sessionServer, e.message); }
        };
        window.addEventListener('map-session-expired', expire);
        const timer = setInterval(check, 15000);
        return () => { active = false; clearInterval(timer); window.removeEventListener('map-session-expired', expire); };
    }, [sessionServer, sessionToken, clearSession]);
    async function signIn(event, resume = false) {
        event?.preventDefault();
        if (busy) return;
        setBusy(true); setError('');
        try {
            const serverUrl = normalizeServerUrl(resume ? saved.serverUrl : server);
            let token, user;
            if (resume) {
                token = saved.serverToken;
                try { user = await createApi(serverUrl, token)('/auth/me'); }
                catch (e) { if (e.offline && saved.user) user = saved.user; else throw e; }
            }
            else { const result = await createApi(serverUrl, 'login')('/auth/login', { mode, login, password }); token = result.token; user = result.user; }
            const next = { serverUrl, serverToken: token, rememberKeys: remember, user };
            saveMapSettings(localStorage, next);
            setSaved(remember ? next : { serverUrl, serverToken: '', rememberKeys: false });
            setPassword(''); setTab('map'); setSession(next);
        } catch (e) { setError(e.message); }
        finally { setBusy(false); }
    }
    async function logout() {
        const previous = session;
        clearSession(previous.serverUrl);
        try { await createApi(previous.serverUrl, previous.serverToken)('/auth/logout', {}); } catch { /* Local logout is immediate; server sessions also expire. */ }
    }
    if (!session) return <main className="auth-screen"><section className="map-settings-panel auth-card" aria-labelledby="login-title">
        <p className="settings-eyebrow">INTARACT MAP</p><h2 id="login-title">Вход в приложение</h2>
        <p className="auth-subtitle">Подключитесь к своей рабочей карте</p>
        <form onSubmit={signIn}><fieldset disabled={busy}>
            <fieldset className="auth-roles"><legend>Войти как</legend>
                {[['user', 'Сотрудник'], ['internal', 'Администратор']].map(([value, title]) => <label key={value}>
                    <input type="radio" name="login-role" value={value} checked={mode === value} onChange={() => { setMode(value); setPassword(''); setError(''); }} /><span>{title}</span>
                </label>)}
            </fieldset>
            <p className="auth-role-hint">{mode === 'internal' ? 'Для входа нужен только адрес и пароль сервера.' : 'Используйте логин и пароль, выданные администратором.'}</p>
            <label>Адрес сервера<input required type="url" value={server} onChange={e => setServer(e.target.value)} placeholder="https://map.example.ru" /></label>
            {mode === 'user' && <label>Логин<input required autoComplete="username" placeholder="Ваш логин" value={login} onChange={e => setLogin(e.target.value)} /></label>}
            <label>{mode === 'internal' ? 'Пароль сервера' : 'Пароль пользователя'}<input required type="password" autoComplete="current-password" placeholder="Введите пароль" value={password} onChange={e => setPassword(e.target.value)} /></label>
            <label className="map-settings-checkbox"><input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} />Запомнить сессию на этом устройстве</label>
            {error && <p role="alert" className="map-settings-notice">{error}</p>}
            <button className="map-settings-save auth-submit" type="submit">{busy ? 'Входим…' : 'Войти'}</button>
            {saved.serverToken?.startsWith('session.') && <button className="auth-resume" type="button" onClick={e => signIn(e, true)}>Продолжить сохранённую сессию</button>}
        </fieldset></form>
    </section></main>;
    return <div className="account-app">
        <nav className="account-nav" aria-label="Вкладки приложения"><button aria-current={tab === 'map' ? 'page' : undefined} onClick={() => { setTab('map'); window.dispatchEvent(new Event('resize')); }}>Карта</button>
            {session.user.role === 'admin' && <button aria-current={tab === 'users' ? 'page' : undefined} onClick={() => setTab('users')}>Пользователи</button>}
            <span>{session.user.internal ? 'Администратор' : session.user.login}</span><button onClick={logout}>Выйти</button>
        </nav>
        <div className="account-content" style={{ display: tab === 'map' ? 'block' : 'none' }}><MapView authenticatedSettings={session} onReconnect={logout} /></div>
        {tab === 'users' && session.user.role === 'admin' && <Users session={session} onPasswordChanged={logout} />}
    </div>;
}

function Users({ session, onPasswordChanged }) {
    const [users, setUsers] = useState([]), [login, setLogin] = useState(''), [password, setPassword] = useState(''), [role, setRole] = useState('worker');
    const [current, setCurrent] = useState(''), [next, setNext] = useState('');
    const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
    const api = createApi(session.serverUrl, session.serverToken);
    useEffect(() => {
        let active = true;
        createApi(session.serverUrl, session.serverToken)('/auth/users').then(data => { if (active) setUsers(data); }).catch(e => { if (active) setMessage(e.message); });
        return () => { active = false; };
    }, [session.serverUrl, session.serverToken]);
    async function run(action) {
        if (busy) return;
        setBusy(true); setMessage('');
        try { await action(); setUsers(await api('/auth/users')); setMessage('Готово'); } catch (e) { setMessage(e.message); }
        finally { setBusy(false); }
    }
    return <main className="users-screen map-settings-panel"><h2>Пользователи</h2>
        <p>Роль «Администратор» даёт доступ к управлению пользователями.</p>
        {message && <p role="status" className="map-settings-notice">{message}</p>}
        <form onSubmit={e => { e.preventDefault(); void run(async () => { await api('/auth/users', { login, password, role }); setLogin(''); setPassword(''); }); }}><fieldset disabled={busy}>
            <h3>Новый пользователь</h3><label>Логин<input required value={login} onChange={e => setLogin(e.target.value)} autoComplete="off" /></label>
            <label>Пароль<input required type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password" /></label>
            <label>Роль<select value={role} onChange={e => setRole(e.target.value)}><option value="worker">Работник</option><option value="admin">Администратор</option></select></label>
            <button type="submit">Создать пользователя</button>
        </fieldset></form>
        <h3>Учётные записи</h3><button disabled={busy} onClick={() => run(async () => {})}>Обновить</button>
        {users.map(user => <article className="account-row" key={user.id}><strong>{user.login}</strong>
            <select aria-label={`Роль ${user.login}`} disabled={busy} value={user.role} onChange={e => { const role = e.target.value; void run(() => api(`/auth/users/${user.id}`, { role }, 'PUT')); }}><option value="worker">Работник</option><option value="admin">Администратор</option></select>
            <button disabled={busy} onClick={() => { if (window.confirm(`Удалить ${user.login} и завершить все его сессии?`)) void run(() => api(`/auth/users/${user.id}`, undefined, 'DELETE')); }}>Удалить</button>
        </article>)}
        {session.user.internal && <form onSubmit={async e => {
            e.preventDefault(); if (busy) return; setBusy(true); setMessage('');
            try { await api('/auth/server-password', { current_password: current, new_password: next }, 'PUT'); setCurrent(''); setNext(''); await onPasswordChanged(); }
            catch (e) { setMessage(e.message); } finally { setBusy(false); }
        }}><fieldset disabled={busy}><h3>Пароль сервера</h3>
            <p>Все входы по паролю сервера будут завершены. Потребуется войти с новым паролем.</p>
            <label>Текущий пароль<input required type="password" value={current} onChange={e => setCurrent(e.target.value)} autoComplete="current-password" /></label>
            <label>Новый пароль<input required type="password" value={next} onChange={e => setNext(e.target.value)} autoComplete="new-password" /></label>
            <button type="submit">Изменить пароль сервера</button>
        </fieldset></form>}
    </main>;
}
