package com.studyos.android

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Test

class StudyRepositoryTest {
    @Test fun `repository reads context and confirms through API`() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"service":"available","api_version":"v1"}"""))
            server.enqueue(MockResponse().setBody("""{"course_id":4,"course_name":"电路基础","classroom_id":8,"classroom_minutes":12}"""))
            server.enqueue(MockResponse().setBody("""{"message":"课堂已结束。","entities":[],"confirmation":null,"active_context":{},"ui_actions":[],"limitations":[]}"""))
            val repository = NetworkStudyRepository(StudyApi(server.url("/").toString(), "test-token"))
            repository.status()
            assertEquals(4, repository.context().courseId)
            assertEquals("课堂已结束。", repository.confirm("one-time-token").message)
            assertEquals("Bearer test-token", server.takeRequest().getHeader("Authorization"))
            assertEquals("/api/v1/context", server.takeRequest().path)
            assertEquals("/api/v1/ai/confirm", server.takeRequest().path)
        }
    }
}
