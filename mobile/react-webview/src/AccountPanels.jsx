import { useEffect, useState } from 'react';
import { createApi } from './api';

export function ProfilePanel({ session, onIdentity }) {
    const [login, setLogin] = useState(session.user.login), [current, setCurrent] = useState(''), [next, setNext] = useState('');
    const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
    return <main className="users-screen map-settings-panel"><h2>Профиль</h2><p>{session.serverUrl}</p>
        {session.user.internal ? <p>Администратор сервера. Пароль находится в «Админ-меню → Настройки сервера».</p> : <form onSubmit={async e => {
            e.preventDefault(); if (busy) return; setBusy(true); setMessage('');
            try {
                const user = await createApi(session.serverUrl, session.serverToken)('/auth/me', { login, current_password: current, ...(next ? { new_password: next } : {}) }, 'PUT');
                onIdentity(user); setCurrent(''); setNext(''); setMessage('Профиль обновлён');
            } catch (e) { setMessage(e.message); } finally { setBusy(false); }
        }}><fieldset disabled={busy}>
            <label>Логин<input required value={login} onChange={e => setLogin(e.target.value)} autoComplete="username" /></label>
            <label>Текущий пароль<input required type="password" value={current} onChange={e => setCurrent(e.target.value)} autoComplete="current-password" /></label>
            <label>Новый пароль (необязательно)<input type="password" value={next} onChange={e => setNext(e.target.value)} autoComplete="new-password" /></label>
            <p>При смене пароля другие сессии завершатся. Текущий вход сохранится.</p>
            <button type="submit" className="map-settings-save">Сохранить профиль</button>
        </fieldset></form>}
        {message && <p role="status" className="map-settings-notice">{message}</p>}
    </main>;
}

export function ServerPanel({ session, onPasswordChanged }) {
    const [current, setCurrent] = useState(''), [next, setNext] = useState('');
    const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
    return <main className="users-screen map-settings-panel"><h2>Настройки сервера</h2><p>{session.serverUrl}</p>
        {session.user.internal ? <form onSubmit={async e => {
            e.preventDefault(); if (busy) return; setBusy(true); setMessage('');
            try { await createApi(session.serverUrl, session.serverToken)('/auth/server-password', { current_password: current, new_password: next }, 'PUT'); setCurrent(''); setNext(''); await onPasswordChanged(); }
            catch (e) { setMessage(e.message); } finally { setBusy(false); }
        }}><fieldset disabled={busy}><h3>Пароль сервера</h3>
            <p>Все входы по паролю сервера будут завершены. Личные учётные записи сотрудников продолжат работать.</p>
            <label>Текущий пароль сервера<input required type="password" value={current} onChange={e => setCurrent(e.target.value)} autoComplete="current-password" /></label>
            <label>Новый пароль сервера<input required type="password" value={next} onChange={e => setNext(e.target.value)} autoComplete="new-password" /></label>
            <button type="submit" className="map-settings-save">Изменить пароль сервера</button>
        </fieldset></form> : <p>Изменить пароль сервера может только администратор, вошедший по паролю сервера.</p>}
        {message && <p role="alert" className="map-settings-notice">{message}</p>}
    </main>;
}

export function UsersPanel({ session, onIdentity }) {
    const [users, setUsers] = useState([]), [query, setQuery] = useState(''), [editor, setEditor] = useState(null);
    const [login, setLogin] = useState(''), [password, setPassword] = useState(''), [role, setRole] = useState('worker');
    const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
    const api = createApi(session.serverUrl, session.serverToken);
    useEffect(() => {
        let active = true;
        createApi(session.serverUrl, session.serverToken)('/auth/users').then(data => { if (active) setUsers(data); }).catch(e => { if (active) setMessage(e.message); });
        return () => { active = false; };
    }, [session.serverUrl, session.serverToken]);
    async function run(action) {
        if (busy) return; setBusy(true); setMessage('');
        try {
            await action(); const user = await api('/auth/me'); onIdentity(user);
            if (user.role === 'admin') setUsers(await api('/auth/users'));
            setMessage('Готово');
        } catch (e) { setMessage(e.message); } finally { setBusy(false); }
    }
    function edit(user) { setEditor(user); setLogin(user.login || ''); setPassword(''); setRole(user.role || 'worker'); }
    return <main className="users-screen map-settings-panel"><header><h2>Пользователи</h2><button disabled={busy} onClick={() => edit({})}>Новый пользователь</button></header>
        {message && <p role="status" className="map-settings-notice">{message}</p>}
        <label>Поиск пользователя<input value={query} onChange={e => setQuery(e.target.value)} /></label>
        <button disabled={busy} onClick={() => run(async () => {})}>Обновить список</button>
        {editor && <form className="user-editor" onSubmit={e => { e.preventDefault(); void run(async () => {
            await api(editor.id ? `/auth/users/${editor.id}` : '/auth/users', { login, role, ...(!editor.id || password ? { password } : {}) }, editor.id ? 'PUT' : 'POST');
            setPassword(''); setEditor(null);
        }); }}><fieldset disabled={busy}><h3>{editor.id ? 'Изменить пользователя' : 'Новый пользователь'}</h3>
            <label>Логин<input required value={login} onChange={e => setLogin(e.target.value)} autoComplete="off" /></label>
            <label>{editor.id ? 'Новый пароль (необязательно)' : 'Пароль'}<input required={!editor.id} type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password" /></label>
            <label>Роль<select value={role} onChange={e => setRole(e.target.value)}><option value="worker">Работник</option><option value="admin">Администратор</option></select></label>
            {editor.id && <p>Смена пароля завершит все сессии пользователя.</p>}
            <footer><button type="button" onClick={() => { setEditor(null); setPassword(''); }}>Отмена</button><button type="submit" className="map-settings-save">Сохранить</button></footer>
        </fieldset></form>}
        {users.filter(user => user.login.toLowerCase().includes(query.trim().toLowerCase())).map(user => <article className="account-row" key={user.id}>
            <div className="account-row-info"><strong>{user.login}</strong><small>{user.role === 'admin' ? 'Администратор' : 'Работник'}</small></div>
            <button disabled={busy} onClick={() => edit(user)}>Изменить</button>
            <button disabled={busy} onClick={() => { if (window.confirm(`Удалить ${user.login} и завершить все его сессии?`)) void run(() => api(`/auth/users/${user.id}`, undefined, 'DELETE')); }}>Удалить</button>
        </article>)}
    </main>;
}
