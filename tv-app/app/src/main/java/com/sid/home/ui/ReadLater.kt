package com.sid.home.ui

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.Text
import com.sid.home.BuildConfig
import com.sid.home.ha.data
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

private const val READ_LATER = "sensor.read_later"

/** One article in sensor.read_later (the readlater service): its text and its voice are files under /local/read/. */
data class Article(val id: String, val title: String, val site: String?, val minutes: Int?, val status: String,
                   val text: String?, val audio: String?, val audioS: Int?, val error: String?)

private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull
private fun JsonObject.int(k: String) = (this[k] as? JsonPrimitive)?.doubleOrNull?.toInt()

fun articles(ctx: Ctx): List<Article> = ctx.s[READ_LATER]?.arr("items").orEmpty().mapNotNull { e ->
    val o = e as? JsonObject ?: return@mapNotNull null
    Article(o.str("id") ?: return@mapNotNull null, o.str("title") ?: "Untitled", o.str("site"), o.int("minutes"),
        o.str("status") ?: "fetching", o.str("text"), o.str("audio"), o.int("audio_s"), o.str("error"))
}

fun articleMeta(a: Article) = when (a.status) {
    "fetching" -> "Fetching…"
    "failed" -> a.error ?: "Couldn't read it"
    else -> listOfNotNull(a.site, a.minutes?.let { "$it min read" },
        if (a.audio != null) "${maxOf(1, (a.audioS ?: 0) / 60)} min to listen" else a.error ?: "recording the voice…").joinToString(" · ")
}

