package com.tosha.android_app.nativeapp

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import org.json.JSONObject

internal val addPointGestures = linkedMapOf("double_tap" to "Двойное нажатие", "long_press" to "Долгое нажатие", "tap" to "Одиночное нажатие", "button" to "Только кнопка «Добавить точку»")
internal fun matchesPoint(point: JSONObject, query: String): Boolean {
    val text = listOf("name", "id", "deep", "filters", "debit", "comments", "lat", "lng").joinToString(" ") { point.textValue(it) }.lowercase().replace('ё', 'е')
    return query.lowercase().replace('ё', 'е').split(Regex("\\s+")).filter { it.isNotBlank() }.all { it in text }
}

@Composable internal fun NavigationCard(symbol: String, title: String, detail: String, enabled: Boolean = true, action: () -> Unit) {
    OutlinedCard(onClick = action, enabled = enabled, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Surface(shape = RoundedCornerShape(12.dp), color = MaterialTheme.colorScheme.primaryContainer) {
                Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) { Text(symbol, style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.primary) }
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Text("›", style = MaterialTheme.typography.headlineSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable internal fun ProfileScreen(state: NativeState, vm: NativeViewModel) {
    var login by remember(state.user.optString("login")) { mutableStateOf(state.user.optString("login")) }
    var current by remember { mutableStateOf("") }
    var next by remember { mutableStateOf("") }
    Text(if (state.user.optBoolean("internal")) "Администратор сервера" else state.user.optString("login"), style = MaterialTheme.typography.headlineSmall)
    Text(state.settings.optString("serverUrl"), style = MaterialTheme.typography.bodySmall)
    if (state.user.optBoolean("internal")) {
        Text("Эта учётная запись использует пароль сервера. Его можно изменить в «Админ-меню → Настройки сервера».")
    } else {
        Text(if (state.user.optString("role") == "admin") "Администратор" else "Работник", color = MaterialTheme.colorScheme.primary)
        Field("Логин", login, enabled = !state.busy) { login = it }
        Field("Текущий пароль", current, secret = true, enabled = !state.busy) { current = it }
        Field("Новый пароль (необязательно)", next, secret = true, enabled = !state.busy) { next = it }
        Text("Текущий пароль подтверждает изменения. При смене пароля другие сессии будут завершены.", style = MaterialTheme.typography.bodySmall)
        Button(onClick = { vm.updateProfile(login, current, next) { current = ""; next = "" } }, enabled = !state.busy && login.isNotBlank() && current.isNotBlank(), modifier = Modifier.fillMaxWidth()) { Text("Сохранить профиль") }
    }
}

@Composable internal fun ServerSettingsScreen(state: NativeState, vm: NativeViewModel) {
    Text(state.settings.optString("serverUrl"), style = MaterialTheme.typography.bodyMedium)
    if (!state.user.optBoolean("internal")) {
        Text("Изменить пароль сервера может только администратор, вошедший по паролю сервера.")
        return
    }
    var current by remember { mutableStateOf("") }
    var next by remember { mutableStateOf("") }
    Text("Пароль сервера", style = MaterialTheme.typography.titleMedium)
    Text("Все входы по паролю сервера будут завершены. Личные учётные записи сотрудников продолжат работать.", style = MaterialTheme.typography.bodyMedium)
    Field("Текущий пароль сервера", current, secret = true, enabled = !state.busy) { current = it }
    Field("Новый пароль сервера", next, secret = true, enabled = !state.busy) { next = it }
    Button(onClick = { vm.changeServerPassword(current, next) }, enabled = !state.busy && current.isNotBlank() && next.isNotBlank(), modifier = Modifier.fillMaxWidth()) { Text("Изменить пароль сервера") }
}

@Composable internal fun ControlsScreen(state: NativeState, vm: NativeViewModel) {
    Text("Добавление точки", style = MaterialTheme.typography.titleMedium)
    Text("Выберите, каким жестом открывать форму новой точки. Настройка сохраняется на этом устройстве.", style = MaterialTheme.typography.bodyMedium)
    val selected = state.controls.optString("addPointGesture", "double_tap")
    for ((id, title) in addPointGestures) OutlinedCard(shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth().clickable { vm.updateControl(id) }) {
        Row(Modifier.padding(10.dp), verticalAlignment = Alignment.CenterVertically) {
            RadioButton(selected = selected == id, onClick = { vm.updateControl(id) })
            Text(title, style = MaterialTheme.typography.bodyLarge)
        }
    }
    Text("При добавлении двойным нажатием этот жест не приближает карту. Кнопка «Добавить точку» доступна всегда.", style = MaterialTheme.typography.bodySmall)
}

@Composable internal fun ColumnScope.PointsScreen(
    state: NativeState,
    focus: (JSONObject) -> Unit,
    edit: (JSONObject) -> Unit,
    recolor: (Set<String>, String) -> Unit,
    deleteSelected: (Set<String>) -> Unit = {},
    confirm: (String, () -> Unit) -> Unit = { _, action -> action() },
) {
    var query by remember { mutableStateOf("") }
    var onlyWithFiles by remember { mutableStateOf(false) }
    var filterColor by remember { mutableStateOf<String?>(null) }
    var coloring by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf(emptySet<String>()) }
    var chooseColor by remember { mutableStateOf(false) }
    var color by remember { mutableStateOf(DEFAULT_POINT_COLOR) }
    val all = state.document.getJSONObject("points").items().map { it.second as JSONObject }.sortedBy { it.textValue("name").lowercase() }
    val colorCounts = all.groupingBy { expandedPointColor(it.optString("color")) }.eachCount()
    val availableColors = colorCounts.keys.toList()
    val points = all.filter { point ->
        matchesPoint(point, query) &&
            (!onlyWithFiles || pointFileNames(point).isNotEmpty()) &&
            (filterColor == null || expandedPointColor(point.optString("color")) == filterColor)
    }
    val selectedIds = selected.intersect(all.map { it.getString("id") }.toSet())
    fun toggle(id: String) { selected = if (id in selected) selected - id else selected + id }
    OutlinedTextField(query, { query = it }, label = { Text("Поиск по названию, координатам, глубине…") }, singleLine = true, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp))
    if (all.isNotEmpty()) {
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            FilterChip(selected = onlyWithFiles, onClick = { onlyWithFiles = !onlyWithFiles }, label = { Text("С вложениями") })
            for (swatch in availableColors) {
                FilterChip(
                    selected = filterColor == swatch,
                    onClick = { filterColor = if (filterColor == swatch) null else swatch },
                    label = {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Surface(Modifier.size(12.dp), shape = androidx.compose.foundation.shape.CircleShape, color = Color(android.graphics.Color.parseColor(swatch))) {}
                            Text("${colorCounts[swatch] ?: 0}")
                        }
                    },
                )
            }
            if (onlyWithFiles || filterColor != null) {
                TextButton(onClick = { onlyWithFiles = false; filterColor = null }) { Text("Сбросить") }
            }
        }
    }
    Text("Найдено: ${points.size} из ${all.size}", style = MaterialTheme.typography.bodySmall)
    if (all.isNotEmpty()) {
        if (!coloring) OutlinedButton(onClick = { coloring = true }, enabled = !state.busy) { Text("Выбрать точки") }
        else {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(onClick = { selected = selectedIds + points.map { it.getString("id") } }, enabled = !state.busy) { Text("Выбрать найденные") }
                TextButton(onClick = { coloring = false; selected = emptySet() }, enabled = !state.busy) { Text("Отмена") }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { chooseColor = true }, enabled = !state.busy && selectedIds.isNotEmpty(), modifier = Modifier.weight(1f)) { Text("Изменить цвет (${selectedIds.size})") }
                OutlinedButton(
                    onClick = { confirm("Удалить выбранные точки (${selectedIds.size})?") { deleteSelected(selectedIds); selected = emptySet() } },
                    enabled = !state.busy && selectedIds.isNotEmpty(),
                ) { Text("Удалить") }
            }
        }
    }
    if (chooseColor) AlertDialog(onDismissRequest = { chooseColor = false }, title = { Text("Цвет выбранных точек") },
        text = { Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Выбрано: ${selectedIds.size}. Цвет изменится и у выбранных точек, скрытых поиском.")
            PointColorPicker(color, !state.busy) { color = it }
        } },
        confirmButton = { TextButton(onClick = { recolor(selectedIds, color); chooseColor = false }, enabled = !state.busy && selectedIds.isNotEmpty() && validPointColor(color)) { Text("Применить цвет") } },
        dismissButton = { TextButton(onClick = { chooseColor = false }) { Text("Отмена") } })
    if (points.isEmpty()) Text(if (all.isEmpty()) "Пока нет точек. Добавьте новую или синхронизируйте карту." else "Ничего не найдено. Попробуйте другое название или координаты.")
    LazyColumn(Modifier.weight(1f).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp), contentPadding = PaddingValues(bottom = 16.dp)) {
        items(points, key = { it.getString("id") }) { point ->
            OutlinedCard(onClick = { if (coloring) toggle(point.getString("id")) else focus(point) }, enabled = !state.busy, shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (coloring) Checkbox(checked = point.getString("id") in selectedIds, onCheckedChange = { toggle(point.getString("id")) }, enabled = !state.busy,
                            modifier = Modifier.semantics { contentDescription = "Выбрать точку ${point.getString("id")}" })
                        Surface(Modifier.size(16.dp), shape = androidx.compose.foundation.shape.CircleShape, color = Color(android.graphics.Color.parseColor(expandedPointColor(point.optString("color"))))) {}
                        Text(point.textValue("name").ifBlank { "Без названия" }, style = MaterialTheme.typography.titleMedium)
                    }
                    Text("${point.textValue("lat")}, ${point.textValue("lng")}", style = MaterialTheme.typography.bodySmall)
                    if (point.textValue("deep").isNotBlank()) Text("Глубина: ${point.textValue("deep")} м", style = MaterialTheme.typography.bodySmall)
                    val fileCount = pointFileNames(point).size
                    if (fileCount > 0) Text("Вложений: $fileCount", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    if (!coloring) Row { TextButton(onClick = { focus(point) }) { Text("На карте") }; TextButton(onClick = { edit(point) }) { Text("Изменить") } }
                }
            }
        }
    }
}

