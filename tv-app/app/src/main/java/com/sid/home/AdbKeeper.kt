package com.sid.home

import android.content.Context
import android.database.ContentObserver
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Log

/**
 * Keeps the TV's wireless debugging on, so tv-app/deploy can always reach it. Android turns it off after a restart
 * and on some Wi-Fi changes (2026-12-19: off after a restart, so an update couldn't go in until it was turned on by
 * hand). It's one global setting, adb_wifi_enabled: whenever it reads 0, put it back to 1. Only devices already
 * paired (the Mac) can connect, so this opens nothing new. Needs WRITE_SECURE_SETTINGS (tv-app/deploy grants it, as
 * for SurroundGuard); without it, this only logs. Its port changes each time; adb.sh finds it over mDNS.
 */
object AdbKeeper {
    private const val KEY = "adb_wifi_enabled"
    private const val TAG = "AdbKeeper"
    private var started = false

    fun start(context: Context) {
        if (started) return
        started = true
        val c = context.applicationContext
        val main = Handler(Looper.getMainLooper())
        c.contentResolver.registerContentObserver(Settings.Global.getUriFor(KEY), false,
            object : ContentObserver(main) { override fun onChange(selfChange: Boolean) = keep(c) })
        keep(c)
        // Android can turn it off without the setting changing first (Wi-Fi coming back): look again now and then
        main.postDelayed(object : Runnable { override fun run() { keep(c); main.postDelayed(this, 5 * 60_000L) } }, 60_000L)
    }

    private fun keep(c: Context) {
        // developer options off: leave it. (Not ADB_ENABLED: that's USB debugging, off on this TV, which made this a
        // no-op the first time.)
        if (Settings.Global.getInt(c.contentResolver, Settings.Global.DEVELOPMENT_SETTINGS_ENABLED, 0) != 1) return
        if (Settings.Global.getInt(c.contentResolver, KEY, 0) == 1) return
        try {
            Settings.Global.putInt(c.contentResolver, KEY, 1)
            Log.i(TAG, "wireless debugging was off: turned it back on")
        } catch (e: SecurityException) {
            Log.w(TAG, "wireless debugging is off, and WRITE_SECURE_SETTINGS isn't granted")
        }
    }
}
