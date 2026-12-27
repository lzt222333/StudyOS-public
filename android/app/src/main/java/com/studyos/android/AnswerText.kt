package com.studyos.android

/** Small display-only subset. Never interpret HTML or inspect the contents of code blocks. */
internal data class AnswerPart(val text: String, val bold: Boolean = false,
                               val heading: Boolean = false, val code: Boolean = false)

private val headingLine = Regex("""^#{1,6}[ \t]+(.+)$""")
private val bulletLine = Regex("""^(\s*)[-*+][ \t]+(?=\S)""")
private val fence = Regex("""^```[\w.+-]*[ \t]*$""")
private val inlineMarkup = Regex("""`([^`]+)`|(?<![0-9])\*\*([^*]+)\*\*|\\\((.+?)\\\)""")
private val symbols = mapOf("pi" to "π", "omega" to "ω", "times" to "×", "cdot" to "·")
private val command = Regex("""\\([a-zA-Z]+)""")

internal fun answerParts(source: String): List<AnswerPart> = buildList {
    val lines = source.lines()
    var i = 0
    while (i < lines.size) {
        val line = lines[i++]
        if (fence.matches(line.trimStart())) {
            val end = (i until lines.size).firstOrNull { lines[it].trim() == "```" }
            if (end == null) {
                add(AnswerPart(lines.drop(i - 1).joinToString("\n"), code = true))
                break
            }
            add(AnswerPart(lines.subList(i, end).joinToString("\n"), code = true))
            i = end + 1
        } else {
            val heading = headingLine.matchEntire(line)
            val body = heading?.groupValues?.get(1) ?: bulletLine.replaceFirst(line, "$1• ")
            var start = 0
            fun emit(text: String, bold: Boolean = false, code: Boolean = false) {
                if (text.isNotEmpty()) add(AnswerPart(text, bold || heading != null, heading != null, code))
            }
            for (match in inlineMarkup.findAll(body)) {
                emit(body.substring(start, match.range.first))
                val (_, code, strong, math) = match.groupValues
                when {
                    code.isNotEmpty() -> emit(code, code = true)
                    strong.isNotEmpty() -> emit(strong, bold = true)
                    else -> emit(command.replace(math) { symbols[it.groupValues[1]] ?: it.value })
                }
                start = match.range.last + 1
            }
            emit(body.substring(start))
        }
        if (i < lines.size) add(AnswerPart("\n"))
    }
}
