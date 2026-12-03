package com.sid.home

import android.content.Context
import android.content.Intent
import com.sid.home.ha.HaClient
import com.sid.home.ha.HomeState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

/**
 * The TV's side of the sleep timer, so it doesn't hang on adb (the TV switches its debugging off whenever its Wi-Fi
 * drops). When a timer starts, Spotify comes up (Spotify only lists the TV while its app is open); once the music
 * plays, the Hub's night screen with the countdown comes over it. Runs in HomeButtonService's process, which Android
 * keeps alive and lets open activities from the background, with its own connection to Home Assistant.
 */
object SleepConductor {
    private const val TIMER = "sensor.sleep_timer"
    private const val SPOTIFY = "com.spotify.tv.android"
    private const val MUSIC_GRACE_MS = 2 * 60_000L // a pause between songs isn't "stopped"
    private const val SETTLE_MS = 6_000L // Spotify's own screen first, then the night screen once it's playing
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var started = false

    enum class Phase { OFF, STARTING, PLAYING }

    fun phase(state: String?, starting: Boolean?) = when {
        state != "on" -> Phase.OFF
        starting == true -> Phase.STARTING
        else -> Phase.PLAYING
    }

    fun start(context: Context) {
        if (started || BuildConfig.HA_TOKEN.isEmpty()) return
        started = true
        val c = context.applicationContext
        val home = HomeState()
        val client = HaClient(BuildConfig.HA_URL, BuildConfig.HA_TOKEN, home).also { it.start() }
        // waking from standby: reconnect at once rather than wait out a dead socket
        val woke = object : android.content.BroadcastReceiver() {
            override fun onReceive(ctx: Context, intent: Intent) = client.fresh()
        }
        val screenOn = android.content.IntentFilter(Intent.ACTION_SCREEN_ON)
        if (android.os.Build.VERSION.SDK_INT >= 33) c.registerReceiver(woke, screenOn, Context.RECEIVER_EXPORTED)
        else c.registerReceiver(woke, screenOn)
        TvVoice.watch(c, home, scope) // the house's voice (Welcome home), played here inside the Hub
        TvMic.watch(c, home, scope) // music sync's ears: the TV's microphone, streamed to the server while it's on
        // the TV puts itself to sleep after its "no remote for a while" timeout (19 min here) whatever's playing, which
        // cut sleep timers short: hold it awake while one runs (from the first state seen too: a restart mid-timer)
        scope.launch {
            home.entities.map { it[TIMER]?.state == "on" }.distinctUntilChanged().collect { Awake.hold(c, "sleep timer", it) }
        }
        // and while music plays (any app, Spotify in the background included), until MUSIC_GRACE_MS of quiet
        scope.launch {
            val audio = c.getSystemService(android.media.AudioManager::class.java)
            var heard = 0L
            while (true) {
                val now = System.currentTimeMillis()
                if (audio.isMusicActive) heard = now
                Awake.hold(c, "music", heard > 0 && now - heard < MUSIC_GRACE_MS)
                delay(20_000)
            }
        }
        scope.launch {
            var last: Phase? = null // the first state seen is where things already are: nothing to do for it
            home.entities.map { it[TIMER] }.map { phase(it?.state, it?.bool("starting")) }.distinctUntilChanged()
                .collect { now ->
                    val before = last.also { last = now } ?: return@collect
                    if (now == Phase.STARTING) openSpotify(c)
                    if (now == Phase.PLAYING && before != Phase.PLAYING) {
                        delay(SETTLE_MS)
                        if (last == Phase.PLAYING) openNightScreen(c)
                    }
                }
        }
    }

    private fun openSpotify(c: Context) = runCatching {
        c.packageManager.getLeanbackLaunchIntentForPackage(SPOTIFY)?.let { c.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    private fun openNightScreen(c: Context) = runCatching {
        c.startActivity(Intent(c, HomeActivity::class.java).putExtra("saver", true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
    }
}

/**
 * Keeps the TV from putting itself to sleep after its "no remote for a while" timeout (secure sleep_timeout, 19 min
 * here), which ignores music: while a sleep timer runs (it turns the TV off itself at the end) or music plays. Dim is
 * enough. The remote's power button works as ever, and the TV's own 4-hour "are you still there?" still applies.
 */
object Awake {
    private val reasons = mutableSetOf<String>()
    private var lock: android.os.PowerManager.WakeLock? = null

    @Synchronized @Suppress("DEPRECATION")
    fun hold(c: Context, reason: String, on: Boolean) {
        if (on) reasons += reason else reasons -= reason
        if (reasons.isNotEmpty() && lock == null) {
            lock = c.getSystemService(android.os.PowerManager::class.java)
                .newWakeLock(android.os.PowerManager.SCREEN_DIM_WAKE_LOCK, "home:awake").also { it.acquire() }
            android.util.Log.i("Awake", "keeping the TV awake: ${reasons.joinToString()}")
        } else if (reasons.isEmpty() && lock != null) {
            lock?.let { if (it.isHeld) it.release() }
            lock = null
            android.util.Log.i("Awake", "the TV may sleep again")
        }
    }
}
