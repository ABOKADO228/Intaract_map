package com.tosha.android_app.nativeapp

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.webkit.MimeTypeMap
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.tosha.android_app.R
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.charset.Charset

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
    LaunchedEffect(screen, state.authenticated) { if (screen == "assistant" && state.authenticated) vm.refreshAiStatus() }
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { if (it.isNotEmpty()) vm.chooseFiles(it) }
    val folderPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { if (it != null) vm.chooseFolder(it) }
    val pointFilePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { if (it.isNotEmpty()) vm.attachPointFiles(it) }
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
    LaunchedEffect(state.message, state.authenticated) { if (state.authenticated && state.message.isNotBlank()) { snackbar.showSnackbar(state.message, withDismissAction = true); vm.notice("") } }
    LaunchedEffect(state.authenticated, state.user.optString("role")) {
        if (!state.authenticated || (screen in listOf("users", "admin", "server") && state.user.optString("role") != "admin")) screen = "map"
    }
    LaunchedEffect(state.settings.optString("serverUrl")) {
        if (state.settings.optString("serverUrl").isBlank()) screen = "connection"
        else if (state.mapDraft.optBoolean("editorOpen") && state.mapDraft.nullableObject("point") != null) screen = "point"
    }
    BackHandler(screen != "map" && !state.busy) {
        if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false))
        screen = when (screen) { "users", "server" -> "admin"; "controls" -> "settings"; "profile", "points", "maps", "settings", "admin" -> "menu"; else -> "map" }
    }
    if (!state.authenticated) {
        MaterialTheme(colorScheme = lightColorScheme(primary = Color(0xFF247663), onPrimary = Color.White, surface = Color.White, onSurface = Color(0xFF243D35), outline = Color(0xFFB7CBBE))) {
            Surface(Modifier.fillMaxSize(), color = Color(0xFFF0F5F2)) {
                Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.Center) {
                    Card(shape = RoundedCornerShape(24.dp), colors = CardDefaults.cardColors(containerColor = Color.White), modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                Image(painterResource(R.drawable.ic_brand_logo), contentDescription = "BurMap", modifier = Modifier.size(44.dp))
                                Column {
                                    Text("BurMap", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                                    Text("Вход в приложение", style = MaterialTheme.typography.headlineSmall)
                                }
                            }
                            Text("Подключитесь к своей рабочей карте", style = MaterialTheme.typography.bodyMedium, color = Color(0xFF73867C))
                            Spacer(Modifier.height(4.dp))
                            if (!state.ready) Text("Подготавливаем локальные данные…")
                            ConnectionFields(state, vm) { screen = "map" }
                            if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                            if (state.message.isNotBlank()) Text(state.message, color = MaterialTheme.colorScheme.error)
                        }
                    }
                }
            }
        }
        return
    }
    MaterialTheme(colorScheme = lightColorScheme(
        primary = Color(0xFF247663), onPrimary = Color.White,
        primaryContainer = Color(0xFFE0F0E7), onPrimaryContainer = Color(0xFF173C30),
        secondary = Color(0xFF55796A), secondaryContainer = Color(0xFFE7F0EA), onSecondaryContainer = Color(0xFF294538),
        surface = Color(0xFFFFFEFB), onSurface = Color(0xFF243D35), surfaceTint = Color(0xFF247663),
        surfaceVariant = Color(0xFFEDF4F0), onSurfaceVariant = Color(0xFF53685E),
        surfaceContainerLow = Color(0xFFFAFCFA), surfaceContainer = Color(0xFFF4F8F5),
        outline = Color(0xFF93A89B), outlineVariant = Color(0xFFDCE6DF),
    )) {
        Box(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize()) {
            NativeMap(vm, state, Modifier.fillMaxSize(), { openPoint(it) }, { openPoint(null) })
            Surface(shape = MaterialTheme.shapes.large, tonalElevation = 2.dp, modifier = Modifier.statusBarsPadding().padding(16.dp).align(Alignment.TopStart)) {
                Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Image(painterResource(R.drawable.ic_brand_logo), contentDescription = null, modifier = Modifier.size(32.dp))
                    Column {
                        Text("BurMap", style = MaterialTheme.typography.titleSmall)
                        Text("${if (state.online) "На связи" else "Офлайн"} · Точек: ${state.document.getJSONObject("points").length()}", style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
            FilledTonalButton(onClick = { screen = "menu" }, modifier = Modifier.statusBarsPadding().padding(16.dp).align(Alignment.TopEnd).semantics { contentDescription = "Открыть меню" }) { Text("☰") }
            Row(Modifier.fillMaxWidth().navigationBarsPadding().padding(16.dp).align(Alignment.BottomCenter), horizontalArrangement = Arrangement.SpaceBetween) {
                FilledTonalButton(onClick = {
                    if (state.mapDraft.nullableObject("point") != null) { vm.updateMap(JSONObject().put("editorOpen", true)); screen = "point" } else openPoint(null)
                }) { Text(if (state.mapDraft.nullableObject("point") == null) "Добавить точку" else "✎ Черновик") }
                Button(onClick = { vm.restoreImport(); screen = "assistant" }) { Text("Помощник") }
            }
        }
        val fullPage = screen in listOf("menu", "admin", "profile", "users", "server", "points", "maps", "settings", "controls", "connection")
        val pageContent: @Composable () -> Unit = {
            Column(Modifier.fillMaxWidth().then(if (fullPage) Modifier.fillMaxSize().safeDrawingPadding() else Modifier.fillMaxHeight(0.92f)).imePadding().then(if (screen in listOf("assistant", "points")) Modifier else Modifier.verticalScroll(sheetScroll)).padding(horizontal = 20.dp).padding(top = 12.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                    if (fullPage && screen != "menu") TextButton(onClick = { screen = when (screen) { "users", "server" -> "admin"; "controls" -> "settings"; else -> "menu" } }, enabled = !state.busy) { Text("‹ Назад") }
                    if (!fullPage || screen == "menu") Text("BurMap", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                    TextButton(onClick = { if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false)); close() }, enabled = !state.busy) { Text(if (fullPage) "На карту" else "Закрыть") }
                }
                Text(when (screen) { "menu" -> "Меню"; "admin" -> "Админ-меню"; "profile" -> "Профиль"; "settings" -> "Настройки"; "controls" -> "Управление"; "server" -> "Настройки сервера"; "users" -> "Пользователи"; "connection" -> "Подключение"; "maps" -> "Карты и синхронизация"; "point" -> "Точка"; "points" -> "Точки на карте"; else -> "Помощник" }, style = MaterialTheme.typography.headlineSmall)
                if (state.busy || state.syncing) LinearProgressIndicator(Modifier.fillMaxWidth())
                when (screen) {
                    "menu" -> {
                        Text(if (state.user.optBoolean("internal")) "Администратор сервера" else state.user.optString("login"), style = MaterialTheme.typography.headlineSmall)
                        Text("${if (state.online) "На связи" else "Офлайн"} · ${state.document.getJSONObject("points").length()} точек", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(8.dp))
                        NavigationCard("○", "Профиль", "Ваш логин и личный пароль", !state.busy) { screen = "profile" }
                        NavigationCard("⌖", "Точки на карте", "Все точки, поиск и переход на карту") { screen = "points" }
                        NavigationCard("↻", "Карты и синхронизация", "Офлайн-области · ${state.document.getJSONObject("pending").length()} изменений в очереди") { screen = "maps" }
                        NavigationCard("⚙", "Настройки", "Управление картой и жесты") { screen = "settings" }
                        if (state.user.optString("role") == "admin") {
                            Spacer(Modifier.height(8.dp))
                            Text("АДМИНИСТРИРОВАНИЕ", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            NavigationCard("◇", "Админ-меню", "Пользователи и настройки сервера", !state.busy) { screen = "admin" }
                        }
                        OutlinedButton(onClick = vm::logout, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) { Text("Выйти / сменить сервер") }
                    }
                    "admin" -> if (state.user.optString("role") == "admin") {
                        Text("Управление доступом", style = MaterialTheme.typography.headlineSmall)
                        Text("Учётные записи и параметры вашего сервера", color = MaterialTheme.colorScheme.onSurfaceVariant)
                        NavigationCard("○", "Пользователи", "Создать, изменить данные или удалить", !state.busy) { screen = "users"; vm.loadUsers() }
                        NavigationCard("⚙", "Настройки сервера", "Адрес и пароль сервера", !state.busy) { screen = "server" }
                    }
                    "profile" -> ProfileScreen(state, vm)
                    "server" -> if (state.user.optString("role") == "admin") ServerSettingsScreen(state, vm)
                    "settings" -> NavigationCard("⌖", "Управление", "Жест добавления точки на карту") { screen = "controls" }
                    "controls" -> ControlsScreen(state, vm)
                    "connection" -> {
                        Text("Для смены учётной записи или сервера выйдите и авторизуйтесь снова.")
                        Button(onClick = vm::logout, enabled = !state.busy) { Text("Выйти") }
                    }
                    "users" -> if (state.user.optString("role") == "admin") UsersScreen(state, vm) { question, action -> confirm = question to action }
                    "point" -> {
                        val point = state.mapDraft.nullableObject("point")
                        if (point == null) Text("Нет черновика") else {
                            for ((key, label) in pointLabels) Field(label, point.textValue(key), numeric = key in listOf("lat", "lng"), enabled = !state.busy) { vm.pointField(key, it) }
                            PointColorPicker(point.optString("color", DEFAULT_POINT_COLOR), !state.busy) { vm.pointField("color", it) }
                            val files = pointFileNames(point)
                            HorizontalDivider()
                            Text("Вложения (${files.size})", style = MaterialTheme.typography.titleSmall)
                            if (files.isEmpty()) {
                                Text("Файлы не прикреплены", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                for (fileName in files) {
                                    OutlinedCard(Modifier.fillMaxWidth()) {
                                        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Text(fileName, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                                            TextButton(onClick = { vm.openPointAttachment(fileName) { file, name -> openLocalAttachment(context, file, name, vm) } }, enabled = !state.busy) { Text("Открыть") }
                                            TextButton(onClick = { vm.removePointAttachment(fileName) }, enabled = !state.busy) { Text("Убрать") }
                                        }
                                    }
                                }
                            }
                            OutlinedButton(onClick = { pointFilePicker.launch(arrayOf("*/*")) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) { Text("Прикрепить файлы") }
                            Text("Черновик сохраняется при вводе", style = MaterialTheme.typography.bodySmall)
                            Button(onClick = { vm.savePoint(close) }, enabled = !state.busy && validPointColor(point.optString("color", DEFAULT_POINT_COLOR)), modifier = Modifier.fillMaxWidth()) { Text("Сохранить точку") }
                            TextButton(onClick = { vm.updateMap(JSONObject().put("editorOpen", false)); close() }) { Text("Свернуть черновик") }
                            TextButton(onClick = { confirm = "Сбросить введённые значения?" to { vm.updateMap(JSONObject().put("point", JSONObject.NULL).put("base", JSONObject.NULL).put("editorOpen", false)); close() } }) { Text("Сбросить черновик") }
                            if (point.optString("id").isNotBlank()) TextButton(onClick = { confirm = "Удалить точку?" to { vm.deletePoint(close) } }, enabled = !state.busy) { Text("Удалить точку") }
                        }
                    }
                    "points" -> PointsScreen(state, { point -> vm.focusPoint(point); close() }, { point -> openPoint(point) }, vm::colorPoints, vm::deletePoints) { question, action -> confirm = question to action }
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
                        val chatTabs = listOf("Чат", "История", "Настройки")
                        SecondaryTabRow(selectedTabIndex = chatTabs.indexOf(chatTab).coerceAtLeast(0), containerColor = MaterialTheme.colorScheme.surface) {
                            for (tab in chatTabs) Tab(selected = chatTab == tab, onClick = { chatTab = tab }, text = { Text(tab) }, enabled = !state.busy)
                        }
                        when (chatTab) {
                            "Настройки" -> Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                                Field("Модель (необязательно)", state.aiDraft.optString("model"), enabled = !state.busy) { vm.updateAi("model", it) }
                                Field("API-ключ", state.aiDraft.optString("apiKey"), secret = true, enabled = !state.busy) { vm.updateAi("apiKey", it) }
                                if (state.aiProvider.isNotBlank()) Text("Провайдер: ${state.aiProvider}", style = MaterialTheme.typography.bodySmall)
                                val serverUrl = state.settings.optString("serverUrl").trimEnd('/')
                                if (serverUrl.isNotBlank()) Text("MCP-сервер: $serverUrl/mcp", style = MaterialTheme.typography.bodySmall)
                                Toggle("Запомнить API-ключ на устройстве", state.aiDraft.optBoolean("rememberApiKey")) { vm.updateAi("rememberApiKey", it) }
                                Text("Для работы нужен API-ключ. Пустая модель использует настройку сервера.", style = MaterialTheme.typography.bodySmall)
                                Text("Запрос, история и сводки файлов передаются провайдеру через сервер карты. Сервер локально отбирает полезные поля замеров и исключает таблицы кривых. Ключ сохраняется на устройстве только по галочке, без шифрования.", style = MaterialTheme.typography.bodySmall)
                                OutlinedButton(onClick = { screen = "connection" }, enabled = !state.busy) { Text("Подключение к серверу") }
                            }
                            "История" -> Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Button(onClick = { vm.selectSession(""); chatTab = "Чат" }, enabled = !state.busy) { Text("Новый диалог") }
                                val sessions = state.history.optJSONArray("sessions")?.objects().orEmpty().sortedByDescending { it.optString("updated_at") }
                                for (s in sessions) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                    TextButton(onClick = { vm.selectSession(s.getString("id")); chatTab = "Чат" }, enabled = !state.busy, modifier = Modifier.weight(1f)) { Text(s.optString("title")) }
                                    TextButton(onClick = { confirm = "Удалить этот диалог?" to { vm.deleteSession(s.getString("id")) } }, enabled = !state.busy) { Text("Удалить") }
                                }
                                if (sessions.isNotEmpty()) TextButton(onClick = { confirm = "Удалить все диалоги? Точки останутся." to { vm.deleteSession(null) } }, enabled = !state.busy) { Text("Очистить историю") }
                            }
                            else -> AssistantChat(state, vm, { picker.launch(arrayOf("*/*")) }, { folderPicker.launch(null) }, { chatTab = "Настройки" }, { ids -> vm.focusPoints(ids); close() })
                        }
                    }
                }
            }
        }
        if (screen != "map") {
            if (fullPage) Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surfaceContainerLow) { pageContent() }
            else ModalBottomSheet(onDismissRequest = {
                if (!state.busy) { if (screen == "point") vm.updateMap(JSONObject().put("editorOpen", false)); close() }
            }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = MaterialTheme.colorScheme.surface) { pageContent() }
        }
        SnackbarHost(snackbar, Modifier.align(if (fullPage) Alignment.BottomCenter else Alignment.TopCenter).then(if (fullPage) Modifier.navigationBarsPadding().imePadding() else Modifier.statusBarsPadding().padding(top = 80.dp)).padding(16.dp))
        state.attachmentPreview?.let { (fileName, previewText) ->
            AlertDialog(
                onDismissRequest = vm::dismissAttachmentPreview,
                title = { Text(fileName, style = MaterialTheme.typography.titleMedium) },
                text = {
                    Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                        Text(previewText, style = MaterialTheme.typography.bodySmall)
                    }
                },
                confirmButton = { TextButton(onClick = vm::dismissAttachmentPreview) { Text("Закрыть") } },
            )
        }
        confirm?.let { (message, action) -> AlertDialog(onDismissRequest = { confirm = null }, text = { Text(message) }, confirmButton = { TextButton(onClick = { confirm = null; action() }) { Text("Подтвердить") } }, dismissButton = { TextButton(onClick = { confirm = null }) { Text("Отмена") } }) }
        }
    }
}

