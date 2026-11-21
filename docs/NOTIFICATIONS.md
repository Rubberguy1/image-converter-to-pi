# Notifications: getting them onto the panel

Anything that can make an HTTP request can raise a notification. It shows as a
pop-up banner, or, if the scene has a sprite that presents notifications, the
sprite says it in a speech bubble (and comes on screen for it if it's set to
hide when idle). Sources can be muted individually in Settings ▸ Notifications.

## The endpoint

```
POST http://<pi>:8000/api/notifications
Content-Type: application/json

{ "title": "Alex", "message": "ready to play?", "source": "sms",
  "color": "#1A73E8", "duration": 6, "priority": 1 }
```

Only `title` or `message` is required. `source` is a short tag shown on the
banner and used for muting. `color` is the accent. `duration` is seconds (1–120)
and `priority` 0–10 (higher jumps the queue).

The backend has no login, so only expose it on your LAN or over Tailscale.

## Discord

Two ways, covering different things:

| | Browser extension forwarding | Bot on the Pi |
|---|---|---|
| Your personal DMs from friends | ✅ (Discord shows a desktop notification) | ❌ Discord doesn't allow bots to read them |
| Mentions of you in servers | ✅ | ✅ |
| Every message in chosen channels | ❌ | ✅ |
| Needs | Discord open in a tab of a browser with the extension, tab not focused | A bot token + the bot invited to your server |

**Extension:** extension options ▸ *Forward web notifications* ▸ keep
`discord.com` in the list. Discord must be allowed to show notifications in the
browser (Discord ▸ User Settings ▸ Notifications ▸ Enable Desktop
Notifications) and only raises them for a tab that isn't focused.

**Bot:** Settings ▸ Discord in the web app has the steps. In short:
discord.com/developers → New Application → Bot → Reset Token → enable *Message
Content Intent* → OAuth2 URL Generator (scope `bot`, permissions View Channels +
Read Message History) → invite → paste the token and your user ID → Save &
connect. The bot needs `discord.py` on the Pi (in requirements.txt; `deploy/update.sh` installs it).

## Text messages from your phone

**Android:** open [messages.google.com/web](https://messages.google.com/web)
in the browser that has the extension, pair it with Google Messages on the
phone, allow notifications, and keep the tab open (it can be in the background).
Every incoming SMS/RCS shows as a desktop notification, and the extension
forwards it with source `sms`.

**iPhone:** there's no web client for iMessage, so send them straight from the
phone with a Shortcuts automation (the phone must be able to reach the Pi:
same Wi-Fi, or Tailscale on both):

1. Shortcuts ▸ Automation ▸ **+** ▸ **Message** ▸ "When I get a message"
   (you can restrict to specific senders) ▸ Run Immediately.
2. Action **Get Contents of URL**:
   - URL `http://<pi>:8000/api/notifications`, Method **POST**, Request Body **JSON**
   - fields: `title` = *Shortcut Input ▸ Sender*, `message` = *Shortcut Input ▸ Content*,
     `source` = `sms`, `color` = `#34C759`.
3. Done. Test by texting yourself.

Any Android automation app works the same way (MacroDroid / Tasker: trigger
"SMS received" → action "HTTP request" POST with the JSON above).

## Other sources

- **Home Assistant:** a `rest_command` pointing at the endpoint, called from any
  automation (doorbell, washing machine done, someone home).
- **ntfy / Pushover style:** point a webhook at the endpoint, or forward from a
  small script.
- **Anything with a browser**: the extension's forwarding list accepts any
  site — add `web.whatsapp.com`, `web.telegram.org`, `app.slack.com`,
  `mail.google.com`, or your own web app.
- **Scripts / CI:**
  ```bash
  curl -X POST http://raspberrypi.local:8000/api/notifications \
    -H 'Content-Type: application/json' \
    -d '{"title":"Build","message":"main passed","source":"ci","color":"#33d6a6"}'
  ```
