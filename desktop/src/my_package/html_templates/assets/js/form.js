var dialogBridge = null;
var selectedFiles = [];
var existingFiles = [];
var initialFormData = window.initialFormData || null;
var pendingFileReads = 0;
var submitting = false;
var manualColorChosen = false;

function colorForDepth(raw) {
    const match = String(raw || '').match(/\d+(?:[.,]\d+)?/);
    if (!match) return null;
    const depth = parseFloat(match[0].replace(',', '.'));
    if (!Number.isFinite(depth) || depth < 0 || depth >= 20000) return null;
    if (depth <= 50) return '#2ed573';
    if (depth <= 80) return '#4361ee';
    if (depth <= 110) return '#a55eea';
    return '#ffa502';
}

function showFormMessage(message) {
    const element = document.getElementById('form-message');
    element.textContent = message;
    element.hidden = !message;
}

function refreshSubmitState() {
    document.getElementById('submit-btn').disabled = pendingFileReads > 0 || submitting;
    document.getElementById('cancel-btn').disabled = submitting;
}

function setFormColor(value) {
    let color = String(value || '').trim().toLowerCase();
    if (/^#[0-9a-f]{3}$/.test(color)) color = '#' + color.slice(1).split('').map(c => c + c).join('');
    if (!/^#[0-9a-f]{6}$/.test(color)) color = '#4361ee';
    document.getElementById('color').value = color;
    document.getElementById('customColor').value = color;
    document.querySelectorAll('.color-option').forEach(function(option) {
        const selected = option.getAttribute('data-color') === color;
        option.classList.toggle('selected', selected);
        option.setAttribute('aria-pressed', String(selected));
    });
}

function cancelForm() {
    if (dialogBridge && !submitting) dialogBridge.cancel();
}

function collectPointDraft() {
    const data = {};
    ['name','lat','lng','deep','filters','debit','comments','color'].forEach(function(key) { data[key] = document.getElementById(key).value; });
    return Object.assign(data, {files:selectedFiles, existingFileNames:existingFiles});
}
function savePointDraft() {
    if (dialogBridge && typeof dialogBridge.saveDraft === 'function' && !submitting) dialogBridge.saveDraft(JSON.stringify(collectPointDraft()));
}

function escapeHtml(unsafe) {
    return String(unsafe || '')
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// Инициализация WebChannel
document.addEventListener("DOMContentLoaded", function() {
    if (typeof qt !== 'undefined') {
        new QWebChannel(qt.webChannelTransport, function(channel) {
            dialogBridge = channel.objects.dialogBridge;
            console.log("WebChannel для формы инициализирован");
        });
    }

    applyInitialData();
    const coords = window.formCoordinates;
    if (Array.isArray(coords)) ['lat','lng'].forEach(function(key,index) { document.getElementById(key).value = coords[index] === null ? '' : coords[index]; });
    if (window.initialPointDraft) {
        const draft = window.initialPointDraft;
        ['name','lat','lng','deep','filters','debit','comments','color'].forEach(function(key) { if (draft[key] !== undefined) document.getElementById(key).value = draft[key]; });
        selectedFiles = draft.files || [];
        existingFiles = draft.existingFileNames || [];
        setFormColor(draft.color);
        updateFileList();
    }
    if (window.initialDraftError) { showFormMessage(window.initialDraftError); }
    if (Array.isArray(coords) && coords.length === 2 && coords.every(value => value !== null && value !== '' && Number.isFinite(Number(value)))) {
        const label = document.getElementById('form-coordinates');
        label.textContent = coords.map(value => Number(value).toFixed(6)).join(', ');
        label.hidden = false;
    }
    document.getElementById('name').focus();
});

function applyInitialData() {
    if (!initialFormData) {
        return;
    }

    var title = document.getElementById('form-title');
    var submitBtn = document.getElementById('submit-btn');
    if (title) {
        title.textContent = 'Изменить точку';
    }
    if (submitBtn) {
        submitBtn.textContent = 'Сохранить изменения';
    }

    ['name', 'deep', 'filters', 'debit', 'comments'].forEach(function(field) {
        const value = initialFormData[field];
        document.getElementById(field).value = value === undefined || value === null ? '' : value;
    });

    if (initialFormData.color) {
        manualColorChosen = true;
        setFormColor(initialFormData.color);
    }

    var incomingFiles = [];
    if (Array.isArray(initialFormData.fileNames) && initialFormData.fileNames.length > 0) {
        incomingFiles = initialFormData.fileNames.slice();
    } else if (initialFormData.fileName) {
        incomingFiles = [initialFormData.fileName];
    }

    existingFiles = incomingFiles;
    updateFileList();
}

// Обработчики цветовых опций
document.querySelectorAll('.color-option').forEach(function(option) {
    option.addEventListener('click', function() {
        manualColorChosen = true;
        setFormColor(this.getAttribute('data-color'));
        savePointDraft();
    });
});
document.getElementById('customColor').addEventListener('input', function() { manualColorChosen = true; setFormColor(this.value); savePointDraft(); });
document.getElementById('deep').addEventListener('input', function() {
    if (!initialFormData && !manualColorChosen) {
        const autoColor = colorForDepth(this.value);
        if (autoColor) { setFormColor(autoColor); savePointDraft(); }
    }
});
document.getElementById('cancel-btn').addEventListener('click', cancelForm);
document.addEventListener('keydown', function(event) {
    if (event.key === 'Escape') cancelForm();
});

// Обработчики загрузки файлов
document.getElementById('fileUpload').addEventListener('click', function() {
    document.getElementById('fileInput').click();
});

document.getElementById('fileUpload').addEventListener('dragover', function(e) {
    e.preventDefault();
    this.classList.add('drag-over');
});

document.getElementById('fileUpload').addEventListener('dragleave', function(e) {
    e.preventDefault();
    this.classList.remove('drag-over');
});

document.getElementById('fileUpload').addEventListener('drop', function(e) {
    e.preventDefault();
    this.classList.remove('drag-over');
    handleFiles(e.dataTransfer.files);
});

document.getElementById('fileInput').addEventListener('change', function(e) {
    handleFiles(e.target.files);
    this.value = '';
});

function handleFiles(files) {
    for (let file of files) {
        const reader = new FileReader();
        pendingFileReads++;
        refreshSubmitState();
        reader.onload = function(e) {
            selectedFiles.push({
                fileName: file.name,
                fileSize: file.size,
                fileData: e.target.result
            });
            updateFileList();
            savePointDraft();
        };
        reader.onerror = function() { showFormMessage('Не удалось прочитать файл: ' + file.name); };
        reader.onloadend = function() { pendingFileReads--; refreshSubmitState(); };
        reader.readAsDataURL(file);
    }
}

function updateFileList() {
    const fileList = document.getElementById('fileList');
    fileList.innerHTML = '';

    if (existingFiles.length > 0) {
        const header = document.createElement('div');
        header.className = 'file-section-header';
        header.textContent = 'Сохранённые файлы';
        fileList.appendChild(header);

        existingFiles.forEach(function(fileName, index) {
            const safeName = escapeHtml(fileName);
            const fileItem = document.createElement('div');
            fileItem.className = 'file-item existing';
            fileItem.innerHTML = `
                <span class="file-name" title="${safeName}">${safeName}</span>
                <span class="file-status">Сохранён</span>
            `;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = '×';
            remove.setAttribute('aria-label', 'Открепить файл ' + fileName);
            remove.addEventListener('click', function() { existingFiles.splice(index, 1); updateFileList(); savePointDraft(); });
            fileItem.appendChild(remove);
            fileList.appendChild(fileItem);
        });
    }

    if (selectedFiles.length > 0) {
        const header = document.createElement('div');
        header.className = 'file-section-header';
        header.textContent = 'Новые файлы';
        fileList.appendChild(header);
    }

    selectedFiles.forEach(function(file, index) {
        const safeName = escapeHtml(file.fileName);
        const fileItem = document.createElement('div');
        fileItem.className = 'file-item';
        fileItem.innerHTML = `
            <span class="file-name" title="${safeName}">${safeName}</span>
            <button type="button" class="remove-file" data-index="${index}" title="Убрать файл" aria-label="Убрать файл ${safeName}">
                ×
            </button>
        `;
        fileList.appendChild(fileItem);
    });

    // Обработчики удаления файлов
    document.querySelectorAll('.remove-file').forEach(function(button) {
        button.addEventListener('click', function() {
            const index = parseInt(this.getAttribute('data-index'));
            selectedFiles.splice(index, 1);
            updateFileList();
            savePointDraft();
        });
    });
}

// Обработчик отправки формы
document.getElementById('pointForm').addEventListener('submit', function(e) {
    e.preventDefault();
    if (submitting || pendingFileReads > 0) return;

    if (!dialogBridge) {
        showFormMessage('Форма ещё подключается к приложению. Повторите сохранение через секунду.');
        return;
    }

    const formData = {
        lat: Number(document.getElementById('lat').value.trim().replace(',', '.')),
        lng: Number(document.getElementById('lng').value.trim().replace(',', '.')),
        name: document.getElementById('name').value,
        deep: document.getElementById('deep').value,
        filters: document.getElementById('filters').value,
        debit: document.getElementById('debit').value,
        comments: document.getElementById('comments').value,
        color: document.getElementById('color').value,
        files: selectedFiles,
        existingFileNames: existingFiles,
        id: initialFormData && initialFormData.id ? initialFormData.id : null
    };

    if (!document.getElementById('lat').value.trim() || !document.getElementById('lng').value.trim() || !Number.isFinite(formData.lat) || !Number.isFinite(formData.lng) || Math.abs(formData.lat) > 90 || Math.abs(formData.lng) > 180) {
        showFormMessage('Укажите числовые координаты WGS84.');
        return;
    }

    // Проверка обязательных полей
    if (!formData.name.trim()) {
        document.getElementById('name').focus();
        showFormMessage('Введите название точки.');
        return;
    }

    showFormMessage('');
    submitting = true;
    refreshSubmitState();
    try {
        dialogBridge.sendFormData(JSON.stringify(formData), function() {
            submitting = false;
            refreshSubmitState();
        });
    } catch (error) {
        submitting = false;
        refreshSubmitState();
        showFormMessage('Не удалось сохранить точку. Повторите попытку.');
    }
});

document.getElementById('pointForm').addEventListener('input', savePointDraft);
document.getElementById('pointForm').addEventListener('change', savePointDraft);

