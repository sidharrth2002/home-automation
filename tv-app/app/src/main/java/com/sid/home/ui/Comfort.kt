package com.sid.home.ui

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.time.LocalDateTime
import java.time.ZoneId
import kotlin.random.Random

/** Gentle words for the home page's quiet panel when the day has nothing left in it: comfort, not instruction. */
val COMFORT = listOf(
    "Let everything happen to you: beauty and terror. Just keep going. No feeling is final." to "Rainer Maria Rilke",
    "There is a crack in everything. That's how the light gets in." to "Leonard Cohen",
    "The best way out is always through." to "Robert Frost",
    "You don't have to see the whole staircase, just take the first step." to "Martin Luther King Jr.",
    "Hope is the thing with feathers that perches in the soul." to "Emily Dickinson",
    "Nothing is permanent in this wicked world, not even our troubles." to "Charlie Chaplin",
    "And now that you don't have to be perfect, you can be good." to "John Steinbeck",
    "I am not afraid of storms, for I am learning how to sail my ship." to "Louisa May Alcott",
    "What we have once enjoyed we can never lose." to "Helen Keller",
    "Rock bottom became the solid foundation on which I rebuilt my life." to "J. K. Rowling",
    "Fall seven times, stand up eight." to "Japanese proverb",
    "This too shall pass." to "Persian proverb",
    "You are allowed to be both a masterpiece and a work in progress at the same time." to "Sophia Bush",
    "It's a bad day, not a bad life." to "Unknown",
)

const val OWN_QUOTES = "sensor.screensaver_quotes"

/** The household's own quotes: the core's /v1/quotes, mirrored to sensor.screensaver_quotes {quotes: [[text, by]]}. */
fun ownQuotes(ctx: Ctx): List<Pair<String, String>> = ctx.s[OWN_QUOTES]?.arr("quotes").orEmpty().mapNotNull { q ->
    val a = q as? JsonArray ?: return@mapNotNull null
    val text = (a.getOrNull(0) as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
    text to ((a.getOrNull(1) as? JsonPrimitive)?.contentOrNull ?: "")
}

/**
 * The quote for this moment. With the household's own list: a new one every ten minutes, in a shuffled order that
 * shows them all before any comes back (worked out from the clock, so the home page and the screensaver agree and
 * nothing needs remembering). Without it: the gentle COMFORT one, the same all day.
 */
fun quoteAt(ctx: Ctx, now: LocalDateTime): Pair<String, String> {
    val own = ownQuotes(ctx)
    if (own.isEmpty()) return COMFORT[now.dayOfYear % COMFORT.size]
    val slot = now.atZone(ZoneId.systemDefault()).toEpochSecond() / 600
    val order = own.indices.shuffled(Random(slot / own.size * 31 + own.hashCode()))
    return own[order[(slot % own.size).toInt()]]
}
