package com.tosha.android_app.nativeapp

internal const val DEFAULT_POINT_COLOR = "#4361ee"
private val pointColorPattern = Regex("#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?")
internal fun validPointColor(value: String) = pointColorPattern.matches(value.trim())
internal fun pointColor(value: String) = value.trim().takeIf(::validPointColor) ?: DEFAULT_POINT_COLOR

/** Android's color parser requires six digits; desktop also accepts shorthand HEX. */
internal fun expandedPointColor(value: String): String {
    val color = pointColor(value)
    return if (color.length == 4) "#" + color.drop(1).map { "$it$it" }.joinToString("") else color
}
