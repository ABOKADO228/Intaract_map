package com.tosha.android_app.nativeapp

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import org.json.JSONArray
import org.json.JSONObject

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun NativeApp(vm: NativeViewModel) {
    val state by vm.state.collectAsStateWithLifecycle()
    var screen by rememberSaveable { mutableStateOf("map") }
    var confirm by remember { mutableStateOf<Pair<String, () -> Unit>?>(null) }
    var chatTab by rememberSaveable { mutableStateOf("Чат") }
    val snackbar = remember { SnackbarHostState() }
    val sheetScroll = rememberScrollState()
    LaunchedEffect(screen) { sheetScroll.scrollTo(0) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { if (it.isNotEmpty()) vm.chooseFiles(it) }
    val close = { screen = "map" }
    fun openPoint(p: JSONObject?) {
        val current = state.mapDraft.nullableObject("point")
        val action = {
            if (current == null || p?.optString("id").isNullOrBlank() || p?.optString("id") != current.optString("id")) vm.openPoint(p)
            else vm.updateMap(JSONObject().put("editorOpen", true))
            screen = "point"
        }
        if (current != null && (p == null || current.optString("id").isBlank() || current.optString("id") != p.optString("id"))) confirm = "Заменить текущий черновик другой точкой?" to action
        else action()
    }
    LaunchedEffect(state.message) { if (state.message.isNotBlank()) { snackbar.showSnackbar(state.message, withDismissAction = true); vm.notice("") } }
    LaunchedEffect(state.settings.optString("serverUrl")) {
        if (state.settings.optString("serverUrl").isBlank()) screen = "connection"
        else if (state.mapDraft.optBoolean("editorOpen") && state.mapDraft.nullableObject("point") != null) screen = "point"
    }
    BackHandler(screen != "map" && !state.busy) {
        if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false))
        close()
    }
    MaterialTheme(colorScheme = lightColorScheme(primary = Color(0xFF247663), secondary = Color(0xFF55796A), surface = Color(0xFFFFFEFB))) {
        Box(Modifier.fillMaxSize()) {
            NativeMap(vm, state, Modifier.fillMaxSize(), { openPoint(it) }, { openPoint(null) })
            Surface(shape = MaterialTheme.shapes.large, tonalElevation = 2.dp, modifier = Modifier.statusBarsPadding().padding(16.dp).align(Alignment.TopStart)) {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
                    Text("Intaract Map", style = MaterialTheme.typography.titleSmall)
                    Text("${if (state.online) "На связи" else "Офлайн"} · Точек: ${state.document.getJSONObject("points").length()}", style = MaterialTheme.typography.labelSmall)
                }
            }
            FilledTonalButton(onClick = { screen = "menu" }, modifier = Modifier.statusBarsPadding().padding(16.dp).align(Alignment.TopEnd).semantics { contentDescription = "Открыть меню" }) { Text("☰") }
            Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(16.dp).align(Alignment.BottomCenter), horizontalArrangement = Arrangement.SpaceBetween) {
                FilledTonalButton(onClick = {
                    if (state.mapDraft.nullableObject("point") != null) { vm.updateMap(JSONObject().put("editorOpen", true)); screen = "point" } else openPoint(null)
                }) { Text(if (state.mapDraft.nullableObject("point") == null) "＋ Точка" else "✎ Черновик") }
                Button(onClick = { vm.restoreImport(); screen = "assistant" }) { Text("Помощник") }
            }
            SnackbarHost(snackbar, Modifier.align(Alignment.TopCenter).statusBarsPadding().padding(top = 80.dp))
        }
        if (screen != "map") ModalBottomSheet(onDismissRequest = {
            if (!state.busy) { if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false)); close() }
        }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
            Column(Modifier.fillMaxWidth().fillMaxHeight(0.92f).imePadding().verticalScroll(sheetScroll).padding(horizontal = 20.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(when (screen) { "menu" -> "Меню"; "connection" -> "Подключение"; "maps" -> "Карты и синхронизация"; "point" -> "Точка"; "points" -> "Точки на карте"; else -> "Помощник" }, style = MaterialTheme.typography.titleLarge)
                    TextButton(onClick = { if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false)); close() }, enabled = !state.busy) { Text("Закрыть") }
                }
                if (state.busy || state.syncing) LinearProgressIndicator(Modifier.fillMaxWidth())
                when (screen) {
                    "menu" -> {
                        Text("${state.document.getJSONObject("pending").length()} изменений ждут синхронизации", style = MaterialTheme.typography.bodySmall)
                        MenuRow("Подключение", !state.busy) { screen = "connection" }
                        MenuRow("Точки на карте") { screen = "points" }
                        MenuRow("Карты и синхронизация") { screen = "maps" }
                        MenuRow("Новая точка", !state.busy) { openPoint(null) }
                    }
                    "connection" -> {
                        Field("Адрес сервера", state.connection.optString("serverUrl"), enabled = !state.busy) { vm.updateConnection("serverUrl", it) }
                        Field("Пароль сервера", state.connection.optString("serverToken"), secret = true, enabled = !state.busy) { vm.updateConnection("serverToken", it) }
                        Toggle("Запомнить пароль на устройстве", state.connection.optBoolean("rememberKeys")) { vm.updateConnection("rememberKeys", it) }
                        Text("Поля сохраняются автоматически. Пароль — только по галочке, локально без шифрования.", style = MaterialTheme.typography.bodySmall)
                        OutlinedButton(onClick = vm::checkConnection, enabled = !state.busy) { Text("Проверить сервер") }
                        Button(onClick = { vm.applyConnection(close) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) { Text("Сохранить") }
                        Text("На телефоне укажите адрес сервера в сети. localhost — сам телефон, 10.0.2.2 — адрес только для эмулятора.", style = MaterialTheme.typography.bodySmall)
                    }
                    "point" -> {
                        val point = state.mapDraft.nullableObject("point")
                        if (point == null) Text("Нет черновика") else {
                            for ((key, label) in pointLabels) Field(label, point.textValue(key), numeric = key in listOf("lat", "lng"), enabled = !state.busy) { vm.pointField(key, it) }
                            Text("Черновик сохраняется при вводе", style = MaterialTheme.typography.bodySmall)
                            Button(onClick = { vm.savePoint(close) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) { Text("Сохранить точку") }
                            TextButton(onClick = { vm.updateMap(JSONObject().put("editorOpen", false)); close() }) { Text("Свернуть черновик") }
                            TextButton(onClick = { confirm = "Сбросить введённые значения?" to { vm.updateMap(JSONObject().put("point", JSONObject.NULL).put("base", JSONObject.NULL).put("editorOpen", false)); close() } }) { Text("Сбросить черновик") }
                            if (point.optString("id").isNotBlank()) TextButton(onClick = { confirm = "Удалить точку?" to { vm.deletePoint(close) } }, enabled = !state.busy) { Text("Удалить точку") }
                        }
                    }
                    "points" -> {
                        if (state.document.getJSONObject("points").length() == 0) Text("Пока нет точек. Добавьте новую или подключите сервер.")
                        for ((_, raw) in state.document.getJSONObject("points").items()) {
                            val p = raw as JSONObject
                            OutlinedCard(onClick = { openPoint(p) }, modifier = Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(14.dp)) { Text(p.textValue("name").ifBlank { "Без названия" }); Text("${p.getDouble("lat")}, ${p.getDouble("lng")} · ${p.textValue("deep")} м", style = MaterialTheme.typography.bodySmall) }
                            }
                        }
                    }
                    "maps" -> {
                        Text(if (state.online) "На связи" else "Офлайн: изменения сохраняются на устройстве")
                        if (state.syncError.isNotBlank()) Text(state.syncError, style = MaterialTheme.typography.bodySmall)
                        OutlinedButton(onClick = vm::sync, enabled = !state.syncing) { Text("Синхронизировать") }
                        val conflicts = state.document.getJSONObject("pending").items().map { it.second as JSONObject }.filter { it.has("conflict") }
                        for (c in conflicts) OutlinedCard(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("Точку изменили на другом устройстве", style = MaterialTheme.typography.titleSmall)
                            Text("На устройстве: ${c.nullableObject("point")?.textValue("name") ?: "удалена"}")
                            Text("На сервере: ${c.nullableObject("conflict")?.textValue("name") ?: "удалена"}")
                            var expanded by rememberSaveable(c.getString("id")) { mutableStateOf(false) }
                            TextButton(onClick = { expanded = !expanded }) { Text("Сравнить поля") }
                            if (expanded) Text(c.toString(2), style = MaterialTheme.typography.bodySmall)
                            Button(onClick = { vm.resolve(c.getString("point_id"), true) }, enabled = !state.busy) { Text("Оставить мою версию") }
                            OutlinedButton(onClick = { vm.resolve(c.getString("point_id"), false) }, enabled = !state.busy) { Text("Принять с сервера") }
                        } }
                        HorizontalDivider()
                        Text("Карты без интернета", style = MaterialTheme.typography.titleMedium)
                        Text("Обычно карта подгружается при просмотре. Перед поездкой без связи скачайте нужный участок.", style = MaterialTheme.typography.bodySmall)
                        Field("Название области", state.mapDraft.optString("areaName", "Моя область")) { vm.updateMap(JSONObject().put("areaName", it)) }
                        Button(onClick = vm::downloadArea, enabled = !state.busy) { Text("Скачать видимую область") }
                        for (area in state.areas) OutlinedCard(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp)) {
                            Text(area.optString("name")); Text("%.1f МБ".format(area.optLong("bytes") / 1048576.0), style = MaterialTheme.typography.bodySmall)
                            Row { TextButton(onClick = { vm.focusArea(area); close() }) { Text("Показать") }; TextButton(onClick = { confirm = "Удалить скачанный участок?" to { vm.removeArea(area.getString("id")) } }, enabled = !state.busy) { Text("Удалить") } }
                        } }
                        HorizontalDivider()
                        Text("Временный кэш до 200 МБ. Скачанные участки хранятся отдельно.", style = MaterialTheme.typography.bodySmall)
                        OutlinedButton(onClick = { vm.clearMapCache() }, enabled = !state.busy) { Text("Очистить временный кэш") }
                    }
                    "assistant" -> {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (tab in listOf("Чат", "История", "Настройки")) FilterChip(selected = chatTab == tab, onClick = { chatTab = tab }, label = { Text(tab) })
                        }
                        when (chatTab) {
                            "Настройки" -> {
                                Field("Модель", state.aiDraft.optString("model"), enabled = !state.busy) { vm.updateAi("model", it) }
                                Field("API-ключ", state.aiDraft.optString("apiKey"), secret = true, enabled = !state.busy) { vm.updateAi("apiKey", it) }
                                Toggle("Запомнить API-ключ на устройстве", state.aiDraft.optBoolean("rememberApiKey")) { vm.updateAi("rememberApiKey", it) }
                                Text("Модель и запрос сохраняются автоматически. Ключ — только по галочке, локально без шифрования. Пустой ключ включает деморежим.", style = MaterialTheme.typography.bodySmall)
                                Text("С ключом ИИ запрос, история и текст выбранных файлов передаются вашему провайдеру через сервер карты.", style = MaterialTheme.typography.bodySmall)
                                OutlinedButton(onClick = { screen = "connection" }, enabled = !state.busy) { Text("Подключение к серверу") }
                            }
                            "История" -> {
                                Button(onClick = { vm.selectSession(""); chatTab = "Чат" }, enabled = !state.busy) { Text("Новый диалог") }
                                val sessions = state.history.optJSONArray("sessions")?.objects().orEmpty().sortedByDescending { it.optString("updated_at") }
                                for (s in sessions) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                    TextButton(onClick = { vm.selectSession(s.getString("id")); chatTab = "Чат" }, enabled = !state.busy, modifier = Modifier.weight(1f)) { Text(s.optString("title")) }
                                    TextButton(onClick = { confirm = "Удалить этот диалог?" to { vm.deleteSession(s.getString("id")) } }, enabled = !state.busy) { Text("Удалить") }
                                }
                                if (sessions.isNotEmpty()) TextButton(onClick = { confirm = "Удалить все диалоги? Точки останутся." to { vm.deleteSession(null) } }, enabled = !state.busy) { Text("Очистить историю") }
                            }
                            else -> {
                                val session = state.history.optJSONArray("sessions")?.objects()?.find { it.optString("id") == state.aiDraft.optString("sessionId") }
                                TextButton(onClick = { vm.selectSession("") }, enabled = !state.busy) { Text("Новый диалог") }
                                if (session == null) Text("Что хотите узнать о скважинах?", style = MaterialTheme.typography.titleMedium)
                                val transcriptScroll = rememberScrollState()
                                LaunchedEffect(session?.optJSONArray("messages")?.length()) { transcriptScroll.scrollTo(transcriptScroll.maxValue) }
                                Column(Modifier.fillMaxWidth().heightIn(max = 300.dp).verticalScroll(transcriptScroll), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    for (m in session?.optJSONArray("messages")?.objects().orEmpty()) {
                                        Text(if (m.getString("role") == "user") "Вы" else "Помощник", style = MaterialTheme.typography.labelSmall)
                                        Text(m.optString("content"))
                                    }
                                }
                                val last = session?.optJSONArray("messages")?.objects()?.lastOrNull()
                                val proposals = last?.optJSONArray("points")?.objects().orEmpty()
                                if (proposals.isNotEmpty() && last?.optBoolean("applied") != true && last?.optBoolean("dismissed") != true) {
                                    Text("Предложено точек: ${proposals.size}", style = MaterialTheme.typography.titleSmall)
                                    for (p in proposals) Text("${p.textValue("name")} · ${p.optDouble("lat")}, ${p.optDouble("lng")} · ${p.textValue("deep")} м")
                                    Button(onClick = vm::applyProposals, enabled = !state.busy) { Text("Добавить на карту") }
                                    TextButton(onClick = vm::discardProposals, enabled = !state.busy) { Text("Не добавлять") }
                                }
                                if (state.answer.isNotBlank()) Text(state.answer)
                                state.importPlan?.let { ImportReview(it, vm, state.busy) }
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    for ((id, title) in listOf("analyze" to "Анализ", "create" to "Добавить точки")) FilterChip(selected = state.aiDraft.optString("mode", "analyze") == id, onClick = { vm.updateAi("mode", id) }, label = { Text(title) }, enabled = !state.busy)
                                }
                                Field("Сообщение", state.aiDraft.optString("prompt"), enabled = !state.busy, multiline = true) { vm.updateAi("prompt", it) }
                                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    OutlinedButton(onClick = { picker.launch(arrayOf("*/*")) }, enabled = !state.busy) { Text("Файлы") }
                                    Button(onClick = vm::ask, enabled = !state.busy) { Text("Отправить") }
                                }
                            }
                        }
                    }
                }
            }
        }
        confirm?.let { (message, action) -> AlertDialog(onDismissRequest = { confirm = null }, text = { Text(message) }, confirmButton = { TextButton(onClick = { confirm = null; action() }) { Text("Подтвердить") } }, dismissButton = { TextButton(onClick = { confirm = null }) { Text("Отмена") } }) }
    }
}

