package com.studyos.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.res.Configuration
import android.database.Cursor
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import android.text.style.TypefaceSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.inputmethod.InputMethodManager
import android.widget.*
import androidx.core.content.FileProvider
import androidx.core.widget.doAfterTextChanged
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.Executors

/**
 * Mobile v1: two destinations, course-owned local documents,
 * and the existing StudyOS conversation API. No demo responses.
 */
class MinimalActivity : Activity() {
    // Foreground work is still serialized by busy. Only the startup probe may overlap.
    private val worker = Executors.newFixedThreadPool(2)
    private var restoring = false
    private lateinit var config: ServerConfig
    private lateinit var shell: LinearLayout
    private lateinit var body: LinearLayout
    private var homeFooter: LinearLayout? = null
    private lateinit var prompt: EditText
    private var sendButton: TextView? = null
    private var page = "home"
    private var chosen: StudyCourse? = null
    private var remoteCourses = emptyList<StudyCourse>()
    private val defaults = listOf("电路基础", "概率论", "Python", "示例课程")
    private var connected = false
    private var busy = false
    private var status = ""
    private var session: Int? = null
    private var chatCourse: StudyCourse? = null
    private var messages = mutableListOf<StudyMessage>()
    private var proposal: StudyConfirmation? = null
    private val trial by lazy { packageName == "com.studyos.android.minimal.publictrial" }
    private var knownIdentity = false
    private val drafts = mutableMapOf<Pair<StudyCourse?, Int?>, QuestionDraft>()
    private fun slot(course: StudyCourse?, id: Int?) =
        if (trial && knownIdentity) config.slot(course, id) else null
    private fun draftFor(course: StudyCourse?, id: Int?) =
        drafts.getOrPut(course to (if (trial) id else null)) {
            QuestionDraft().apply {
                slot(course, id)?.let { owner ->
                    text = config.restore(owner)
                    if (course == null && id == null && text.isEmpty()) {
                        RetryText.read(config.restore(owner + "_retry"), 0)?.let { restoreHome(it) }
                    }
                }
            }
        }
    private val draft get() = if (page == "chat") draftFor(chatCourse, session) else draftFor(null, null)
    private fun currentSlot() = if (page == "chat") slot(chatCourse, session) else slot(null, null)

    private val timer = android.os.Handler(android.os.Looper.getMainLooper())
    private var pendingSave: Runnable? = null
    private fun flushText() {
        pendingSave?.let { timer.removeCallbacks(it); it.run() }
    }

    override fun onPause() {
        flushText()
        super.onPause()
    }

    private var pendingId: String? = null
    private var pendingQuestion: String? = null
    private var pendingImages = emptyList<StudyImage>()
    private var fileCourse: StudyCourse? = null
    private var importing: StudyCourse? = null
    private val prefs by lazy { getSharedPreferences("minimal_v1", MODE_PRIVATE) }
    private val dark get() = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES
    private val bg get() = if (dark) 0xff18181b.toInt() else 0xfffafafa.toInt()
    private val paper get() = if (dark) 0xff252529.toInt() else Color.WHITE
    private val lightFg = 0xff202024.toInt()
    private val lightMuted = 0xff71717a.toInt()
    private val fg get() = if (dark) 0xfff4f4f5.toInt() else lightFg
    private val muted get() = if (dark) 0xffa1a1aa.toInt() else lightMuted
    private val line get() = if (dark) 0xff3a3a40.toInt() else 0xffe4e4e7.toInt()

    // Only the local Binder handle enters saved state. No Activity, Views, image
    // bytes or draft text are serialized. After process death the cast fails.
    private class PickerReturn(
        val server: String, val token: String?, val connected: Boolean,
        val courses: List<StudyCourse>, val page: String, val chosen: StudyCourse?,
        val course: StudyCourse?, val session: Int?, val messages: List<StudyMessage>,
        val proposal: StudyConfirmation?, val drafts: Map<Pair<StudyCourse?, Int?>, QuestionDraft>
    ) : android.os.Binder()

