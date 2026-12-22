export function createApi(baseUrl, token = '', fetcher = fetch) {
    const url = new URL(baseUrl);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
        throw new Error('Укажите HTTP/HTTPS-адрес сервера без пароля в URL.');
    }
    const base = baseUrl.replace(/\/+$/, '');
    const password = token.trim();
    if (!password) throw new Error('Укажите пароль сервера в настройках карты.');
    if (new TextEncoder().encode(password).length > 4096 || [...password].some(char => char.codePointAt(0) < 32 || char.codePointAt(0) === 127)) throw new Error('Некорректный пароль сервера.');
    const credentials = btoa(String.fromCharCode(...new TextEncoder().encode(`map:${password}`)));
    return async (path, body, method) => {
        if (body?.api_key?.trim() && url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]', '10.0.2.2'].includes(url.hostname)) {
            throw new Error('Для передачи ключа ИИ укажите HTTPS-адрес сервера карты.');
        }
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 90000);
        try {
            const response = await fetcher(base + path, {
                method: method || (body === undefined ? 'GET' : 'POST'),
                headers: { 'Content-Type': 'application/json', Authorization: password.startsWith('session.') ? `Bearer ${password}` : `Basic ${credentials}` },
                ...(body === undefined ? {} : { body: JSON.stringify(body) }),
                signal: controller.signal,
                redirect: 'error',
            });
            if (response.status === 401) {
                if (password.startsWith('session.') && typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('map-session-expired', { detail: password }));
                const error = new Error(password.startsWith('session.') ? 'Сессия завершена. Войдите снова.' : 'Неверный пароль сервера. Проверьте его в настройках карты.');
                error.status = 401;
                throw error;
            }
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || `Сервер: HTTP ${response.status}`);
            return data;
        } catch (error) {
            if (error.name === 'AbortError' || error instanceof TypeError) {
                const offline = new Error(error.name === 'AbortError' ? 'Превышено время ожидания сервера.' : 'Сервер недоступен. Проверьте адрес и подключение к интернету. Если ошибка повторяется, обратитесь к администратору.');
                offline.offline = true;
                throw offline;
            }
            throw error;
        } finally { clearTimeout(timer); }
    };
}
