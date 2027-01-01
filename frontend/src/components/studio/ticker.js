// One clock for every animation preview. A player says how long until its
// picture changes; between changes nothing runs (no 60 Hz polling), and a hidden
// tab stops by itself because animation frames do.
const players = new Map(); // fn → time it's due
let raf = 0;
let timer = 0;

function run(now) {
  raf = 0;
  for (const [fn, due] of players) if (due <= now + 1) players.set(fn, now + fn(now));
  schedule();
}
function schedule() {
  if (raf) return;
  clearTimeout(timer);
  const wait = Math.min(...players.values()) - performance.now(); // Infinity when there are none
  if (wait === Infinity) return;
  if (wait <= 17) raf = requestAnimationFrame(run);
  else timer = setTimeout(() => { raf = requestAnimationFrame(run); }, wait - 16);
}

// fn(now) draws and returns the ms until it must be called again (Infinity: never).
export function play(fn) {
  players.set(fn, 0);
  schedule();
  return () => players.delete(fn);
}
