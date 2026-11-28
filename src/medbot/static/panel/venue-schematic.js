// Fictional layouts for planning rehearsals. All coordinates are local metres.
const designs = {
  hangar: {
    name: "Hangar",
    width: 13,
    depth: 8,
    door: [4, 8],
    items: [
      [0.6, 1.3, 3.2, 2.0, 0.7],
      [0.6, 4.9, 3.2, 5.6, 0.7],
      [9.1, 4.7, 11.8, 7.1, 1.5],
      [9.1, 1.2, 10.1, 2.2, 0.85],
      [10.5, 1.2, 11.5, 2.2, 0.85],
    ],
  },
  pavilion: {
    name: "Pavilion",
    width: 8,
    depth: 7,
    door: [2.4, 5.6],
    items: [
      [0.7, 1.5, 1.1, 1.9, 2.2],
      [6.9, 1.5, 7.3, 1.9, 2.2],
      [0.7, 5.5, 1.1, 5.9, 2.2],
      [6.9, 5.5, 7.3, 5.9, 2.2],
      [2.6, 4.6, 5.4, 5.5, 1.0],
      [0.8, 3.0, 2.2, 3.45, 0.5],
    ],
  },
  depot: {
    name: "Depot",
    width: 14,
    depth: 5.5,
    door: [1.6, 4.7],
    items: [
      [1.0, 3.4, 4.2, 4.7, 0.55],
      [5.6, 3.4, 8.8, 4.7, 0.55],
      [10.3, 3.4, 13.0, 4.7, 1.25],
      [11.5, 0.7, 12.7, 1.9, 1.0],
      [7.0, 0.6, 9.0, 1.2, 0.7],
    ],
  },
};

function rectangle(x0, y0, x1, y1) {
  return [
    [x0, y0],
    [x1, y0],
    [x1, y1],
    [x0, y1],
  ];
}

export function venueSchematic(scene) {
  const design = designs[scene];
  if (!design) throw new Error("No planning schematic is available for this venue.");
  const { name, width, depth, door, items } = design;
  const corners = rectangle(0, 0, width, depth);
  const segments = [
    [
      [0, 0],
      [door[0], 0],
    ],
    [
      [door[1], 0],
      [width, 0],
    ],
    [corners[1], corners[2]],
    [corners[2], corners[3]],
    [corners[3], corners[0]],
  ];
  const model = {
    min: [0, 0, 0],
    max: [width, depth, 2.8],
    height: 2.8,
    floor: [{ outline: corners }],
    walls: segments.map(([a, b]) => ({ a, b, t: 0.14, h: 2.8 })),
    things: items.map(([x0, y0, x1, y1, h]) => ({ outline: rectangle(x0, y0, x1, y1), h })),
  };
  const res = 0.1,
    cols = Math.round(width / res),
    rows = Math.round(depth / res);
  const cells = new Uint8Array(cols * rows);
  for (let r = 0; r < rows; r++)
    for (let c = 0; c < cols; c++) {
      const x = (c + 0.5) * res,
        y = (rows - r - 0.5) * res;
      const wall = !c || c === cols - 1 || !r || (r === rows - 1 && (x < door[0] || x > door[1]));
      const fixture = items.some(([x0, y0, x1, y1]) => x > x0 && x < x1 && y > y0 && y < y1);
      cells[r * cols + c] = wall || fixture ? 2 : 1;
    }
  return {
    map: {
      name,
      width: cols,
      height: rows,
      resolution: res,
      origin: [0, 0, 0],
      schematicModel: model,
      cells: URL.createObjectURL(new Blob([cells])),
      walkable: null,
    },
    pose: { x: (door[0] + door[1]) / 2, y: 1.15, yaw: Math.PI / 2 },
  };
}
