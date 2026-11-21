import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";

// Discord bot → notifications. The bot lives on the Pi and raises a panel
// notification for mentions, DMs to the bot, and watched channels.
export default function DiscordPanel({ onToast }) {
  const [st, setSt] = useState(null);
  const [form, setForm] = useState({ token: "", user_id: "", watch: "", max_length: 120 });
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await api.discord();
      setSt(d);
      setForm((f) => ({
        ...f,
        user_id: d.settings.user_id || "",
        watch: (d.settings.watch_channels || []).join("\n"),
        max_length: d.settings.max_length || 120,
      }));
    } catch (e) {
      onToast(`Couldn't load Discord settings: ${e.message}`, true);
    }
  }, [onToast]);

  useEffect(() => {
    load();
    const t = setInterval(() => !document.hidden && load(), 5000);
    return () => clearInterval(t);
  }, [load]);

  const patch = async (p) => {
    setBusy(true);
    try {
      const d = await api.updateDiscord(p);
      setSt(d);
      if (p.token) setForm((f) => ({ ...f, token: "" }));
      onToast("Discord settings saved");
    } catch (e) {
      onToast(`Save failed: ${e.message}`, true);
    } finally {
      setBusy(false);
    }
  };

  if (!st) return <p className="field-hint">Loading…</p>;
  const s = st.settings;
  const dot = !st.available ? "err" : st.connected ? "live" : s.enabled ? "warn" : "";
  const state = !st.available
    ? "discord.py not installed"
    : st.connected
    ? `Connected as ${st.bot} · ${st.servers} server${st.servers === 1 ? "" : "s"}`
    : s.enabled
    ? st.error
      ? `Error: ${st.error}`
      : "Connecting…"
    : "Off";

  return (
    <div className="discord-panel">
      <div className="settings-section">
        <h4 className="sub">Have a bot already? Point it here</h4>
        <p className="field-hint">
          The simplest integration is your own bot POSTing to the panel — no token on the Pi, and you keep your
          bot's logic. From wherever it runs (same LAN, or Tailscale):
        </p>
        <pre className="code-block">{`POST http://<pi>:8000/api/notifications
{ "title": "Alex · #general", "message": "ready to play?",
  "source": "discord", "color": "#5865F2", "priority": 1, "duration": 6 }`}</pre>
        <p className="field-hint">
          Full discord.py / discord.js examples are in <code>docs/NOTIFICATIONS.md</code>. Everything below is the
          optional built-in bridge for when you don't want to run your own bot.
        </p>
      </div>
      <p className="status-line">
        <span className={`onair-dot ${dot}`} aria-hidden="true" /> {state}
      </p>
      {!st.available && (
        <p className="field-hint">
          The built-in bridge needs its library on the Pi (optional, not installed by default):{" "}
          <code>backend/.venv/bin/pip install "discord.py==2.4.0"</code>, then restart the service.
        </p>
      )}

      <div className="settings-section">
        <h4 className="sub">Bot</h4>
        <p className="field-hint">
          One-time setup: <b>discord.com/developers</b> → New Application → <b>Bot</b> → Reset Token (paste below)
          → turn on <b>Message Content Intent</b> → OAuth2 ▸ URL Generator: scope <code>bot</code>, permissions
          "View Channels" + "Read Message History" → open the URL to invite it to your server.
        </p>
        <div className="control">
          <label>Bot token {s.token_set && <span className="val">(set — leave blank to keep)</span>}</label>
          <input
            type="password"
            value={form.token}
            placeholder={s.token_set ? "••••••••" : "paste the bot token"}
            onChange={(e) => setForm((f) => ({ ...f, token: e.target.value }))}
            autoComplete="off"
          />
        </div>
        <div className="control">
          <label>Your Discord user ID</label>
          <input
            type="text"
            value={form.user_id}
            placeholder="e.g. 123456789012345678"
            onChange={(e) => setForm((f) => ({ ...f, user_id: e.target.value }))}
          />
          <p className="field-hint">Discord ▸ Settings ▸ Advanced ▸ Developer Mode, then right-click your name ▸ Copy User ID. Needed for mention alerts.</p>
        </div>
      </div>

      <div className="settings-section">
        <h4 className="sub">Notify me for</h4>
        <label className="checkbox">
          <input type="checkbox" checked={s.notify_mentions} onChange={(e) => patch({ notify_mentions: e.target.checked })} />
          Mentions of me (or my roles) in servers the bot is in
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={s.notify_dms} onChange={(e) => patch({ notify_dms: e.target.checked })} />
          Direct messages sent to the bot
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={s.notify_everyone} onChange={(e) => patch({ notify_everyone: e.target.checked })} />
          @everyone / @here
        </label>
        <div className="control">
          <label>Watch channels (every message) — channel IDs, one per line</label>
          <textarea
            rows={3}
            value={form.watch}
            onChange={(e) => setForm((f) => ({ ...f, watch: e.target.value }))}
            placeholder="right-click a channel ▸ Copy Channel ID"
          />
        </div>
        <div className="control">
          <label>Max message length on the panel</label>
          <input type="number" min="20" max="400" value={form.max_length} onChange={(e) => setForm((f) => ({ ...f, max_length: Number(e.target.value) || 120 }))} />
        </div>
        <p className="field-hint">
          A bot can only see servers it was invited to and DMs sent to <em>it</em> — Discord doesn't let bots read your personal DMs from other people.
          For those, use the browser extension's notification forwarding (extension options ▸ Forward web notifications).
        </p>
      </div>

      <div className="actions">
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            patch({
              token: form.token || undefined,
              user_id: form.user_id,
              watch_channels: form.watch.split(/\r?\n/).map((x) => x.trim()).filter(Boolean),
              max_length: form.max_length,
              enabled: true,
            })
          }
        >
          {s.enabled ? "Save & reconnect" : "Save & connect"}
        </button>
        {s.enabled && (
          <button disabled={busy} onClick={() => patch({ enabled: false })}>Disconnect</button>
        )}
      </div>
      {st.last_event && <p className="field-hint">Last: {st.last_event}</p>}
    </div>
  );
}
