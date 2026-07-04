# Media & volume
triggers: play, pause, volume, mute, unmute, louder, quieter, turn it up, turn it down, next track, previous track, skip, music, song, spotify, youtube, video, watch, movie
---
Media & volume keys work in ANY app via `press_keys` — no need to focus the player:
- `press_keys "playpause"`   ·   `press_keys "nexttrack"` / `"prevtrack"`
- `press_keys "volumeup"` / `"volumedown"` / `"volumemute"`
  (call volumeup/volumedown a few times for a big change — each step is small)

To pick WHAT to play, use the BROWSER tools (see the Browser how-to):
- YouTube: `browser_open "https://www.youtube.com/results?search_query=<query>"`, `browser_read`,
  `browser_click` the first video. In a video: `browser_key "k"` (play/pause), `"f"` (fullscreen),
  `"j"`/`"l"` (seek back/forward).
- Spotify web: `browser_open "https://open.spotify.com"`, `browser_read`, search & click.

Prefer the media keys for simple play/pause/volume; use the browser only to choose the content.
