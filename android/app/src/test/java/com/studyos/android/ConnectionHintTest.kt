package com.studyos.android

import org.junit.Assert.*
import org.junit.Test

class ConnectionHintTest {
    @Test fun connectionErrorsAreActionableAndDoNotEchoDetails() {
        val detail = "sensitive-test-value"
        val cases = listOf(
            ApiException(401, detail) to "Token",
            ApiException(404, detail) to "根地址",
            ApiException(503, detail) to "后端",
            java.net.UnknownHostException(detail) to "域名",
            java.net.ConnectException(detail) to "是否已启动",
            java.net.SocketTimeoutException(detail) to "超时",
            javax.net.ssl.SSLException(detail) to "证书"
        )
        for ((error, action) in cases) {
            val hint = connectionHint(error)
            assertTrue(hint.contains(action))
            assertFalse(hint.contains(detail))
        }
    }
}
