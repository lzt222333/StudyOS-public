package com.studyos.android

import java.io.File
import java.io.IOException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class CourseFilesTest {
    @get:Rule val root = TemporaryFolder()

    @Test fun failedReadNeverExposesPartialDataOrReplacesAnOriginal() {
        val course = root.newFolder()
        val original = CourseFiles.save(course, "notes.pdf") { it.writeText("first") }
        assertThrows(IOException::class.java) {
            CourseFiles.save(course, "notes.pdf") { partial ->
                partial.writeText("short")
                val visible = CourseFiles.open(course).listFiles()!!.filter { it.isFile }
                assertEquals(listOf(original), visible)
                assertTrue(partial.exists())
                throw IOException("synthetic read failure")
            }
        }
        assertEquals("first", original.readText())
        assertEquals(listOf(original), course.walk().filter { it.isFile }.toList())
    }

    @Test fun firstOpenOnlyCleansStagingFiles() {
        val course = root.newFolder()
        val saved = File(course, "existing__notes.pdf").apply { writeText("keep") }
        val orphan = File(course, ".pending").apply { mkdir() }.resolve("unfinished__notes.pdf")
        orphan.writeText("partial")
        CourseFiles.open(course)
        assertFalse(orphan.exists())
        assertEquals("keep", saved.readText())
    }
}
