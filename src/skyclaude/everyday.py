"""Everyday requests that need no model: sound, media, windows, time, sums, reminders.

`match` gets one clause without polite words. It returns a command only if the
whole clause has one clear meaning; everything else goes to Claude.
"""
from __future__ import annotations

import ast
import datetime as dt
import math
import re
import shutil
from functools import lru_cache
from pathlib import Path

from .commands import Command, parse_line

ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                   "seventeen eighteen nineteen".split())}
TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
NUMBER_WORD = "|".join([*ONES, *TENS, "hundred", "thousand", "half"])
LITTLE = r"(?:\s+(?:for (?:a|one) (?:second|sec|moment|minute)|a (?:little |tiny )?(?:bit|little|touch|notch)|a little bit more|a lot|some|slightly|more|a bit more|please|right now|now|again))*"
THE = r"(?:(?:the|my|this|that|your|all|all the|all my)\s+)?"
SOUND = r"(?:volume|sound|audio|music|speakers?)"
SCREEN = r"(?:(?:screen|display|monitor)(?:'s)? )?brightness|(?:screen|display|monitor)"
MUSIC = r"(?:music|song|track|video|movie|film|playback|podcast|media|player|audio|it|that|this|episode|show|youtube|spotify)"
SPAN = rf"(?:the last )?(?P<S>(?:(?:{NUMBER_WORD}|\d+|a|an|few)[ -]?)+ ?(?:seconds?|minutes?|hours?))"
N = rf"(?P<n>\d+|(?:(?:{NUMBER_WORD})[ -]?)+)(?: ?%| ?percent)?"
WIN = r"(?:windows?|apps?|programs?)"

