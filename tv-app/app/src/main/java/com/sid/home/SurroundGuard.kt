package com.sid.home

import android.content.Context
import android.database.ContentObserver
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Log

/**
 * Keeps Netflix's sound on the TV's own speakers. Netflix reads the global setting nrdp_external_surround_sound_enabled
 * when it starts: at 1 it sends Dolby 5.1 straight out for a surround system, and with none connected the speakers
 * play nothing (2026-12-19: Netflix silent, everything else fine). Something (a Bluetooth speaker once paired, or
 * TCL's own settings) turned it on and nothing turned it off. Here: whenever it's 1 while no external sound system is
 * connected (HDMI ARC/eARC, Bluetooth, USB, a wired or line-out device), put it back to 0. Needs
 * WRITE_SECURE_SETTINGS, which tv-app/deploy grants over adb; without it this only logs.
 */
object SurroundGuard {
    private const val KEY = "nrdp_external_surround_sound_enabled"
    private const val TAG = "SurroundGuard"
    private val EXTERNAL = setOf(
        AudioDeviceInfo.TYPE_HDMI_ARC, AudioDeviceInfo.TYPE_HDMI_EARC, AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,
        AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_USB_DEVICE,
        AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET,
    )
    private var started = false

    fun start(context: Context) {
        if (started) return
        started = true
        val c = context.applicationContext
        val main = Handler(Looper.getMainLooper())
        c.contentResolver.registerContentObserver(Settings.Global.getUriFor(KEY), false,
            object : ContentObserver(main) { override fun onChange(selfChange: Boolean) = check(c) })
        // a sound system connecting or going away changes the answer too
        c.getSystemService(AudioManager::class.java).registerAudioDeviceCallback(object : android.media.AudioDeviceCallback() {
            override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = check(c)
        }, main)
        check(c)
    }

    private fun external(c: Context): List<String> = c.getSystemService(AudioManager::class.java)
        .getDevices(AudioManager.GET_DEVICES_OUTPUTS).filter { it.type in EXTERNAL }.map { "${it.type}:${it.productName}" }

    fun check(c: Context) {
        if (Settings.Global.getInt(c.contentResolver, KEY, 0) != 1) return
        val ext = external(c)
        if (ext.isNotEmpty()) { Log.i(TAG, "external surround on, and a sound system is connected ($ext): leaving it"); return }
        try {
            Settings.Global.putInt(c.contentResolver, KEY, 0)
            Log.w(TAG, "external surround was on with no sound system connected: turned it off (Netflix was silent)")
        } catch (e: SecurityException) {
            Log.w(TAG, "external surround is on with no sound system connected, but WRITE_SECURE_SETTINGS isn't granted")
        }
    }
}
