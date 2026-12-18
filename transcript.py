"""Render the same speaker turns for reading and local audio playback."""

import math
import re
from html import escape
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
    return _PAGE.substitute(title=escape(title), note=escape(note),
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
.controls { position: sticky; top: 0; background: var(--page); padding: 1.2rem 0 .85rem;
            border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap;
            align-items: center; justify-content: space-between; gap: .6rem }
audio { width: 100% }
input { accent-color: var(--ink); vertical-align: middle }
label, button { cursor: pointer }
.turn { color: inherit; background: transparent; border: 0; border-bottom: 1px solid var(--line);
        font: inherit; width: 100%; text-align: left; padding: 1rem .75rem;
        overflow-wrap: anywhere; scroll-margin-top: 9rem;
        display: grid; grid-template-columns: 6rem 8rem 1fr; gap: .25rem .75rem; align-items: baseline }
.turn:hover { background: color-mix(in srgb, var(--speaker) 5%, transparent) }
.turn[aria-current] { background: color-mix(in srgb, var(--speaker) 11%, transparent);
                      box-shadow: inset 4px 0 var(--speaker) }
.turn:focus-visible { outline: 2px solid var(--speaker); outline-offset: -2px }
strong { color: var(--speaker); font-size: .9rem }
.time { font-variant-numeric: tabular-nums }
@media (max-width: 38rem) {
  body { padding-top: 1.5rem }
  .turn { grid-template-columns: auto 1fr }
  .turn span:last-child { grid-column: 1 / -1 }
}
</style>
</head>
<body>
<header><b>Transcript</b><h1>$title</h1>$note</header>
<div class="controls">
  <audio controls preload="metadata" src="audio.mp3" aria-label="Call recording"></audio>
  <span id="hint" role="status">Select a line to play from that point.</span>
  <label><input type="checkbox" checked> Follow playback</label>
</div>
<main>
$turns
</main>
<script>
const player = document.querySelector('audio');
const follow = document.querySelector('input');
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
    if (follow.checked && !player.paused) {
      const rect = turn.button.getBoundingClientRect();
      const top = controls.getBoundingClientRect().bottom;
      if (rect.top < top || rect.bottom > innerHeight) scrollBy(0, rect.top - top);
    }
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
</script>
</body>
</html>
""")
