package com.nuzmtech.hesba.caller

import android.telecom.Call
import android.telecom.CallScreeningService

/**
 * Hesba only listens: it never blocks, silences or rejects a call. The response is sent first, because Android
 * holds the ringing until it gets one (5 second limit); only then is the number handed to the background sender.
 */
class HesbaCallScreeningService : CallScreeningService() {
    override fun onScreenCall(details: Call.Details) {
        respondToCall(details, CallResponse.Builder().build())
        if (details.callDirection != Call.Details.DIRECTION_INCOMING) return
        val number = details.handle?.schemeSpecificPart?.takeIf { it.isNotBlank() } ?: return
        try {
            if (!Store(applicationContext).isPaired) return
            SendWorker.enqueue(applicationContext, number)
        } catch (e: RuntimeException) {
            // The call is already answered; a failed enqueue only loses the card.
        }
    }
}