/** Today's Read later list: press one to open it. Only shown while there's something in it. */
@Composable
fun ReadLaterCard(ctx: Ctx, modifier: Modifier = Modifier, onOpen: (String) -> Unit) {
    val items = articles(ctx).filter { it.status != "failed" }
    HubCard(modifier) {
        CardHead("Read later", HubIcons.book) { Kicker("${items.size} saved") }
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            for (a in items.take(6)) Pressable(onClick = { if (a.status == "ready") onOpen(a.id) }, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(horizontal = 10.dp, vertical = 7.dp)) {
                    Text(a.title, style = Hub.text(11.sp, if (a.status == "ready") Hub.ink else Hub.ink2, 500), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(articleMeta(a), style = Hub.text(8.5.sp, Hub.ink3), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

/** Where each article's voice was left, on this TV: it carries on from there. */
private fun prefs(c: Context) = c.getSharedPreferences("read_later", Context.MODE_PRIVATE)

/**
 * One article, full screen and quiet: Listen (the voice from the server, played here), back and forward 30 s, Done
 * (removes it everywhere), Close. Down scrolls the text; Back closes.
 */
@Composable
fun ReaderView(ctx: Ctx, id: String, onClose: () -> Unit) {
    val a = articles(ctx).firstOrNull { it.id == id } ?: return onClose()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var paragraphs by remember { mutableStateOf<List<String>?>(null) }
    LaunchedEffect(a.text) {
        paragraphs = a.text?.let { path ->
            withContext(Dispatchers.IO) {
                runCatching {
                    val body = java.net.URL(BuildConfig.HA_URL + path).readText()
                    kotlinx.serialization.json.Json.parseToJsonElement(body).jsonObject["paragraphs"]!!.jsonArray.map { it.jsonPrimitive.content }
                }.getOrNull()
            }
        } ?: emptyList()
    }
    val player = remember { mutableStateOf<MediaPlayer?>(null) }
    var playing by remember { mutableStateOf(false) }
    var at by remember { mutableIntStateOf(prefs(context).getInt(id, 0)) }
    DisposableEffect(id) {
        onDispose {
            player.value?.let { p -> runCatching { prefs(context).edit().putInt(id, p.currentPosition / 1000).apply() }; p.release() }
            player.value = null
        }
    }
    LaunchedEffect(playing) { // the time shown, while it plays
        while (playing) { player.value?.let { at = it.currentPosition / 1000 }; delay(1000) }
    }
    fun listen() {
        val p = player.value
        if (p != null) { if (p.isPlaying) { p.pause(); playing = false } else { p.start(); playing = true }; return }
        val url = BuildConfig.HA_URL + (a.audio ?: return)
        player.value = MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            setDataSource(url)
            setOnPreparedListener { it.seekTo(at * 1000); it.start(); playing = true }
            setOnCompletionListener { playing = false; at = 0; prefs(context).edit().remove(id).apply() }
            setOnErrorListener { _, _, _ -> playing = false; ctx.toast("Couldn't play the voice"); true }
            prepareAsync()
        }
    }
    fun skip(s: Int) { player.value?.let { p -> val t = (p.currentPosition + s * 1000).coerceIn(0, p.duration); p.seekTo(t); at = t / 1000 } }
    val scroll = rememberScrollState()
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(150); runCatching { first.requestFocus() } }
    androidx.activity.compose.BackHandler { onClose() }
    Box(Modifier.fillMaxSize().background(Hub.bg.copy(alpha = .97f)).padding(horizontal = 150.dp, vertical = 34.dp)) {
        Column(Modifier.fillMaxSize()) {
            Kicker(listOfNotNull(a.site, a.minutes?.let { "$it min read" }).joinToString(" · "))
            Text(a.title, style = Hub.text(26.sp, family = Hub.serif), maxLines = 2, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 6.dp, bottom = 12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                @Composable fun button(label: String, modifier: Modifier = Modifier, onClick: () -> Unit) =
                    Pressable(onClick = onClick, modifier = modifier, shape = CircleShape, color = Color.White.copy(alpha = .06f)) {
                        Text(label, style = Hub.text(10.sp, weight = 500), modifier = Modifier.padding(horizontal = 14.dp, vertical = 7.dp))
                    }
                if (a.audio != null) {
                    button(if (playing) "Pause" else if (at > 5) "Listen · from ${at / 60}:${"%02d".format(at % 60)}" else "Listen",
                        Modifier.focusRequester(first)) { listen() }
                    if (player.value != null) { button("−30 s") { skip(-30) }; button("+30 s") { skip(30) } }
                } else Text(a.error ?: "The voice is still being recorded.", style = Hub.text(10.sp, Hub.ink3))
                Spacer(Modifier.weight(1f))
                button("Done · remove it") {
                    ctx.act.callService("script", "read_later", data("action" to "done", "id" to a.id)); onClose()
                }
                button("Close", if (a.audio == null) Modifier.focusRequester(first) else Modifier) { onClose() }
            }
            Spacer(Modifier.height(16.dp))
            // the text: focus it (down from the buttons) and up/down scroll it a few lines at a time
            Column(Modifier.weight(1f).fillMaxWidth().focusable().onPreviewKeyEvent {
                if (it.type != KeyEventType.KeyDown) return@onPreviewKeyEvent false
                val step = when (it.key) { Key.DirectionDown -> 160; Key.DirectionUp -> -160; else -> return@onPreviewKeyEvent false }
                if (step < 0 && scroll.value == 0) return@onPreviewKeyEvent false // at the top: up goes back to the buttons
                scope.launch { scroll.animateScrollBy(step.toFloat()) }
                true
            }.verticalScroll(scroll)) {
                val ps = paragraphs
                when {
                    ps == null -> Text("Fetching the text…", style = Hub.text(11.sp, Hub.ink3))
                    ps.isEmpty() -> Text("Couldn't fetch the text.", style = Hub.text(11.sp, Hub.ink3))
                    else -> for (p in ps) Text(p, style = Hub.text(13.sp, Hub.ink2).copy(lineHeight = 21.sp),
                        modifier = Modifier.widthIn(max = 640.dp).padding(bottom = 12.dp))
                }
            }
        }
    }
}