RULES: list[tuple[str, str]] = [
    # sound
    (rf"(?:turn|crank|bring) (?:up {THE}(?:volume|sound|audio|music|speakers?|it)|{THE}(?:volume|sound|audio|music|speakers?|it) up)|"
     rf"(?:increase|raise) {THE}(?:volume|sound)|louder|(?:make (?:it|this|that|the music|the sound) )louder|volume up|(?:it'?s |that'?s )?too quiet", "system volume up"),
    (rf"(?:turn|bring) (?:down {THE}(?:volume|sound|audio|music|speakers?|it)|{THE}(?:volume|sound|audio|music|speakers?|it) down)|"
     rf"(?:decrease|lower|reduce) {THE}(?:volume|sound)|quieter|softer|(?:make (?:it|this|that|the music|the sound) )(?:quieter|softer|less loud)|volume down|"
     rf"(?:it'?s |that'?s )?(?:way )?too loud", "system volume down"),
    # "Raise the volume 10 percent" is a step and not a level: "to" must be there.
    (rf"(?:(?:set|put|change) )?{THE}(?:volume|sound)(?: (?:to|at))? {N}|(?:turn|bring|increase|raise|lower|reduce|decrease|crank) (?:(?:up |down )?{THE}(?:volume|sound|music|it)|{THE}(?:volume|sound|music|it) (?:up|down)) to {N}", "system volume {n}"),
    (rf"(?:(?:set|turn|put|change) )?{THE}(?:volume|sound)(?: up)? (?:to |at )?(?:the )?(?:max(?:imum)?|full|all the way up)|(?:full|max(?:imum)?) (?:volume|sound)", "system volume 100"),
    (rf"muted?(?: {THE}(?:sound|volume|audio|music|computer|pc|speakers?|it|everything))?|(?:turn|switch|shut) (?:off {THE}(?:sound|audio|volume)|{THE}(?:sound|audio|volume) off)", "system sound off"),
    (rf"unmute(?: {THE}(?:sound|volume|audio|music|computer|pc|speakers?|it|everything))?|(?:turn|switch) (?:(?:back )?on {THE}(?:sound|audio|volume)|{THE}(?:sound|audio|volume) (?:back )?on)", "system sound on"),
    (rf"(?:mute|turn off|switch off) {THE}(?:mic|microphone)|turn {THE}(?:mic|microphone) off", "system microphone off"),
    (rf"(?:unmute|turn on|switch on) {THE}(?:mic|microphone)|turn {THE}(?:mic|microphone) (?:back )?on", "system microphone on"),
    # media
    (rf"pause(?: {THE}{MUSIC})?|(?:stop|hold) {THE}(?:music|song|video|movie|film|playback|podcast)|stop playing(?: {THE}{MUSIC})?", "system media pause"),
    (rf"(?:play|resume|unpause|continue|continue playing)(?: {THE}(?:music|song|video|movie|film|playback|podcast|it))?|"
     rf"(?:start|resume) {THE}(?:music|song|video|movie|playback)(?: again)?|(?:play|resume) (?:it|the music|the video) again|press play|hit play|"
     rf"(?:put|turn|switch) (?:{THE}(?:music|song|video|movie|podcast) (?:back )?on|(?:back )?on {THE}(?:music|song|video|movie|podcast))(?: again)?", "system media play"),
    (rf"skip(?: (?:to )?{THE}(?:next |this )?(?:song|track|one|video|episode))?|next (?:song|track|video|episode)|(?:play|go to|skip to|put on) {THE}next (?:song|track|one|video|episode)|"
     rf"skip (?:it|this)", "system media next"),
    (rf"(?:previous|last) (?:song|track)|(?:play|go back to|go to) {THE}(?:previous|last) (?:song|track|episode|video|one)", "system media previous"),
    (rf"(?:(?:skip|jump) (?:ahead|forward)|fast ?-?forward)(?: {THE}{MUSIC})?(?: (?:by )?{SPAN})?(?: in {THE}{MUSIC})?|go (?:ahead|forward) (?:by )?{SPAN}|skip {SPAN}|forward {SPAN}", "system media forward {s}"),
    (rf"(?:rewind|(?:skip|jump) back)(?: {THE}{MUSIC})?(?: (?:by )?{SPAN})?(?: in {THE}{MUSIC})?|go back (?:by )?{SPAN}(?: in {THE}{MUSIC})?|back {SPAN}", "system media back {s}"),
    # screen
    (rf"(?:turn up|increase|raise) {THE}(?:{SCREEN})|turn {THE}(?:{SCREEN}) up|brighter|make {THE}(?:screen|display|monitor|it) (?:a (?:little |bit |little bit )?)?brighter|(?:it'?s |the screen is |the screen'?s )?too dark(?: in here)?", "system brightness up"),
    (rf"(?:turn down|decrease|lower|reduce|dim) {THE}(?:{SCREEN})|turn {THE}(?:{SCREEN}) down|dimmer|make {THE}(?:screen|display|monitor|it) (?:a (?:little |bit |little bit )?)?(?:dimmer|darker|less bright)|(?:it'?s |the screen is |the screen'?s )?too bright", "system brightness down"),
    (rf"(?:(?:set|put|change) )?{THE}(?:(?:screen|display|monitor)(?:'s)? )?brightness(?: (?:to|at))? {N}|(?:turn|increase|raise|lower|reduce|decrease|dim|set) (?:up |down )?{THE}(?:{SCREEN})(?: up| down)? to {N}", "system brightness {n}"),
    (r"(?:(?:set|put|turn) )?(?:the )?(?:(?:screen )?brightness(?: up)? (?:to |at )?(?:the )?(?:max(?:imum)?|full|all the way up)|(?:full|max(?:imum)?) brightness)", "system brightness 100"),
    (r"(?:(?:turn|switch) on |enable |use |go to |switch to |change to |put on |activate |make (?:it|everything) |(?:switch|change|set|put|turn) (?:the |my )?(?:desktop|computer|pc|system|screen|everything|windows) (?:to|in|into) )?(?:the )?dark(?: (?:mode|theme))(?: on)?|turn (?:the )?dark mode on", "system theme dark"),
    (r"(?:(?:turn|switch) on |enable |use |go to |switch to |change to |put on |activate |(?:switch|change|set|put|turn) (?:the |my )?(?:desktop|computer|pc|system|screen|everything|windows) (?:to|in|into) )?(?:the )?light (?:mode|theme)(?: on)?|(?:turn|switch) (?:off (?:the )?dark (?:mode|theme)|(?:the )?dark (?:mode|theme) off)|disable dark mode", "system theme light"),
    (r"(?:(?:turn|switch) on |enable |activate )(?:the )?(?:night (?:light|mode|color)|blue light filter)|turn (?:the )?night (?:light|mode|color) on", "system nightlight on"),
    (r"(?:(?:turn|switch) off |disable |stop )(?:the )?(?:night (?:light|mode|color)|blue light filter)|turn (?:the )?night (?:light|mode|color) off", "system nightlight off"),
    (r"(?:(?:take|make|grab|capture|get|do)(?: me)? )?(?:a |another )?(?:full )?(?:screen ?shot|screen capture|screen ?grab)(?: of (?:(?:my|the|this) )?(?:whole |entire |full )?(?:screen|desktop|display|everything|this))?|screenshot (?:this|the screen)|capture (?:the|my) screen", "system screenshot screen"),
    (r"(?:(?:take|make|grab|capture|get)(?: me)? )?(?:a )?(?:screen ?shot|screen capture) of (?:this|the|the current|the active|my) window", "system screenshot window"),
    (rf"(?:minimi[sz]e|hide) (?:everything|all|all of it|{THE}(?:open )?windows|all of my windows|all the open windows|every window)|(?:show|go to|take me to|get me to|clear)(?: me)? {THE}desktop", "system desktop now"),
    (r"what(?:'s| is)(?: currently)? playing(?: (?:in|on) .+)?|what (?:song|music|track) is (?:this|that|it|playing|on)|(?:what(?:'s| is) )?(?:the name of )?this song|who (?:sings|is singing) this(?: song)?", "system playing now"),
    (r"lock (?:(?:the|my|this) )?(?:screen|computer|pc|machine|laptop|desktop)", "system lock now"),
    # keys of the active window
    (r"(?:close|get rid of) (?:this|that|the|the current|current) tab", "press ctrl+w"),
    (r"(?:reopen|bring back|restore|open|get back) (?:(?:the|that|my) )?(?:last |closed |last closed |tab i just closed|tab i closed)(?: ?tab)?|(?:reopen|bring back) (?:the|that|my) tab", "press ctrl+shift+t"),
    (r"open (?:a|another|one more) tab", "press ctrl+t"),
    (r"(?:copy|cop) (?:it|this|the (?:selection|text|selected text))", "press ctrl+c"),
    (r"undo (?:it|this|the last (?:change|step))", "press ctrl+z"),
    (r"select (?:everything|all (?:the|of the|of it)(?: text)?|all text)", "press ctrl+a"),
    (r"back", "press alt+left"),
    (r"(?:go to |switch to |show )?(?:the )?next tab|(?:change|switch) tabs?", "press ctrl+tab"),
    (r"(?:go (?:back )?to |switch (?:back )?to |show )?(?:the )?(?:previous|last) tab|go back a tab", "press ctrl+shift+tab"),
    (rf"(?:refresh|reload)(?: {THE}(?:page|tab|site|website|browser|it))?", "press f5"),
    (rf"(?:zoom in|z(?:oo|u)m[ei]n)(?: on (?:this page|the page|this|it|that))?|make {THE}(?:text|page|letters|font|font size|text size|writing|words) (?:(?:on|in) (?:this|the) (?:page|screen|app|window|text editor|editor|document|browser) )?(?:bigger|larger)(?: (?:on|in) (?:this|the) (?:page|screen|app|window|text editor|editor|document|browser))?", "press ctrl+="),
    (rf"zoom out(?: on (?:this page|the page|this|it|that))?|make {THE}(?:text|page|letters|font|font size|text size|writing|words) (?:(?:on|in) (?:this|the) (?:page|screen|app|window|text editor|editor|document|browser) )?smaller", "press ctrl+-"),
    (r"(?:reset|normal) zoom|zoom (?:back )?to (?:normal|100(?: percent|%)?)", "press ctrl+0"),
    (rf"go (?:back )?to {THE}(?:(?:previous|last) page|page (?:i was (?:just )?on|before))|(?:go )?back (?:a|one) page|previous page", "press alt+left"),
    (r"(?:go |scroll )?(?:all the way )?(?:back )?(?:up )?to the top(?: of (?:the|this) page)?|scroll all the way (?:back )?up", "press ctrl+home"),
    (r"(?:go |scroll )?(?:all the way )?(?:down )?to the bottom(?: of (?:the|this) page)?|scroll all the way down", "press ctrl+end"),
    (r"(?:switch|go|change)(?: back)? to (?:the |my )?(?:other|previous|last) (?:window|app|program)", "press alt+tab"),
    (r"redo(?: (?:that|it))?", "press ctrl+shift+z"),
    (rf"save(?: {THE}(?:file|document|it|work|changes))?(?: file| document)?", "press ctrl+s"),
    (r"(?:press|hit) (?P<key>escape|tab|f\d\d?)(?: key)?", "press {key}"),
]


