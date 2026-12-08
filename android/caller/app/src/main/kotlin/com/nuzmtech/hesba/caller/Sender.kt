package com.nuzmtech.hesba.caller

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** One POST of `number=<phone>` to the secret address. Never logs the address or the number. */
object Sender {
    private const val TIMEOUT_MS = 10_000

    /** The result of this one try: SENT, RETRY (offline, busy) or REJECTED (the address is wrong or off). */
    fun post(address: String, number: String): Delivery {
        var opened: HttpURLConnection? = null
        return try {
            val body = FormBody.encode(number).toByteArray(Charsets.UTF_8)
            val connection = (URL(address).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = TIMEOUT_MS
                readTimeout = TIMEOUT_MS
                doOutput = true
                instanceFollowRedirects = false
                setRequestProperty("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
                setFixedLengthStreamingMode(body.size)
            }
            opened = connection
            connection.outputStream.use { it.write(body) }
            val code = connection.responseCode
            runCatching { (if (code in 200..299) connection.inputStream else connection.errorStream)?.close() }
            DeliveryRules.classify(code)
        } catch (e: IOException) {
            Delivery.RETRY
        } finally {
            opened?.disconnect()
        }
    }
}
