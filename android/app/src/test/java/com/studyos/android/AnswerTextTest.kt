package com.studyos.android

import org.junit.Assert.*
import org.junit.Test

class AnswerTextTest {
    private fun display(source: String) = answerParts(source).joinToString("") { it.text }

    @Test fun headingEmphasisListAndInlineFormula() {
        val source = """## 理想电感
- **相位**：电压领先电流 90°。
- **感抗**：\(X_L = 2\pi fL\)"""
        assertEquals("理想电感\n• 相位：电压领先电流 90°。\n• 感抗：X_L = 2π fL", display(source))
        val parts = answerParts(source)
        assertTrue(parts.first().heading && parts.first().bold)
        assertTrue(parts.any { it.bold && it.text == "相位" })
    }

    @Test fun preserveCodeAndIdsIncludingLiteralMarkup() {
        val code = """# **student example**
example = {"id": 7, "conversation_id": 8, "power": 2**3}
print(r"\(2\pi\)")"""
        val block = "```python\n$code\n```"
        assertEquals(code, display(block))
        assertTrue(answerParts(block).single().code)
        assertEquals("2**3 + 4**5", display("`2**3 + 4**5`"))
        assertEquals("2**3 + 4**5", display("2**3 + 4**5"))
        assertEquals(block.dropLast(3), display(block.dropLast(3)))
        assertEquals("<b>id = 7</b>", display("<b>id = 7</b>"))
    }
}