private val TEXT_ATTACHMENT_EXTENSIONS = setOf("car", "gddf", "txt", "csv", "json", "log", "md")

private fun openLocalAttachment(context: Context, file: File, displayName: String, vm: NativeViewModel) {
    val extension = displayName.substringAfterLast('.', "").lowercase()
    val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)
        ?: if (extension in TEXT_ATTACHMENT_EXTENSIONS) "text/plain" else "*/*"
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
    val viewIntent = Intent(Intent.ACTION_VIEW)
        .setDataAndType(uri, mime)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        context.startActivity(viewIntent)
    } catch (_: ActivityNotFoundException) {
        if (extension in TEXT_ATTACHMENT_EXTENSIONS || file.length() <= 512 * 1024) {
            val bytes = file.readBytes()
            val utf8 = String(bytes, Charsets.UTF_8)
            val decoded = if ('\uFFFD' in utf8) {
                runCatching { String(bytes, Charset.forName("windows-1251")) }.getOrDefault(utf8)
            } else utf8
            vm.showAttachmentPreview(displayName, decoded.take(100_000))
        } else {
            val shareIntent = Intent(Intent.ACTION_SEND)
                .setType(mime)
                .putExtra(Intent.EXTRA_STREAM, uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            try {
                context.startActivity(Intent.createChooser(shareIntent, displayName))
            } catch (_: ActivityNotFoundException) {
                vm.notice("Нет приложения для открытия файла: $displayName")
            }
        }
    }
}

