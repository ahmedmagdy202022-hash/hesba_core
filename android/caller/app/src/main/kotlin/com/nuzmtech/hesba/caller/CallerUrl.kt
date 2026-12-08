package com.nuzmtech.hesba.caller

import java.net.URI
import java.net.URISyntaxException
import java.net.URLEncoder

/**
 * The secret address Hesba shows once on its set-up page: `https://<host>/restaurant/calls/in/<token>/`.
 * Pure Kotlin on purpose (no Android classes), so the JVM unit tests cover it.
 * The address is a secret: nothing here ever logs it or puts it in an error message.
 */
object CallerUrl {
    sealed class Parsed {
        /** [url] is the cleaned address (trimmed, trailing slash); [host] is what the screen may show. */
        data class Valid(val url: String, val host: String) : Parsed()
        data class Invalid(val reason: Reason) : Parsed()
    }

    enum class Reason { EMPTY, NOT_AN_ADDRESS, NEEDS_HTTPS, NOT_A_HESBA_LINE }

    /** Plain http is for testing against the Android emulator / a local server only. */
    private val CLEARTEXT_HOSTS = setOf("10.0.2.2", "localhost")
    private val PATH = Regex("^/restaurant/calls/in/([A-Za-z0-9_-]{16,})/?$")

    fun parse(raw: String?): Parsed {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty()) return Parsed.Invalid(Reason.EMPTY)
        val uri = try {
            URI(text)
        } catch (e: URISyntaxException) {
            return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        }
        val scheme = uri.scheme?.lowercase()
        val host = uri.host?.lowercase()
        if (scheme == null || host.isNullOrEmpty()) return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        when (scheme) {
            "https" -> Unit
            "http" -> if (host !in CLEARTEXT_HOSTS) return Parsed.Invalid(Reason.NEEDS_HTTPS)
            else -> return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        }
        if (uri.userInfo != null || uri.rawQuery != null || uri.rawFragment != null) {
            return Parsed.Invalid(Reason.NOT_A_HESBA_LINE)
        }
        val match = PATH.matchEntire(uri.rawPath.orEmpty()) ?: return Parsed.Invalid(Reason.NOT_A_HESBA_LINE)
        val port = if (uri.port == -1) "" else ":${uri.port}"
        val clean = "$scheme://$host$port/restaurant/calls/in/${match.groupValues[1]}/"
        return Parsed.Valid(clean, host + port)
    }
}

/** The body the Hesba receiver reads: `number=<phone>` as `application/x-www-form-urlencoded`. */
object FormBody {
    fun encode(number: String): String = "number=" + URLEncoder.encode(number.trim(), "UTF-8")
}

enum class Delivery { SENT, RETRY, REJECTED, EXPIRED, GAVE_UP }

/**
 * What to do with a send. A call card older than two minutes is useless to the cashier, so the work is
 * dropped after [MAX_AGE_MS] or [MAX_ATTEMPTS] tries (WorkManager backs off 10 s, 20 s, 40 s...).
 */
object DeliveryRules {
    const val MAX_AGE_MS = 120_000L
    const val MAX_ATTEMPTS = 4
    const val TEST_NUMBER = "+201000000000"

    /** 2xx is done; a busy, throttled or failing server is worth a retry; anything else (404 = address changed/off, 400 = number) is not. */
    fun classify(httpStatus: Int): Delivery = when (httpStatus) {
        in 200..299 -> Delivery.SENT
        408, 429, in 500..599 -> Delivery.RETRY
        else -> Delivery.REJECTED
    }

    /** [attempt] is 0 for the first try. [result] is what that try gave. */
    fun afterTry(result: Delivery, attempt: Int, ageMs: Long): Delivery = when {
        result != Delivery.RETRY -> result
        ageMs > MAX_AGE_MS -> Delivery.EXPIRED
        attempt + 1 >= MAX_ATTEMPTS -> Delivery.GAVE_UP
        else -> Delivery.RETRY
    }
}
