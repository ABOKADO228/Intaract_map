import { importProblem } from './import_files';

export default function ImportReview({ plan, onChange, onApply, onCancel, onRefresh, busy }) {
    function edit(index, change) { onChange({ ...plan, rows: plan.rows.map((row, i) => i === index ? { ...row, ...change } : row) }); }
    const problem = importProblem(plan);
    return <section className="proposal-card import-review" aria-label="Разбор файлов и конфликты">
        <h3>Импорт из файлов · {plan.rows.length}</h3>
        <p>Проверьте данные. Для дублей и замечаний выберите действие. Координаты — WGS84.</p>
        <p>Для поиска существующей точки укажите её название и нажмите «Проверить дубли».</p>
        {plan.warnings.map((w, i) => <p role="status" key={i}>{w}</p>)}
        {plan.rows.map((row, index) => <fieldset disabled={busy} key={index}>
            <legend>Точка {index + 1} · {row.source}</legend>
            {row.issues.map((issue, i) => <p className="import-issue" key={i}>{issue}</p>)}
            {row.previous.length > 0 && <p className="import-issue">Похожая точка внутри импорта: {row.previous.map(id => Number(id.slice(4)) + 1).join(', ')}.</p>}
            {row.matches.map(p => <details key={p.id} open><summary>Возможный дубль: {p.name || p.id}</summary>
                <p>{p.lat}, {p.lng} · Глубина: {p.deep || '—'}<br />Фильтры: {p.filters || '—'} · Дебит: {p.debit || '—'}<br />{p.comments}<br />Вложения: {p.fileNames.join(', ') || '—'}</p>
            </details>)}
            <label>Действие<select value={row.action} onChange={e => edit(index, { action: e.target.value, target: '' })}>
                <option value="">Выберите действие…</option><option value="skip">Пропустить</option>
                <option value="create">Создать отдельную точку</option>
                {(row.matches.length > 0 || row.previous.length > 0) && <><option value="update">Обновить точку данными из файла</option><option value="attach">Только прикрепить файлы к точке</option></>}
            </select></label>
            {['update', 'attach'].includes(row.action) && <label>К какой точке<select value={row.target} onChange={e => edit(index, { target: e.target.value })}>
                <option value="">Выберите точку…</option>
                {row.matches.map(p => <option key={p.id} value={p.id}>{p.name || p.id} · {p.lat}, {p.lng}</option>)}
                {row.previous.map(id => <option key={id} value={id}>Точка {Number(id.slice(4)) + 1} из этого импорта</option>)}
            </select></label>}
            {row.action !== 'skip' && row.action !== 'attach' && <div className="import-fields">
                {['name', 'lat', 'lng', 'deep', 'filters', 'debit', 'comments'].map((field, i) => <label key={field}>{['Название', 'Широта', 'Долгота', 'Глубина', 'Фильтры', 'Дебит', 'Комментарий'][i]}<input
                    type={['lat', 'lng'].includes(field) ? 'number' : 'text'} step="any" value={row.point[field] ?? ''}
                    onChange={e => edit(index, { point: { ...row.point, [field]: ['lat', 'lng'].includes(field) ? e.target.value === '' ? null : Number(e.target.value) : e.target.value } })} /></label>)}
            </div>}
            <small>Вложения: {row.files.map(key => plan.files[key].name).join(', ') || 'нет'}</small>
        </fieldset>)}
        {problem && <p role="status">{problem}</p>}
        <button className="primary-button full-width" disabled={busy || Boolean(problem)} onClick={onApply}>Подтвердить импорт</button>
        <button className="text-button full-width" disabled={busy} onClick={onRefresh}>Проверить дубли с учётом правок</button>
        <button className="text-button full-width" disabled={busy} onClick={onCancel}>Отменить импорт</button>
    </section>;
}