internal val pointLabels = listOf("name" to "Название", "lat" to "Широта", "lng" to "Долгота", "deep" to "Глубина, м", "filters" to "Фильтры", "debit" to "Дебит", "comments" to "Комментарий")
internal fun JSONObject.textValue(key: String) = if (isNull(key)) "" else opt(key)?.toString() ?: ""
@Composable private fun MenuRow(label: String, enabled: Boolean = true, action: () -> Unit) { TextButton(onClick = action, enabled = enabled, modifier = Modifier.fillMaxWidth()) { Text(label, Modifier.fillMaxWidth()) } }
@Composable internal fun Field(label: String, value: String, secret: Boolean = false, numeric: Boolean = false, enabled: Boolean = true, multiline: Boolean = false, update: (String) -> Unit) {
    OutlinedTextField(value = value, onValueChange = update, label = { Text(label) }, singleLine = !multiline, minLines = if (multiline) 3 else 1, modifier = Modifier.fillMaxWidth(), enabled = enabled,
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else if (numeric) KeyboardType.Decimal else KeyboardType.Text))
}
@Composable private fun Toggle(label: String, checked: Boolean, update: (Boolean) -> Unit) { Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) { Checkbox(checked, update); Text(label, style = MaterialTheme.typography.bodySmall) } }

