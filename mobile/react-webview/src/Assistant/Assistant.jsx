import { useEffect, useRef, useState } from 'react';
import { readHistory, writeHistory, clearHistory, appendExchange, markApplied, dismissProposal, contextMessages } from './history';
import './Assistant.css';
import ImportReview from './ImportReview';
import { encodeFiles, importProblem, importSummary } from './import_files';
import { assistantDraftKey, assistantFieldsToStore } from '../form_drafts';
import { useFormDraft } from '../useFormDraft';

function Icon({ name }) {
    const paths = {
        spark: 'm12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z',
        close: 'm6 6 12 12M6 18 18 6',
        plus: 'M12 5v14M5 12h14',
        send: 'm5 12 7-7 7 7M12 5v14',
        chat: 'M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9H13a8.5 8.5 0 0 1 8 8v.5Z',
        history: 'M3 11a9 9 0 1 1 3 8M3 4v7h7M12 7v5l3 2',
        settings: 'M4 7h16M4 17h16M8 4v6M16 14v6',
        trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
    };
    return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]} /></svg>;
}

export default function Assistant({ api, serverUrl, online = true, onConnect, onImported, onRequestMapSettings, onBusyChange, onOpenChange }) {
    const [open, setOpen] = useState(false);
    const [view, setView] = useState('chat');
    const [draft, updateDraft, draftError] = useFormDraft(assistantDraftKey(serverUrl), {
        apiKey: '', model: '', mode: 'analyze', prompt: '', sessionId: '', rememberApiKey: false,
    }, assistantFieldsToStore);
    const { apiKey, model, prompt, rememberApiKey } = draft;
    const mode = draft.mode === 'create' ? 'create' : 'analyze';
    const setApiKey = value => updateDraft({ apiKey: value });
    const setModel = value => updateDraft(current => ({ model: typeof value === 'function' ? value(current.model) : value }));
    const setMode = value => updateDraft({ mode: value });
    const setPrompt = value => updateDraft({ prompt: value });
    const setSessionId = value => updateDraft({ sessionId: value || '' });
    const [provider, setProvider] = useState('');
    const [answer, setAnswer] = useState('');
    const [busy, setBusy] = useState(false);
    const [attachments, setAttachments] = useState([]);
    const [importPlan, setImportPlan] = useState(null);
    const transcript = useRef(null);
    const [initialHistory] = useState(() => {
        try { return { sessions: readHistory(localStorage), error: '' }; }
        catch (error) { return { sessions: [], error: error.message }; }
    });
    const [sessions, setSessions] = useState(initialHistory.sessions);
    const [proposals, setProposals] = useState(() => {
        const last = initialHistory.sessions.find(s => s.id === draft.sessionId)?.messages.at(-1);
        return last?.role === 'assistant' && !last.applied && !last.dismissed ? last.points || [] : [];
    });
    const [historyError, setHistoryError] = useState(initialHistory.error);
    const sessionId = sessions.some(s => s.id === draft.sessionId) ? draft.sessionId : null;
    const session = sessions.find(s => s.id === sessionId);
    useEffect(() => {
        transcript.current?.scrollTo({ top: transcript.current.scrollHeight, behavior: 'smooth' });
    }, [session, answer, busy, view]);

    function selectSession(id) {
        setAttachments([]); setImportPlan(null);
        setSessionId(id);
        setPrompt('');
        setAnswer('');
        setView('chat');
        const last = sessions.find(s => s.id === id)?.messages.at(-1);
        if (last?.mode) setMode(last.mode);
        setProposals(last?.role === 'assistant' && !last.applied && !last.dismissed ? last.points || [] : []);
    }
    function persist(next) {
        if (historyError) throw new Error(historyError);
        writeHistory(localStorage, next);
        setSessions(next);
    }
    function deleteSession(id) {
        if (!id || !window.confirm('Удалить этот диалог? Точки на карте останутся.')) return;
        try {
            persist(sessions.filter(s => s.id !== id));
            if (sessionId === id) { setSessionId(null); setProposals([]); setPrompt(''); setImportPlan(null); setAttachments([]); }
        } catch (error) { setAnswer(error.message); }
    }
    function deleteAllHistory() {
        if (!window.confirm('Удалить все диалоги на этом устройстве? Точки на карте останутся.')) return;
        try {
            clearHistory(localStorage);
            setSessions([]);
            setHistoryError('');
            setSessionId(null);
            setProposals([]);
            setPrompt('');
            setAnswer('');
            setImportPlan(null); setAttachments([]);
        } catch (error) { setAnswer(error.message); }
    }
    async function run(operation) {
        setBusy(true);
        onBusyChange?.(true);
        try { await operation(); }
        catch (error) { setAnswer(error.message); }
        finally { setBusy(false); onBusyChange?.(false); }
    }
    function connect() {
        return run(async () => {
            const settings = await onConnect();
            setModel(current => current || settings.model || '');
            setProvider(settings.provider);
            setAnswer('');
            setView('chat');
        });
    }
    function toggle() {
        setOpen(!open);
        onOpenChange?.(!open);
        if (!open && online && !busy) connect();
    }
    function ask(event) {
        event.preventDefault();
        if (!api || !online || busy || (!prompt.trim() && !attachments.length)) return;
        if (attachments.length) { previewFiles(); return; }
        if (historyError) { setAnswer(historyError); return; }
        if (apiKey.trim() && !model.trim()) { setAnswer('Укажите модель в настройках.'); setView('settings'); return; }
        setProposals([]);
        setAnswer('');
        run(async () => {
            const text = prompt.trim();
            const data = await api('/ai/chat', { mode, prompt: text, history: contextMessages(session), ...(apiKey.trim() ? { api_key: apiKey.trim(), model: model.trim() } : {}) });
            const next = appendExchange(sessions, sessionId, text, mode, data);
            try {
                persist(next.sessions);
                setSessionId(next.sessionId);
                setPrompt('');
            } catch (error) { setAnswer(`${data.answer}\n\n${error.message}`); }
            setProposals(data.points);
        });
    }
    function previewFiles(repeat = false) {
        if (apiKey.trim() && !model.trim()) { setAnswer('Укажите модель в настройках.'); setView('settings'); return; }
        if (historyError) { setAnswer(historyError); return; }
        run(async () => {
            const input = repeat ? null : {
                files: await encodeFiles(attachments), prompt: prompt.trim(),
                ...(apiKey.trim() ? { api_key: apiKey.trim(), model: model.trim() } : {}),
            };
            const plan = await api(repeat ? '/ai/import/review' : '/ai/import/preview', repeat ? importPlan : input);
            setImportPlan(plan); setProposals([]);
            setAnswer('Файлы разобраны. Выберите действия для дублей и замечаний, затем подтвердите импорт.');
            if (!repeat) {
                const next = appendExchange(sessions, sessionId, `Импорт файлов: ${attachments.map(f => f.name).join(', ')}${input.prompt ? `\n${input.prompt}` : ''}`, 'create', {
                    answer: `Разобрано точек: ${plan.rows.length}. Решения и содержимое файлов доступны до закрытия диалога; для продолжения позже выберите файлы заново.`, points: [], demo: !apiKey.trim(),
                });
                try { persist(next.sessions); setSessionId(next.sessionId); }
                catch (error) { setAnswer(`Файлы разобраны. ${error.message}`); }
            }
        });
    }
    function applyFiles() {
        const problem = importProblem(importPlan);
        if (problem) { setAnswer(problem); return; }
        run(async () => {
            const result = await api('/ai/import/apply', importPlan);
            setImportPlan(null); setAttachments([]); setPrompt('');
            onImported(result.points);
            const summary = importSummary(result);
            setAnswer(summary);
            try {
                persist(sessions.map(s => s.id !== sessionId ? s : { ...s, messages: [...s.messages, { role: 'assistant', content: summary, points: [], applied: true, mode: 'create' }] }));
            } catch (error) { setAnswer(`${summary} ${error.message}`); }
        });
    }
    function apply() {
        run(async () => {
            const result = await api('/points/import', proposals);
            onImported(result.points);
            setProposals([]);
            setAnswer(`На устройстве сохранено точек: ${result.points.length}. Изменения отправятся при подключении.`);
            try { persist(markApplied(sessions, sessionId, result.points.length)); }
            catch (error) { setAnswer(`Точки сохранены на устройстве. ${error.message}`); }
        });
    }
    function example(nextMode) {
        setMode(nextMode);
        setProposals([]);
        setPrompt(nextMode === 'analyze' ? 'Сделай сводку по скважинам и укажи, каких данных не хватает.' : apiKey.trim() ? 'Добавь скважину «Новая» в точке 59.93, 30.34, глубина 120 м.' : 'Скважина 1;59.93;30.34;120');
    }
    const badge = busy ? 'Обработка' : !online ? 'Офлайн · история доступна' : !api ? 'Нет подключения' : apiKey.trim() ? 'ИИ включён' : 'Деморежим';
    return <div className="assistant-shell">
        {!open && <button className="assistant-launch" onClick={toggle} aria-label="Открыть помощника" aria-expanded="false"><Icon name="spark" /><span>Помощник</span></button>}
        <section className="assistant-panel" hidden={!open} aria-label="ИИ-помощник карты">
            <header className="assistant-header">
                <div className="assistant-avatar"><Icon name="spark" /></div>
                <div className="assistant-heading"><h2>Помощник карты</h2><span className={`assistant-badge ${api ? 'connected' : ''}`}>{badge}</span></div>
                <button className="icon-button" title="Новый диалог" aria-label="Новый диалог" disabled={busy} onClick={() => selectSession(null)}><Icon name="plus" /></button>
                <button className="icon-button" aria-label="Закрыть помощника" onClick={toggle}><Icon name="close" /></button>
            </header>
            <nav className="assistant-tabs" aria-label="Разделы помощника">
                {[['chat', 'chat', 'Чат'], ['history', 'history', 'История'], ['settings', 'settings', 'Настройки']].map(([id, icon, label]) =>
                    <button key={id} className={view === id ? 'active' : ''} aria-current={view === id ? 'page' : undefined} onClick={() => setView(id)}><Icon name={icon} />{label}</button>)}
            </nav>
            {view === 'chat' && <>
                <div className="assistant-conversation" ref={transcript} aria-label="Переписка сессии" aria-live="polite">
                    {!session && <div className="assistant-welcome">
                        <div className="welcome-symbol"><Icon name="spark" /></div>
                        <span className="eyebrow">ВАША КАРТА. ВАШИ ДАННЫЕ.</span>
                        <h3>С чего начнём?</h3>
                        <p>Помогу разобраться в скважинах<br />и добавить новые точки на карту.</p>
                        <div className="assistant-examples">
                            <button onClick={() => example('analyze')} disabled={busy}><span className="example-icon">↗</span><span><strong>Разобраться в данных</strong><small>Сводка и недостающие сведения</small></span><span>→</span></button>
                            <button onClick={() => example('create')} disabled={busy}><span className="example-icon">＋</span><span><strong>Добавить точки</strong><small>По описанию и координатам</small></span><span>→</span></button>
                        </div>
                        {!apiKey.trim() && <p className="demo-hint">Сейчас доступна демоверсия. Для свободного общения добавьте API-ключ в <button onClick={() => setView('settings')}>настройках</button>.</p>}
                    </div>}
                    {session?.messages.map((message, index) => <div key={index} className={`assistant-message assistant-message-${message.role}`}>
                        <span className="message-author">{message.role === 'user' ? 'Вы' : 'Помощник'}</span><p>{message.content}</p>
                    </div>)}
                    {busy && <div className="assistant-thinking"><span /><span /><span /><span className="thinking-label">Секунду, обрабатываю…</span></div>}
                    {answer && <p className="assistant-notice" role="status">{answer}</p>}
                    {historyError && <p className="assistant-notice" role="alert">{historyError}</p>}
                    {draftError && <p className="assistant-notice" role="alert">{draftError}</p>}
                    {importPlan && <ImportReview plan={importPlan} onChange={setImportPlan} busy={busy} onApply={applyFiles} onRefresh={() => previewFiles(true)} onCancel={() => { setImportPlan(null); setAttachments([]); setAnswer('Импорт отменён.'); }} />}
                    {proposals.length > 0 && <div className="proposal-card">
                        <div className="proposal-heading"><span className="proposal-check">✓</span><div><h3>Точки готовы к добавлению</h3><p>Проверьте данные перед сохранением</p></div></div>
                        <div className="proposal-list">{proposals.map(p => <article key={p.id}>
                            <strong>{p.name || 'Без названия'}</strong><span>{p.lat}, {p.lng}</span>
                            {p.deep && <small>Глубина: {p.deep}</small>}{p.filters && <small>Фильтры: {p.filters}</small>}{p.debit && <small>Дебит: {p.debit}</small>}{p.comments && <small>{p.comments}</small>}
                        </article>)}</div>
                        <button className="primary-button full-width" disabled={busy || !api} onClick={apply}>Добавить на карту · {proposals.length}</button>
                        <button className="text-button full-width" disabled={busy} onClick={() => {
                            try { persist(dismissProposal(sessions, sessionId)); setProposals([]); }
                            catch (error) { setAnswer(error.message); }
                        }}>Не добавлять</button>
                    </div>}
                </div>
                <form className="assistant-composer" onSubmit={ask}>
                    <details className="composer-attachments"><summary>Прикрепить файлы{attachments.length ? ` · ${attachments.length}` : ''}</summary>
                    <label className="import-picker"><input aria-label="Файлы для создания точек" type="file" multiple accept=".car,.gis,.las,.gddf,.zip,.rar,.7z" disabled={busy || !api || !online} onChange={e => { setAttachments(Array.from(e.target.files)); setImportPlan(null); setProposals([]); e.target.value = ''; }} /></label>
                    <p className="composer-caption">До 100 точек / 24 MiB. С ключом ИИ текст выбранных замеров передаётся провайдеру.</p></details>
                    {attachments.length > 0 && <p className="composer-caption">{attachments.map(f => f.name).join(', ')} <button type="button" disabled={busy} onClick={() => { setAttachments([]); setImportPlan(null); }}>Убрать файлы</button></p>}
                    <div className="mode-switch" aria-label="Задача помощника">
                        <button type="button" className={mode === 'analyze' ? 'selected' : ''} disabled={busy} onClick={() => { setMode('analyze'); setProposals([]); }}>Анализ данных</button>
                        <button type="button" className={mode === 'create' ? 'selected' : ''} disabled={busy} onClick={() => { setMode('create'); setProposals([]); }}>Добавить точки</button>
                    </div>
                    <div className="composer-input">
                        <textarea aria-label="Сообщение" value={prompt} maxLength={4000} disabled={busy} onChange={e => { setPrompt(e.target.value); setProposals([]); }} placeholder={mode === 'analyze' ? 'Что хотите узнать о скважинах?' : apiKey.trim() ? 'Название, координаты и данные скважины…' : 'Название;широта;долгота;глубина'} onKeyDown={e => {
                            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask(e); }
                        }} />
                        <button type="submit" className="send-button" aria-label="Отправить сообщение" disabled={busy || !api || !online || (!prompt.trim() && !attachments.length) || Boolean(historyError)}><Icon name="send" /></button>
                    </div>
                    <p className="composer-caption">{!online ? 'Для новых ответов ИИ нужно подключение. История доступна офлайн.' : !api ? <button type="button" disabled={busy} onClick={onRequestMapSettings}>Настроить подключение к карте</button> : 'Диалоги сохраняются только на этом устройстве'}</p>
                </form>
            </>}
            {view === 'history' && <div className="assistant-page">
                <div className="page-heading"><h3>Ваши диалоги</h3><button className="soft-button" disabled={busy} onClick={() => selectSession(null)}><Icon name="plus" />Новый</button></div>
                <p className="page-description">Откройте разговор, чтобы продолжить с того же места.</p>
                {!sessions.length && <div className="history-empty"><Icon name="history" /><h4>Здесь появятся ваши диалоги</h4><p>Начните разговор — он сохранится автоматически.</p></div>}
                <div className="session-list">{[...sessions].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).map(s => <div key={s.id} className={`session-item ${sessionId === s.id ? 'current' : ''}`}>
                    <button className="session-open" disabled={busy} onClick={() => selectSession(s.id)}><Icon name="chat" /><span><strong>{s.title}</strong><small>{new Date(s.updated_at).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' })} · {s.messages.length} сообщений</small></span></button>
                    <button className="icon-button delete-button" disabled={busy} aria-label={`Удалить диалог: ${s.title}`} onClick={() => deleteSession(s.id)}><Icon name="trash" /></button>
                </div>)}</div>
                {historyError && <p className="assistant-notice" role="alert">{historyError}</p>}
                {(sessions.length > 0 || historyError) && <button className="text-button danger-button" disabled={busy} onClick={deleteAllHistory}><Icon name="trash" />Очистить всю историю</button>}
                <p className="settings-footnote">Удаление диалогов не затрагивает точки на карте.</p>
                {answer && <p className="assistant-notice" role="status">{answer}</p>}
            </div>}
            {view === 'settings' && <div className="assistant-page">
                <h3>Настройки помощника</h3><p className="page-description">Модель и ключ вашего провайдера.</p>
                <fieldset className="settings-card" disabled={busy}>
                    <label>API-ключ<input type="password" autoComplete="off" value={apiKey} placeholder="Вставьте свой API-ключ" onChange={e => { setApiKey(e.target.value); setProposals([]); }} /></label>
                    <label>Модель<input value={model} placeholder="Название модели у провайдера" onChange={e => { setModel(e.target.value); setProposals([]); }} /></label>
                    <label className="assistant-remember"><input type="checkbox" checked={rememberApiKey} onChange={e => updateDraft({ rememberApiKey: e.target.checked })} />Запомнить API-ключ на устройстве</label>
                    <p className="field-hint">Модель и текст запроса сохраняются автоматически. Ключ — только по галочке, локально без шифрования.</p>
                    {provider && <p className="provider-caption">Провайдер: {provider}</p>}
                </fieldset>
                <button className="soft-button full-width" disabled={busy} onClick={onRequestMapSettings}>Настройки подключения</button>
                <button className="primary-button full-width" disabled={busy} onClick={() => {
                    if (apiKey.trim() && !model.trim()) { setAnswer('Укажите название модели у вашего провайдера.'); return; }
                    if (!api) connect(); else { setAnswer(''); setView('chat'); }
                }}>Готово</button>
                {answer && <p className="assistant-notice" role="status">{answer}</p>}
                {draftError && <p className="assistant-notice" role="alert">{draftError}</p>}
                <details className="settings-footnote"><summary>Как используются данные</summary><p>Ключ передаётся через сервер карты провайдеру. Запрос, переписка и выборка данных используются для ответа. Выбранные файлы разбираются сервером карты; с ключом ИИ текст замеров и уточнение передаются провайдеру. Без ключа работает локальный разбор.</p></details>
            </div>}
        </section>
    </div>;
}
