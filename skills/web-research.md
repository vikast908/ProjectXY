# Web research
triggers: search, look up, google, find out, latest, news, research, weather, price, how to, define, definition, when is, who is, what's the, current
---
When the user wants current or factual info, actually check the web with the BROWSER tools —
don't answer from memory.
1. `browser_open "https://www.google.com/search?q=<query>"` (url-encode spaces as +), then `browser_read`.
2. Read the results in the page text; pick the 1-3 most relevant.
3. For depth, `browser_open` a promising result, `browser_read`, pull out the specific facts.
4. Synthesize a SHORT spoken answer — lead with the answer; name the source briefly
   ("according to <site>") only when it matters.

For quick facts (weather, definitions, conversions, scores) the Google results page text is
usually enough — read it and answer without opening another page. Don't read raw URLs or long
quotes aloud. If results are thin or sources disagree, say so.
