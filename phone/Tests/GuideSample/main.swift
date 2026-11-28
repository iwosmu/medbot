import Foundation

// Laptop-side check of the scan guide. tests/test_phone_guide.py compiles this
// file with Scan/Coverage.swift and Scan/ScanGuide.swift and reads what it
// prints. It is not part of the app.
//
// A scene is drawn in characters, one for each 20 cm cell; a row goes along
// x, the rows go along z:
//   "." floor   "#" a wall up to 2.6 m   "l" a wall seen only up to 1.2 m
//   "c" floor with the ceiling seen above it   "P" the phone, on floor
//   " " not seen

let floorY: Float = -1.3

func coverage(_ rows: [String]) -> (Coverage, ScanGuide.Phone?) {
  var c = Coverage()
  var phone: ScanGuide.Phone?
  for (z, row) in rows.enumerated() {
    for (x, ch) in row.enumerated() {
      let px = (Float(x) + 0.5) * Coverage.cell, pz = (Float(z) + 0.5) * Coverage.cell
      func at(_ h: Float) { c.add(SIMD3(px, floorY + h, pz)) }
      switch ch {
      case ".": at(0)
      case "P": at(0); phone = ScanGuide.Phone(position: SIMD3(px, 0, pz), forward: SIMD2(0, -1))
      case "c": at(0); at(2.7)
      case "#": for k in 0...26 { at(Float(k) * 0.1) }
      case "l": for k in 0...12 { at(Float(k) * 0.1) }
      default: break
      }
    }
  }
  return (c, phone)
}

func box(_ w: Int, _ h: Int, wall: Character = "#", phone: (Int, Int)? = nil, inner: Character = ".") -> [String] {
  var rows: [[Character]] = []
  for z in 0..<h {
    var row: [Character] = []
    for x in 0..<w { row.append(x == 0 || z == 0 || x == w - 1 || z == h - 1 ? wall : inner) }
    rows.append(row)
  }
  let (px, pz) = phone ?? (w / 2, h / 2)
  rows[pz][px] = "P"
  return rows.map { String($0) }
}

func pad(_ rows: [String], left: Int = 0, top: Int = 0) -> [String] {
  Array(repeating: "", count: top) + rows.map { String(repeating: " ", count: left) + $0 }
}

func set(_ rows: inout [String], _ x: Int, _ z: Int, _ ch: Character) {
  while rows.count <= z { rows.append("") }
  var row = Array(rows[z])
  while row.count <= x { row.append(" ") }
  row[x] = ch
  rows[z] = String(row)
}

func report(_ name: String, _ rows: [String], forward: SIMD2<Float> = SIMD2(0, -1), walked: [Coverage.Spot] = [], skipped: [Coverage.Spot] = []) -> ScanGuide.Result {
  let (c, phone) = coverage(rows)
  let p = phone.map { ScanGuide.Phone(position: $0.position, forward: forward) }
  let r = ScanGuide.find(c, phone: p, walked: walked, skipped: skipped)
  let near = r.nearest
  print(
    name, "open=\(r.open.count)", "skipped=\(r.skipped.count)", "low=\(r.lowWalls ? 1 : 0)", "way=\(r.way?.rawValue ?? "-")",
    "dist=\(near.flatMap { $0.distance }.map { String(format: "%.1f", $0) } ?? "-")",
    "at=\(near.map { String(format: "%.1f,%.1f", $0.middle.x, $0.middle.z) } ?? "-")",
    "len=\(near.map { String(format: "%.1f", $0.length) } ?? "-")",
    "toward=\(r.toward.map { String(format: "%.1f,%.1f", $0.x, $0.z) } ?? "-")",
    "ms=\(String(format: "%.1f", r.milliseconds))",
    "words=\(r.words ?? "-")", separator: " | ")
  return r
}

// 1. A closed room, 5 m x 4 m: no edge.
let room = box(26, 21)
_ = report("closed", room)

