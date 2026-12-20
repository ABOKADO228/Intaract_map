export const CONNECTION_DRAFT_KEY = 'intaract-map.connection-draft.v1';
export const mapDraftKey = server => `intaract-map.map-draft.v1:${server}`;
export const assistantDraftKey = server => `intaract-map.ai-draft.v1:${server}`;

export function pointDraftNeedsConfirmation(current, next) {
    // Reopening the same saved point resumes its edits, rather than replacing them.
    return Boolean(current && (!current.id || current.id !== next.id));
}

export function readFormDraft(storage, key, defaults) {
    try {
        const raw = storage.getItem(key);
        if (!raw) return { ...defaults };
        const data = JSON.parse(raw);
        if (data.version !== 1 || !data.values || typeof data.values !== 'object' || Array.isArray(data.values)) throw new Error();
        const values = { ...defaults };
        for (const [field, fallback] of Object.entries(defaults)) {
            const value = data.values[field];
            if (fallback === null ? value === null || (value && typeof value === 'object' && !Array.isArray(value)) : typeof value === typeof fallback) values[field] = value;
        }
        return values;
    } catch { throw new Error('Не удалось прочитать черновик. Сохранённые точки не изменены.'); }
}

export function writeFormDraft(storage, key, values) {
    try { storage.setItem(key, JSON.stringify({ version: 1, values })); }
    catch { throw new Error('Не удалось сохранить введённые значения. Проверьте свободное место на устройстве.'); }
}

export const connectionFieldsToStore = values => ({
    serverUrl: values.serverUrl, rememberKeys: Boolean(values.rememberKeys),
    serverToken: values.rememberKeys ? values.serverToken : '',
});

export const assistantFieldsToStore = values => ({
    model: values.model, mode: values.mode, prompt: values.prompt, sessionId: values.sessionId,
    rememberApiKey: Boolean(values.rememberApiKey), apiKey: values.rememberApiKey ? values.apiKey : '',
});
