import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import Gallery from "./components/Gallery.jsx";
import SpritesPanel from "./components/SpritesPanel.jsx";
import WorldsPanel from "./components/WorldsPanel.jsx";
import SpriteStudio from "./components/studio/SpriteStudio.jsx";
import LivePanel from "./components/LivePanel.jsx";
import MusicPanel from "./components/MusicPanel.jsx";
import WledPanel from "./components/WledPanel.jsx";
import ScreenMirror from "./components/ScreenMirror.jsx";
import StatusBar from "./components/StatusBar.jsx";
import SettingsModal from "./components/SettingsModal.jsx";
import SceneCanvas from "./components/SceneCanvas.jsx";
import SceneControls from "./components/SceneControls.jsx";
import SceneSidebar from "./components/SceneSidebar.jsx";
import SceneConflict from "./components/SceneConflict.jsx";
import HeaderDropdown from "./components/HeaderDropdown.jsx";
import PowerWidget from "./components/PowerWidget.jsx";
import PerfBadge from "./components/PerfBadge.jsx";
import ConnectScreen from "./components/ConnectScreen.jsx";
import Resizer, { clamp } from "./components/Resizer.jsx";
import MobileShell from "./components/MobileShell.jsx";
import { useScene } from "./hooks/useScene.js";
import { useIsMobile } from "./hooks/useIsMobile.js";
import { backendBase, setBackendBase, isRemoteBackend, rememberDevice } from "./backend.js";

// Panel content pixel dimensions. For 90/270 orientation the content is rendered
// with axes swapped (the as-mounted shape).
function contentDims(m) {
  if (!m || !m.width || !m.height) return { cols: 64, rows: 64 };
  const swapped = m.orientation === 90 || m.orientation === 270;
  return swapped ? { cols: m.height, rows: m.width } : { cols: m.width, rows: m.height };
}