// 2. The same room with a door 1 m wide in its top wall; the floor seen
// 40 cm out through it, then nothing: one edge, at the door.
var door = pad(room, top: 3)
for x in 11...15 { set(&door, x, 3, "."); set(&door, x, 2, "."); set(&door, x, 1, ".") }
_ = report("door", door)

// 3. The end of a corridor 1.6 m wide: the floor stops, nothing seen beyond.
var corridor: [String] = []
for _ in 0..<30 { corridor.append("#" + String(repeating: ".", count: 8) + "#") }
corridor.append(String(repeating: "#", count: 10))
set(&corridor, 4, 25, "P")
_ = report("corridor", corridor)

// 4. Glass: a closed room, and beyond its right wall floor seen through the
// wall, 1 m wide, then nothing. Not reachable: no edge.
var glass = room
for z in 0..<glass.count { glass[z] += String(repeating: ".", count: 5) }
_ = report("glass", glass)

// 5. A door on the left wall, the phone looking along -z: to the left.
var leftDoor = pad(room, left: 3)
for z in 8...12 { for x in 0...3 { set(&leftDoor, x, z, ".") } }
_ = report("left", leftDoor)
_ = report("left-facing-door", leftDoor, forward: SIMD2(-1, 0))

// 6. The door skipped ("I cannot go there"): no open edge, one skipped.
let doorCells = (11...15).map { Coverage.middle(Coverage.Key(x: Int32($0), z: 1)) }
_ = report("door-skipped", door, skipped: doorCells)

// 7. Walls seen only up to 1.2 m: tilt up.
_ = report("low", box(26, 21, wall: "l"))

// 8. A hole of one cell in the floor seen: no edge.
var hole = room
set(&hole, 6, 6, " ")
_ = report("hole", hole)

// 9. The ceiling seen over the whole floor: still floor, no edge.
let ceiling = box(26, 21, inner: "c")
_ = report("ceiling", ceiling)
let (cc, _) = coverage(ceiling)
print("ceiling-picture | floor=\(cc.picture().floor.count) | walls=\(cc.picture().walls.count)")

// 10. An L corridor: the phone at the bottom of the long leg, the open end at
// the far end of the short leg. The arrow follows the corridor, not the wall.
var ell = [String(repeating: "#", count: 25)]
for _ in 1...8 { ell.append("#" + String(repeating: ".", count: 24)) }
ell.append("#........#" + String(repeating: "#", count: 15))
for _ in 10..<30 { ell.append("#........#") }
ell.append(String(repeating: "#", count: 10))
set(&ell, 4, 27, "P")
_ = report("ell", ell)

// 11. Cost: a ring of corridors 2 m wide round a centre block, 44 x 55 m, with
// 8 m of its left side not seen: two edges, one at each end of the gap.
var ring: [String] = []
let rw = 220, rh = 275, cw = 10
for z in 0..<rh {
  var row = [Character](repeating: " ", count: rw)
  for x in 0..<rw {
    let outer = x == 0 || z == 0 || x == rw - 1 || z == rh - 1
    let inner = (x == cw + 1 || x == rw - cw - 2) && z >= cw + 1 && z <= rh - cw - 2
      || (z == cw + 1 || z == rh - cw - 2) && x >= cw + 1 && x <= rw - cw - 2
    let corridor = x <= cw || x >= rw - cw - 1 || z <= cw || z >= rh - cw - 1
    if outer || inner { row[x] = "#" } else if corridor { row[x] = "." }
    if z >= 120 && z < 160 && x <= cw + 1 { row[x] = " " }  // the left side's gap
  }
  ring.append(String(row))
}
set(&ring, rw / 2, 5, "P")
let walked = stride(from: 5, to: rw - 5, by: 5).map { Coverage.Spot(x: (Float($0) + 0.5) * 0.2, z: 1.1) }
_ = report("ring", ring, walked: walked)