def _compiled(pattern: str):
    n = iter(range(99))  # a length of time or a number can stand at several places of one pattern
    return re.compile("(?:" + re.sub(r"\(\?P<(S|n)>", lambda m: f"(?P<{m[1].lower()}{next(n)}>", pattern) + ")", re.I)


_RULES = [(_compiled(p), line) for p, line in RULES]
_TAIL = re.compile(LITTLE + r"$", re.I)
CLOSE = re.compile(rf"(?:close|quit|exit|shut|shut down|kill)(?: down)? (?:out of )?(?P<what>.+)", re.I)
CURRENT = re.compile(r"(?:(?:this|that|the|the current|the active|my) (?:window|app|program)|current window)", re.I)
CURRENT_SHORT = re.compile(r"close (?:this|that|it)", re.I)  # "Quit it!" and "Kill it!" are talk
PRIVATE = re.compile(r"(?:open|start|launch)(?: up)?(?: me)? (?:(?:a|an|the) )?(?:new )?(?:incognito|private)(?: (?:window|tab|browser|mode|browsing)){0,2}|(?:go )?incognito(?: mode| window)?", re.I)
WEATHER = re.compile(r"(?:what(?:'s| is| will) (?:the )?weather|how(?:'s| is) the weather|(?:show|tell|check)(?: me)? the weather|(?:is it|will it) (?:going to |gonna )?(?:rain|snow|be sunny)|weather)(?: (?:like|going to be(?: like)?|be(?: like)?|forecast|outside|today|tomorrow|tonight|right now|now|this \w+|next week|on \w+day|for (?:today|tomorrow|tonight|this \w+)|in [a-z .'-]{2,40}))*|what(?:'s| is) the temperature(?: (?:outside|today|right now|in (?!here\b)[a-z .'-]{2,40}))*", re.I)
TIME = re.compile(r"(?:what(?:'s| is)? (?:the )?(?:(?:current )?time(?: is it)?|time it is)|the (?:current )?time)(?: (?:right )?now)?(?: in (?P<city>[a-z .'-]+?))?(?: right(?: now)?| now)?", re.I)
DATE = re.compile(r"what(?:'s| is)? (?:(?:the|today'?s) date(?: today)?|day is (?:it|today)(?: today)?|today|the day today)|what date is (?:it|today)(?: today)?", re.I)
SPACE = re.compile(r"(?:how much (?:free |disk |storage |free disk |hard drive )?space (?:do i have|is|have i got|is there|i have)(?: (?:left|free|still free))?(?: (?:on|in) (?:(?:my|the|this) )?(?:computer|pc|disk|drive|hard drive|laptop|machine|main drive))?(?: left)?|(?:is|check if|see if) my (?:disk|drive|hard drive) (?:is )?(?:almost |nearly )?full)", re.I)
BATTERY = re.compile(r"(?:how much battery (?:do i have|is|i have)(?: left)?(?: on (?:the|my|this) (?:laptop|computer))?|what(?:'s| is) (?:my|the) battery(?: level| percentage)?|battery(?: level)?)", re.I)
TIMER = re.compile(r"(?:(?:set|start|make|create|give me)(?: me)? )?(?:a |an )?(?:timer|alarm|countdown)? ?(?:for |of )?(?P<d>.+?)(?: timer)?(?: (?:so|because|to)\b.*)?", re.I)
REMIND = [
    re.compile(r"(?:remind me|give me a reminder|set a reminder)(?: to| about| that)? (?P<what>.+?) (?P<when>in .+|at .+)", re.I),
    re.compile(r"(?:remind me|give me a reminder|set a reminder) (?P<when>(?:in|at) .+?) (?:to|about|that) (?P<what>.+)", re.I),
]
UNITS = {"second": 1, "minute": 60, "hour": 3600, "sec": 1, "min": 60}
SUM = re.compile(r"(?:what(?:'s| is| are)|how much is|calculate|compute|work out)\s+(.+)", re.I)
MEANING = re.compile(r"(?:what does (?:the word )?(?P<a>[a-z'-]+) mean|(?:define|what(?:'s| is) the meaning of|what is the definition of)(?: the word)? (?P<b>[a-z'-]+))", re.I)
SPELL = re.compile(r"(?:how (?:do (?:you|i)|is|to) )?(?:spell|spelled)(?: the word)? (?P<w>[a-z]{3,})|how is (?P<x>[a-z]{3,}) spelled", re.I)
THINGS = re.compile(r"(?:this|that|it|these|those|the|my|your|something|everything|word|life|love|he|she|they)", re.I)
# "Tell me how much space is left" is the question itself.
ASK = re.compile(r"^(?:tell|show) me\s+|^(?:check|find out|see)\s+(?=(?:how|what|when)\b)", re.I)
# Facts that a search page shows at once.
FACTS = [
    re.compile(r"(?:(?:show|tell|get) me |check |what(?:'s| is) |look up )?(?P<q>the (?:(?:current|latest|live) )?(?:price|cost|value|stock price|exchange rate|population|score) of (?!(?:this|that|it|my|the)\b).+?)(?: (?:right )?now| right)?", re.I),
    re.compile(r"(?P<q>(?:what time|when) (?:does|do) (?!(?:my|he|she|it|they|we|you|i|this|that|these|those)\b)(?:the )?.+ (?:open|close|shut)s?(?: (?:today|tomorrow|tonight|on \w+day))?)", re.I),
    re.compile(r"(?:(?:show|tell|read|get|give) me |what(?:'s| is| are) |check |look up )?(?:the |today'?s |this morning'?s )?(?P<q>(?:latest |top |local )?news(?: headlines)?(?: (?:from )?(?:today|this morning|tonight))?)", re.I),
    re.compile(r"find out (?P<q>(?:how|what|when|where|who|why|which)\b(?!.*\b(?:my|this|that|these|i|we|he|she|it|they|you|him|her|them)\b).{8,})", re.I),
    re.compile(r"search for (?P<q>(?:the (?:best|cheapest|latest|nearest|top|fastest|easiest)|a (?:good|cheap|simple|quick|easy)|how to|cheap|recipes?)\b(?!.*\b(?:my|this|that|these|file|folder|document|e-?mail|page)\b).{4,})", re.I),
    re.compile(r"(?P<q>(?!.*\b(?:my|this|that|these)\b)convert .+ (?:dollars|euros|pounds|yen|francs|usd|eur|gbp|rupees|yuan|aud|cad))(?: to .+)?", re.I),
]
CREATE = re.compile(r"(?:create|make|add|start)(?: me)? (?:a |another )?(?:new )?(?:empty )?(?:(?P<folder>folder|directory)|(?:text )?file)(?: (?:on|in) (?:the |my )?(?P<a>desktop|documents|downloads)(?: folder)?)?"
                    r" (?:called|named|with the name) (?P<name>.+?)(?: (?:on|in) (?:the |my )?(?P<b>desktop|documents|downloads)(?: folder)?)?", re.I)