@Composable private fun ColumnScope.AssistantChat(state: NativeState, vm: NativeViewModel, pickFiles: () -> Unit, pickFolder: () -> Unit, openSettings: () -> Unit, showOnMap: (List<String>) -> Unit) {
    val sessionId = state.aiDraft.optString("sessionId")
    val session = state.history.optJSONArray("sessions")?.objects()?.find { it.optString("id") == sessionId }
    val messages = session?.optJSONArray("messages")?.objects().orEmpty()
    val transcript = remember(sessionId) { LazyListState() }
    var previousCount by remember(sessionId) { mutableIntStateOf(0) }
    var followReplies by remember(sessionId) { mutableStateOf(true) }
    LaunchedEffect(transcript) {
        snapshotFlow { transcript.isScrollInProgress }.collect { scrolling ->
            if (!scrolling) followReplies = !transcript.canScrollForward
        }
    }
    LaunchedEffect(sessionId, messages.size) {
        if (messages.isNotEmpty() && (previousCount == 0 || followReplies)) transcript.scrollToItem(messages.lastIndex)
        previousCount = messages.size
    }
    LazyColumn(Modifier.fillMaxWidth().weight(1f), state = transcript, verticalArrangement = Arrangement.spacedBy(12.dp), contentPadding = PaddingValues(vertical = 8.dp)) {
        if (messages.isEmpty()) item { Text("Что хотите узнать о скважинах?", style = MaterialTheme.typography.titleMedium) }
        itemsIndexed(messages, key = { index, message -> message.optString("id").ifBlank { "$sessionId:$index" } }) { index, message ->
            val isUser = message.optString("role") == "user"
            Surface(
                color = if (isUser) Color(0xFFEEF7F3) else Color(0xFFF2F5FD),
                shape = MaterialTheme.shapes.medium,
            ) {
                Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        if (isUser) "Вы" else "Помощник",
                        style = MaterialTheme.typography.labelMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = if (isUser) Color(0xFF1D6B57) else Color(0xFF2B59C3),
                    )
                    if (message.optString("content").isNotBlank()) Text(message.optString("content"))
                    message.optJSONArray("attachments")?.objects()?.forEach { Text(it.optString("name"), style = MaterialTheme.typography.bodySmall) }
                    val focusIds = message.optJSONArray("focus_ids")?.let { arr -> (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() } }.orEmpty()
                    if (focusIds.isNotEmpty()) {
                        OutlinedButton(onClick = { showOnMap(focusIds) }, enabled = !state.busy) {
                            Text("Показать на карте (${focusIds.size})")
                        }
                    }
                    val actions = message.optJSONArray("actions")?.objects().orEmpty()
                    val hasNonCreateActions = actions.any { it.optString("type") != "create" }
                    if (hasNonCreateActions) {
                        Text("Изменений: ${actions.size}" + when { message.optBoolean("applied") -> " · применены"; message.optBoolean("dismissed") -> " · отклонены"; else -> "" }, style = MaterialTheme.typography.labelMedium)
                        if (!message.optBoolean("applied") && !message.optBoolean("dismissed")) {
                            OutlinedCard(Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    for (action in actions) {
                                        Text("• ${action.optString("summary").ifBlank { action.optString("type") }}", style = MaterialTheme.typography.bodySmall)
                                    }
                                }
                            }
                            Button(onClick = { vm.applyAssistantActions(sessionId, index) }, enabled = !state.busy) { Text("Применить изменения") }
                            TextButton(onClick = { vm.discardProposals(sessionId, index) }, enabled = !state.busy) { Text("Отклонить") }
                        }
                    }
                    val proposals = message.optJSONArray("points")?.objects().orEmpty()
                    if (!hasNonCreateActions && proposals.isNotEmpty()) {
                        Text("Точек: ${proposals.size}" + when { message.optBoolean("applied") -> " · добавлены"; message.optBoolean("dismissed") -> " · отклонены"; else -> "" }, style = MaterialTheme.typography.labelMedium)
                        if (!message.optBoolean("applied") && !message.optBoolean("dismissed")) {
                            var expanded by rememberSaveable(sessionId, index) { mutableStateOf(proposals.size <= 3) }
                            TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "Скрыть точки" else "Посмотреть точки") }
                            if (expanded) for (point in proposals) OutlinedCard(Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    for ((key, label) in pointLabels) {
                                        val value = point.textValue(key)
                                        Text("$label: ${value.ifBlank { "—" }}", style = MaterialTheme.typography.bodySmall)
                                    }
                                }
                            }
                            Button(onClick = { vm.applyProposals(sessionId, index) }, enabled = !state.busy) { Text("Добавить на карту") }
                            TextButton(onClick = { vm.discardProposals(sessionId, index) }, enabled = !state.busy) { Text("Не добавлять") }
                        }
                    }
                }
            }
        }
        state.importPlan?.let { plan -> item(key = "import-review") { Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { ImportReview(plan, vm, state.busy) } } }
    }
    HorizontalDivider()
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (state.attachments.isNotEmpty()) Column(Modifier.heightIn(max = 96.dp).verticalScroll(rememberScrollState())) {
            state.attachments.forEachIndexed { index, name ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(name, Modifier.weight(1f), maxLines = 1, style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { vm.removeAttachment(index) }, enabled = !state.busy) { Text("Убрать") }
                }
            }
        }
        OutlinedTextField(value = state.aiDraft.optString("prompt"), onValueChange = { vm.updateAi("prompt", it) }, placeholder = { Text("Сообщение") }, minLines = 1, maxLines = 4, enabled = !state.busy, modifier = Modifier.fillMaxWidth())
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = pickFiles, enabled = !state.busy) { Text("Файлы") }
            TextButton(onClick = pickFolder, enabled = !state.busy) { Text("Папка") }
            var modeMenu by remember { mutableStateOf(false) }
            Box {
                TextButton(onClick = { modeMenu = true }, enabled = !state.busy) { Text(if (state.aiDraft.optString("mode", "analyze") == "create") "Точки" else "Анализ") }
                DropdownMenu(expanded = modeMenu, onDismissRequest = { modeMenu = false }) {
                    for ((id, title) in listOf("analyze" to "Анализ", "create" to "Добавить точки")) DropdownMenuItem(text = { Text(title) }, onClick = { vm.updateAi("mode", id); modeMenu = false })
                }
            }
            Spacer(Modifier.weight(1f))
            if (state.aiDraft.optString("apiKey").isBlank()) TextButton(onClick = openSettings, enabled = !state.busy) { Text("API-ключ") }
            else Button(onClick = vm::ask, enabled = !state.busy && (state.aiDraft.optString("prompt").isNotBlank() || state.attachments.isNotEmpty())) { Text("Отправить") }
        }
    }
}

