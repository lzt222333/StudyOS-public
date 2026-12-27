package com.studyos.android

import android.net.Uri
import android.os.Bundle
import android.graphics.BitmapFactory
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.result.PickVisualMediaRequest
import androidx.compose.foundation.clickable
import androidx.compose.foundation.Image
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.Dp
import androidx.core.content.FileProvider
import androidx.core.view.WindowCompat
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

@OptIn(ExperimentalMaterial3Api::class)
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val config = ServerConfig(this)
        val conversationStore = ConversationStore(this)
        setContent {
            val model: StudyViewModel = viewModel()
            val state by model.state.collectAsState()
            var showSettings by remember { mutableStateOf(config.server().isBlank() || config.token().isNullOrBlank()) }
            var showAttach by remember { mutableStateOf(false) }
            var server by remember { mutableStateOf(config.server()) }
            var token by remember { mutableStateOf("") }
            var input by remember { mutableStateOf("") }
            var cameraUri by remember { mutableStateOf<Uri?>(null) }
            var selectedEntity by remember { mutableStateOf<StudyEntity?>(null) }
            var editing by remember { mutableStateOf<StudyConfirmation?>(null) }
            var showHistory by remember { mutableStateOf(false) }
            var showCoursePicker by remember { mutableStateOf(false) }
            var historyQuery by remember { mutableStateOf("") }

            fun loadImage(uri: Uri) {
                val mime = contentResolver.getType(uri) ?: "image/jpeg"
                val suffix = when (mime) { "image/png" -> "png"; "image/webp" -> "webp"; else -> "jpg" }
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return
                model.addImage(StudyImage("study.$suffix", mime, bytes))
            }

            val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(4)) { uris ->
                uris.forEach { loadImage(it) }
            }
            val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { success ->
                if (success) cameraUri?.let { loadImage(it) }
            }
            LaunchedEffect(Unit) {
                withContext(Dispatchers.IO) { conversationStore.load() }?.let(model::restore)
                launch {
                    model.state.map { it.toHistory() }.distinctUntilChanged().collect { history ->
                        try {
                            withContext(Dispatchers.IO) { conversationStore.save(history) }
                        } catch (error: CancellationException) {
                            throw error
                        } catch (_: Exception) {
                            // 本地持久化失败时保留当前会话，避免中断课堂。
                        }
                    }
                }
                val saved = config.token()
                if (server.isNotBlank() && saved != null) model.connect(NetworkStudyRepository(StudyApi(server, saved)))
            }

            val dark = isSystemInDarkTheme()
            SideEffect {
                WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightStatusBars = !dark
                WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightNavigationBars = !dark
            }
            MaterialTheme(colorScheme = if (dark) darkColorScheme(
                primary = Color(0xFFBBC7D5), background = Color(0xFF11161D), surface = Color(0xFF11161D))
                else lightColorScheme(primary = Color(0xFF34475D), background = Color.White, surface = Color.White)) {
                if (showSettings) {
                    SettingsScreen(server, token, state.busy, state.error,
                        onServer = { server = it }, onToken = { token = it },
                        onConnect = {
                            if (validServerUrl(server, BuildConfig.DEBUG) && token.isNotBlank()) {
                                model.connect(NetworkStudyRepository(StudyApi(server, token))) {
                                    config.save(server, token)
                                    token = ""
                                    showSettings = false
                                }
                            }
                        }, canGoBack = state.connected, onBack = { showSettings = false })
                } else {
                    StudyHome(state, input, { input = it }, onSend = {
                        model.send(input)
                        input = ""
                    }, onAttach = { showAttach = true }, onClearPending = model::discardImages,
                        onStopVisual = model::clearImages,
                        onHistory = { historyQuery = ""; model.searchHistory(""); showHistory = true },
                        onCourse = { showCoursePicker = true },
                        onLoadOlder = model::loadOlder,
                        onConfirm = model::confirm, onEdit = { editing = it }, onSettings = { showSettings = true },
                        onRetrySummary = model::retryClassSummary, onRetrySend = model::retrySend,
                        onRetry = {
                            config.token()?.let { model.connect(NetworkStudyRepository(StudyApi(config.server(), it))) }
                        }, onEntity = { selectedEntity = it })
                }
                if (showHistory) {
                    LaunchedEffect(historyQuery) {
                        delay(250)
                        model.searchHistory(historyQuery)
                    }
                    ModalBottomSheet(onDismissRequest = { showHistory = false }) {
                        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
                            Text("对话历史", style = MaterialTheme.typography.titleLarge)
                            Spacer(Modifier.height(12.dp))
                            OutlinedButton(onClick = {
                                model.newChat(); input = ""; showHistory = false
                            }, modifier = Modifier.fillMaxWidth()) { Text("＋ 新对话") }
                            Spacer(Modifier.height(12.dp))
                            OutlinedTextField(historyQuery, { historyQuery = it },
                                label = { Text("搜索标题或消息") }, modifier = Modifier.fillMaxWidth())
                            Spacer(Modifier.height(12.dp))
                            LazyColumn(modifier = Modifier.height(420.dp)) {
                                state.conversations.groupBy { it.courseName ?: "未分类" }.forEach { (course, entries) ->
                                    item { Text(course, style = MaterialTheme.typography.titleSmall,
                                        modifier = Modifier.padding(vertical = 8.dp)) }
                                    itemsIndexed(entries) { _, conversation ->
                                        TextButton(onClick = {
                                            model.openConversation(conversation.id)
                                            showHistory = false
                                        }, modifier = Modifier.fillMaxWidth()) {
                                            Text(conversation.title, modifier = Modifier.fillMaxWidth())
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                if (showCoursePicker) {
                    ModalBottomSheet(onDismissRequest = { showCoursePicker = false }) {
                        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
                            Text("对话所属课程", style = MaterialTheme.typography.titleLarge)
                            TextButton(onClick = {
                                model.changeCourse(null); showCoursePicker = false
                            }, modifier = Modifier.fillMaxWidth()) { Text("未分类") }
                            state.courses.forEach { course ->
                                TextButton(onClick = {
                                    model.changeCourse(course.id); showCoursePicker = false
                                }, modifier = Modifier.fillMaxWidth()) { Text(course.name) }
                            }
                            Spacer(Modifier.height(24.dp))
                        }
                    }
                }
                if (showAttach) {
                    ModalBottomSheet(onDismissRequest = { showAttach = false }) {
                        TextButton(onClick = {
                            showAttach = false
                            val file = File(cacheDir, "camera/${System.currentTimeMillis()}.jpg")
                            file.parentFile?.mkdirs()
                            val uri = FileProvider.getUriForFile(this@MainActivity,
                                "$packageName.files", file)
                            cameraUri = uri
                            camera.launch(uri)
                        }, modifier = Modifier.fillMaxWidth()) { Text("拍照") }
                        TextButton(onClick = {
                            showAttach = false
                            picker.launch(PickVisualMediaRequest(
                                ActivityResultContracts.PickVisualMedia.ImageOnly))
                        }, modifier = Modifier.fillMaxWidth()) { Text("相册") }
                        Spacer(Modifier.height(24.dp))
                    }
                }
                selectedEntity?.let { entity ->
                    androidx.compose.material3.AlertDialog(onDismissRequest = { selectedEntity = null },
                        title = { Text(entity.title) }, text = { Text(entity.detail ?: entity.title) },
                        confirmButton = { TextButton(onClick = { selectedEntity = null }) { Text("关闭") } })
                }
                editing?.let { proposal ->
                    EditProposalDialog(proposal, onDismiss = { editing = null }, onSave = { fields ->
                        model.edit(proposal.id, fields)
                        editing = null
                    })
                }
            }
        }
    }
}

@Composable
private fun SettingsScreen(server: String, token: String, busy: Boolean, error: String?,
                           onServer: (String) -> Unit, onToken: (String) -> Unit,
                           onConnect: () -> Unit, canGoBack: Boolean, onBack: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text("连接 StudyOS", style = MaterialTheme.typography.headlineMedium)
        Spacer(Modifier.height(24.dp))
        OutlinedTextField(server, onServer, label = { Text("StudyOS Server 地址") },
            singleLine = true, modifier = Modifier.fillMaxWidth())
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(token, onToken, label = { Text("Access Token") },
            visualTransformation = PasswordVisualTransformation(), singleLine = true,
            modifier = Modifier.fillMaxWidth())
        if (server.isNotBlank() && !validServerUrl(server, BuildConfig.DEBUG)) {
            Text("请使用 HTTPS 地址。", color = MaterialTheme.colorScheme.error)
        }
        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Spacer(Modifier.height(20.dp))
        Button(onClick = onConnect, enabled = !busy && token.isNotBlank() &&
            validServerUrl(server, BuildConfig.DEBUG), modifier = Modifier.fillMaxWidth()) {
            Text(if (busy) "正在连接…" else "连接")
        }
        if (canGoBack) TextButton(onClick = onBack) { Text("返回") }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun StudyHome(state: StudyUiState, input: String, onInput: (String) -> Unit,
                      onSend: () -> Unit, onAttach: () -> Unit, onClearPending: () -> Unit,
                      onStopVisual: () -> Unit, onHistory: () -> Unit, onCourse: () -> Unit,
                      onLoadOlder: () -> Unit,
                      onConfirm: (String) -> Unit, onEdit: (StudyConfirmation) -> Unit, onSettings: () -> Unit,
                      onRetry: () -> Unit, onRetrySummary: () -> Unit, onRetrySend: () -> Unit,
                      onEntity: (StudyEntity) -> Unit) {
    val listState = rememberLazyListState()
    LaunchedEffect(state.scrollToBottomToken) {
        if (state.items.isNotEmpty()) listState.animateScrollToItem(state.items.lastIndex +
            if (state.hasOlderMessages) 1 else 0)
    }
    LaunchedEffect(listState.firstVisibleItemIndex, state.hasOlderMessages) {
        if (state.hasOlderMessages && listState.firstVisibleItemIndex == 0 &&
            state.items.isNotEmpty() && !state.loadingOlder) onLoadOlder()
    }
    Scaffold(topBar = { TopAppBar(title = { Text(state.conversationTitle ?: "StudyOS",
        maxLines = 1) },
        navigationIcon = { TextButton(onClick = onHistory) { Text("历史") } },
        actions = {
            if (state.conversationId != null) TextButton(onClick = onCourse) {
                Text(state.conversationCourseName ?: "未分类")
            }
            TextButton(onClick = onSettings) { Text("设置") }
        }) },
        bottomBar = {
            Column(Modifier.navigationBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp)) {
                if (state.images.isNotEmpty()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("已选 ${state.images.size} 张图片", modifier = Modifier.weight(1f))
                        TextButton(onClick = onClearPending) { Text("清除") }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        state.images.forEach { StudyThumbnail(it, 48.dp, "已选图片") }
                    }
                }
                Row(verticalAlignment = Alignment.Bottom) {
                    TextButton(onClick = onAttach, enabled = state.connected && !state.busy) { Text("＋") }
                    OutlinedTextField(value = input, onValueChange = onInput,
                        placeholder = { Text("问我任何学习问题") }, maxLines = 4,
                        modifier = Modifier.weight(1f), shape = RoundedCornerShape(24.dp))
                    TextButton(onClick = onSend, enabled = state.connected && !state.busy &&
                        (input.isNotBlank() || state.images.isNotEmpty())) {
                        Text("↑")
                    }
                }
            }
        }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal = 16.dp)) {
            if (state.context.classroomId != null) {
                Text("${state.context.courseName} · 课堂进行中 · ${state.context.minutes ?: 0} min",
                    style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.height(12.dp))
            }
            if (state.activeVisualMessageId != null) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    val count = state.items.firstOrNull { it.id == state.activeVisualMessageId }?.images?.size
                    Text(if (count != null && count > 0) "正在参考 $count 张图片" else "正在参考上一张图片",
                        modifier = Modifier.weight(1f), color = MaterialTheme.colorScheme.primary)
                    TextButton(onClick = onStopVisual) { Text("停止参考") }
                }
            }
            if (!state.connected) {
                Spacer(Modifier.height(24.dp))
                if (state.busy) Text("正在连接 StudyOS…") else {
                    Text("StudyOS Server 暂时无法连接。")
                    OutlinedButton(onClick = onRetry) { Text("重试") }
                }
            }
            LazyColumn(state = listState, modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(16.dp)) {
                if (state.hasOlderMessages) item {
                    TextButton(onClick = onLoadOlder, enabled = !state.loadingOlder) {
                        Text(if (state.loadingOlder) "正在加载…" else "加载更早消息")
                    }
                }
                itemsIndexed(state.items) { index, item ->
                    Column(Modifier.fillMaxWidth()) {
                        Text(if (item.role == "user") "你" else "StudyOS",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.primary)
                        Text(item.text, style = MaterialTheme.typography.bodyLarge)
                        if (item.images.isNotEmpty()) {
                            Row(Modifier.padding(top = 8.dp),
                                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                item.images.forEach { StudyThumbnail(it, 68.dp, "已发送图片") }
                            }
                        }
                        item.response?.entities?.forEach { entity ->
                            Card(Modifier.fillMaxWidth().padding(top = 8.dp).clickable { onEntity(entity) }) {
                                Column(Modifier.padding(16.dp)) {
                                    Text(entity.title, style = MaterialTheme.typography.titleMedium)
                                    entity.detail?.let { Text(it) }
                                }
                            }
                        }
                        item.response?.confirmation?.let { confirmation ->
                            Card(Modifier.fillMaxWidth().padding(top = 8.dp)) {
                                Column(Modifier.padding(16.dp)) {
                                    Text(confirmation.title, style = MaterialTheme.typography.titleMedium)
                                    confirmation.preview.forEach { (key, value) ->
                                        if (value.isNotBlank() && value != "null") Text("$key：$value")
                                    }
                                    if (index == state.items.lastIndex) {
                                        Spacer(Modifier.height(8.dp))
                                        Button(onClick = { onConfirm(confirmation.id) }, enabled = !state.busy) {
                                            Text(confirmationButtonText(confirmation))
                                        }
                                        if (confirmation.type == ProposalType.PROBLEM ||
                                            confirmation.type == ProposalType.MISTAKE) {
                                            TextButton(onClick = { onEdit(confirmation) }, enabled = !state.busy) {
                                                Text("编辑")
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                if (state.busy && state.connected) item {
                    Text("正在思考…", color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (state.summaryRetrySessionId != null) item {
                    OutlinedButton(onClick = onRetrySummary, enabled = !state.busy) { Text("重试生成总结") }
                }
                if (state.canRetrySend) item {
                    OutlinedButton(onClick = onRetrySend, enabled = !state.busy) { Text("重试") }
                }
                state.error?.let { message -> item { Text(message, color = MaterialTheme.colorScheme.error) } }
            }
        }
    }
}

@Composable
private fun StudyThumbnail(image: StudyImage, size: Dp, description: String) {
    val bitmap = remember(image) {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(image.bytes, 0, image.bytes.size, bounds)
        var sample = 1
        while (bounds.outWidth / sample > 256 || bounds.outHeight / sample > 256) sample *= 2
        BitmapFactory.decodeByteArray(image.bytes, 0, image.bytes.size,
            BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
    }
    if (bitmap != null) {
        Image(bitmap = bitmap, contentDescription = description,
            modifier = Modifier.size(size).clip(RoundedCornerShape(8.dp)),
            contentScale = ContentScale.Crop)
    } else {
        Text("图片", modifier = Modifier.size(size))
    }
}

internal fun confirmationButtonText(confirmation: StudyConfirmation): String =
    if (confirmation.type == ProposalType.END_CLASSROOM) "结束并总结" else "保存"

@Composable
private fun EditProposalDialog(proposal: StudyConfirmation, onDismiss: () -> Unit,
                               onSave: (Map<String, Any?>) -> Unit) {
    val preview = proposal.preview.toMap()
    val isProblem = proposal.type == ProposalType.PROBLEM
    var question by remember(proposal.id) { mutableStateOf(preview["题目"].orEmpty()) }
    var chapter by remember(proposal.id) { mutableStateOf(preview["章节"].orEmpty()) }
    var difficulty by remember(proposal.id) { mutableStateOf(preview["难度"].orEmpty()) }
    var mistakeType by remember(proposal.id) { mutableStateOf(preview["错误类型"].orEmpty()) }
    var mistakeReason by remember(proposal.id) { mutableStateOf(preview["可能原因"].orEmpty()) }
    androidx.compose.material3.AlertDialog(onDismissRequest = onDismiss,
        title = { Text("编辑${if (isProblem) "题目" else "错题"}") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (isProblem) {
                    OutlinedTextField(question, { question = it }, label = { Text("题目") })
                    OutlinedTextField(chapter, { chapter = it }, label = { Text("章节") })
                    OutlinedTextField(difficulty, { difficulty = it }, label = { Text("难度 1–5") })
                } else {
                    OutlinedTextField(mistakeType, { mistakeType = it }, label = { Text("错误类型") })
                    OutlinedTextField(mistakeReason, { mistakeReason = it }, label = { Text("可能原因") })
                }
            }
        }, confirmButton = {
            TextButton(onClick = {
                onSave(if (isProblem) mapOf("question" to question, "chapter" to chapter.ifBlank { null },
                    "difficulty" to difficulty.toInt()) else mapOf("mistake_type" to mistakeType.ifBlank { null },
                    "mistake_reason" to mistakeReason.ifBlank { null }))
            }, enabled = !isProblem || (question.isNotBlank() && difficulty.toIntOrNull() in 1..5)) {
                Text("更新预览")
            }
        }, dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } })
}
