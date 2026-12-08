package com.nuzmtech.hesba.caller

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Sends one call's number in the background: needs a network, backs off, and gives up after about two minutes. */
class SendWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val number = inputData.getString(KEY_NUMBER) ?: return Result.failure()
        val queuedAt = inputData.getLong(KEY_AT, 0L)
        val store = Store(applicationContext)
        val address = store.url ?: return Result.failure()
        val age = System.currentTimeMillis() - queuedAt
        if (age > DeliveryRules.MAX_AGE_MS) {
            store.recordResult(Delivery.EXPIRED)
            return Result.failure()
        }
        val outcome = DeliveryRules.afterTry(Sender.post(address, number), runAttemptCount, age)
        if (outcome == Delivery.RETRY) return Result.retry()
        store.recordResult(outcome)
        return if (outcome == Delivery.SENT) Result.success() else Result.failure()
    }

    companion object {
        private const val KEY_NUMBER = "number"
        private const val KEY_AT = "at"

        fun enqueue(context: Context, number: String) {
            val request = OneTimeWorkRequestBuilder<SendWorker>()
                .setInputData(Data.Builder().putString(KEY_NUMBER, number).putLong(KEY_AT, System.currentTimeMillis()).build())
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context.applicationContext).enqueue(request)
        }
    }
}