internal val pointLabels = listOf("name" to "Название", "lat" to "Широта", "lng" to "Долгота", "deep" to "Глубина, м", "filters" to "Фильтры", "debit" to "Дебит", "comments" to "Комментарий")
internal fun JSONObject.textValue(key: String) = if (isNull(key)) "" else opt(key)?.toString() ?: ""
@Composable
private fun ConnectionFields(state: NativeState, vm: NativeViewModel, onDone: () -> Unit) {
    val mode = state.connection.optString("mode", "user")
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        val colors = FilterChipDefaults.filterChipColors(selectedContainerColor = MaterialTheme.colorScheme.primary, selectedLabelColor = Color.White)
        FilterChip(selected = mode == "user", enabled = !state.busy, colors = colors, shape = RoundedCornerShape(12.dp), modifier = Modifier.weight(1f), onClick = { vm.updateConnection("mode", "user"); vm.updateConnection("password", "") }, label = { Text("Сотрудник") })
        FilterChip(selected = mode == "internal", enabled = !state.busy, colors = colors, shape = RoundedCornerShape(12.dp), modifier = Modifier.weight(1f), onClick = { vm.updateConnection("mode", "internal"); vm.updateConnection("password", "") }, label = { Text("Администратор") })
    }
    Text(if (mode == "internal") "Для входа нужен только адрес и пароль сервера." else "Используйте логин и пароль, выданные администратором.", style = MaterialTheme.typography.bodySmall, color = Color(0xFF73867C))
    Field("Адрес сервера", state.connection.optString("serverUrl"), enabled = !state.busy) { vm.updateConnection("serverUrl", it) }
    if (mode == "user") Field("Логин", state.connection.optString("login"), enabled = !state.busy) { vm.updateConnection("login", it) }
    Field(if (mode == "internal") "Пароль сервера" else "Пароль пользователя", state.connection.optString("password"), secret = true, enabled = !state.busy) { vm.updateConnection("password", it) }
    Toggle("Запомнить сессию на этом устройстве", state.connection.optBoolean("rememberKeys")) { vm.updateConnection("rememberKeys", it) }
    Button(onClick = { vm.applyConnection(onDone) }, enabled = state.ready && !state.busy, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("Войти") }
}

