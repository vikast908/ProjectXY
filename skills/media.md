# Media & volume
triggers: play, pause, resume, stop, volume, mute, unmute, louder, quieter, turn it up, turn it down, next track, previous track, skip, music, song, spotify, youtube, video, watch, movie
description: play/pause/stop/seek or change the volume of a video or song, especially one already on screen
---
Media keys work in ANY app via `press_keys`, EVEN when a browser is focused (they're exempt from the
browser lock and control the foreground player directly — no need to focus, read, or navigate to it).

**If a video/song is ALREADY on the screen** and the user says play / pause / resume / stop / louder /
skip: this is ONE step — just press the media key. Do NOT call capture_screen, browser_read, browser_open,
or browser_click for this, and do NOT guess a video URL:
- `press_keys "playpause"`  (play or pause the current video)
- `press_keys "volumeup"` / `"volumedown"` / `"volumemute"`  (repeat up/down a few times for a big change)
- `press_keys "nexttrack"` / `"prevtrack"`

Note: your `browser_*` tools may drive a SEPARATE automation browser, not the tab the user is watching —
so for controlling something already on their screen, media keys are correct and reliable; browser tools
are not.

Only when nothing suitable is on screen yet, use the BROWSER tools to CHOOSE content:
- YouTube: `browser_open "https://www.youtube.com/results?search_query=<query>"`, `browser_read`,
  `browser_click` the first video. In a video, `browser_key "k"` = play/pause, `"f"` = fullscreen,
  `"j"`/`"l"` = seek. If a `browser_click` times out, do NOT repeat it — press `"k"` (or the playpause
  media key) instead.
- Spotify web: `browser_open "https://open.spotify.com"`, `browser_read`, search & click.
