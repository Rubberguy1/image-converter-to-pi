const ext = globalThis.browser ?? globalThis.chrome;

const $ = (id) => document.getElementById(id);
const statusEl = $("status");

function setStatus(msg, cls) {
  statusEl.textContent = msg;
  statusEl.className = cls || "";
}

const DEFAULT_NOTIF_HOSTS = [
  "discord.com", "messages.google.com", "web.whatsapp.com", "web.telegram.org",
  "app.slack.com", "teams.microsoft.com", "mail.google.com",
];

async function load() {
  const d = await ext.storage.local.get(["baseUrl", "enabled", "notifEnabled", "notifHosts"]);
  $("baseUrl").value = d.baseUrl || "";
  $("enabled").checked = d.enabled !== false;
  $("notifEnabled").checked = d.notifEnabled === true;
  $("notifHosts").value = (Array.isArray(d.notifHosts) ? d.notifHosts : DEFAULT_NOTIF_HOSTS).join("\n");
}

async function save() {
  const baseUrl = $("baseUrl").value.trim();
  const notifHosts = $("notifHosts").value.split(/\r?\n/).map((s) => s.trim().toLowerCase()).filter(Boolean);
  await ext.storage.local.set({
    baseUrl,
    enabled: $("enabled").checked,
    notifEnabled: $("notifEnabled").checked,
    notifHosts,
  });
  setStatus("Saved.", "ok");
}

async function testNotif() {
  const baseUrl = $("baseUrl").value.trim().replace(/\/+$/, "");
  if (!baseUrl) {
    setStatus("Enter the Pi address first.", "err");
    return;
  }
  try {
    const r = await fetch(baseUrl + "/api/notifications", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "Browser", message: "Notification forwarding works", source: "browser", color: "#ffb62e" }),
    });
    if (!r.ok) throw new Error("HTTP " + r.status);
    setStatus("Sent a test notification to the panel ✓", "ok");
  } catch (e) {
    setStatus("Could not send: " + e.message, "err");
  }
}

async function test() {
  const baseUrl = $("baseUrl").value.trim().replace(/\/+$/, "");
  if (!baseUrl) {
    setStatus("Enter the Pi address first.", "err");
    return;
  }
  setStatus("Testing…");
  try {
    const r = await fetch(baseUrl + "/api/status");
    if (!r.ok) throw new Error("HTTP " + r.status);
    const d = await r.json();
    if (d.app === "pixel-pusher" || d.matrix) {
      setStatus(`Connected to ${d.name || "Pixel Pusher"} ✓`, "ok");
    } else {
      setStatus("Reached a server, but it doesn't look like Pixel Pusher.", "err");
    }
  } catch (e) {
    setStatus("Could not reach it: " + e.message, "err");
  }
}

$("save").addEventListener("click", save);
$("test").addEventListener("click", test);
$("testNotif").addEventListener("click", testNotif);
load();
