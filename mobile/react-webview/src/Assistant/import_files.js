export const MAX_IMPORT_BYTES = 24 * 1024 * 1024;

export async function encodeFiles(files) {
    if (!files.length || files.length > 100 || files.reduce((n, file) => n + file.size, 0) > MAX_IMPORT_BYTES) {
        throw new Error('Выберите до 100 файлов общим размером не более 24 MiB.');
    }
    return Promise.all(files.map(file => new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error(`Не удалось прочитать ${file.name}.`));
        reader.onload = () => resolve({ name: file.name, data: reader.result.split(',')[1] });
        reader.readAsDataURL(file);
    })));
}

export function importProblem(plan) {
    if (!plan?.rows?.length) return 'Нет точек для импорта.';
    for (let i = 0; i < plan.rows.length; i++) {
        const row = plan.rows[i];
        if (!['skip', 'create', 'update', 'attach'].includes(row.action)) return `Точка ${i + 1}: выберите действие.`;
        if (row.action === 'skip') continue;
        if (['attach', 'update'].includes(row.action)) {
            if (!row.target) return `Точка ${i + 1}: выберите, с какой точкой работать.`;
            if (row.target.startsWith('row:')) {
                const index = Number(row.target.slice(4));
                if (index >= i || !plan.rows[index] || plan.rows[index].action === 'skip') return `Точка ${i + 1}: выбранная предыдущая точка пропущена.`;
            }
        }
        if (row.action !== 'attach' && (!Number.isFinite(row.point.lat) || Math.abs(row.point.lat) > 90 || !Number.isFinite(row.point.lng) || Math.abs(row.point.lng) > 180)) return `Точка ${i + 1}: укажите числовые координаты WGS84.`;
    }
    return '';
}

export function importSummary(result) {
    return `Создано: ${result.created}. Обновлено: ${result.updated}. Прикреплено к точкам: ${result.attached}. Пропущено: ${result.skipped}.`;
}