# one unit: factor to metre, kilogram, litre or square metre
MEASURES = [
    {"kilomet(?:er|re)s?|km": 1000, "met(?:er|re)s?": 1, "centimet(?:er|re)s?|cm": .01, "millimet(?:er|re)s?|mm": .001, "miles?": 1609.344, "yards?": .9144, "feet|foot|ft": .3048, "inch(?:es)?": .0254},
    {"kilograms?|kilos?|kg": 1, "grams?": .001, "pounds?|lbs?": .45359237, "ounces?|oz": .028349523125},
    {"lit(?:er|re)s?": 1, "millilit(?:er|re)s?|ml": .001},
    {"gigabytes?|gb": 1e9, "megabytes?|mb": 1e6, "terabytes?|tb": 1e12},
]
CONVERT = re.compile(r"(?:convert|what(?:'s| is| are)|how much (?:is|are))\s+(?P<n>.+?)\s+(?P<a>(?:degrees )?[a-z]+)\s+(?:to|in|into)\s+(?P<b>(?:degrees )?[a-z]+)|"
                     r"how many\s+(?P<b2>[a-z]+)\s+(?:are|is)(?: in)?\s+(?P<n2>.+?)\s+(?P<a2>[a-z]+)", re.I)
# Words to write as they are. "Type my address" or "type hello and send it" is work for Claude.
DICTATE = re.compile(r"type\s+(?P<q>[\"“']?)(?P<t>(?!(?:(?:one|two|1|2|i|ii|a|b) (?:is|are|diabetes|errors?)\b|(?:faster|slower|louder|quieter)\b|my|the|a|an|this|that|it|in|out|up|something|what|whatever|down|some|your|his|her)\b).{2,2000}?)[\"”']?", re.I | re.S)
DO_MORE = re.compile(r"(?:\b(?:and|then)|[,.;])\s+(?:then\s+)?(?:press|hit|send|click|save|open|search|go|submit|close|post|delete|select|copy|paste|make|print|type)\b|"
                     r"\b(?:in|into|to|on|at)\s+(?:the|my|this|that|a|here|there|discord|word|google|slack|whatsapp|notepad|search)\b|\benter\b|[\"\n\\]", re.I)
