# Browser
triggers: browser, chrome, tab, tabs, url, website, web, page, link, google, search, youtube, open site, on the internet, online, navigate, post, write a post, draft, compose, publish, share, linkedin, twitter, tweet, facebook, instagram, reddit, message, comment, reply, feed, profile, sign in, log in, fill, form, type in
---
For ANYTHING on the web, use the BROWSER tools. They drive Chrome directly and are
far more reliable than looking at the screen. Do NOT use capture_screen / click_target
for web pages.

Core loop: **browser_read → act by number → browser_read again to check it worked.**

Tools:
- `browser_tabs` — list open tabs, each with a #. `browser_switch_tab(#)` focuses one.
- `browser_open(url)` — go to a site in the active tab (e.g. "github.com").
- `browser_read` — ALWAYS call before clicking/typing. Returns the page's interactive
  elements, each with a # and label, plus the page text. The numbers are only valid
  until the page changes — re-read after any navigation or a click that reloads.
- `browser_click(#)` — click the element with that number.
- `browser_type(#, text)` — type into the field with that number.
- `browser_key(keys)` — a keyboard shortcut on the page: "Enter", "Control+Enter", "Escape".
- `browser_wait(seconds OR text)` — pause N seconds, or wait until some text appears.

NEVER use `capture_screen`, `scroll`, `click_element`, `type_text`, or `press_keys` on a web
page. `capture_screen` on a browser only shows the browser's frame (tabs/buttons), NOT the page —
you'll be blind and scroll forever. And `type_text` types into whatever OS window has focus, so it
can land in the WRONG app (e.g. a terminal). Web = `browser_read` / `browser_click` / `browser_type`
only; these target the page element directly regardless of focus.

Writing a post / comment / message (LinkedIn, X, Reddit, etc.):
1. `browser_read` the page and find the composer trigger in the element list — e.g. "Start a post",
   "Create post", "Tweet", "What's on your mind", a text box or `contenteditable`.
2. `browser_click` it, then `browser_read` again (the composer/dialog just opened — indices changed).
3. `browser_type(#, "<the text>")` into the post/body field. `browser_read` to CONFIRM your text is in.
4. Read the drafted text back to the user and `ask_user` to confirm before posting/sending.
5. On yes, `browser_click` the Post/Send/Tweet button (or `browser_key "Control+Enter"`), then
   `browser_read` to confirm it posted. Never post/send without the confirm.

Habits:
- To search the web: `browser_open("https://www.google.com/search?q=...")`, then browser_read.
- After typing into a search/URL box, `browser_key("Enter")`, then browser_wait / browser_read.
- If `browser_click` returns an error, the page changed — call browser_read again; the
  numbers are different now.
- Verify: after finishing, browser_read and confirm what you see before reporting success.
- Login state: this may be a fresh automation Chrome, so a site can show a sign-in page. If
  browser_read shows you're signed out of a site the task needs, tell the user to log in in
  this browser window (don't try to type their password) — the login then persists.
