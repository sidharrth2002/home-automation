package com.sid.home

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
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

/**
 * Music sync's ears: while input_boolean.music_sync is on, the TV's own far-field microphone streams to the server
 * (music_sync/capture.py TVFeed): raw 16-bit mono PCM at 44.1 kHz over TCP on the home network, never recorded or
 * kept. It hears every app, Netflix included (the Visualizer on the output mix goes silent for copy-protected apps).
 *
 * Smooth over Wi-Fi by never letting a delay build: 20 ms chunks, sent at once (no Nagle), at most QUEUE_MAX of them
 * waiting (the oldest are dropped after a stall, so the lights come back live rather than late), a write that stalls
 * past WRITE_TIMEOUT_MS drops the connection, and it reconnects every RETRY_MS while music sync is on.
 * Runs in HomeButtonService's process, beside SleepConductor.
 */
object TvMic {
    private const val TAG = "TvMic"
    private const val SWITCH = "input_boolean.music_sync"
    private const val RATE = 44100
    private const val CHUNK = RATE / 50 // 20 ms
    private const val QUEUE_MAX = 10 // 200 ms
    private const val PORT = 8797 // music_sync's MUSIC_SYNC_TV_PORT
    private const val RETRY_MS = 1500L
    private const val WRITE_TIMEOUT_MS = 1000

    @Volatile private var on = false
    private var worker: Thread? = null

    fun watch(home: HomeState, scope: CoroutineScope) {
        scope.launch {
            home.entities.map { it[SWITCH]?.state == "on" }.distinctUntilChanged().collect { want ->
                if (want) start() else stop()
            }
        }
    }

    @Synchronized private fun start() {
        if (on) return
        on = true
        worker = Thread(::run, "tv-mic").also { it.start() }
        Log.i(TAG, "music sync on: listening")
    }

    @Synchronized private fun stop() {
        if (!on) return
        on = false
        worker?.interrupt()
        worker = null
        Log.i(TAG, "music sync off: the microphone is closed")
    }

    /** The server: Home Assistant's host (it's the same machine). */
    private fun host() = java.net.URI(BuildConfig.HA_URL).host

    @SuppressLint("MissingPermission")
    private fun run() {
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, CHUNK * 8))
        } catch (e: Exception) { Log.w(TAG, "can't open the microphone: $e"); on = false; return }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { Log.w(TAG, "the microphone isn't available"); rec.release(); on = false; return }
        val queue = ArrayBlockingQueue<ByteArray>(QUEUE_MAX)
        val sender = Thread({ send(queue) }, "tv-mic-send").also { it.start() }
        try {
            rec.startRecording()
            val samples = ShortArray(CHUNK)
            while (on && !Thread.currentThread().isInterrupted) {
                val n = rec.read(samples, 0, CHUNK)
                if (n <= 0) continue
                val bytes = ByteArray(n * 2)
                for (i in 0 until n) { bytes[2 * i] = (samples[i].toInt() and 0xff).toByte(); bytes[2 * i + 1] = (samples[i].toInt() shr 8).toByte() }
                while (!queue.offer(bytes)) queue.poll() // full (a stall): drop the oldest, stay live
            }
        } finally {
            runCatching { rec.stop() }
            rec.release()
            sender.interrupt()
        }
    }

    /** Sends whatever's queued; reconnects while music sync is on. */
    private fun send(queue: ArrayBlockingQueue<ByteArray>) {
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
                    val chunk = queue.poll(200, TimeUnit.MILLISECONDS) ?: continue
                    out.write(chunk)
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