@Composable private fun MenuRow(label: String, enabled: Boolean = true, action: () -> Unit) { TextButton(onClick = action, enabled = enabled, modifier = Modifier.fillMaxWidth()) { Text(label, Modifier.fillMaxWidth()) } }
@Composable internal fun Field(label: String, value: String, secret: Boolean = false, numeric: Boolean = false, enabled: Boolean = true, multiline: Boolean = false, update: (String) -> Unit) {
    OutlinedTextField(value = value, onValueChange = update, label = { Text(label) }, singleLine = !multiline, minLines = if (multiline) 3 else 1, modifier = Modifier.fillMaxWidth(), enabled = enabled,
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else if (numeric) KeyboardType.Decimal else KeyboardType.Text))
}
@Composable private fun Toggle(label: String, checked: Boolean, update: (Boolean) -> Unit) { Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) { Checkbox(checked, update); Text(label, style = MaterialTheme.typography.bodySmall) } }

@Composable private fun ImportReview(plan: JSONObject, vm: NativeViewModel, busy: Boolean) {
    val rows = plan.getJSONArray("rows").objects()
    val pendingCount = rows.count { it.optString("action") !in listOf("create", "update", "attach", "skip") }
    val approved = importPlanProblem(plan) == null
    Text("Проверьте импорт · ${rows.size}" + if (pendingCount > 0) " · нужен выбор: $pendingCount" else "", style = MaterialTheme.typography.titleMedium)
    if (!approved) {
        OutlinedButton(onClick = { vm.updateImport(acceptAllImportRows(plan)) }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
            Text(if (pendingCount > 0) "Согласиться со всеми ($pendingCount)" else "Согласиться со всеми")
        }
    }
    plan.optJSONArray("warnings")?.let { warnings -> for (i in 0 until warnings.length()) Text(warnings.getString(i), style = MaterialTheme.typography.bodySmall) }
    for ((index, row) in rows.withIndex()) {
        var expanded by rememberSaveable(plan.optString("id"), index) { mutableStateOf(false) }
        val point = row.getJSONObject("point")
        fun edit(field: String, value: Any) {
            val next = JSONObject()
            plan.items().forEach { (key, entry) -> next.put(key, if (key == "rows") JSONArray(entry.toString()) else entry) }
            next.getJSONArray("rows").getJSONObject(index).put(field, value); vm.updateImport(next)
        }
        val actions = listOf("" to "Выберите действие", "create" to "Создать точку", "update" to "Обновить точку", "attach" to "Прикрепить файлы", "skip" to "Пропустить")
        OutlinedCard(Modifier.fillMaxWidth()) { Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(point.textValue("name").ifBlank { "Точка ${index + 1}" }, style = MaterialTheme.typography.titleSmall)
            Text(if (point.isNull("lat") || point.isNull("lng")) "Нужно уточнить координаты" else "${point.textValue("lat")}, ${point.textValue("lng")}", style = MaterialTheme.typography.bodySmall)
            val issues = row.optJSONArray("issues") ?: JSONArray()
            for (i in 0 until issues.length()) Text(issues.getString(i), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            var actionMenu by remember { mutableStateOf(false) }
            Box {
                OutlinedButton(onClick = { actionMenu = true }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text(actions.find { it.first == row.optString("action") }?.second ?: "Выберите действие") }
                DropdownMenu(expanded = actionMenu, onDismissRequest = { actionMenu = false }) {
                    actions.filter { it.first.isNotBlank() }.forEach { (id, title) -> DropdownMenuItem(text = { Text(title) }, onClick = { edit("action", id); actionMenu = false }) }
                }
            }
            if (row.optString("action") in listOf("update", "attach")) {
                val targets = row.optJSONArray("matches")?.objects().orEmpty().map { candidate -> candidate.getString("id") to (pointLabels.joinToString(" · ") { (key, label) -> "$label: ${candidate.textValue(key)}" } + " · Файлы: ${candidate.optJSONArray("fileNames") ?: JSONArray()}") } +
                    (row.optJSONArray("previous") ?: JSONArray()).let { previous -> (0 until previous.length()).map { previous.getString(it) to "Предыдущая точка ${previous.getString(it).substringAfter(':').toIntOrNull()?.plus(1) ?: previous.getString(it)}" } }
                var targetMenu by remember { mutableStateOf(false) }
                Box {
                    OutlinedButton(onClick = { targetMenu = true }, enabled = !busy && targets.isNotEmpty(), modifier = Modifier.fillMaxWidth()) { Text(targets.find { it.first == row.optString("target") }?.second ?: if (targets.isEmpty()) "Сначала уточните данные и проверьте дубли" else "Выберите точку") }
                    DropdownMenu(expanded = targetMenu, onDismissRequest = { targetMenu = false }) {
                        targets.forEach { (id, title) -> DropdownMenuItem(text = { Text(title) }, onClick = { edit("target", id); targetMenu = false }) }
                    }
                }
            }
            TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "Скрыть сведения" else "Сведения и правки") }
            if (expanded) {
                Text(row.optString("source"), style = MaterialTheme.typography.bodySmall)
                if (row.optString("action") !in listOf("skip", "attach")) for ((key, label) in pointLabels) {
                    var text by rememberSaveable(plan.optString("id"), index, key) { mutableStateOf(point.textValue(key)) }
                    Field(label, text, enabled = !busy, numeric = key in listOf("lat", "lng")) { value ->
                        text = value
                        val edited = row.getJSONObject("point").copyJson().put(key, if (key in listOf("lat", "lng")) value.replace(',', '.').toDoubleOrNull() ?: JSONObject.NULL else value)
                        edit("point", edited)
                    }
                }
                val files = row.optJSONArray("files") ?: JSONArray()
                for (i in 0 until files.length()) Text(plan.getJSONObject("files").getJSONObject(files.getString(i)).optString("name"), style = MaterialTheme.typography.bodySmall)
            }
        } }
    }
    Button(onClick = vm::applyImport, enabled = !busy && approved, modifier = Modifier.fillMaxWidth()) { Text("Подтвердить импорт") }
    OutlinedButton(onClick = vm::reviewImport, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Проверить дубли") }
    TextButton(onClick = vm::cancelImport, enabled = !busy) { Text("Отменить импорт") }
}
