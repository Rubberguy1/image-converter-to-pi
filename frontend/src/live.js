// The live view: what's on the panel, as it happens. The Pi only sends a picture that was
// asked for, as what changed since the one before (backend/app/display/live.py). So a page
// nobody looks at costs it nothing, and a slow connection never falls behind.
const AHEAD = 2; // pictures to ask for at once: the next one is on its way while this one is shown
const RETRY = 3000; // ms until the next try

/** The picture that a message makes of the one `before` it: {width, height, pixels}, RGBA. */
export function nextPicture(before, message) {
  const view = new DataView(message);
  const [width, height] = [view.getUint16(0, true), view.getUint16(2, true)];
  const changes = new Uint8Array(message, 4);
  let picture = before;
  if (before?.width !== width || before?.height !== height) {
    picture = { width, height, pixels: new Uint8ClampedArray(width * height * 4) };
    for (let at = 3; at < picture.pixels.length; at += 4) picture.pixels[at] = 255;
  }
  const { pixels } = picture;
  for (let from = 0, to = 0; from < changes.length; from += 3, to += 4) {
    pixels[to] = (pixels[to] + changes[from]) & 255;
    pixels[to + 1] = (pixels[to + 1] + changes[from + 1]) & 255;
    pixels[to + 2] = (pixels[to + 2] + changes[from + 2]) & 255;
  }
  return picture;
}

/** Watches the panel until the function it returns is called. `connect` opens the WebSocket.
 *  `paint` gets each picture; `lost` is called when there are none for now: after every try
 *  that failed. */
export function watchPanel(connect, { paint, lost, nextFrame = requestAnimationFrame, later = setTimeout }) {
  let socket = null;
  let stopped = false;

  const open = () => {
    if (stopped) return;
    let picture = null;
    let taken = 0;
    const mine = connect();
    socket = mine;
    mine.binaryType = "arraybuffer";
    mine.onopen = () => {
      for (let i = 0; i < AHEAD; i++) mine.send("");
    };
    mine.onmessage = ({ data }) => {
      picture = nextPicture(picture, data);
      if (taken++) return; // shown together with the one before
      nextFrame(() => {
        if (stopped || socket !== mine) return;
        paint(picture);
        for (; taken; taken--) mine.send("");
      });
    };
    mine.onclose = () => {
      if (stopped) return;
      socket = null;
      lost();
      later(open, RETRY);
    };
  };

  open();
  return () => {
    stopped = true;
    socket?.close();
  };
}