export default function App() {
  const [status, setStatus] = useState(null);
  const [items, setItems] = useState([]);
  const [sprites, setSprites] = useState([]);
  const [worlds, setWorlds] = useState([]);
  const [libTab, setLibTab] = useState(() => localStorage.getItem("pp.libTab") || "media");
  // Top-level section: the scene editor or the Sprite Studio.
  const [view, setView] = useState(() => localStorage.getItem("pp.view") || "scenes");
  const [studioId, setStudioId] = useState(null);
  const openStudio = useCallback((spriteId) => {
    if (spriteId) setStudioId(spriteId);
    setView("sprites");
  }, []);
  const [toast, setToast] = useState(null);
  const [error, setError] = useState(null);
  const [showSettings, setShowSettings] = useState(false);
  const [fonts, setFonts] = useState([{ name: "5x7", height: 7 }]);
  const [leftWidth, setLeftWidth] = useState(
    () => Number(localStorage.getItem("pp.leftWidth")) || 340
  );
  useEffect(() => {
    localStorage.setItem("pp.leftWidth", leftWidth);
  }, [leftWidth]);

  const toastTimer = useRef(null);
  const showToast = useCallback((msg, isError = false, action = null) => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast({ msg, isError, action });
    // Give an actionable toast (e.g. Undo) longer to be clicked.
    toastTimer.current = setTimeout(() => setToast(null), action ? 6000 : 3000);
  }, []);

  const asked = useRef(0);
  const answered = useRef(0);
  const refreshStatus = useCallback(async () => {
    const n = ++asked.current;
    try {
      const s = await api.status();
      if (n < answered.current) return; // a newer answer was faster
      answered.current = n;
      setStatus(s);
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  const refreshMedia = useCallback(async () => {
    try {
      setItems(await api.listMedia());
    } catch (e) {
      showToast(`Could not load library: ${e.message}`, true);
    }
  }, [showToast]);

  const refreshSprites = useCallback(async () => {
    try {
      setSprites((await api.listSprites()).sprites || []);
    } catch (e) {
      showToast(`Could not load sprites: ${e.message}`, true);
    }
  }, [showToast]);

  const refreshWorlds = useCallback(async () => {
    try {
      setWorlds((await api.listWorlds()).worlds || []);
    } catch (e) {
      showToast(`Could not load worlds: ${e.message}`, true);
    }
  }, [showToast]);

  useEffect(() => {
    localStorage.setItem("pp.libTab", libTab);
  }, [libTab]);
  useEffect(() => {
    localStorage.setItem("pp.view", view);
  }, [view]);

  const sc = useScene(showToast, refreshStatus, items, status);
  const isMobile = useIsMobile();

  // The starter village is saved as a scene; open it unless that would throw
  // away edits you want to keep.
  const openVillage = async () => {
    try {
      const { scene } = await api.addVillage();
      await Promise.all([refreshWorlds(), refreshSprites(), sc.refreshSaved()]);
      if (!sc.dirty || window.confirm(`Open "${scene}" and discard your unsaved changes?`)) await sc.loadNamed(scene);
      else showToast(`"${scene}" is in your saved scenes`);
    } catch (e) {
      showToast(`Could not add the village: ${e.message}`, true);
    }
  };

  // Undo / redo for scene edits (ignored while typing in a field).
  useEffect(() => {
    const onKey = (e) => {
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable))
        return;
      if (!(e.ctrlKey || e.metaKey)) return;
      const k = e.key.toLowerCase();
      if (k === "z") {
        e.preventDefault();
        e.shiftKey ? sc.redo() : sc.undo();
      } else if (k === "y") {
        e.preventDefault();
        sc.redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sc.undo, sc.redo]);

  // Remember a remote Pi in this browser once we've successfully reached it.
  const remembered = useRef("");
  useEffect(() => {
    const base = backendBase();
    if (status && isRemoteBackend() && remembered.current !== base) {
      remembered.current = base;
      rememberDevice(base, status.name);
    }
  }, [status]);

  // Switch the (single) music source that feeds album-art music widgets.
  const setMusicProvider = useCallback(
    async (provider) => {
      try {
        await api.configureMusic(provider, provider !== "none");
        await refreshStatus();
        showToast(provider === "none" ? "Music source off" : `Music source: ${provider}`);
      } catch (e) {
        showToast(`Error: ${e.message}`, true);
      }
    },
    [refreshStatus, showToast]
  );

  useEffect(() => {
    // Pause the status poll while the tab is hidden — a background tab
    // shouldn't keep the Pi answering requests nobody is looking at. Coming back
    // to it asks at once: another device may have changed things.
    const poll = () => !document.hidden && refreshStatus();
    refreshStatus();
    const t = setInterval(poll, 4000);
    document.addEventListener("visibilitychange", poll);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [refreshStatus]);

  // Everything else once the Pi has answered, however long that took.
  const online = Boolean(status);
  useEffect(() => {
    if (!online) return;
    refreshMedia();
    refreshSprites();
    refreshWorlds();
    api.listFonts().then((r) => r.fonts?.length && setFonts(r.fonts)).catch(() => {});
  }, [online, refreshMedia, refreshSprites, refreshWorlds]);

  // Push this device's battery % so a scene "value" widget named "battery" works.
  useEffect(() => {
    if (!navigator.getBattery) return;
    let battery;
    let timer;
    const push = () => {
      if (battery) api.pushSceneValue("battery", Math.round(battery.level * 100)).catch(() => {});
    };
    navigator.getBattery().then((b) => {
      battery = b;
      push();
      b.addEventListener("levelchange", push);
      timer = setInterval(push, 60000);
    });
    return () => {
      if (timer) clearInterval(timer);
      if (battery) battery.removeEventListener("levelchange", push);
    };
  }, []);

  if (!status) {
    return (
      <ConnectScreen
        error={error}
        onConnect={() => {
          setError(null);
          refreshStatus();
        }}
      />
    );
  }

  const dims = contentDims(status.matrix);
  const mirrorActive = status.now_showing.source === "live";
  const music = {
    provider: status.music.provider,
    enabled: status.music.enabled,
    playing: status.music.playing,
    artist: status.music.artist,
    title: status.music.title,
    setProvider: setMusicProvider,
  };

  const toastEl = toast && (
    <div className={`toast ${toast.isError ? "error" : ""}`}>
      <span>{toast.msg}</span>
      {toast.action && (
        <button
          className="toast-action"
          onClick={() => {
            toast.action.onClick();
            setToast(null);
          }}
        >
          {toast.action.label}
        </button>
      )}
    </div>
  );

  const conflictEl = sc.conflict && <SceneConflict sc={sc} media={items} sprites={sprites} />;

  if (isMobile) {
    return (
      <div className="app mobile">
        <MobileShell
          sc={sc}
          status={status}
          dims={dims}
          items={items}
          sprites={sprites}
          music={music}
          fonts={fonts}
          showToast={showToast}
          refreshStatus={refreshStatus}
          refreshMedia={refreshMedia}
          refreshSprites={refreshSprites}
          worlds={worlds}
          refreshWorlds={refreshWorlds}
          openVillage={openVillage}
          studioId={studioId}
          setStudioId={setStudioId}
        />
        {conflictEl}
        {toastEl}
      </div>
    );
  }

  return (
    <div className="app">
      <header>
        <h1>
          Pixel<span>Pusher</span>
        </h1>
        <nav className="view-nav" aria-label="Sections">
          <button className={`tab ${view === "scenes" ? "active" : ""}`} aria-current={view === "scenes" ? "page" : undefined} onClick={() => setView("scenes")}>
            Scenes
          </button>
          <button className={`tab ${view === "sprites" ? "active" : ""}`} aria-current={view === "sprites" ? "page" : undefined} onClick={() => setView("sprites")}>
            Sprite Studio
          </button>
        </nav>
        <StatusBar status={status} onChanged={refreshStatus} onToast={showToast} />
        <PowerWidget power={status.power} />
        <PerfBadge />
        {isRemoteBackend() && (
          <button
            className="server-chip"
            title={`Backend: ${backendBase()} — click to change`}
            onClick={() => {
              const v = prompt("Backend server URL", backendBase());
              if (v !== null) {
                setBackendBase(v);
                location.reload();
              }
            }}
          >
            🖧 {(() => { try { return new URL(backendBase()).host; } catch { return "remote"; } })()}
          </button>
        )}

        <HeaderDropdown label="📺 Live" title="See what's on the panel right now">
          <h3>📺 On the panel now</h3>
          <div className="live-view">
            <LivePanel />
            <p className="field-hint">{status.now_showing.label}</p>
          </div>
        </HeaderDropdown>
        <HeaderDropdown label="🎵 Music" title="Music sync" badge={status.music.enabled}>
          <MusicPanel music={status.music} onChanged={refreshStatus} onToast={showToast} />
        </HeaderDropdown>
        {status.wled && (
          <HeaderDropdown label="💡 WLED" title="WLED sync" badge={status.wled.enabled}>
            <WledPanel
              wled={status.wled}
              onOpenSettings={() => setShowSettings(true)}
              onChanged={refreshStatus}
              onToast={showToast}
            />
          </HeaderDropdown>
        )}
        <HeaderDropdown label="🖥️ Mirror" title="Screen mirror" badge={mirrorActive}>
          <ScreenMirror cols={dims.cols} rows={dims.rows} onChanged={refreshStatus} onToast={showToast} />
        </HeaderDropdown>

        <button
          className={`hbtn ${sc.musicMode ? "active" : ""}`}
          title="Music mode — fill the panel with now-playing art (clock when idle)"
          onClick={() => sc.setMusicMode(!sc.musicMode)}
        >
          🎵 Music mode
          {sc.musicMode && <span className="hdot" />}
        </button>

        <button className="gear" title="Settings" onClick={() => setShowSettings(true)}>
          ⚙
        </button>
      </header>

      {view === "sprites" ? (
        <main className="studio-main">
          <SpriteStudio
            sprites={sprites}
            onChanged={refreshSprites}
            selId={studioId}
            onSelect={setStudioId}
            onToast={showToast}
          />
        </main>
      ) : (
      <main>
        <aside className="sidebar" style={{ width: leftWidth }}>
          <div className="library">
            <div className="tabs lib-tabs" role="tablist" aria-label="Library">
              <button
                role="tab"
                className={`tab ${libTab === "media" ? "active" : ""}`}
                aria-selected={libTab === "media"}
                onClick={() => setLibTab("media")}
              >
                Media
              </button>
              <button
                role="tab"
                className={`tab ${libTab === "sprites" ? "active" : ""}`}
                aria-selected={libTab === "sprites"}
                onClick={() => setLibTab("sprites")}
              >
                Sprites{sprites.length ? ` (${sprites.length})` : ""}
              </button>
              <button
                role="tab"
                className={`tab ${libTab === "worlds" ? "active" : ""}`}
                aria-selected={libTab === "worlds"}
                onClick={() => setLibTab("worlds")}
              >
                Worlds{worlds.length ? ` (${worlds.length})` : ""}
              </button>
            </div>
            {libTab === "worlds" ? (
              <WorldsPanel
                worlds={worlds}
                onAddWorld={(w) => {
                  if (sc.addWorld(w, dims.cols, dims.rows)) showToast(`Added "${w.name}" — now set sprites to "On world"`);
                }}
                onOpenVillage={openVillage}
                onChanged={refreshWorlds}
                onToast={showToast}
              />
            ) : libTab === "media" ? (
              <Gallery
                items={items}
                onAddImage={(item) => {
                  if (sc.addImage(item, dims.cols, dims.rows)) showToast(`Added "${item.name}" to the scene`);
                }}
                onChanged={refreshMedia}
                onToast={showToast}
              />
            ) : (
              <SpritesPanel
                sprites={sprites}
                onAddSprite={(sp) => {
                  if (sc.addSprite(sp, dims.cols, dims.rows)) showToast(`Added "${sp.name}" to the scene`);
                }}
                onOpenStudio={openStudio}
              />
            )}
          </div>
          <SceneControls
            sc={sc}
            cols={dims.cols}
            rows={dims.rows}
            media={items}
            sprites={sprites}
            worlds={worlds}
            music={music}
            fonts={fonts}
            onOpenStudio={openStudio}
          />
        </aside>

        <Resizer onDrag={(x) => setLeftWidth(clamp(x, 240, 560))} />

        <section className="workspace">
          <SceneCanvas sc={sc} cols={dims.cols} rows={dims.rows} music={music} media={items} sprites={sprites} />
        </section>

        <SceneSidebar sc={sc} cols={dims.cols} rows={dims.rows} media={items} sprites={sprites} />
      </main>
      )}

      {showSettings && (
        <SettingsModal
          onClose={() => setShowSettings(false)}
          onSaved={refreshStatus}
          onToast={showToast}
        />
      )}

      {conflictEl}
      {toastEl}
    </div>
  );
}
