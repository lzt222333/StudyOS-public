package com.studyos.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class StudyHistory(
    val items: List<ConversationItem>, val images: List<StudyImage>,
    val activeImages: List<StudyImage>, val activeProblemId: Int?,
    val summaryRetrySessionId: Int?, val conversationId: Int? = null
)

fun StudyUiState.toHistory() = StudyHistory(items, images, activeImages,
    activeProblemId, summaryRetrySessionId, conversationId)

object ConversationCodec {
    private fun imageJson(image: StudyImage) = JSONObject()
        .put("filename", image.filename).put("mime", image.mime)
        .put("bytes", Base64.getEncoder().encodeToString(image.bytes))

    private fun imageArray(images: List<StudyImage>) = JSONArray().apply {
        images.forEach { put(imageJson(it)) }
    }

    private fun images(value: JSONArray?) = (0 until (value?.length() ?: 0)).map { index ->
        val image = value!!.getJSONObject(index)
        StudyImage(image.getString("filename"), image.getString("mime"),
            Base64.getDecoder().decode(image.getString("bytes")))
    }

    private fun responseJson(response: StudyResponse) = JSONObject()
        .put("message", response.message)
        .put("entities", JSONArray().apply { response.entities.forEach { entity ->
            put(JSONObject().put("type", entity.type).put("id", entity.id)
                .put("title", entity.title).put("detail", entity.detail))
        } })
        .put("confirmation", response.confirmation?.let { confirmation ->
            JSONObject().put("proposal_id", confirmation.id)
                .put("type", confirmation.type.wire).put("title", confirmation.title)
                .put("preview", JSONObject().apply { confirmation.preview.forEach { (key, value) ->
                    put(key, value)
                } })
        })
        .put("active_context", JSONObject()
            .put("course_id", response.context.courseId)
            .put("course_name", response.context.courseName)
            .put("classroom_id", response.context.classroomId)
            .put("classroom_minutes", response.context.minutes))
        .put("ui_actions", JSONArray().apply { response.actions.forEach { action ->
            put(JSONObject().put("type", action))
        } })
        .put("limitations", JSONArray(response.limitations))
        .put("summary_retry_session_id", response.summaryRetrySessionId)

    fun encode(history: StudyHistory): String = JSONObject()
        .put("version", 1)
        .put("items", JSONArray().apply { history.items.takeLast(40).forEach { item ->
            put(JSONObject().put("role", item.role).put("text", item.text)
                .put("images", imageArray(item.images))
                .put("response", item.response?.let(::responseJson)))
        } })
        .put("images", imageArray(history.images))
        .put("active_images", imageArray(history.activeImages))
        .put("active_problem_id", history.activeProblemId)
        .put("summary_retry_session_id", history.summaryRetrySessionId)
        .put("conversation_id", history.conversationId)
        .toString()

    fun decode(raw: String): StudyHistory {
        val value = JSONObject(raw)
        require(value.getInt("version") == 1)
        val items = value.getJSONArray("items")
        return StudyHistory(
            items = (0 until items.length()).map { index ->
                val item = items.getJSONObject(index)
                ConversationItem(item.getString("role"), item.getString("text"),
                    item.optJSONObject("response")?.let(StudyApi::parseResponse),
                    images(item.optJSONArray("images")))
            },
            images = images(value.optJSONArray("images")),
            activeImages = images(value.optJSONArray("active_images")),
            activeProblemId = value.optIntOrNull("active_problem_id"),
            summaryRetrySessionId = value.optIntOrNull("summary_retry_session_id"),
            conversationId = value.optIntOrNull("conversation_id"))
    }
}

private fun JSONObject.optIntOrNull(key: String): Int? = if (!has(key) || isNull(key)) null else getInt(key)

class ConversationStore(context: Context) {
    private val file = AtomicFile(File(context.filesDir, "conversation.enc"))
    private val alias = "studyos_conversation_history"

    fun load(): StudyHistory? = try {
        val data = file.openRead().use { it.readBytes() }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, data.copyOfRange(0, 12)))
        ConversationCodec.decode(String(cipher.doFinal(data.copyOfRange(12, data.size)), Charsets.UTF_8))
    } catch (_: Exception) { null }

    fun save(history: StudyHistory) {
        val compact = history.copy(items = history.items.takeLast(40).map { item ->
            item.copy(images = item.images.map(::thumbnail))
        })
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val bytes = cipher.iv + cipher.doFinal(ConversationCodec.encode(compact).toByteArray(Charsets.UTF_8))
        val output = file.startWrite()
        try {
            output.write(bytes)
            file.finishWrite(output)
        } catch (error: Exception) {
            file.failWrite(output)
            throw error
        }
    }

    private fun thumbnail(image: StudyImage): StudyImage {
        if (image.bytes.size <= 128 * 1024) return image
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(image.bytes, 0, image.bytes.size, bounds)
        var sample = 1
        while (bounds.outWidth / sample > 320 || bounds.outHeight / sample > 320) sample *= 2
        val bitmap = BitmapFactory.decodeByteArray(image.bytes, 0, image.bytes.size,
            BitmapFactory.Options().apply { inSampleSize = sample }) ?: return image
        val output = ByteArrayOutputStream()
        bitmap.compress(Bitmap.CompressFormat.JPEG, 75, output)
        bitmap.recycle()
        return StudyImage(image.filename, "image/jpeg", output.toByteArray())
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(alias,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        return generator.generateKey()
    }
}
