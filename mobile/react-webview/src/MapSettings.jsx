import { useState } from 'react';
import { normalizeServerUrl } from './map_preferences';
import { createApi } from './api';
import './MapSettings.css';

export default function MapSettings({ settings, onSave, onClose }) {
    const [draft, setDraft] = useState({ ...settings });
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState('');
    function update(field, value) { setDraft(current => ({ ...current, [field]: value })); setNotice(''); }
    function values() {
        if (!draft.serverToken.trim()) throw new Error('Укажите обязательный пароль сервера.');
        return { ...draft, serverUrl: normalizeServerUrl(draft.serverUrl), serverToken: draft.serverToken.trim() };
    }
    async function check() {
        setBusy(true);
        try {
            const data = values();
            const request = createApi(data.serverUrl, data.serverToken);
            await request('/health');
            setNotice('Подключение работает. Можно сохранить настройки.');
        } catch (error) { setNotice(error.message); }
        finally { setBusy(false); }
    }
    async function save(event) {
        event.preventDefault();
        setBusy(true);
        try { await onSave(values()); onClose(); }
        catch (error) { setNotice(error.message); }
        finally { setBusy(false); }
    }
    return <div className="map-settings-backdrop">
        <section className="map-settings-panel" role="dialog" aria-modal="true" aria-label="Настройки карты" onKeyDown={event => {
            if (event.key === 'Escape' && !busy) onClose();
            if (event.key === 'Tab') {
                const controls = [...event.currentTarget.querySelectorAll('button:not(:disabled), input:not(:disabled), summary, a[href]')].filter(node => node.offsetParent !== null);
                const first = controls[0], last = controls.at(-1);
                if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
                else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
            }
        }}>
            <header><div><span className="settings-eyebrow">ПОДКЛЮЧЕНИЕ И КАРТА</span><h2>Настройки карты</h2></div><button type="button" className="map-settings-close" disabled={busy} onClick={onClose} aria-label="Закрыть настройки">×</button></header>
            <form onSubmit={save}>
                <fieldset disabled={busy}>
                    <h3>Сервер данных</h3>
                    <label>Адрес сервера<input autoFocus type="url" required value={draft.serverUrl} placeholder="https://map.example.ru" onChange={e => update('serverUrl', e.target.value)} /></label>
                    <label>Пароль сервера <span>обязательно</span><input type="password" required autoComplete="off" value={draft.serverToken} placeholder="Пароль, заданный администратором" onChange={e => update('serverToken', e.target.value)} /></label>
                    <button className="map-settings-secondary" type="button" onClick={check}>Проверить сервер</button>
                    <label className="map-settings-checkbox"><input type="checkbox" checked={draft.rememberKeys} onChange={e => update('rememberKeys', e.target.checked)} />Запомнить пароль сервера</label>
                    <p className="map-settings-help">Адрес сохраняется всегда. Пароль сохраняется локально без шифрования только по этой галочке. Ключ ИИ настраивается отдельно.</p>
                </fieldset>
                <details className="map-settings-instructions"><summary>Как подключиться</summary>
                    <ol><li>Получите адрес сервера и пароль у администратора.</li>
                        <li>Введите их в поля выше, нажмите «Проверить сервер», затем «Сохранить и подключиться».</li>
                        <li>Если пароль изменился, получите новый у администратора и замените его здесь.</li></ol>
                    <p>Не удаётся подключиться? Проверьте адрес и пароль. Если ошибка повторяется, обратитесь к администратору.</p>
                </details>
                {notice && <p className="map-settings-notice" role="status">{notice}</p>}
                <footer><button type="button" disabled={busy} onClick={onClose}>Отмена</button><button type="submit" disabled={busy} className="map-settings-save">{busy ? 'Проверяем…' : 'Сохранить и подключиться'}</button></footer>
            </form>
        </section>
    </div>;
}
