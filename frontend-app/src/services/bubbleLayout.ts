import type { HeadRect } from "../types/pet";

const margin = 12;
function edges(head: HeadRect) {
  const inset = (head.right - head.left) * .08;
  return { left: head.left + inset, right: head.right - inset };
}

export function bubbleWidth(width: number, head: HeadRect | null) {
  const full = Math.min(310, width - margin * 2);
  if (!head || head.right <= head.left) return full;
  const { left, right } = edges(head);
  const free = Math.floor(Math.max(left, width - right) - margin);
  return free < 156 ? full : Math.min(full, free);
}

export function placeBubble(width: number, height: number, head: HeadRect | null, bw: number, bh: number) {
  const clamp = (v: number, max: number) => Math.round(Math.max(margin, Math.min(v, max - margin)));
  let x = (width - bw) / 2, y = height - 260 - bh;
  if (head && head.right > head.left) {
    const { left, right } = edges(head);
    const hh = head.bottom - head.top;
    // Aim for cheek height regardless of whether the text has one line or two.
    y = head.top + .72 * hh - bh * .5;
    // Use the same side for a tiny thinking dot and a full line of text.
    // This matches the column reserved by the native compact viewport.
    if (left + right >= width && left - bw >= margin) x = left - bw;
    else if (right + bw <= width - margin) x = right;
    else if (left - bw >= margin) x = left - bw;
    else {
      // A very large model or a narrow screen can leave no space on either side.
      x = (left + right - bw) / 2;
      y = head.top - bh - margin;
      if (y < margin && height - head.bottom > head.top) y = head.bottom + margin;
    }
  }
  return { left: clamp(x, width - bw), top: clamp(y, height - bh) };
}
