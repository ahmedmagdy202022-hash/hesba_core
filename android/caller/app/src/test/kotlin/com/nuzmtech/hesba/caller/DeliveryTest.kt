package com.nuzmtech.hesba.caller

import org.junit.Assert.assertEquals
import org.junit.Test

class DeliveryTest {
    @Test
    fun `the body is number equals the url-encoded phone`() {
        assertEquals("number=%2B201001234567", FormBody.encode("+201001234567"))
        assertEquals("number=01001234567", FormBody.encode("01001234567"))
    }

    @Test
    fun `spaces, ampersands and arabic digits are encoded and the number is trimmed`() {
        assertEquals("number=%2B20+100+123", FormBody.encode(" +20 100 123 "))
        assertEquals("number=1%262%3D3", FormBody.encode("1&2=3"))
        assertEquals("number=%D9%A0%D9%A1%D9%A0%D9%A0", FormBody.encode("٠١٠٠"))
    }

    @Test
    fun `the test number is a valid looking phone`() {
        assertEquals("number=%2B201000000000", FormBody.encode(DeliveryRules.TEST_NUMBER))
    }

    @Test
    fun `statuses are classified`() {
        assertEquals(Delivery.SENT, DeliveryRules.classify(200))
        assertEquals(Delivery.SENT, DeliveryRules.classify(204))
        assertEquals(Delivery.RETRY, DeliveryRules.classify(429))
        assertEquals(Delivery.RETRY, DeliveryRules.classify(503))
        assertEquals(Delivery.RETRY, DeliveryRules.classify(408))
        assertEquals(Delivery.REJECTED, DeliveryRules.classify(404))
        assertEquals(Delivery.REJECTED, DeliveryRules.classify(400))
        assertEquals(Delivery.REJECTED, DeliveryRules.classify(301))
    }

    @Test
    fun `a retry is kept only while the call is fresh and tries remain`() {
        assertEquals(Delivery.RETRY, DeliveryRules.afterTry(Delivery.RETRY, 0, 1_000))
        assertEquals(Delivery.RETRY, DeliveryRules.afterTry(Delivery.RETRY, DeliveryRules.MAX_ATTEMPTS - 2, 60_000))
        assertEquals(Delivery.GAVE_UP, DeliveryRules.afterTry(Delivery.RETRY, DeliveryRules.MAX_ATTEMPTS - 1, 60_000))
        assertEquals(Delivery.EXPIRED, DeliveryRules.afterTry(Delivery.RETRY, 0, DeliveryRules.MAX_AGE_MS + 1))
    }

    @Test
    fun `a final answer is never changed by age or attempts`() {
        assertEquals(Delivery.SENT, DeliveryRules.afterTry(Delivery.SENT, 3, 500_000))
        assertEquals(Delivery.REJECTED, DeliveryRules.afterTry(Delivery.REJECTED, 0, 0))
    }
}
