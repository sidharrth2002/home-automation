package com.sid.home

import com.sid.home.SleepConductor.Phase
import org.junit.Assert.assertEquals
import org.junit.Test

/** Where the sleep timer is, as the TV reads sensor.sleep_timer: Spotify opens when it starts, the night screen once it plays. */
class SleepConductorTest {
    @Test fun phases() {
        assertEquals(Phase.OFF, SleepConductor.phase(null, null))
        assertEquals(Phase.OFF, SleepConductor.phase("off", null))
        assertEquals(Phase.OFF, SleepConductor.phase("unavailable", true))
        assertEquals(Phase.STARTING, SleepConductor.phase("on", true))
        assertEquals(Phase.PLAYING, SleepConductor.phase("on", false))
        assertEquals(Phase.PLAYING, SleepConductor.phase("on", null)) // a timer from before "starting" was reported
    }
}

/** The house's voice: each line once, and only while it's fresh (not one the TV slept through). */
class TvVoiceTest {
    private val line = TvVoice.Line("a1", "/api/tts_proxy/x.mp3", 1000.0, true)

    @Test fun saysANewRecentLine() = org.junit.Assert.assertTrue(TvVoice.due(line, null, 1010.0))
    @Test fun notTwice() = org.junit.Assert.assertFalse(TvVoice.due(line, "a1", 1010.0))
    @Test fun notAStaleOne() = org.junit.Assert.assertFalse(TvVoice.due(line, null, 1200.0))
    @Test fun clockSkewIsFine() = org.junit.Assert.assertTrue(TvVoice.due(line, null, 990.0))
}
