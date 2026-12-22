import { useCallback, useEffect, useState } from 'react';
import MapView from './MapView/MapView';
import { ProfilePanel, ServerPanel, UsersPanel } from './AccountPanels';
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
                if (active) { setSession(previous => previous?.serverToken === sessionToken ? { ...previous, user } : previous); if (user.role !== 'admin') setTab(previous => ['admin', 'users', 'server'].includes(previous) ? 'menu' : previous); }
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
    function updateIdentity(user) {
        const next = { ...session, user }; setSession(next); saveMapSettings(localStorage, next);
        if (user.role !== 'admin') setTab(previous => ['admin', 'users', 'server'].includes(previous) ? 'menu' : previous);
    }
    const showingMap = ['map', 'points', 'maps'].includes(tab);
    return <div className="account-app">
        <nav className="account-nav" aria-label="Меню приложения"><button onClick={() => { setTab('map'); window.dispatchEvent(new Event('resize')); }}>Карта</button><strong>Intaract Map</strong><span />
            <button aria-current={tab === 'menu' ? 'page' : undefined} onClick={() => setTab('menu')}>Меню</button>
            {session.user.role === 'admin' && <button aria-current={['admin', 'users', 'server'].includes(tab) ? 'page' : undefined} onClick={() => setTab('admin')}>Админ-меню</button>}
        </nav>
        <div className="account-content" style={{ display: showingMap ? 'block' : 'none' }}><MapView authenticatedSettings={session} onReconnect={logout} onMenu={() => setTab('menu')} requestedPanel={tab} onPanelClose={() => setTab('map')} /></div>
        {tab === 'menu' && <main className="users-screen map-settings-panel account-menu"><h2>Меню</h2><p>{session.user.internal ? 'Администратор сервера' : session.user.login}</p>
            <MenuEntry title="Профиль" detail="Ваш логин и личный пароль" onClick={() => setTab('profile')} />
            <MenuEntry title="Точки на карте" detail="Все точки, поиск и переход на карту" onClick={() => setTab('points')} />
            <MenuEntry title="Карты и синхронизация" detail="Офлайн-области, очередь и конфликты" onClick={() => setTab('maps')} />
            {session.user.role === 'admin' && <MenuEntry title="Админ-меню" detail="Пользователи и настройки сервера" onClick={() => setTab('admin')} />}
            <button onClick={logout}>Выйти / сменить сервер</button>
        </main>}
        {tab === 'admin' && session.user.role === 'admin' && <main className="users-screen map-settings-panel account-menu"><h2>Админ-меню</h2><p>Управление доступом и параметрами сервера</p>
            <MenuEntry title="Пользователи" detail="Создать, изменить данные или удалить" onClick={() => setTab('users')} />
            <MenuEntry title="Настройки сервера" detail="Адрес и пароль сервера" onClick={() => setTab('server')} />
        </main>}
        {tab === 'profile' && <ProfilePanel key={session.user.id} session={session} onIdentity={updateIdentity} />}
        {tab === 'users' && session.user.role === 'admin' && <UsersPanel session={session} onIdentity={updateIdentity} />}
        {tab === 'server' && session.user.role === 'admin' && <ServerPanel session={session} onPasswordChanged={logout} />}
    </div>;
}

function MenuEntry({ title, detail, onClick }) {
    return <button className="account-menu-entry" onClick={onClick}><div><strong>{title}</strong><small>{detail}</small></div><span aria-hidden="true">›</span></button>;
}