SEARCH_THERE = re.compile(r"(?:search|look)(?: for| up)?\s+(?P<q>.+)", re.I)
# "Close Chrome, it's frozen": the second part asks for nothing.
REMARK = re.compile(r"^(?:the|i|it|he|she|they|we|you|my|so|because|cause|since|that|this|there)\b.*(?:\b(?:is|are|am|was|were|will|can|can't|cannot|won't|"
                    r"keeps?|hears?|have|has|had|hurts?|needs?|isn't|don't|doesn't|going)\b|'(?:s|m|re|ll|ve)\b)|^so (?:that )?i\b", re.I)
WANTS = re.compile(r"\b(?:can|could|would) you\b|\bplease\b|\bi (?:want|need|would like|'d like)\b|\?|^(?:it|that|this) (?:should|needs to|has to)\b|\bshould\b", re.I)


def number(text: str) -> int | float | None:
    """"twenty five" -> 25, "a" -> 1"""
    text = text.lower().replace("-", " ").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text) if "." in text else int(text)
    if text in {"a", "an"}:
        return 1
    total = part = 0
    parts = [w for w in text.split() if w != "and"]
    if not parts:
        return None
    for w in parts:
        if w in ONES or w in TENS:
            part += ONES.get(w, 0) + TENS.get(w, 0)
        elif w.isdigit():
            part += int(w)
        elif w == "hundred":
            part = max(1, part) * 100
        elif w == "thousand":
            total, part = total + max(1, part) * 1000, 0
        else:
            return None
    return total + part


def duration(text: str) -> int | None:
    """"an hour and a half", "twenty five minutes", "1 minute 30 seconds" in seconds"""
    s = re.sub(r"\b(?:another|about)\b", "", text.lower()).strip()
    s = re.sub(r"^half an? hour$", "30 minutes", s)
    s = re.sub(r"^(.+?) (hour|minute)s? and a half$", lambda m: f"{(number(m[1]) or -1) + .5} {m[2]}s", s)
    s = re.sub(r"^(.+?) and a half (hour|minute)s?$", lambda m: f"{(number(m[1]) or 0) + .5} {m[2]}s", s)
    total, rest = 0.0, s
    while rest:
        m = re.match(r"(?:and )?([a-z0-9. -]+?) ?(second|minute|hour|sec|min)s?\b[ ,]*", rest)
        n = number(m[1]) if m else None
        if n is None:
            return None
        total, rest = total + n * UNITS[m[2]], rest[m.end():]
    return round(total) if 0 < total <= 24 * 3600 else None


