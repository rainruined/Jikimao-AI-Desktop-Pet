// Everyone has a constellation of their own. The two built-in characters have
// drawn ones; a character made in the studio gets hers from her id, so it stays
// the same across launches, renames and outfits. Coordinates share the 600 x 600
// box of the dial. Her figure covers the middle, so stars keep to the sides.
export interface StarMap {
  stars: { x: number; y: number; size: number }[];
  lines: [number, number][];
}

// Gemini, the twins. Castor and Pollux stand on either side of her.
const twins: StarMap = {
  stars: [
    [104, 112, 3], [92, 196, 2], [38, 226, 1], [122, 268, 1], [66, 330, 2], [112, 402, 1],
    [494, 104, 3], [512, 190, 2], [566, 216, 1], [476, 262, 1], [536, 322, 2], [490, 398, 1],
  ].map(([x, y, size]) => ({ x, y, size })),
  lines: [[0, 1], [1, 2], [1, 3], [3, 4], [4, 5], [6, 7], [7, 8], [7, 9], [9, 10], [10, 11], [1, 7]],
};

// A waning moon with one bright companion.
const crescent: StarMap = {
  stars: [
    [436, 70, 2], [524, 122, 1], [568, 212, 3], [562, 308, 1], [512, 388, 1], [436, 428, 2],
    [482, 360, 1], [508, 250, 1], [482, 138, 1], [92, 150, 3], [44, 232, 1], [112, 300, 1],
  ].map(([x, y, size]) => ({ x, y, size })),
  lines: [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [5, 6], [6, 7], [7, 8], [8, 0], [9, 10], [9, 11]],
};

function seeded(id: string) {
  let state = 2166136261;
  for (const letter of id) state = Math.imul(state ^ letter.charCodeAt(0), 16777619);
  return () => {
    state = Math.imul(state ^ (state >>> 15), 1 | state);
    state ^= state + Math.imul(state ^ (state >>> 7), 61 | state);
    return ((state ^ (state >>> 14)) >>> 0) / 4294967296;
  };
}

export function starMap(id: string): StarMap {
  if (id === "jikimao" || id === "jikimao_001") return twins;
  if (id === "grokchan") return crescent;
  const next = seeded(id || "new");
  const map: StarMap = { stars: [], lines: [] };
  // One chain on each side of the figure, top to bottom, with a short branch.
  for (const left of [true, false]) {
    const count = 4 + Math.floor(next() * 2);
    const start = map.stars.length;
    const bright = Math.floor(next() * count);
    for (let i = 0; i < count; i++) {
      const across = 34 + next() * 104;
      map.stars.push({
        x: Math.round(left ? across : 600 - across),
        y: Math.round(78 + (i + .2 + next() * .55) * 330 / count),
        size: i === bright ? 3 : next() > .55 ? 2 : 1,
      });
      if (i) map.lines.push([start + i - 1, start + i]);
    }
    const from = start + 1 + Math.floor(next() * (count - 2));
    const { x, y } = map.stars[from];
    map.stars.push({ x: Math.round(left ? Math.max(18, x - 48) : Math.min(582, x + 48)), y: Math.round(y + 22 + next() * 26), size: 1 });
    map.lines.push([from, map.stars.length - 1]);
  }
  return map;
}

// Noon is at the top of the dial and midnight at the bottom, so the sun climbs
// on the left in the morning and sets on the right.
export function dialAngle(date: Date) {
  return ((date.getHours() + date.getMinutes() / 60) / 24 * 360 + 180) % 360;
}
export const isDaytime = (date: Date) => date.getHours() >= 6 && date.getHours() < 18;
