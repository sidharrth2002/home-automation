package com.sid.home

import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.MediaPlayer
import com.sid.home.ha.HomeState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.launch

/**
 * The house's voice on the TV ("Welcome home, Sid"), played by the TV app itself rather than cast to the TV: a cast
 * brought up Google's "Default Media Receiver" screen. The server's announce service puts Piper's reading in
 * sensor.tv_say {path, at, open_hub} (a new state each time); this plays it, first bringing the Hub to the front when
 * the TV was idle or just woke (never over a film). Runs in HomeButtonService's process, beside SleepConductor.
 */
object TvVoice {
    private const val SAY = "sensor.tv_say"
    private const val FRESH_S = 90 // older than this (the TV slept through it, or it's from before a restart): not said
    private const val HUB_FIRST_MS = 1_200L // the Hub comes up, then the voice

    data class Line(val id: String, val path: String, val at: Double, val openHub: Boolean)

    /** Whether a line should still be said: new to us, and recent. */
    fun due(line: Line, lastSaid: String?, nowS: Double) = line.id != lastSaid && nowS - line.at in -30.0..FRESH_S.toDouble()

    fun watch(c: Context, home: HomeState, scope: CoroutineScope) {
        val prefs = c.getSharedPreferences("tv_voice", Context.MODE_PRIVATE)
        scope.launch {
            home.entities.mapNotNull { it[SAY] }.distinctUntilChanged { a, b -> a.state == b.state }.collect { e ->
                val line = Line(e.state, e.str("path") ?: return@collect, e.num("at") ?: 0.0, e.bool("open_hub") == true)
                if (!due(line, prefs.getString("said", null), System.currentTimeMillis() / 1000.0)) return@collect
                prefs.edit().putString("said", line.id).apply()
                if (line.openHub) {
                    runCatching {
                        c.startActivity(Intent(c, HomeActivity::class.java)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
                    }
                    delay(HUB_FIRST_MS)
                }
                play(BuildConfig.HA_URL + line.path)
            }
        }
    }

    private fun play(url: String) = runCatching {
        MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            setDataSource(url)
            setOnPreparedListener { it.start() }
            setOnCompletionListener { it.release() }
            setOnErrorListener { mp, _, _ -> mp.release(); true }
            prepareAsync()
        }
    }
}
