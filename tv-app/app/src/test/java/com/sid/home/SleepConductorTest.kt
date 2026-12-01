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
