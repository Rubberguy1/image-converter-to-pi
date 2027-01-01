import React, { useRef } from "react";

// Click or drop to choose sheets; an Aseprite .json can come along.
export default function Dropzone({ busy, onFiles, accept = "image/png,image/gif,image/webp,image/bmp,.json,application/json", children }) {
  const input = useRef(null);
  const open = () => !busy && input.current.click();
  return (
    <div
      className="dropzone small"
      role="button"
      tabIndex={0}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault();
        open();
      }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        if (!busy) onFiles([...e.dataTransfer.files]);
      }}
    >
      {busy ? "Uploading…" : children}
      <input
        ref={input}
        type="file"
        accept={accept}
        multiple
        hidden
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => {
          const files = [...e.target.files];
          e.target.value = ""; // so the same file can be picked again
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}
