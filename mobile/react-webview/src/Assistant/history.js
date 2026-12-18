export const HISTORY_KEY = 'intaract-map.ai-history.v1';

export function readHistory(storage) {
    try {
        const text = storage.getItem(HISTORY_KEY);
        if (!text) return [];
        const data = JSON.parse(text);
        if (data.version !== 1 || !Array.isArray(data.sessions)) throw new Error();
        for (const session of data.sessions) {
            if (typeof session.id !== 'string' || typeof session.title !== 'string' || typeof session.updated_at !== 'string' || !Array.isArray(session.messages)) throw new Error();
            for (const message of session.messages) {
                if (!['user', 'assistant'].includes(message.role) || typeof message.content !== 'string') throw new Error();
                if (message.points !== undefined && (!Array.isArray(message.points) || message.points.some(p => !p || typeof p !== 'object'))) throw new Error();
            }
        }
        return data.sessions;
    } catch {
        throw new Error('Не удалось прочитать историю. Данные не изменены. Можно очистить историю целиком.');
    }
}

export function writeHistory(storage, sessions) {
    try { storage.setItem(HISTORY_KEY, JSON.stringify({ version: 1, sessions })); }
    catch { throw new Error('Не удалось сохранить историю на устройстве. Проверьте доступность хранилища и свободное место.'); }
}

export function clearHistory(storage) {
    try { storage.removeItem(HISTORY_KEY); }
    catch { throw new Error('Не удалось очистить историю на устройстве.'); }
}

export function appendExchange(sessions, sessionId, prompt, mode, reply) {
    const now = new Date().toISOString();
    const existing = sessions.find(s => s.id === sessionId);
    const session = existing ? { ...existing, messages: [...existing.messages] } : {
        id: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`,
        title: prompt.slice(0, 60), created_at: now, updated_at: now, messages: [],
    };
    session.updated_at = now;
    session.messages.push({ role: 'user', content: prompt, mode }, {
        role: 'assistant', content: reply.answer, mode, demo: Boolean(reply.demo),
        points: structuredClone(reply.points), applied: false,
    });
    return { sessionId: session.id, sessions: [...sessions.filter(s => s.id !== session.id), session] };
}

export function markApplied(sessions, sessionId, count) {
    return sessions.map(s => s.id !== sessionId ? s : { ...s, messages: s.messages.map((message, index) =>
        index !== s.messages.length - 1 ? message : { ...message, applied: true, content: `${message.content}\nДобавлено: ${count}. Дубликаты пропущены.` }) });
}

export function dismissProposal(sessions, sessionId) {
    return sessions.map(s => s.id !== sessionId ? s : { ...s, messages: s.messages.map((message, index) =>
        index !== s.messages.length - 1 ? message : { ...message, dismissed: true }) });
}

export function contextMessages(session) {
    const result = [];
    let bytes = 0;
    for (const message of [...(session?.messages || [])].slice(-20).reverse()) {
        const content = message.role === 'assistant' && message.points?.length
            ? JSON.stringify({ answer: message.content, points: message.points, applied: Boolean(message.applied), dismissed: Boolean(message.dismissed) }) : message.content;
        bytes += new TextEncoder().encode(content).length;
        if (bytes > 48000) break;
        result.unshift({ role: message.role, content });
    }
    return result;
}
