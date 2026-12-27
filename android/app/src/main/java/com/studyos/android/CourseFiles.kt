package com.studyos.android

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.util.UUID

/** One process owns these private files. Only complete imports are regular files in the course root. */
internal object CourseFiles {
    private val opened = mutableSetOf<File>()

    @Synchronized
    fun open(directory: File): File {
        directory.mkdirs()
        // On first access after process death, discard abandoned copies only.
        // Later renders may overlap a live copy, including across activity recreation.
        if (opened.add(directory)) {
            File(directory, ".pending").listFiles()?.forEach { if (it.isFile) it.delete() }
        }
        return directory
    }

    fun save(directory: File, name: String, copy: (File) -> Unit): File {
        val pending = File(open(directory), ".pending")
        if (!pending.isDirectory && !pending.mkdir() && !pending.isDirectory) {
            throw IOException("无法创建资料临时目录")
        }
        val target = File(directory, UUID.randomUUID().toString() + "__" + name)
        val temp = File(pending, target.name)
        if (!temp.createNewFile()) throw IOException("无法创建资料临时文件")
        try {
            copy(temp)
            if (target.exists()) throw IOException("资料已存在")
            Files.move(temp.toPath(), target.toPath(), ATOMIC_MOVE)
            return target
        } finally {
            temp.delete()
        }
    }
}
