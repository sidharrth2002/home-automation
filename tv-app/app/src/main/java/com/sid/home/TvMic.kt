package com.sid.home

import android.annotation.SuppressLint
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioPlaybackCaptureConfiguration
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import com.sid.home.ha.HomeState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.math.sqrt

/**
 * Music sync's ears: while input_boolean.music_sync is on, what the TV hears streams to the server
 * (music_sync/capture.py TVFeed) over TCP on the home network, never recorded or kept. Two sources:
 *  - "p", the TV's own sound (Android's playback capture): clean and exact, for apps that allow it (Spotify,
 *    YouTube). Getting it needs a screen-capture grant (pre-approved over adb: appops PROJECT_MEDIA allow, so no
 *    prompt) through a brief invisible activity, which pauses whatever's in front: so it's only asked for while
 *    the Hub or the home screen is up (CAPTURE_FRONT), never over an app.
 *  - "m", the TV's far-field microphone: every app, Netflix too (copy-protected apps are silent to playback
 *    capture), quieter; the server rides its gain.
 * The TV's own sound wins whenever it has had something in the last PREFER_MS; otherwise the microphone.
 * The TV's own sound is only held under CAPTURE_OK (Spotify, YouTube, the Hub, the home screen): under anything else
 * (Netflix, Prime Video...) it's let go at once, because holding it broke their audio; the microphone carries on.
 *
 * Smooth over Wi-Fi by never letting a delay build: 20 ms frames (source byte, 16-bit sample count, PCM), sent at
 * once (no Nagle), at most QUEUE_MAX waiting (the oldest dropped after a stall, so the lights come back live rather
 * than late), a write stalling past WRITE_TIMEOUT_MS drops the connection, and it reconnects every RETRY_MS.
 * Runs in HomeButtonService's process, beside SleepConductor.
 */
object TvMic {
    private const val TAG = "TvMic"
    private const val SWITCH = "input_boolean.music_sync"
    private const val TV = "media_player.smart_tv_pro"
    const val RATE = 44100
    private const val CHUNK = RATE / 50 // 20 ms
    private const val QUEUE_MAX = 10 // 200 ms
    private const val PORT = 8797 // music_sync's MUSIC_SYNC_TV_PORT
    private const val RETRY_MS = 1500L
    private const val WRITE_TIMEOUT_MS = 1000
    private const val PREFER_MS = 1500L // the TV's own sound had something this recently: it wins over the mic
    private const val SOUND_RMS = 0.001 // about -60 dBFS: the TV's own sound is "something" above this
    private const val ASK_EVERY_MS = 30_000L
    /** Up front when it's fine to flash the invisible capture activity: only the Hub or the home screen, never an app
     *  you've just opened (it took the remote's focus from Spotify once). The grant then lasts the whole session. */
    private val CAPTURE_FRONT = setOf("com.sid.home", "com.google.android.apps.tv.launcherx", "com.google.android.tvlauncher")
    /** The only apps the TV's own sound is captured under. On this TV, holding a playback capture while Netflix or
     *  Prime Video starts its (surround) audio breaks that audio: Netflix played silent, Prime failed with "Cannot
     *  create AudioTrack" (2026-12-19). Those apps refuse to be captured anyway, so under anything not listed here the
     *  capture is let go and the light show follows the TV's microphone. */
    private val CAPTURE_OK = CAPTURE_FRONT + setOf(
        "com.spotify.tv.android", "com.google.android.youtube.tv", "com.google.android.youtube.tvmusic")

    @Volatile private var on = false
    @Volatile private var lastPlaybackSound = 0L
    private var threads = listOf<Thread>()
    private val queue = ArrayBlockingQueue<ByteArray>(QUEUE_MAX)
    @Volatile private var projection: MediaProjection? = null
    private var playback: Thread? = null
    private var askedAt = 0L