def until(text: str, now: dt.datetime | None = None) -> int | None:
    """Seconds to "four thirty", "half past 3", "4:30 pm": the next time the clock shows it."""
    now = now or dt.datetime.now()
    s = text.lower().strip(" .").replace("o'clock", "").replace("a.m", "am").replace("p.m", "pm")
    half = None
    if m := re.search(r"\s*(am|pm)\b\.?|\s+in the (morning|afternoon|evening)|\s+(tonight)", s):
        half = "am" if (m[1] or m[2]) in {"am", "morning"} else "pm"
        s = (s[:m.start()] + s[m.end():]).strip()
    if s in {"noon", "midnight"}:
        h, mi, half = 12, 0, "pm" if s == "noon" else "am"
    elif m := re.fullmatch(r"(half|quarter) (past|to) (.+)", s):
        h, mi = number(m[3]), 30 if m[1] == "half" else 15
        if h is None or (m[1] == "half" and m[2] == "to"):
            return None
        if m[2] == "to":
            h, mi = h - 1 or 12, 45
    elif m := re.fullmatch(r"(\d{1,2})(?::(\d\d))?", s):
        h, mi = int(m[1]), int(m[2] or 0)
    else:
        w = s.replace("-", " ").split()
        h = number(w[0]) if w else None
        mi = number(" ".join(w[1:]).replace("oh ", "")) if len(w) > 1 else 0
        if mi is not None and 0 < mi < 10 and "oh" not in w:
            return None
    if not isinstance(h, int) or not isinstance(mi, int) or not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    if h > 12 or h == 0:
        hours = [h]
    else:
        hours = [h % 12] if half == "am" else [h % 12 + 12] if half == "pm" else [h % 12, h % 12 + 12]
    times = [now.replace(hour=x, minute=mi, second=0, microsecond=0) for x in hours]
    return min(round(((t if t > now else t + dt.timedelta(days=1)) - now).total_seconds()) for t in times)


@lru_cache(1)
def cities() -> dict[str, str]:
    from zoneinfo import available_timezones

    out = {z.rsplit("/", 1)[1].replace("_", " ").lower(): z for z in sorted(available_timezones()) if "/" in z and not z.startswith(("Etc", "SystemV", "posix", "right"))}
    return out | {"new york city": "America/New_York", "nyc": "America/New_York", "la": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
                  "seattle": "America/Los_Angeles", "boston": "America/New_York", "washington": "America/New_York", "miami": "America/New_York", "dallas": "America/Chicago",
                  "houston": "America/Chicago", "beijing": "Asia/Shanghai", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata", "india": "Asia/Kolkata",
                  "japan": "Asia/Tokyo", "germany": "Europe/Berlin", "france": "Europe/Paris", "spain": "Europe/Madrid", "italy": "Europe/Rome",
                  "england": "Europe/London", "the uk": "Europe/London", "munich": "Europe/Berlin", "barcelona": "Europe/Madrid", "china": "Asia/Shanghai"}


OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}


def expression(text: str) -> str | None:
    """"77 times 29" -> "77*29"; also "15 percent of 80", "the square root of 144" """
    s = f" {text.lower().strip(' ?.=')} ".replace(",", "")
    s = re.sub(rf"\b(?:(?:{'|'.join([*ONES, *TENS, 'hundred', 'thousand'])})(?:[ -]+|\b)(?:and (?=(?:{'|'.join([*ONES, *TENS])})\b))?)+",
               lambda m: f" {number(m[0])} ", s)
    s = re.sub(r"(?:the )?square root of ([\d.]+)", lambda m: f"{math.sqrt(float(m[1]))!r}", s)
    s = " ".join(s.split())
    s = re.sub(r"(?<=\d) (?:dollars?|euros?|pounds?)\b|[$€£](?=\d)|^an? (?=\d)", "", s)
    s = re.sub(r"([\d.]+) ?(?:%|percent) (?:tip )?(?:of|on)", r"\1 / 100 *", s)
    s = f" {s} "
    for word, op in (("multiplied by", "*"), ("divided by", "/"), ("times", "*"), ("plus", "+"), ("minus", "-"), ("over", "/"), ("x", "*"), ("×", "*"), ("÷", "/")):
        s = re.sub(rf"(?<=[\d) ]){re.escape(word)}(?=[\d( ])", op, s)
    if re.search(r"\d-\d", text):
        return None  # 9-11 is a date or a name
    if not re.fullmatch(r"[\d.+\-*/() ]{3,80}", s) or not re.search(r"\d\s*[-+*/]\s*[\d(]|^\s*\d+\.\d+\s*$", s) or "**" in s or "//" in s:
        return None
    return s.replace(" ", "")


