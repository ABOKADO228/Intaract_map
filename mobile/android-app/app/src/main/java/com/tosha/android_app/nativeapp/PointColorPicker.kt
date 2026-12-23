package com.tosha.android_app.nativeapp

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp

@Composable
@OptIn(ExperimentalLayoutApi::class)
internal fun PointColorPicker(value: String, enabled: Boolean = true, onChange: (String) -> Unit) {
    Text("Цвет маркера", style = MaterialTheme.typography.titleSmall)
    FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        for (color in listOf(DEFAULT_POINT_COLOR, "#ff4757", "#2ed573", "#ffa502", "#a55eea", "#00d2d3")) {
            val selected = expandedPointColor(value).equals(color, ignoreCase = true)
            FilledIconToggleButton(checked = selected, onCheckedChange = { onChange(color) }, enabled = enabled,
                shape = CircleShape, modifier = Modifier.size(48.dp).semantics { contentDescription = "Цвет $color" },
                colors = IconButtonDefaults.filledIconToggleButtonColors(
                    containerColor = Color(android.graphics.Color.parseColor(color)),
                    checkedContainerColor = Color(android.graphics.Color.parseColor(color)),
                    contentColor = Color.Black, checkedContentColor = Color.Black)) {
                if (selected) Text("✓")
            }
        }
    }
    OutlinedTextField(value = value, onValueChange = onChange, enabled = enabled, label = { Text("Цвет HEX") },
        singleLine = true, isError = !validPointColor(value), modifier = Modifier.fillMaxWidth(),
        leadingIcon = { Surface(Modifier.size(24.dp), shape = CircleShape, color = Color(android.graphics.Color.parseColor(expandedPointColor(value)))) {} },
        supportingText = { Text(if (validPointColor(value)) "Формат: #RGB или #RRGGBB" else "Укажите цвет в формате #RGB или #RRGGBB") })
}