    private var pickingImage = false

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        if (pickingImage) {
            outState.putBinder("imagePicker", PickerReturn(
                config.server(), config.token(), connected, remoteCourses, page, chosen,
                chatCourse, session, messages.toList(), proposal, drafts.toMap()
            ))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        config = ServerConfig(this)
        val server = config.server()
        val token = config.token()
        knownIdentity = !token.isNullOrBlank()
        val picker = savedInstanceState?.getBinder("imagePicker") as? PickerReturn
        if (picker != null && picker.server == server && picker.token == token) {
            pickingImage = true
            connected = picker.connected
            remoteCourses = picker.courses
            page = picker.page
            chosen = picker.chosen
            chatCourse = picker.course
            session = picker.session
            messages = picker.messages.toMutableList()
            proposal = picker.proposal
            drafts.putAll(picker.drafts)
        }
        if (!connected && server.isNotBlank() && !token.isNullOrBlank()) {
            restoring = true
            worker.submit {
                val result = runCatching { fetchCourses(server, token) }
                runOnUiThread {
                    // A manual connection supersedes this read-only probe, even if it failed.
                    if (!restoring || isDestroyed || isFinishing) return@runOnUiThread
                    restoring = false
                    captureDraft()
                    result.onSuccess { useCourses(it) }
                        .onFailure { status = connectionHint(it) }
                    // Keep the active home editor, including its selection and IME connection.
                    if (!busy) homeFooter?.let { updateSendState(); renderHomeFooter(it) } ?: render()
                }
            }
        }
        render()
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density + .5f).toInt()
    private fun box(horizontal: Boolean = false) = LinearLayout(this).apply {
        orientation = if (horizontal) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        if (horizontal) gravity = Gravity.CENTER_VERTICAL
    }
    private fun shape(color: Int, radius: Int = 14, stroke: Boolean = false) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat()
        if (stroke) setStroke(dp(1), line)
    }
    private fun text(s: String, size: Int = 15, color: Int = fg, bold: Boolean = false) = TextView(this).apply {
        this.text = s; textSize = size.toFloat(); setTextColor(color)
        if (bold) setTypeface(null, Typeface.BOLD)
        setLineSpacing(dp(3).toFloat(), 1f)
    }
    private fun button(s: String, primary: Boolean = false, action: () -> Unit) = TextView(this).apply {
        text = s; textSize = 14f; gravity = Gravity.CENTER
        setPadding(dp(13), dp(12), dp(13), dp(12))
        minHeight = dp(48); setTextColor(if (primary) bg else fg)
        background = shape(if (primary) fg else Color.TRANSPARENT, 12)
        isClickable = true; isFocusable = true; setOnClickListener { action() }
        contentDescription = s
    }
    private fun LinearLayout.space(n: Int) = addView(View(this@MinimalActivity), LinearLayout.LayoutParams(1, dp(n)))
    private fun LinearLayout.rule() = addView(View(this@MinimalActivity).apply { setBackgroundColor(line) },
        LinearLayout.LayoutParams(-1, dp(1)))
    private fun LinearLayout.title(s: String) { addView(text(s, 28, fg, true)); space(18) }
    private fun LinearLayout.weighted(v: View) = addView(v, LinearLayout.LayoutParams(0, -2, 1f))
    private fun LinearLayout.card(): LinearLayout = box().also {
        it.background = shape(paper, 16, true); it.setPadding(dp(14), dp(12), dp(14), dp(12))
        addView(it, LinearLayout.LayoutParams(-1, -2))
    }
    private fun toast(s: String) = Toast.makeText(this, s, Toast.LENGTH_LONG).show()
    private fun courseList() = if (remoteCourses.isNotEmpty()) remoteCourses else defaults.mapIndexed { i, n -> StudyCourse(-i-1, n) }
    private fun lastCourse() = courseList().firstOrNull { it.name == prefs.getString("last_course", "") }
    private fun rememberCourse(c: StudyCourse) { prefs.edit().putString("last_course", c.name).apply() }
    private fun select(c: StudyCourse) { chosen = c; rememberCourse(c); go("course") }
    private fun captureDraft() {
        flushText()
        if ((page == "home" || page == "chat") && ::prompt.isInitialized) draft.text = prompt.text.toString()
    }
    private fun go(p: String) {
        if (busy) return
        if (pendingId != null && p != "chat") { toast("请先重试当前消息"); return }
        captureDraft()
        page = p; render()
    }

    private fun render() {
        if (isFinishing || isDestroyed) return
        window.statusBarColor = bg; window.navigationBarColor = bg
        window.decorView.systemUiVisibility = if (dark) 0 else
            View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        shell = box().apply { setBackgroundColor(bg) }
        shell.setOnApplyWindowInsetsListener { v, insets ->
            @Suppress("DEPRECATION")
            v.setPadding(0, insets.systemWindowInsetTop, 0, insets.systemWindowInsetBottom)
            insets
        }
        val header = box(true).apply { setPadding(dp(12), dp(4), dp(12), dp(4)) }
        val label = when(page) { "course" -> "‹  课程"; "chat" -> "‹  返回"; else -> "学习" }
        header.addView(button(label) {
            go(if (page == "course") "courses" else if (page == "chat" && chatCourse != null) "course" else "home")
        }.actionState(when (page) {
            "course" -> "返回课程列表"
            "chat" -> if (chatCourse == null) "返回首页" else "返回课程详情"
            "courses" -> "返回首页"
            else -> label
        }, !busy && pendingId == null))
        // A plain View with WRAP_CONTENT height can fill the header's entire height.
        header.addView(View(this), LinearLayout.LayoutParams(0, 0, 1f))
        header.addView(button("设置") { settings() }.actionState("设置", !busy && pendingId == null))
        shell.addView(header)
        homeFooter = null
        sendButton = null
        body = box().apply { setPadding(dp(22), dp(12), dp(22), dp(16)) }
        val scroll = ScrollView(this).apply { isFillViewport = true; addView(body) }
        shell.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        val nav = box(true).apply { ruleNav(this) }
        shell.rule(); shell.addView(nav)
        setContentView(shell)
        shell.requestApplyInsets()
        when(page) {
            "courses" -> renderCourses()
            "course" -> renderCourse()
            "chat" -> {
                renderChat()
                if (pendingId == null && chatCourse != null) {
                    // Resize normally brings just the caret into view. Reveal the attachment
                    // and send controls too, but never push the caret out for a tall draft.
                    val editor = prompt.parent as View
                    scroll.addOnLayoutChangeListener { _, _, top, _, bottom, _, oldTop, _, oldBottom ->
                        if (bottom - top < oldBottom - oldTop && editor.hasFocus()) {
                            scroll.post {
                                if (editor.hasFocus() && editor.height <= scroll.height) {
                                    editor.requestRectangleOnScreen(android.graphics.Rect(0, 0, editor.width, editor.height), true)
                                }
                            }
                        }
                    }
                }
                scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
            }
            else -> renderHome()
        }
    }
    private fun TextView.actionState(label: String, available: Boolean) = apply {
        contentDescription = label
        isEnabled = available
        isFocusable = available
        alpha = if (available) 1f else 0.5f
    }

    private fun ruleNav(nav: LinearLayout) {
        val available = !busy && pendingId == null
        nav.weighted(button("⌂  首页") { go("home") }.actionState("首页", available))
        nav.weighted(button("▤  课程") { go("courses") }.actionState("课程", available))
    }
    private fun renderHome() {
        body.gravity = Gravity.CENTER_VERTICAL
        body.addView(text("今天想学什么？", 29, fg, true).apply { gravity = Gravity.CENTER })
        body.space(26)
        composer(body, true)
        body.space(22)
        val footer = box()
        body.addView(footer)
        homeFooter = footer
        renderHomeFooter(footer)
    }
    private fun renderHomeFooter(footer: LinearLayout) {
        footer.removeAllViews()
        if (connected && !busy && homeFollow() != null) {
            footer.addView(button("继续上次对话") { resumeHomeFollow() })
        }
        lastCourse()?.let { c -> footer.addView(button("继续学习 · " + c.name + "  ›") { startCourseChat(c) }) }
        if (busy || restoring || status.isNotBlank()) footer.addView(text(if (busy || restoring) "正在连接…" else status, 12, muted))
    }
    private fun renderCourses() {
        body.title("我的课程")
        if (!connected && config.server().isNotBlank()) {
            val hint = if (restoring) "正在连接，可先查看预置课程的本机资料。"
                else "当前仅显示预置课程。其他课程的本机资料仍保留，请在设置中重连原服务器后查看。"
            body.addView(text(hint, 14, muted))
            body.space(12)
        }
        courseList().forEach { c ->
            val row = box(true)
            row.weighted(button(c.name) { select(c) }.apply { gravity = Gravity.CENTER_VERTICAL or Gravity.START }); row.addView(button("›") { select(c) })
            body.addView(row); body.rule()
        }
    }
    private fun renderCourse() {
        val c = chosen ?: run { page = "courses"; render(); return }
        body.title(c.name)
        if (busy || importing?.name == c.name) body.addView(text("正在加载…", 13, muted))
        body.addView(button("继续学习", true) { startCourseChat(c) })
        body.space(22)
        val row = box(true); row.weighted(text("课程资料", 18, fg, true))
        row.addView(button("＋ 添加") { chooseDocument(c) }); body.addView(row)
        val files = directory(c).listFiles()?.filter { it.isFile }?.sortedByDescending { it.lastModified() }.orEmpty()
        if (files.isEmpty()) body.addView(text("还没有资料", 13, muted))
        files.forEach { f ->
            val name = f.name.substringAfter("__", f.name)
            val item = box(true)
            item.weighted(button(name + "  ›") { openFile(f) }.apply {
                gravity = Gravity.CENTER_VERTICAL or Gravity.START
                maxLines = 2
                ellipsize = android.text.TextUtils.TruncateAt.END
            })
            if (QuestionDraft.mime(f) != null) {
                item.addView(button("提问") { startCourseChat(c, f) }.apply {
                    contentDescription = "用$name 提问"
                })
            }
            body.addView(item); body.rule()
        }
        body.space(8)
        body.addView(text("资料保存在本机。选图提问后，点发送才会上传图片。", 12, muted))
    }
    private fun composer(parent: LinearLayout, home: Boolean) {
        val panel = parent.card()
        prompt = EditText(this).apply {
            setText(draft.text); setSelection(text.length)
            isEnabled = !busy && pendingId == null
            hint = "告诉我你想学什么…"; textSize = 15f
            setTextColor(fg); setHintTextColor(muted); background = null
            minHeight = dp(48); maxLines = 5
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
            setPadding(dp(4), dp(6), dp(4), dp(6))
        }
        panel.addView(prompt)
        draft.images.forEachIndexed { index, image ->
            val row = box(true)
            row.weighted(text(image.filename, 13, muted).apply {
                maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            })
            row.addView(button("移除") {
                if (!busy && pendingId == null) { captureDraft(); draft.remove(index); render() }
            }.actionState("移除 " + image.filename, !busy && pendingId == null))
            panel.addView(row)
        }
        val tools = box(true)
        tools.addView(button("＋") { captureDraft(); chooseImage() }.actionState("添加图片", !busy && pendingId == null))
        tools.addView(View(this), LinearLayout.LayoutParams(0, 0, 1f))
        val submit = button("↑", true) {
            if (!busy) {
                captureDraft()
                if (pendingId != null) { toast("请先重试上一条消息"); return@button }
                if (!connected) { settings(); return@button }
                if (draft.text.isBlank() && draft.images.isEmpty()) return@button
                if (home) { chatCourse = null; session = null; messages.clear(); proposal = null }
                send(draft.text.ifBlank { "请讲解图片中的内容。" }, false)
            }
        }
        tools.addView(submit)
        sendButton = submit
        updateSendState()
        val editor = prompt
        val owner = currentSlot()
        val model = draft
        prompt.doAfterTextChanged {
            if (editor !== prompt) return@doAfterTextChanged
            updateSendState()
            if (home && owner != null && model.detachHomeRetry()) {
                config.persist(owner + "_retry", "")
            }
            if (trial) model.text = editor.text.toString()
            if (owner != null) {
                pendingSave?.let { timer.removeCallbacks(it) }
                val save = Runnable {
                    pendingSave = null
                    config.persist(owner, model.text)
                }
                pendingSave = save
                if (model.text.isBlank()) save.run() else timer.postDelayed(save, 300)
            }
        }
        panel.addView(tools)
    }

    private fun updateSendState() {
        // Before connection the arrow opens settings, even for an empty draft.
        val available = !busy && pendingId == null &&
            (!connected || prompt.text.isNotBlank() || draft.images.isNotEmpty())
        sendButton?.actionState(if (connected) "发送问题" else "连接服务器", available)
    }
    private fun formattedAnswer(source: String) = SpannableStringBuilder().apply {
        for (part in answerParts(source)) {
            val start = length
            append(part.text)
            if (start == length) continue
            val flags = Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
            if (part.bold) setSpan(StyleSpan(Typeface.BOLD), start, length, flags)
            if (part.heading) setSpan(RelativeSizeSpan(1.12f), start, length, flags)
            if (part.code) setSpan(TypefaceSpan("monospace"), start, length, flags)
        }
    }

    private fun renderChat() {
        body.addView(text(chatCourse?.name ?: "学习对话", 22, fg, true))
        body.space(12)
        messages.forEach { m ->
            val panel = body.card()
            panel.addView(text(if (m.role == "user") "你" else "StudyOS", 12, muted, true))
            panel.space(6)
            panel.addView(text(m.content.ifBlank { "图片" }, 16).apply {
                if (m.role == "assistant" && m.content.isNotBlank()) text = formattedAnswer(m.content)
                setTextIsSelectable(true)
            })
            if (m.images.isNotEmpty()) panel.addView(text("图片附件 · " + m.images.size, 12, muted))
            body.space(10)
        }
        if (pendingId == null) proposal?.let { p ->
            val panel = body.card()
            panel.addView(text(p.title, 16, fg, true))
            p.preview.forEach { panel.addView(text(it.first + "：" + it.second, 13, muted)) }
            panel.addView(button("确认", true) { confirm(p) }); body.space(10)
        }
        if (busy) body.addView(text("正在处理…", 13, muted))
        if (status.isNotBlank()) body.addView(text(status, 13, muted))
        if (pendingId != null && !busy) {
            body.addView(button("重试上一条消息") { pendingQuestion?.let { send(it, true) } })
            body.addView(button("放弃重试") { forgetRetry(); pendingId = null; pendingQuestion = null; pendingImages = emptyList(); draft.clear(); status = if (chatCourse == null) "已放弃重试。" else "如服务器已收到消息，可从课程中重新打开对话。"; render() })
        }
        body.space(10)
        if (pendingId == null) composer(body, false)
    }
    private fun chooseImage() {
        pickingImage = true
        startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            type = "image/*"; addCategory(Intent.CATEGORY_OPENABLE)
        }, 41)
    }
    private fun chooseDocument(c: StudyCourse) {
        if (busy) return
        importing?.let { toast("正在导入资料到 " + it.name + "，请稍后再添加"); return }
        fileCourse = c
        startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            type = "*/*"; addCategory(Intent.CATEGORY_OPENABLE)
        }, 42)
    }
    private fun directory(c: StudyCourse): File {
        val key = java.security.MessageDigest.getInstance("SHA-256")
            .digest(c.name.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it.toInt() and 255) }
        return CourseFiles.open(File(filesDir, "minimal/" + key))
    }
    private fun safeName(uri: Uri): String {
        val raw = contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "文件"
        return raw.replace(Regex("[/\\\\\\p{Cntrl}]"), "_").take(120).ifBlank { "文件" }
    }
    private class ShortDocument : IOException()

    // SIZE is optional. Do not turn absent, unsupported or placeholder metadata into a limit.
    private fun reportedSize(uri: Uri): Long? = try {
        contentResolver.query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { row ->
            val column = row.getColumnIndex(OpenableColumns.SIZE)
            if (column >= 0 && row.moveToFirst() && row.getType(column) == Cursor.FIELD_TYPE_INTEGER)
                row.getLong(column).takeIf { it > 0 }
            else null
        }
    } catch (_: RuntimeException) { null }

    private fun copyLimited(
        uri: Uri, dest: File, limit: Long,
        onOverflow: () -> Nothing = { throw IOException("文件超过大小限制") }
    ) {
        try {
            val input = contentResolver.openInputStream(uri) ?: throw IOException("无法读取文件")
            input.use { source -> dest.outputStream().use { target ->
                val buffer = ByteArray(8192); var total = 0L
                while (true) {
                    val n = source.read(buffer); if (n < 0) break
                    total += n; if (total > limit) onOverflow()
                    target.write(buffer, 0, n)
                }
            } }
        } catch (e: Exception) { dest.delete(); throw e }
    }
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 41) {
            if (!pickingImage) {
                if (resultCode == RESULT_OK) toast("选图上下文已失效，请回原对话重新选择图片")
                return
            }
            pickingImage = false
        }
        if (resultCode != RESULT_OK) return
        val uri = data?.data ?: return
        when(requestCode) {
            41 -> {
                if (draft.images.size >= QuestionDraft.MAX_IMAGES) { toast("一次最多四张图片"); return }
                val mime = contentResolver.getType(uri) ?: ""
                if (mime !in listOf("image/jpeg", "image/png", "image/webp")) { toast("请选择 JPG、PNG 或 WebP 图片"); return }
                work({
                    val temp = File.createTempFile("attach", ".tmp", cacheDir)
                    try {
                        copyLimited(uri, temp, QuestionDraft.MAX_BYTES.toLong()) {
                            throw DraftError("每张提问图片最多 5 MiB，请缩小图片或换一张再试")
                        }
                        StudyImage(safeName(uri), mime, temp.readBytes())
                    } finally { temp.delete() }
                }) { img ->
                    try { draft.add(img) } catch (e: DraftError) { toast(e.message.orEmpty()) }
                    render()
                }
            }
            42 -> {
                val c = fileCourse ?: return
                fileCourse = null
                importDocument(c, uri)
            }
        }
    }
    // Serialize imports only. Navigation and other foreground work keep their own state.
    private fun importDocument(course: StudyCourse, uri: Uri) {
        importing = course
        render()
        worker.submit {
            val notice = try {
                CourseFiles.save(directory(course), safeName(uri)) { temp ->
                    val expected = reportedSize(uri)
                    copyLimited(uri, temp, 100L * 1024 * 1024)
                    // Recheck a short read in case the provider updated its size during download.
                    if (expected != null && temp.length() < expected && reportedSize(uri) == expected) {
                        throw ShortDocument()
                    }
                }
                "资料已保存到 " + course.name
            } catch (_: ShortDocument) {
                "读取的资料比来源标注的短，请确认文件已下载完整后重试"
            } catch (_: Exception) {
                "操作失败，请检查连接或文件后重试"
            }
            runOnUiThread {
                if (isDestroyed || isFinishing) return@runOnUiThread
                importing = null
                toast(notice)
                if (page == "course" && chosen?.name == course.name) render()
            }
        }
    }
    private fun openFile(f: File) {
        try {
            val uri = FileProvider.getUriForFile(this, packageName + ".files", f)
            val ext = f.extension.lowercase()
            val type = android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "*/*"
            startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (_: Exception) { toast("手机上没有适合打开此文件的应用") }
    }
    override fun onDestroy() { worker.shutdownNow(); super.onDestroy() }
    @Deprecated("Legacy back navigation")
    override fun onBackPressed() {
        if (busy) return
        if (pendingId != null) { toast("请先重试当前消息"); return }
        if (page == "course") go("courses")
        else if (page == "chat" && chatCourse != null) go("course")
        else if (page != "home") go("home") else super.onBackPressed()
    }
    private fun api() = StudyApi(config.server(), config.token() ?: throw IOException("请先连接服务器"))
    private fun <T> work(task: () -> T, failed: ((Exception) -> Unit)? = null, done: (T) -> Unit) {
        if (busy) return
        busy = true; status = ""
        render()
        worker.submit {
            try {
                val value = task()
                runOnUiThread { if (!isDestroyed && !isFinishing) { busy = false; done(value) } }
            } catch (e: Exception) {
                runOnUiThread { if (!isDestroyed && !isFinishing) {
                    busy = false
                    if (failed != null) {
                        failed(e)
                        return@runOnUiThread
                    }
                    status = when (e) {
                        is DraftError -> e.message.orEmpty()
                        is ApiException -> if (e.status == 401) "认证失败，请在设置中核对地址并重新填写访问 Token。" else "服务器请求失败（" + e.status + "）"
                        else -> if (pendingId != null && e is IOException) {
                            "未收到服务器确认。请保留当前页面，连接恢复后点「重试上一条消息」。"
                        } else "操作失败，请检查连接或文件后重试"
                    }
                    toast(status); render()
                } }
            }
        }
    }
    private fun settings(afterConnect: (() -> Unit)? = null) {
        val fields = box().apply { setPadding(dp(20), dp(8), dp(20), dp(8)) }
        val server = EditText(this).apply { hint = "StudyOS HTTPS 地址"; setText(config.server()); inputType = 17 }
        val token = EditText(this).apply { hint = "访问 Token（原地址可留空）"; inputType = 129 }
        // A retry may still have a typed credential. Never carry it to a changed address.
        server.doAfterTextChanged { if (token.text.isNotEmpty()) token.text.clear() }
        fields.addView(server); fields.addView(token)
        // The platform AlertDialog inherits Theme.Material.Light in both system modes.
        val guidance = text("连接已有 StudyOS 后端，首次需要填写地址及 Token。", 12, lightMuted)
        fields.addView(guidance)
        val dialog = AlertDialog.Builder(this).setTitle("连接 StudyOS").setView(fields)
            .setNegativeButton("取消", null).setPositiveButton("连接", null).create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val s = server.text.toString().trim().trimEnd('/')
                val t = connectionToken(s, token.text.toString(), config.server()) { config.token() }
                if (!validServerUrl(s, BuildConfig.DEBUG)) {
                    guidance.text = "请填写 HTTPS 根地址，不要附加路径或参数。"
                    guidance.setTextColor(lightFg)
                    server.requestFocus()
                    return@setOnClickListener
                }
                if (t.isBlank()) {
                    guidance.text = "首次连接或更换地址时请填写访问 Token"
                    guidance.setTextColor(lightFg)
                    token.requestFocus()
                    return@setOnClickListener
                }
                captureDraft()
                dialog.dismiss()
                connect(s, t, afterConnect, onFailure = { error ->
                    guidance.text = connectionHint(error)
                    guidance.setTextColor(lightFg)
                    dialog.show()
                    if (error is ApiException && error.status == 401) token.requestFocus()
                })
            }
        }
        dialog.show()
    }
    private fun fetchCourses(server: String, token: String): List<StudyCourse> {
        val api = StudyApi(server, token)
        api.status()
        return api.courses()
    }

    private fun useCourses(courses: List<StudyCourse>) {
        connected = true; remoteCourses = courses
        chosen = chosen?.let { c -> courses.firstOrNull { it.name == c.name } ?: c }
    }

    private fun connect(s: String, t: String, afterConnect: (() -> Unit)? = null,
                        onFailure: ((Exception) -> Unit)? = null) {
        if (busy) return
        restoring = false
        // A saved identity owns drafts even before startup restore finishes.
        val previousServer = config.server()
        val switching = previousServer.isNotBlank() && (previousServer != s || config.token() != t)
        work({
            val courses = fetchCourses(s, t)
            config.save(s, t, trial && (switching || previousServer.isBlank())); courses
        }, failed = { error ->
            status = connectionHint(error)
            render()
            onFailure?.invoke(error) ?: toast(status)
        }) { courses ->
            knownIdentity = true
            if (switching) {
                drafts.clear(); messages.clear(); session = null; proposal = null
                chatCourse = null; chosen = null; page = "home"
            }
            useCourses(courses)
            status = ""; render()
            afterConnect?.invoke()
        }
    }
    private fun startCourseChat(c: StudyCourse, picture: File? = null) {
        if (busy) return
        if (pendingId != null) { toast("请先在当前对话重试上一条消息"); page = "chat"; render(); return }
        captureDraft()
        if (!connected) { settings { startCourseChat(c, picture) }; return }
        val mapped = remoteCourses.firstOrNull { it.id == c.id && it.name == c.name }
            ?: remoteCourses.singleOrNull { it.name == c.name }
        if (mapped == null) { toast("请先在服务器确认同名课程"); return }
        // Keep the current screen and draft intact until both the image and history are ready.
        work({
            val image = picture?.let { file ->
                QuestionDraft.readPicture(file) { bytes ->
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                    bounds.outMimeType.takeIf { bounds.outWidth > 0 && bounds.outHeight > 0 }
                }
            }
            val api = api()
            val recent = api.conversations().firstOrNull { it.courseId == mapped.id }
            val history = recent?.let { api.messages(it.id).messages }.orEmpty()
            Triple(recent?.id, history, image)
        }) { (id, history, image) ->
            // A newly created remote session supersedes an uncertain first turn.
            if (id != null) slot(mapped, null)?.let { config.persist(it + "_retry", "") }
            val saved = slot(mapped, id)?.let { owner ->
                val key = owner + "_retry"
                val record = config.restore(key)
                val retry = RetryText.read(record, history.lastOrNull()?.id ?: 0)
                if (record.isNotEmpty() && retry == null) config.persist(key, "")
                retry
            }
            if (saved != null) {
                pendingQuestion = saved.question
                pendingId = saved.client
                pendingImages = emptyList()
                status = "上次发送未确认，可手动重试。"
                messages = history.toMutableList()
                messages.add(StudyMessage(0, "user", saved.question, emptyList()))
                rememberCourse(mapped); chosen = mapped; chatCourse = mapped
                session = id; proposal = null; page = "chat"
                render()
                if (image != null) toast("请先处理上次提问，再添加图片")
                return@work
            }
            if (image != null) {
                try { draftFor(mapped, id).add(image) } catch (e: DraftError) { toast(e.message.orEmpty()); render(); return@work }
            }
            rememberCourse(mapped); chosen = mapped; chatCourse = mapped
            session = id; messages = history.toMutableList(); proposal = null
            page = "chat"; render()
        }
    }
    private fun followKey() = slot(null, null)?.plus("_follow")
    private fun homeFollow() = followKey()?.let { HomeFollow.read(config.restore(it)) }

    private fun resumeHomeFollow() {
        val saved = homeFollow() ?: return
        captureDraft()
        work({
            val api = api()
            val chat = api.conversation(saved.session)
            val history = if (chat.id == saved.session && chat.courseId == null)
                api.messages(saved.session).messages else emptyList()
            saved.check(chat, history) to history
        }) { (state, history) ->
            if (saved != homeFollow()) return@work
            if (state == HomeFollow.State.MISMATCH) {
                render()
                AlertDialog.Builder(this).setMessage("无法核对原对话，未发送追问。")
                    .setNegativeButton("保留", null)
                    .setPositiveButton("放弃重试") { _, _ ->
                        if (saved == homeFollow()) followKey()?.let { config.persist(it, "") }
                        render()
                    }.show()
                return@work
            }
            chatCourse = null; session = saved.session; proposal = null
            messages = history.toMutableList()
            page = "chat"
            if (state == HomeFollow.State.ANSWERED) {
                followKey()?.let { config.persist(it, "") }
            } else {
                pendingQuestion = saved.retry.question
                pendingId = saved.retry.client
                pendingImages = emptyList()
                if (state == HomeFollow.State.UNSENT)
                    messages.add(StudyMessage(0, "user", saved.retry.question))
                status = "上次发送未确认，可手动重试。"
            }
            render()
        }
    }

    private fun forgetRetry() {
        if (chatCourse == null && session != null && homeFollow()?.retry?.client == pendingId)
            followKey()?.let { config.persist(it, "") }
        currentSlot()?.let { config.persist(it + "_retry", "") }
    }

    private fun send(question: String, retry: Boolean) {
        if (busy) return
        // Only the unchanged, manually submitted home first turn reuses its UUID.
        val recovered = if (page == "home") draft.homeClient() else null
        val client = if (retry) pendingId ?: return else recovered ?: UUID.randomUUID().toString()
        val imgs = if (retry) pendingImages else draft.images.toList()
        val previousSession = session; val course = chatCourse?.id
        flushText()
        if (!retry) currentSlot()?.let { owner ->
            if ((course != null || page == "home") && imgs.isEmpty()) {
                val record = RetryText(client, question, messages.lastOrNull()?.id ?: 0)
                config.persist(owner + "_retry", record.encode(), replace = owner)
            } else {
                config.persist(owner, "")
                if (page == "home") config.persist(owner + "_retry", "")
            }
        }
        if (!retry && course == null && previousSession != null && imgs.isEmpty()) {
            val anchor = messages.lastOrNull()
            if (anchor != null && anchor.role == "assistant" && anchor.id > 0 && homeFollow() == null) {
                followKey()?.let { key ->
                    config.persist(key, HomeFollow(previousSession, RetryText(client, question, anchor.id)).encode())
                }
            }
        }
        if (!retry) messages.add(StudyMessage(0, "user", question, imgs))
        pendingId = client; pendingQuestion = question; pendingImages = imgs; draft.clear(); page = "chat"
        (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(shell.windowToken, 0)
        work({ api().turn(question, imgs, previousSession, client, course, null) }) { response ->
            forgetRetry()
            session = response.conversationId ?: session
            messages.add(StudyMessage(response.assistantMessageId ?: 0, "assistant", response.message))
            proposal = response.confirmation; pendingId = null; pendingQuestion = null; pendingImages = emptyList()
            status = ""; render()
        }
    }
    private fun confirm(p: StudyConfirmation) {
        val id = session
        captureDraft()
        work({ api().confirm(p.id, id) }) { result ->
            messages.add(StudyMessage(result.assistantMessageId ?: 0, "assistant", result.message))
            proposal = result.confirmation; render()
        }
    }
}

