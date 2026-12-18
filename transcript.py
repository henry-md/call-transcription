"""Render the same speaker turns for reading and local audio playback."""

import math
import re
from html import escape
from pathlib import Path
from string import Template


def timestamp(seconds):
    minutes, hundredths = divmod(round(seconds * 100), 6000)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes:02}:{hundredths // 100:02}.{hundredths % 100:02}"


def _markdown(value):
    # Keep caller-supplied text on one line and disable links, embeds and HTML.
    plain = escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\*_`\[\]()!|#~])", r"\\\1", plain)


def render_markdown(segments, note, title):
    lines = [f"# {_markdown(title)}", f"> {_markdown(note)}"]
    for turn in segments:
        lines.append(f"[{timestamp(turn['start'])}] **{_markdown(turn['speaker'])}** "
                     f"{_markdown(turn['text'])}")
    if not segments:
        lines.append("No speech detected.")
    return "\n\n".join(lines) + "\n"


def render_html(segments, note, title):
    colors = {}
    rows = []
    for turn in segments:
        start, end = float(turn["start"]), float(turn["end"])
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
            raise ValueError("Invalid transcript interval.")
        speaker = turn["speaker"]
        color = colors.setdefault(speaker, len(colors) % 6)
        rows.append(
            f'<button type="button" class="turn c{color}" data-start="{start}" data-end="{end}">'
            f'<span class="time">{timestamp(start)}</span> '
            f'<strong>{escape(speaker)}</strong> <span>{escape(turn["text"])}</span></button>'
        )
    search = Path(__file__).with_name("transcript_search.bundle.js").read_text(encoding="utf-8")
    return _PAGE.substitute(title=escape(title), note=escape(note), search=search,
                            turns="\n".join(rows) or "<p>No speech detected.</p>")


_PAGE = Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; media-src 'self' file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>$title | Transcript</title>
<style>
:root { color-scheme: light dark; --page: #fafaf7; --ink: #202727; --quiet: #586566; --line: #dbdfdc }
.c0 { --speaker: #006862 } .c1 { --speaker: #924018 } .c2 { --speaker: #6840a4 }
.c3 { --speaker: #1d56a5 } .c4 { --speaker: #9d245e } .c5 { --speaker: #48621a }
@media (prefers-color-scheme: dark) {
  :root { --page: #171c1d; --ink: #f1f4f3; --quiet: #b1bfbe; --line: #394041 }
  .c0 { --speaker: #75e1cd } .c1 { --speaker: #ffb489 } .c2 { --speaker: #ceb1ff }
  .c3 { --speaker: #92beff } .c4 { --speaker: #ffa7cf } .c5 { --speaker: #c2db80 }
}
body { margin: auto; max-width: 50rem; padding: 2.5rem 4vw 5rem; background: var(--page);
       color: var(--ink); font: 1rem/1.55 system-ui, sans-serif; overflow-wrap: anywhere }
header, .controls, .time { color: var(--quiet); font-size: .875rem }
header b { font-size: .75rem; letter-spacing: .12em; text-transform: uppercase }
h1 { color: var(--ink); font-size: clamp(1.6rem, 5vw, 2.4rem); line-height: 1.16;
     letter-spacing: -.03em; margin: .4rem 0 .6rem }
.controls { position: sticky; top: 0; z-index: 1; background: var(--page); padding: 1.2rem 0 .85rem;
            border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap;
            align-items: center; justify-content: space-between; gap: .6rem }
audio { width: 100% }
input { accent-color: var(--ink); vertical-align: middle }
label, button { cursor: pointer }
.search { display: flex; align-items: center; gap: .65rem; width: 100%; min-width: 0;
          padding: .55rem .8rem; border: 1px solid var(--line); border-radius: .65rem;
          background: color-mix(in srgb, var(--ink) 3%, var(--page)) }
.search:focus-within { outline: 2px solid var(--ink); outline-offset: 1px }
.search svg { flex: none }
#search { flex: 1; min-width: 0; border: 0; padding: 0; outline: none; color: var(--ink);
          background: transparent; font: 1rem/1.6 system-ui, sans-serif }
#search::placeholder { color: var(--quiet) }
#search::-webkit-search-cancel-button { display: none }
#count { font-variant-numeric: tabular-nums; white-space: nowrap }
kbd { border: 1px solid var(--line); padding: 0 .4rem; border-radius: .3rem; font: inherit }
#clear { border: 0; border-left: 1px solid var(--line); padding: .2rem 0 .2rem .65rem;
         color: var(--ink); background: transparent; font: inherit; font-weight: 600 }
#clear:hover { text-decoration: underline }
#empty { text-align: center; color: var(--quiet); margin: 2rem 0 }
mark { color: #392600; background: #ffe394; border-radius: .2rem }
[hidden] { display: none !important }
.turn { color: inherit; background: transparent; border: 0; border-bottom: 1px solid var(--line);
        font: inherit; width: 100%; text-align: left; padding: 1rem .75rem;
        overflow-wrap: anywhere; scroll-margin-top: 13rem;
        display: grid; grid-template-columns: 6rem 8rem 1fr; gap: .25rem .75rem; align-items: baseline }
.turn:hover { background: color-mix(in srgb, var(--speaker) 5%, transparent) }
.turn[aria-current] { background: color-mix(in srgb, var(--speaker) 11%, transparent);
                      box-shadow: inset 4px 0 var(--speaker) }
.turn:focus-visible { outline: 2px solid var(--speaker); outline-offset: -2px }
strong { color: var(--speaker); font-size: .9rem }
.time { font-variant-numeric: tabular-nums }
@media (max-width: 38rem) {
  body { padding-top: 1.5rem }
  .controls { padding-top: .6rem }
  .search { gap: .45rem; padding: .5rem .6rem }
  kbd { display: none }
  .turn { grid-template-columns: auto 1fr; scroll-margin-top: 15rem }
  .turn span:last-child { grid-column: 1 / -1 }
}
@media (max-height: 26rem) { .controls { position: static } }
</style>
</head>
<body>
<header><b>Transcript</b><h1>$title</h1>$note</header>
<div class="controls">
  <audio controls preload="metadata" src="audio.mp3" aria-label="Call recording"></audio>
  <span id="hint" role="status">Select a line to play from that point.</span>
  <label><input type="checkbox" checked> Follow playback</label>
  <div class="search" role="search">
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
      <circle cx="8.5" cy="8.5" r="6.3"/><path d="M13 13l5 5" stroke-linecap="round"/>
    </svg>
    <input type="search" id="search" aria-label="Search transcript and speakers" aria-controls="lines"
           placeholder="Search words or speakers" maxlength="256" autocomplete="off" spellcheck="false" aria-keyshortcuts="/">
    <span id="count" role="status"></span>
    <kbd aria-hidden="true">/</kbd>
    <button type="button" id="clear" aria-label="Clear search" hidden>Clear</button>
  </div>
</div>
<p id="empty" hidden>Try fewer words or a speaker’s name.</p>
<div id="lines">
<main>
$turns
</main>
</div>
<script>
const player = document.querySelector('audio');
const follow = document.querySelector('input[type="checkbox"]');
const controls = document.querySelector('.controls');
const hint = document.getElementById('hint');
const turns = Array.from(document.querySelectorAll('.turn'), button => {
  const start = Number(button.dataset.start), end = Number(button.dataset.end);
  button.addEventListener('click', () => {
    player.currentTime = start;
    update();
    player.play().catch(() => {
      if (!player.error) hint.textContent = 'Press play to resume.';
    });
  });
  return { button, start, end };
});

function reveal(button) {
  const rect = button.getBoundingClientRect();
  const top = Math.max(0, controls.getBoundingClientRect().bottom);
  if (rect.top < top || rect.bottom > innerHeight) scrollBy(0, rect.top - top);
}

function update() {
  const time = player.currentTime;
  // Several participants can speak at once. Clear all highlights in silent gaps.
  for (const turn of turns) {
    const active = !player.ended && turn.start <= time && time < turn.end;
    if (turn.active === active) continue;
    turn.active = active;
    if (!active) {
      turn.button.removeAttribute('aria-current');
      continue;
    }
    turn.button.setAttribute('aria-current', 'time');
    if (follow.checked && !player.paused && !turn.button.hidden) reveal(turn.button);
  }
}
for (const event of ['timeupdate', 'seeking', 'seeked', 'play', 'ended']) {
  player.addEventListener(event, update);
}
function audioError() {
  hint.textContent = 'Check that audio.mp3 is beside this page and playable.';
}
player.addEventListener('error', audioError);
if (player.error) audioError();

$search
TranscriptSearch.enableSearch(turns, reveal);
</script>
</body>
</html>
""")
