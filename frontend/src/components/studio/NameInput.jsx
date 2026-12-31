import React, { useLayoutEffect, useState } from "react";

// A name that is only applied when you leave the field (or press Enter), so it
// can be cleared and retyped freely. The field then shows whatever `value` became,
// so a rejected or tidied-up name corrects itself.
export default function NameInput({ value, onCommit, ...rest }) {
  const [text, setText] = useState(value);
  useLayoutEffect(() => setText(value), [value]);
  const commit = () => {
    if (text === value) return;
    onCommit(text);
    setText(value);
  };
  return (
    <input
      type="text"
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        else if (e.key === "Escape") setText(value);
      }}
      {...rest}
    />
  );
}