@Composable internal fun UsersScreen(state: NativeState, vm: NativeViewModel, confirm: (String, () -> Unit) -> Unit) {
    var creating by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<JSONObject?>(null) }
    var query by remember { mutableStateOf("") }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
        Text("Учётных записей: ${state.users.size}", style = MaterialTheme.typography.bodySmall)
        FilledTonalButton(onClick = { creating = true }, enabled = !state.busy) { Text("Новый пользователь") }
    }
    OutlinedTextField(query, { query = it }, label = { Text("Поиск пользователя") }, singleLine = true, modifier = Modifier.fillMaxWidth())
    OutlinedButton(onClick = vm::loadUsers, enabled = !state.busy) { Text("Обновить список") }
    for (user in state.users.filter { it.optString("login").contains(query.trim(), ignoreCase = true) }) OutlinedCard(shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(user.getString("login"), style = MaterialTheme.typography.titleMedium)
            Text(if (user.getString("role") == "admin") "Администратор" else "Работник", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
            Row {
                TextButton(onClick = { editing = user }, enabled = !state.busy) { Text("Изменить") }
                TextButton(onClick = { confirm("Удалить ${user.getString("login")} и завершить все его сессии?") { vm.deleteUser(user.getString("id")) } }, enabled = !state.busy) { Text("Удалить") }
            }
        }
    }
    if (creating || editing != null) {
        val user = editing
        var login by remember(user?.optString("id")) { mutableStateOf(user?.optString("login") ?: "") }
        var password by remember(user?.optString("id")) { mutableStateOf("") }
        var role by remember(user?.optString("id")) { mutableStateOf(user?.optString("role") ?: "worker") }
        val dismiss = { creating = false; editing = null }
        AlertDialog(onDismissRequest = { if (!state.busy) dismiss() }, title = { Text(if (user == null) "Новый пользователь" else "Изменить пользователя") },
            text = { Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Field("Логин", login, enabled = !state.busy) { login = it }
                Field(if (user == null) "Пароль" else "Новый пароль (необязательно)", password, secret = true, enabled = !state.busy) { password = it }
                if (user != null) Text("Смена пароля завершит все сессии пользователя.", style = MaterialTheme.typography.bodySmall)
                for ((id, title) in listOf("worker" to "Работник", "admin" to "Администратор")) Row(verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(role == id, { role = id }, enabled = !state.busy); Text(title)
                }
                if (state.message.isNotBlank()) Text(state.message, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            } },
            confirmButton = { TextButton(onClick = { if (user == null) vm.createUser(login, password, role, dismiss) else vm.updateUser(user.getString("id"), login, password, role, dismiss) }, enabled = !state.busy && login.isNotBlank() && (user != null || password.isNotBlank())) { Text("Сохранить") } },
            dismissButton = { TextButton(onClick = dismiss, enabled = !state.busy) { Text("Отмена") } })
    }
}