/** Never send a saved credential to a different server. */
internal fun connectionToken(server: String, input: String, savedServer: String, saved: () -> String?): String {
    val entered = input.trim()
    if (entered.isNotEmpty()) return entered
    return if (server.isNotBlank() && server == savedServer) saved().orEmpty() else ""
}

// Use only categories and HTTP status. Server bodies and exception details may be sensitive.
internal fun connectionHint(error: Throwable): String = when (error) {
    is ApiException -> when (error.status) {
        401 -> "认证失败，请核对该服务器的访问 Token 后重试。"
        404 -> "未找到 StudyOS 接口，请核对服务器根地址。"
        in 500..599 -> "服务暂不可用，请检查后端状态后重试。"
        else -> "连接失败（HTTP ${error.status}），请核对服务器地址和访问权限。"
    }
    is java.net.UnknownHostException -> "无法解析服务器地址，请检查域名和网络。"
    is javax.net.ssl.SSLException -> "无法建立安全连接，请核对 HTTPS 地址和服务器证书。"
    is java.net.ConnectException -> "无法连接，请核对地址、网络及后端是否已启动。"
    is java.net.SocketTimeoutException -> "连接超时，请检查网络和后端状态后重试。"
    else -> "连接未完成，请检查 StudyOS 服务后重试。"
}