@Composable private fun ImportReview(plan: JSONObject, vm: NativeViewModel, busy: Boolean) {
    Text("Проверьте импорт", style = MaterialTheme.typography.titleMedium)
    for (warning in (0 until plan.getJSONArray("warnings").length()).map { plan.getJSONArray("warnings").getString(it) }) Text(warning, style = MaterialTheme.typography.bodySmall)
    for ((index, row) in plan.getJSONArray("rows").objects().withIndex()) {
        OutlinedCard(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Точка ${index + 1} · ${row.optString("source")}")
            Text(row.optJSONArray("issues")?.toString() ?: "", style = MaterialTheme.typography.bodySmall)
            fun edit(field: String, value: Any) { val next = plan.copyJson(); next.getJSONArray("rows").getJSONObject(index).put(field, value); vm.updateImport(next) }
            for ((action, title) in listOf("skip" to "Пропустить", "create" to "Создать", "update" to "Обновить", "attach" to "Прикрепить")) {
                Row(verticalAlignment = Alignment.CenterVertically) { RadioButton(selected = row.optString("action") == action, onClick = { edit("action", action) }, enabled = !busy); Text(title) }
            }
            if (row.optString("action") in listOf("update", "attach")) {
                for (p in row.getJSONArray("matches").objects()) Row(verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(row.optString("target") == p.getString("id"), onClick = { edit("target", p.getString("id")) }, enabled = !busy); Text(p.optString("name") + " · " + p.optDouble("lat") + ", " + p.optDouble("lng"))
                }
                val previous = row.optJSONArray("previous") ?: JSONArray()
                for (i in 0 until previous.length()) { val target = previous.getString(i)
                    Row(verticalAlignment = Alignment.CenterVertically) { RadioButton(row.optString("target") == target, onClick = { edit("target", target) }, enabled = !busy); Text("Предыдущая точка $target") }
                }
            }
            if (row.optString("action") !in listOf("skip", "attach")) for ((key, label) in pointLabels) Field(label, row.getJSONObject("point").textValue(key), enabled = !busy, numeric = key in listOf("lat", "lng")) { text ->
                val point = row.getJSONObject("point").copyJson().put(key, if (key in listOf("lat", "lng")) text.replace(',', '.').toDoubleOrNull() ?: JSONObject.NULL else text)
                edit("point", point)
            }
            val files = row.optJSONArray("files") ?: JSONArray()
            for (i in 0 until files.length()) Text(plan.getJSONObject("files").getJSONObject(files.getString(i)).optString("name"), style = MaterialTheme.typography.bodySmall)
        } }
    }
    Button(onClick = vm::applyImport, enabled = !busy) { Text("Подтвердить импорт") }
    OutlinedButton(onClick = vm::reviewImport, enabled = !busy) { Text("Проверить дубли") }
    TextButton(onClick = vm::cancelImport, enabled = !busy) { Text("Отменить импорт") }
}
