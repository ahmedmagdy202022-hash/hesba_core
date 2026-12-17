package com.nuzmtech.hesba.caller

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.security.GeneralSecurityException
import java.io.IOException

/** The secret address lives in EncryptedSharedPreferences; the last result (no number, no address) in a plain file. */
class Store(context: Context) {
    private val app = context.applicationContext
    private val plain: SharedPreferences = app.getSharedPreferences("status", Context.MODE_PRIVATE)

    private val secure: SharedPreferences? by lazy { openSecure() }

    private fun openSecure(): SharedPreferences? = try {
        val key = MasterKey.Builder(app).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
        EncryptedSharedPreferences.create(
            app, "line", key,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    } catch (e: GeneralSecurityException) {
        null
    } catch (e: IOException) {
        null
    }

    var url: String?
        get() = secure?.getString(KEY_URL, null)
        set(value) {
            val prefs = secure ?: return
            prefs.edit().apply { if (value == null) remove(KEY_URL) else putString(KEY_URL, value) }.apply()
        }

    /** True once a valid address is saved. */
    val isPaired: Boolean get() = url != null

    val host: String?
        get() = (CallerUrl.parse(url) as? CallerUrl.Parsed.Valid)?.host

    fun recordResult(result: Delivery) {
        plain.edit().putLong(KEY_TIME, System.currentTimeMillis()).putString(KEY_RESULT, result.name).apply()
    }

    val lastTime: Long get() = plain.getLong(KEY_TIME, 0L)
    val lastResult: Delivery? get() = plain.getString(KEY_RESULT, null)?.let { name -> Delivery.values().firstOrNull { it.name == name } }

    fun clearAll() {
        url = null
        plain.edit().clear().apply()
    }

    private companion object {
        const val KEY_URL = "url"
        const val KEY_TIME = "last_time"
        const val KEY_RESULT = "last_result"
    }
}
