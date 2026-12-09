package com.nuzmtech.hesba.caller

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CallerUrlTest {
    private val token = "abcDEF0123456789_-abcDEF0123456789_-abc"

    private fun valid(raw: String?): CallerUrl.Parsed.Valid {
        val parsed = CallerUrl.parse(raw)
        assertTrue("expected valid but got $parsed", parsed is CallerUrl.Parsed.Valid)
        return parsed as CallerUrl.Parsed.Valid
    }

    private fun reason(raw: String?): CallerUrl.Reason {
        val parsed = CallerUrl.parse(raw)
        assertTrue("expected invalid", parsed is CallerUrl.Parsed.Invalid)
        return (parsed as CallerUrl.Parsed.Invalid).reason
    }

    @Test
    fun `a https hesba address is valid and gives its host`() {
        val parsed = valid("https://hesba.example.com/restaurant/calls/in/$token/")
        assertEquals("https://hesba.example.com/restaurant/calls/in/$token/", parsed.url)
        assertEquals("hesba.example.com", parsed.host)
    }

    @Test
    fun `the host never carries the token`() {
        assertTrue(!valid("https://hesba.example.com/restaurant/calls/in/$token/").host.contains(token))
    }

    @Test
    fun `spaces are trimmed and a missing trailing slash is added`() {
        val parsed = valid("  https://hesba.example.com/restaurant/calls/in/$token \n")
        assertEquals("https://hesba.example.com/restaurant/calls/in/$token/", parsed.url)
    }

    @Test
    fun `a port is kept and shown`() {
        val parsed = valid("https://hesba.example.com:8443/restaurant/calls/in/$token/")
        assertEquals("hesba.example.com:8443", parsed.host)
        assertTrue(parsed.url.startsWith("https://hesba.example.com:8443/"))
    }

    @Test
    fun `the host is lower-cased`() {
        assertEquals("hesba.example.com", valid("https://HESBA.Example.com/restaurant/calls/in/$token/").host)
    }

    @Test
    fun `plain http is only for the emulator host and localhost`() {
        assertEquals("10.0.2.2:8000", valid("http://10.0.2.2:8000/restaurant/calls/in/$token/").host)
        assertEquals("localhost:8000", valid("http://localhost:8000/restaurant/calls/in/$token/").host)
        assertEquals(CallerUrl.Reason.NEEDS_HTTPS, reason("http://hesba.example.com/restaurant/calls/in/$token/"))
        assertEquals(CallerUrl.Reason.NEEDS_HTTPS, reason("http://192.168.1.5/restaurant/calls/in/$token/"))
    }

    @Test
    fun `empty and blank input is empty`() {
        assertEquals(CallerUrl.Reason.EMPTY, reason(null))
        assertEquals(CallerUrl.Reason.EMPTY, reason(""))
        assertEquals(CallerUrl.Reason.EMPTY, reason("   "))
    }

    @Test
    fun `things that are not addresses are refused`() {
        assertEquals(CallerUrl.Reason.NOT_AN_ADDRESS, reason("hello"))
        assertEquals(CallerUrl.Reason.NOT_AN_ADDRESS, reason("ftp://hesba.example.com/restaurant/calls/in/$token/"))
        assertEquals(CallerUrl.Reason.NOT_AN_ADDRESS, reason("https://exa mple.com/x"))
        assertEquals(CallerUrl.Reason.NOT_AN_ADDRESS, reason("https:///restaurant/calls/in/$token/"))
    }

    @Test
    fun `other paths and short tokens are not a hesba line`() {
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/setup/"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/in/short/"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/in//"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/in/$token/extra/"))
    }

    @Test
    fun `a query, fragment or login in the address is refused`() {
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/in/$token/?x=1"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://hesba.example.com/restaurant/calls/in/$token/#top"))
        assertEquals(CallerUrl.Reason.NOT_A_HESBA_LINE, reason("https://user:pw@hesba.example.com/restaurant/calls/in/$token/"))
    }
}