def calculate(text: str) -> str | None:
    s = expression(text)
    if s is None:
        return None

    def value(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](value(n.left), value(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -value(n.operand)
        raise ValueError

    try:
        result = value(ast.parse(s.strip(), mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
        return None
    result = round(result, 6)
    return f"{int(result):,}" if result == int(result) else f"{result:,}"


def say(text: str) -> Command:
    return Command("say", {"text": text}, f'say "{text}"')


AND_DO = re.compile(r"\b(?:and|then)\s+(?:then\s+)?(?:book|open|buy|order|send|tell|show|play|click|close|write|type|save|copy|put|add|make|read|download|reserve|call|e-?mail|message|print|set)\b", re.I)


def facts(s: str) -> Command | None:
    if AND_DO.search(s):
        return None
    for p in FACTS:
        if m := p.fullmatch(s):
            from .desktop import apps as _apps

            target = _apps.search("google", s if "convert" in s.lower()[:8] else m["q"])
            return Command("open", {"target": target, "text": target, "search": True}, f'open "{target}"')
    return None


def create(s: str) -> Command | None:
    m = CREATE.fullmatch(s)
    if not m or re.search(r"\b(?:and|then|with|from)\b", m["name"], re.I):
        return None
    cmd = parse_line(f'system {"newfolder" if m["folder"] else "newfile"} {(m["a"] or m["b"] or "desktop").lower()} "{m["name"].strip()}"')
    return cmd if isinstance(cmd, Command) else None


def question(s: str) -> Command | None:
    if m := TIME.fullmatch(s):
        if not m["city"]:
            return say(f"It is {dt.datetime.now():%H:%M}.")
        zone = cities().get(m["city"].lower().strip())
        if zone is None:
            return None
        from zoneinfo import ZoneInfo

        return say(f"It is {dt.datetime.now(ZoneInfo(zone)):%H:%M, %A} in {m['city'].strip().title()}.")
    if DATE.fullmatch(s):
        now = dt.datetime.now()
        return say(f"Today is {now:%A}, {now.day} {now:%B %Y}.")
    if SPACE.fullmatch(s):
        free = shutil.disk_usage(Path.home())
        return say(f"{free.free / 1e9:.0f} GB of {free.total / 1e9:.0f} GB are free.")
    if BATTERY.fullmatch(s):
        for f in Path("/sys/class/power_supply").glob("BAT*/capacity"):
            return say(f"The battery is at {f.read_text().strip()} %.")
        return None
    m = SUM.fullmatch(s)
    answer = calculate(m[1] if m else s)
    return say(f"{answer}") if answer is not None else None


def convert(s: str) -> Command | None:
    m = CONVERT.fullmatch(s)
    if not m:
        return None
    n, a, b = number(m["n"] or m["n2"]), (m["a"] or m["a2"]).lower(), (m["b"] or m["b2"]).lower()
    if n is None:
        return None
    heat = [w.removeprefix("degrees ") for w in (a, b)]
    if heat == ["celsius", "fahrenheit"]:
        return say(f"{n:g} °C is {n * 9 / 5 + 32:.4g} °F.")
    if heat == ["fahrenheit", "celsius"]:
        return say(f"{n:g} °F is {(n - 32) * 5 / 9:.4g} °C.")
    for group in MEASURES:
        have, want = (next((f for names, f in group.items() if re.fullmatch(names, u)), None) for u in (a, b))
        if have and want:
            return say(f"{n:g} {a} is {n * have / want:,.6g} {b}.")
    return None


def words(s: str) -> Command | None:
    """What a word means, how it is spelled."""
    if m := SPELL.fullmatch(s):
        word = m["w"] or m["x"]
        return None if THINGS.fullmatch(word) else say(f"{word.lower()}: {' '.join(word.upper())}")
    if (m := MEANING.fullmatch(s)) and not THINGS.fullmatch(m["a"] or m["b"]):
        from .desktop import apps as _apps

        target = _apps.search("google", f"define {m['a'] or m['b']}")
        return Command("open", {"target": target, "text": target}, f'open "{target}"')
    return None


def dictate(request: str) -> Command | None:
    """"type dear Margaret, thank you": the whole request, never a part of one."""
    m = DICTATE.fullmatch(request.strip())
    if not m or DO_MORE.search(m["t"]):
        return None
    return Command("type", {"text": m["t"]}, f'type "{m["t"]}"')


def sum_to_type(s: str) -> str | None:
    """"calculate 12 times 34" -> "12*34=" for a calculator that was just opened"""
    m = SUM.fullmatch(s.strip(" .!,"))
    e = expression(m[1]) if m else None
    return f"{e}=" if e and len(e) <= 30 and calculate(m[1]) else None


def reminder(s: str) -> Command | None:
    for p in REMIND:
        if m := p.fullmatch(s):
            when = m["when"]
            if re.search(r"\b(?:tomorrow|tonight|today|\w+day|next|every|each|morning|evening|week|month)\b", m["what"], re.I):
                return None  # more than a time of the next 24 hours
            seconds = duration(when[3:]) if when.lower().startswith("in ") else until(when[3:])
            return remind(seconds, m["what"]) if seconds else None
    if re.search(r"\b(?:timer|alarm|countdown)\b", s, re.I):
        rest = re.sub(r"^(?:(?:set|start|make|create|give)(?: me)? )?(?:an? (?!hour|half)|the |another )?", "", s, flags=re.I)
        rest = re.sub(r"\s+(?:so|because|to)\b.*$", "", rest, flags=re.I)  # not "and": "an hour and a half"
        if (m := re.fullmatch(r"alarm (?:for|at) (.+)", rest, re.I)) and (seconds := until(m[1])):
            return remind(seconds, "This is your alarm.")
        if m := re.fullmatch(r"(?:(?:timer|alarm|countdown) (?:for |of |in )?(?P<a>.+)|(?P<b>.+?)[ -](?:timer|countdown|alarm))", rest, re.I):
            seconds = duration((m["a"] or m["b"]).replace("-", " "))
            return remind(seconds, "The time is up.") if seconds else None
    return None


def remind(seconds: int, text: str) -> Command:
    text = re.sub(r'["\n]', " ", text).strip()[:200]
    return Command("system", {"what": "remind", "value": str(seconds), "text": text}, f'system remind {seconds} "{text}"')


def match(s: str, apps) -> Command | None:
    """s: one clause; apps: AppIndex"""
    full, s = s, s.strip(" .!?,")
    short = _TAIL.sub("", s)
    for text in dict.fromkeys((s, short)):
        for pattern, line in _RULES:
            m = pattern.fullmatch(text)
            if not m:
                continue
            got = {k: v for k, v in m.groupdict().items() if not re.fullmatch(r"[sn]\d+", k)}
            span, count = (next((v for k, v in m.groupdict().items() if v and re.fullmatch(rf"{x}\d+", k)), "") for x in "sn")
            if count:
                n = number(count)
                if not isinstance(n, int) or n > 100:
                    return None
                got["n"] = str(n)
            got["s"] = str(duration(span.replace("few", "10")) or "") if span else ""
            cmd = parse_line(line.format(**got).strip())
            return cmd if isinstance(cmd, Command) else None
    if PRIVATE.fullmatch(s):
        app = apps.usual("browser")
        return Command("open", {"app": app, "text": app.name, "private": True}, f'open "{app.name}" in a private window') if app else None
    if m := CLOSE.fullmatch(s):
        if CURRENT.fullmatch(m["what"]) or CURRENT_SHORT.fullmatch(s):
            return parse_line("window close")
        app = apps.find_open(re.sub(r"^(?:the|my)\s+|\s+(?:app|window|program)$", "", m["what"], flags=re.I))
        return Command("window", {"action": "close", "app": app.name}, f'window close "{app.name}"') if app else None
    if WEATHER.fullmatch(s):
        from .desktop import apps as _apps

        place = re.search(r"\bin ([a-z .'-]+)$", s, re.I)
        when = re.search(r"\b(tomorrow|tonight|this (?:morning|afternoon|evening|weekend|week)|next week|on \w+day|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", s, re.I)
        target = _apps.search("google", " ".join(["weather", *([when[1]] if when else []), *([place[1]] if place else [])]))
        return Command("open", {"target": target, "text": target}, f'open "{target}"')
    asked = ASK.sub("", s)
    if asked != s and (cmd := match(asked, apps)) is not None and (cmd.verb == "say" or cmd.raw == "system playing now"):
        return cmd
    return reminder(s) or words(s) or convert(s) or create(s) or question(full.strip()) or facts(s)


REASON = re.compile(r"^(?:i (?:need|want|have|'ve got|would like) to\b(?!.*\b(?:see|hear|listen|watch|read|find|play|open)\b)|sorry\b|thanks?\b|thank you\b|people\b|someone\b|everyone\b|no one\b)", re.I)


def is_remark(text: str, after: str = "open") -> bool:
    """Words after a finished request that ask for nothing. "I need to" is a
    reason after "pause", and a request after "open"."""
    s = text.strip(" .!?,")
    if after != "open" and len(s.split()) <= 14 and "?" not in text and REASON.search(s) and not re.search(r"\b(?:and|then|you|please)\b", s, re.I):
        return True
    return len(s.split()) <= 12 and "?" not in text and bool(REMARK.search(s)) and not WANTS.search(s)
