package com.studyos.android

import java.io.File
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class QuestionDraftTest {
    @get:Rule val folder = TemporaryFolder()
    private fun image(n: Int) = StudyImage("$n.png", "image/png", byteArrayOf(n.toByte()))

    @Test fun courseMaterialUsesOriginalNameAndBytes() {
        val file = folder.newFile("id__板书__2.PNG").apply { writeBytes(byteArrayOf(1, 2)) }
        val img = QuestionDraft.readPicture(file) { "image/png" }
        assertEquals("板书__2.PNG", img.filename)
        assertEquals("image/png", img.mime)
        assertArrayEquals(file.readBytes(), img.bytes)
        assertEquals("image/jpeg", QuestionDraft.mime(File("a.JPEG")))
        assertEquals("image/jpeg", QuestionDraft.mime(File("a.jpg")))
        assertEquals("image/webp", QuestionDraft.mime(File("a.WeBp")))
        assertNull(QuestionDraft.mime(File("notes.pdf")))
    }

    @Test fun wrongFormatEmptyAndLargeFilesStayLocal() {
        val file = folder.newFile("id__photo.jpg")
        assertThrows(DraftError::class.java) { QuestionDraft.readPicture(file) { "image/jpeg" } }
        file.writeBytes(byteArrayOf(1))
        assertThrows(DraftError::class.java) { QuestionDraft.readPicture(file) { "image/png" } }
        assertThrows(DraftError::class.java) { QuestionDraft.readPicture(file) { null } }
        java.io.RandomAccessFile(file, "rw").use { it.setLength(QuestionDraft.MAX_BYTES + 1L) }
        assertThrows(DraftError::class.java) { QuestionDraft.readPicture(file) { error("oversized file decoded") } }
    }

    @Test fun duplicateOrFifthImageIsRejectedWithoutChangingDraft() {
        val draft = QuestionDraft()
        draft.add(image(1))
        assertThrows(DraftError::class.java) { draft.add(image(1).copy(filename = "copy.png")) }
        (2..4).forEach { draft.add(image(it)) }
        assertThrows(DraftError::class.java) { draft.add(image(5)) }
        draft.remove(1)
        draft.add(image(5))
        assertEquals(listOf("1.png", "3.png", "4.png", "5.png"), draft.images.map { it.filename })
    }

    @Test fun removalAndSendingKeepOtherDraftAndRetryPayload() {
        val home = QuestionDraft().apply { text = "首页"; add(image(0)) }
        val course = QuestionDraft().apply { text = "电路"; add(image(1)); add(image(2)) }
        course.remove(0)
        assertEquals("电路", course.text)
        val retry = course.images.toList()
        course.clear()
        assertTrue(course.images.isEmpty())
        assertTrue(course.text.isEmpty())
        assertEquals("2.png", retry.single().filename)
        assertEquals("首页", home.text)
        assertEquals("0.png", home.images.single().filename)
    }
}
