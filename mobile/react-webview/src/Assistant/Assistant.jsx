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

function Proposal({ points, busy, onApply, onDismiss }) {
    return <div className="proposal-card">
        <div className="proposal-heading"><div><h3>Точки готовы к добавлению · {points.length}</h3><p>Проверьте данные перед сохранением</p></div></div>
        <div className="proposal-list">{points.map((point, index) => <article key={point.id || index}>
            <strong>{point.name || 'Без названия'}</strong><span>{point.lat}, {point.lng}</span>
            {point.deep && <small>Глубина: {point.deep}</small>}{point.filters && <small>Фильтры: {point.filters}</small>}{point.debit && <small>Дебит: {point.debit}</small>}{point.comments && <small>{point.comments}</small>}
        </article>)}</div>
        <button className="primary-button full-width" disabled={busy} onClick={onApply}>Добавить на карту</button>
        <button className="text-button full-width" disabled={busy} onClick={onDismiss}>Не добавлять</button>
    </div>;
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
    const shell = useRef(null);
    const transcript = useRef(null);
    const stickToBottom = useRef(true);
    const scrollPosition = useRef(0);
    const previousSession = useRef(null);
    const connected = useRef(false);
    const running = useRef(false);
    const [initialHistory] = useState(() => {
        try { return { sessions: readHistory(localStorage, serverUrl), error: '' }; }
        catch (error) { return { sessions: [], error: error.message }; }
    });
    const [sessions, setSessions] = useState(initialHistory.sessions);
    // Only replies whose history write failed live here; saved proposals stay beside their messages.
    const [proposals, setProposals] = useState([]);
    const [historyError, setHistoryError] = useState(initialHistory.error);
    const sessionId = sessions.some(s => s.id === draft.sessionId) ? draft.sessionId : null;
    const session = sessions.find(s => s.id === sessionId);
    useEffect(() => {
        const element = transcript.current;
        if (!open || view !== 'chat' || !element) return;
        const changedSession = previousSession.current !== sessionId;
        previousSession.current = sessionId;
        if (changedSession || stickToBottom.current) {
            element.scrollTo({ top: element.scrollHeight, behavior: 'auto' });
            stickToBottom.current = true;
        } else element.scrollTop = scrollPosition.current;
    }, [session, sessionId, answer, busy, view, open, proposals]);
    useEffect(() => {
        const viewport = window.visualViewport;
        function resize() {
            const height = viewport?.height || window.innerHeight;
            shell.current?.style.setProperty('--assistant-viewport-height', `${height}px`);
            shell.current?.style.setProperty('--assistant-viewport-top', `${viewport?.offsetTop || 0}px`);
            if (shell.current) shell.current.dataset.compact = String(height < 500);
        }
        resize();
        viewport?.addEventListener('resize', resize);
        viewport?.addEventListener('scroll', resize);
        window.addEventListener('resize', resize);
        return () => {
            viewport?.removeEventListener('resize', resize);
            viewport?.removeEventListener('scroll', resize);
            window.removeEventListener('resize', resize);
        };
    }, []);

    function selectSession(id) {
        if (id === sessionId) { setView('chat'); return; }
        if ((prompt.trim() || attachments.length || importPlan || proposals.length) && !window.confirm('Перейти в другой диалог? Незавершённый запрос, выбранные файлы и правки импорта будут сброшены.')) return;
        setAttachments([]); setImportPlan(null);
        setSessionId(id);
        setPrompt('');
        setAnswer('');
        setView('chat');
        const last = sessions.find(s => s.id === id)?.messages.at(-1);
        if (last?.mode) setMode(last.mode);
        setProposals([]);
        stickToBottom.current = true;
    }
    function persist(next) {
        if (historyError) throw new Error(historyError);
        writeHistory(localStorage, next, serverUrl);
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
            clearHistory(localStorage, serverUrl);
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
        if (running.current) return;
        running.current = true;
        setBusy(true);
        onBusyChange?.(true);
        try { await operation(); }
        catch (error) { setAnswer(error.message); }
        finally { running.current = false; setBusy(false); onBusyChange?.(false); }
    }
    function connect() {
        return run(async () => {
            const settings = await onConnect();
            setModel(current => current || settings.model || '');
            setProvider(settings.provider);
            connected.current = true;
        });
    }
    function toggle() {
        setOpen(!open);
        onOpenChange?.(!open);
        if (!open && online && !busy && !connected.current) connect();
    }
    function readyForAi() {
        if (!apiKey.trim() || !model.trim()) {
            setAnswer(!apiKey.trim() ? 'Добавьте API-ключ в настройках помощника.' : 'Укажите модель в настройках помощника.');
            setView('settings');
            return false;
        }
        return true;
    }
    function ask(event) {
        event.preventDefault();
        if (!api || !online || busy || (!prompt.trim() && !attachments.length)) return;
        if (!readyForAi()) return;
        if (historyError) return;
        if (proposals.length) { setAnswer('Сначала сохраните или отклоните точки из предыдущего ответа.'); return; }
        if (attachments.length) {
            if (importPlan) { setAnswer('Завершите или отмените текущий импорт перед новым запросом.'); return; }
            previewFiles(); return;
        }
        setAnswer('');
        stickToBottom.current = true;
        run(async () => {
            const text = prompt.trim();
            const data = await api('/ai/chat', { mode, prompt: text, history: contextMessages(session), api_key: apiKey.trim(), model: model.trim() });
            const next = appendExchange(sessions, sessionId, text, mode, data);
            try {
                persist(next.sessions);
                setSessionId(next.sessionId);
                setPrompt('');
            } catch (error) { setAnswer(`${data.answer}\n\n${error.message}`); setProposals(data.points || []); }
        });
    }
    function previewFiles(repeat = false) {
        if (!repeat && !readyForAi()) return;
        if (historyError) return;
        run(async () => {
            const input = repeat ? null : {
                files: await encodeFiles(attachments), prompt: prompt.trim(),
                api_key: apiKey.trim(), model: model.trim(),
            };
            const plan = await api(repeat ? '/ai/import/review' : '/ai/import/preview', repeat ? importPlan : input);
            setImportPlan(plan); setProposals([]);
            setAnswer('');
            if (!repeat) {
                const next = appendExchange(sessions, sessionId, `Импорт файлов: ${attachments.map(f => f.name).join(', ')}${input.prompt ? `\n${input.prompt}` : ''}`, 'create', {
                    answer: `Разобрано точек: ${plan.rows.length}. Проверьте данные перед импортом. После перезагрузки страницы выберите файлы заново.`, points: [], demo: false,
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
            setAnswer('');
            try {
                if (!sessionId) { setAnswer(summary); return; }
                persist(sessions.map(s => s.id !== sessionId ? s : { ...s, messages: [...s.messages, { role: 'assistant', content: summary, points: [], applied: true, mode: 'create' }] }));
            } catch (error) { setAnswer(`${summary} ${error.message}`); }
        });
    }
    function apply(points, messageIndex = null) {
        run(async () => {
            const result = await api('/points/import', points);
            onImported(result.points);
            if (messageIndex === null) setProposals([]);
            setAnswer(messageIndex === null ? `На устройстве сохранено точек: ${result.points.length}. Изменения отправятся при подключении.` : '');
            try { if (messageIndex !== null) persist(markApplied(sessions, sessionId, result.points.length, messageIndex)); }
            catch (error) { setAnswer(`Точки сохранены на устройстве. ${error.message}`); }
        });
    }
    function dismiss(messageIndex = null) {
        try {
            if (messageIndex !== null) persist(dismissProposal(sessions, sessionId, messageIndex));
            else setProposals([]);
        } catch (error) { setAnswer(error.message); }
    }
    function example(nextMode) {
        if (prompt.trim() && !window.confirm('Заменить текущий запрос примером?')) return;
        setMode(nextMode);
        setPrompt(nextMode === 'analyze' ? 'Сделай сводку по скважинам и укажи, каких данных не хватает.' : 'Добавь скважину «Новая» в точке 59.93, 30.34, глубина 120 м.');
    }
    const badge = busy ? 'Обработка' : !online ? 'Офлайн · история доступна' : apiKey.trim() && model.trim() ? 'ИИ готов' : 'Нужны ключ и модель';
    return <div ref={shell} className={`assistant-shell${open ? ' is-open' : ''}`}>
        {!open && <button className="assistant-launch" onClick={toggle} aria-label="Открыть помощника" aria-expanded="false"><Icon name="spark" /><span>Помощник</span></button>}
        <section className="assistant-panel" hidden={!open} aria-label="ИИ-помощник карты">
            <header className="assistant-header">
                <div className="assistant-avatar"><Icon name="spark" /></div>
                <div className="assistant-heading"><h2>Помощник карты</h2><span className={`assistant-badge ${online && apiKey.trim() && model.trim() ? 'connected' : ''}`}>{badge}</span></div>
                <button className="icon-button" title="Новый диалог" aria-label="Новый диалог" disabled={busy} onClick={() => selectSession(null)}><Icon name="plus" /></button>
                <button className="icon-button" aria-label="Закрыть помощника" onClick={toggle}><Icon name="close" /></button>
            </header>
            <nav className="assistant-tabs" aria-label="Разделы помощника">
                {[['chat', 'chat', 'Чат'], ['history', 'history', 'История'], ['settings', 'settings', 'Настройки']].map(([id, icon, label]) =>
                    <button key={id} className={view === id ? 'active' : ''} aria-current={view === id ? 'page' : undefined} onClick={() => setView(id)}><Icon name={icon} />{label}</button>)}
            </nav>
            {view === 'chat' && <>
                <div className="assistant-conversation" ref={transcript} aria-label="Переписка сессии" aria-live="polite" onScroll={event => {
                    const element = event.currentTarget;
                    scrollPosition.current = element.scrollTop;
                    stickToBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 48;
                }}>
                    {!session && <div className="assistant-welcome">
                        <h3>С чего начнём?</h3>
                        <p>Помогу разобраться в скважинах<br />и добавить новые точки на карту.</p>
                        <div className="assistant-examples">
                            <button onClick={() => example('analyze')} disabled={busy}><span className="example-icon">↗</span><span><strong>Разобраться в данных</strong><small>Сводка и недостающие сведения</small></span><span>→</span></button>
                            <button onClick={() => example('create')} disabled={busy}><span className="example-icon">＋</span><span><strong>Добавить точки</strong><small>По описанию и координатам</small></span><span>→</span></button>
                        </div>
                        {(!apiKey.trim() || !model.trim()) && <button className="text-button full-width" onClick={() => setView('settings')}>Настроить ИИ</button>}
                    </div>}
                    {session?.messages.map((message, index) => <div key={index} className={`assistant-message assistant-message-${message.role}`}>
                        <span className="message-author">{message.role === 'user' ? 'Вы' : 'Помощник'}</span><p>{message.content}</p>
                        {message.role === 'assistant' && message.points?.length > 0 && !message.applied && !message.dismissed && <Proposal points={message.points} busy={busy} onApply={() => apply(message.points, index)} onDismiss={() => dismiss(index)} />}
                    </div>)}
                    {busy && <div className="assistant-thinking"><span /><span /><span /><span className="thinking-label">Секунду, обрабатываю…</span></div>}
                    {answer && <p className="assistant-notice" role="status">{answer}</p>}
                    {historyError && <p className="assistant-notice" role="alert">{historyError}</p>}
                    {draftError && <p className="assistant-notice" role="alert">{draftError}</p>}
                    {importPlan && <ImportReview plan={importPlan} onChange={setImportPlan} busy={busy} onApply={applyFiles} onRefresh={() => previewFiles(true)} onCancel={() => { setImportPlan(null); setAttachments([]); setAnswer('Импорт отменён.'); }} />}
                    {proposals.length > 0 && <Proposal points={proposals} busy={busy} onApply={() => apply(proposals)} onDismiss={() => dismiss()} />}
                </div>
                <form className="assistant-composer" onSubmit={ask}>
                    <details className="composer-attachments"><summary>Прикрепить файлы{attachments.length ? ` · ${attachments.length}` : ''}</summary>
                    <label className="import-picker"><input aria-label="Файлы для создания точек" type="file" multiple accept=".car,.gis,.las,.gddf,.zip,.rar,.7z" disabled={busy || !api || !online} onChange={e => {
                        const files = Array.from(e.target.files); e.target.value = '';
                        if (!files.length || (importPlan && !window.confirm('Заменить файлы? Правки текущего импорта будут сброшены.'))) return;
                        setAttachments(files); setImportPlan(null);
                    }} /></label>
                    <p className="composer-caption">До 100 файлов / 24 MiB. Текст замеров передаётся ИИ-провайдеру.</p></details>
                    {attachments.length > 0 && <div className="composer-selected-files"><span>{attachments.map(f => f.name).join(', ')}</span><button type="button" disabled={busy} onClick={() => {
                        if (importPlan && !window.confirm('Убрать файлы и сбросить правки импорта?')) return;
                        setAttachments([]); setImportPlan(null);
                    }}>Убрать файлы</button></div>}
                    <div className="mode-switch" aria-label="Задача помощника">
                        <button type="button" className={mode === 'analyze' ? 'selected' : ''} disabled={busy} onClick={() => setMode('analyze')}>Анализ данных</button>
                        <button type="button" className={mode === 'create' ? 'selected' : ''} disabled={busy} onClick={() => setMode('create')}>Добавить точки</button>
                    </div>
                    <div className="composer-input">
                        <textarea aria-label="Сообщение" value={prompt} maxLength={4000} disabled={busy} onChange={e => setPrompt(e.target.value)} placeholder={mode === 'analyze' ? 'Что хотите узнать о скважинах?' : 'Опишите точки и их координаты…'} onKeyDown={e => {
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
                    <label>API-ключ<input type="password" autoComplete="off" value={apiKey} placeholder="Вставьте свой API-ключ" onChange={e => setApiKey(e.target.value)} /></label>
                    <label>Модель<input value={model} placeholder="Название модели у провайдера" onChange={e => setModel(e.target.value)} /></label>
                    <label className="assistant-remember"><input type="checkbox" checked={rememberApiKey} onChange={e => updateDraft({ rememberApiKey: e.target.checked })} />Запомнить API-ключ на устройстве</label>
                    <p className="field-hint">Модель и текст запроса сохраняются автоматически. Ключ — только по галочке, локально без шифрования.</p>
                    {provider && <p className="provider-caption">Провайдер: {provider}</p>}
                </fieldset>
                <button className="soft-button full-width" disabled={busy} onClick={onRequestMapSettings}>Настройки подключения</button>
                <button className="primary-button full-width" disabled={busy} onClick={() => {
                    if (!readyForAi()) return;
                    setAnswer(''); setView('chat');
                }}>Готово</button>
                {answer && <p className="assistant-notice" role="status">{answer}</p>}
                {draftError && <p className="assistant-notice" role="alert">{draftError}</p>}
                <details className="settings-footnote"><summary>Как используются данные</summary><p>Ключ передаётся через сервер карты провайдеру. Запрос, переписка и выборка данных используются для ответа ИИ. Текст выбранных замеров и уточнение также передаются провайдеру.</p></details>
            </div>}
        </section>
    </div>;
}
