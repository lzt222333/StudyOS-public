package com.studyos.android

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class ServerConfig(context: Context) {
    private val preferences = context.getSharedPreferences("studyos_server", Context.MODE_PRIVATE)
    private val alias = "studyos_device_token"

    fun server(): String = preferences.getString("server", "").orEmpty()

    fun token(): String? {
        return try {
        val encrypted = preferences.getString("token", null) ?: return null
        val iv = preferences.getString("iv", null) ?: return null
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
        String(cipher.doFinal(Base64.decode(encrypted, Base64.NO_WRAP)), Charsets.UTF_8)
    } catch (_: Exception) { null }
    }

    fun save(server: String, token: String, rotateDrafts: Boolean = false) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val encrypted = cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        val edit = preferences.edit()
        if (rotateDrafts) {
            preferences.all.keys.filter { it.startsWith("draft_") }.forEach { edit.remove(it) }
            edit.putString("generation", java.util.UUID.randomUUID().toString())
        }
        edit.putString("server", server.trimEnd('/'))
            .putString("token", Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .putString("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP)).apply()
    }

    fun slot(course: StudyCourse?, session: Int?) =
        draftSlot(server(), preferences.getString("generation", null)
            ?: preferences.getString("iv", "").orEmpty(), course, session)

    fun restore(slot: String): String = runCatching {
        val encoded = preferences.getString(slot, null) ?: return ""
        val bytes = Base64.decode(encoded, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key("studyos_trial_text"), GCMParameterSpec(128, bytes, 0, 12))
        cipher.updateAAD(slot.toByteArray())
        String(cipher.doFinal(bytes, 12, bytes.size - 12), Charsets.UTF_8)
    }.getOrDefault("")

    fun persist(slot: String, text: String, replace: String? = null) {
        val edit = preferences.edit().remove(slot)
        if (text.isNotBlank()) runCatching {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key("studyos_trial_text"))
            check(cipher.iv.size == 12)
            cipher.updateAAD(slot.toByteArray())
            val bytes = cipher.iv + cipher.doFinal(text.toByteArray())
            replace?.let { edit.remove(it) }
            edit.putString(slot, Base64.encodeToString(bytes, Base64.NO_WRAP))
        }
        edit.apply()
    }

    private fun key(alias: String = this.alias): SecretKey {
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