    fun watch(c: Context, home: HomeState, scope: CoroutineScope) {
        scope.launch {
            home.entities.map { (it[SWITCH]?.state == "on") to it[TV]?.str("app_id") }.distinctUntilChanged().collect { (want, front) ->
                if (want) start() else stop(c)
                if (want && front !in CAPTURE_OK) release(c, front)
                if (want && projection == null && front in CAPTURE_FRONT && System.currentTimeMillis() - askedAt > ASK_EVERY_MS) {
                    askedAt = System.currentTimeMillis()
                    runCatching { c.startActivity(Intent(c, CaptureGrant::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }
            }
        }
    }

    @Synchronized private fun start() {
        if (on) return
        on = true
        queue.clear()
        threads = listOf(Thread(::micLoop, "tv-mic"), Thread(::send, "tv-mic-send")).onEach { it.start() }
        Log.i(TAG, "music sync on: listening")
    }

    @Synchronized private fun stop(c: Context) {
        if (!on) return
        on = false
        threads.forEach { it.interrupt() }
        threads = emptyList()
        detach()
        c.stopService(Intent(c, CaptureService::class.java))
        Log.i(TAG, "music sync off: stopped listening")
    }

    /** Let go of the TV's own sound (an app came to the front that it would break): the microphone carries on. */
    @Synchronized private fun release(c: Context, front: String?) {
        if (projection == null) return
        detach()
        c.stopService(Intent(c, CaptureService::class.java))
        Log.i(TAG, "$front in front: let go of the TV's own sound (the microphone carries on)")
    }

    /** The grant came through (CaptureService): record the TV's own sound too. */
    @Synchronized fun attach(p: MediaProjection) {
        if (!on) { p.stop(); return }
        projection = p
        p.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { if (projection === p) detach() }
        }, Handler(Looper.getMainLooper()))
        playback = Thread({ playbackLoop(p) }, "tv-playback").also { it.start() }
        Log.i(TAG, "capturing the TV's own sound")
    }

    @Synchronized private fun detach() {
        playback?.interrupt(); playback = null
        projection?.let { p -> projection = null; runCatching { p.stop() } }
    }

    private fun frame(src: Char, samples: ShortArray, n: Int): ByteArray {
        val out = ByteArray(3 + n * 2)
        out[0] = src.code.toByte(); out[1] = (n and 0xff).toByte(); out[2] = (n shr 8).toByte()
        for (i in 0 until n) { out[3 + 2 * i] = (samples[i].toInt() and 0xff).toByte(); out[4 + 2 * i] = (samples[i].toInt() shr 8).toByte() }
        return out
    }

    private fun offer(f: ByteArray) { while (!queue.offer(f)) queue.poll() } // full (a stall): drop the oldest, stay live

    private fun rms(s: ShortArray, n: Int): Double { var sum = 0.0; for (i in 0 until n) sum += s[i].toDouble() * s[i]; return sqrt(sum / maxOf(1, n)) / 32768 }

    @SuppressLint("MissingPermission")
    private fun micLoop() {
        val rec = record { AudioRecord(MediaRecorder.AudioSource.MIC, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, it) } ?: return
        pump(rec) { s, n -> if (System.currentTimeMillis() - lastPlaybackSound > PREFER_MS) offer(frame('m', s, n)) }
    }

    @SuppressLint("MissingPermission")
    private fun playbackLoop(p: MediaProjection) {
        val config = AudioPlaybackCaptureConfiguration.Builder(p).addMatchingUsage(AudioAttributes.USAGE_MEDIA)
            .addMatchingUsage(AudioAttributes.USAGE_GAME).addMatchingUsage(AudioAttributes.USAGE_UNKNOWN).build()
        val rec = record { size ->
            AudioRecord.Builder().setAudioPlaybackCaptureConfig(config).setBufferSizeInBytes(size).setAudioFormat(
                AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()).build()
        } ?: return
        pump(rec) { s, n ->
            val now = System.currentTimeMillis()
            if (rms(s, n) > SOUND_RMS) lastPlaybackSound = now
            if (now - lastPlaybackSound <= PREFER_MS) offer(frame('p', s, n)) // quiet bars inside a song still go
        }
    }

    private fun record(make: (Int) -> AudioRecord): AudioRecord? {
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try { make(maxOf(min, CHUNK * 8)) } catch (e: Exception) { Log.w(TAG, "can't open a recorder: $e"); return null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { Log.w(TAG, "recorder not available"); rec.release(); return null }
        return rec
    }

    private fun pump(rec: AudioRecord, each: (ShortArray, Int) -> Unit) {
        try {
            rec.startRecording()
            val samples = ShortArray(CHUNK)
            while (on && !Thread.currentThread().isInterrupted) {
                val n = rec.read(samples, 0, CHUNK)
                if (n > 0) each(samples, n)
            }
        } finally {
            runCatching { rec.stop() }
            rec.release()
        }
    }

    /** The server: Home Assistant's host (it's the same machine). */
    private fun host() = java.net.URI(BuildConfig.HA_URL).host

    private fun send() {
        while (on && !Thread.currentThread().isInterrupted) {
            var socket: Socket? = null
            try {
                socket = Socket().apply {
                    tcpNoDelay = true
                    sendBufferSize = CHUNK * 2 * 4 // the kernel holds ~80 ms at most: no hidden backlog
                    soTimeout = WRITE_TIMEOUT_MS
                    connect(InetSocketAddress(host(), PORT), 3000)
                }
                Log.i(TAG, "streaming to the server")
                queue.clear() // start live, not with what piled up while connecting
                val out: OutputStream = socket.getOutputStream()
                var lastWrite = System.currentTimeMillis()
                while (on) {
                    val f = queue.poll(200, TimeUnit.MILLISECONDS) ?: continue
                    out.write(f)
                    val now = System.currentTimeMillis()
                    // a blocking write that took too long means the link stalled: start over, live
                    if (now - lastWrite > WRITE_TIMEOUT_MS + 200) throw java.io.IOException("stalled")
                    lastWrite = now
                }
            } catch (e: InterruptedException) {
                break
            } catch (e: Exception) {
                Log.i(TAG, "stream dropped (${e.message}); retrying")
            } finally {
                runCatching { socket?.close() }
            }
            try { Thread.sleep(RETRY_MS) } catch (e: InterruptedException) { break }
        }
    }
}

/** An invisible moment on screen: asks for the screen-capture grant (pre-approved, so no prompt) and hands it on. */
class CaptureGrant : Activity() {
    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        startActivityForResult(getSystemService(MediaProjectionManager::class.java).createScreenCaptureIntent(), 1)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (resultCode == RESULT_OK && data != null)
            startForegroundService(Intent(this, CaptureService::class.java).putExtra("code", resultCode).putExtra("data", data))
        else Log.i("TvMic", "no capture grant ($resultCode): the microphone only")
        finish()
    }
}

/** Holds the capture grant (Android wants a foreground service for it); TvMic does the listening. */
class CaptureService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("music_sync", "Music sync", NotificationManager.IMPORTANCE_MIN))
        startForeground(1, Notification.Builder(this, "music_sync").setContentTitle("Music sync is listening")
            .setSmallIcon(android.R.drawable.ic_media_play).build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        @Suppress("DEPRECATION") val data = intent?.getParcelableExtra<Intent>("data")
        if (data == null) { stopSelf(); return START_NOT_STICKY }
        runCatching { TvMic.attach(getSystemService(MediaProjectionManager::class.java).getMediaProjection(intent.getIntExtra("code", 0), data)) }
            .onFailure { Log.w("TvMic", "capture failed: $it"); stopSelf() }
        return START_NOT_STICKY
    }
}
