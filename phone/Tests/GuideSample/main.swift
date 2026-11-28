import Foundation

// Laptop-side check of the scan guide. tests/test_phone_guide.py compiles this
// file with Scan/Coverage.swift, Scan/ScanGuide.swift, Scan/ScanDisk.swift and
// Scan/PointCloud.swift, and reads what it prints. It is not part of the app.
//
//   guide-sample              the guide on floors drawn in characters
//   guide-sample read <dir>   saved scans read back: the same coverage as the collector made
//   guide-sample time <file> <points>   writes a scan of that many points, reads it back, says how long
//
// A scene is drawn in characters, one for each 20 cm cell; a row goes along
// x, the rows go along z:
//   "." floor   "#" a wall up to 2.6 m   "l" a wall seen only up to 1.2 m
//   "c" floor with the ceiling seen above it   "P" the phone, on floor
//   " " not seen

let floorY: Float = -1.3
let mode = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "guide"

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

if mode == "guide" {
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

// 12. The way said for a door to the right and one behind (the phone looks along -z).
var rightDoor = room
for z in 8...12 { for x in 25...28 { set(&rightDoor, x, z, ".") } }
_ = report("right", rightDoor)
var behindDoor = room
for x in 11...15 { for z in 20...23 { set(&behindDoor, x, z, ".") } }
_ = report("behind", behindDoor)

// 13. From the review of PR #40: walls 2 cells thick with a door of 2 to 5
// cells, nothing seen in the doorway or beyond. Narrow doors are small gaps,
// never "closed".
func thickRoom(door: Int) -> [String] {
  let w = 26, h = 21
  var rows: [[Character]] = []
  for z in 0..<h {
    var r: [Character] = []
    for x in 0..<w { r.append(x < 2 || z < 2 || x >= w - 2 || z >= h - 2 ? "#" : ".") }
    rows.append(r)
  }
  for x in 11..<(11 + door) { rows[0][x] = " "; rows[1][x] = " " }
  rows[10][13] = "P"
  return rows.map { String($0) }
}
for d in 2...5 { _ = report("thick-door-\(d)", thickRoom(door: d)) }
// A side made of posts one cell wide with gaps of 2 to 4 cells, nothing beyond.
func posts(gap: Int) -> [String] {
  var rows = box(26, 21).map { Array($0) }
  for x in 1..<25 { rows[0][x] = (x % (gap + 1) == 0) ? "#" : "." }
  return rows.map { String($0) }
}
for g in 2...4 { _ = report("posts-gap-\(g)", posts(gap: g)) }
}

/// Points of a floor drawn in characters, as a LiDAR scan gives them: the
/// floor and walls sampled every `step` metres, then one point kept in each cube of `cube` metres.
func points(_ rows: [String], step: Float, cube: Float) -> [SIMD3<Float>] {
  var kept: [SIMD3<Int32>: SIMD3<Float>] = [:]
  var order: [SIMD3<Int32>] = []
  let n = Int((Coverage.cell / step).rounded())
  for (z, row) in rows.enumerated() {
    for (x, ch) in row.enumerated() where ch != " " {
      for i in 0..<n {
        for j in 0..<n {
          let px = Float(x) * Coverage.cell + (Float(i) + 0.5) * step, pz = Float(z) * Coverage.cell + (Float(j) + 0.5) * step
          let heights: [Float] = ch == "#" ? stride(from: 0, through: 2.6, by: step).map { $0 } : [0]
          for h in heights {
            let p = SIMD3(px, floorY + h, pz)
            let key = SIMD3(Int32((p.x / cube).rounded(.down)), Int32((p.y / cube).rounded(.down)), Int32((p.z / cube).rounded(.down)))
            if kept[key] == nil { kept[key] = p; order.append(key) }
          }
        }
      }
    }
  }
  return order.map { kept[$0]! }
}

func write(_ points: [SIMD3<Float>], to url: URL) {
  var data = Data(capacity: points.count * 12)
  for p in points { withUnsafeBytes(of: p.x) { data.append(contentsOf: $0) }; withUnsafeBytes(of: p.y) { data.append(contentsOf: $0) }; withUnsafeBytes(of: p.z) { data.append(contentsOf: $0) } }
  try! data.write(to: url)
}

func same(_ a: Coverage, _ b: Coverage) -> Bool { a.cells == b.cells && a.floor == b.floor }

/// A ring of corridors 2 m wide round a block, 30 x 22 m, with 8 m of its left side not seen.
func ring(gapFrom: Int = 40, gapTo: Int = 80) -> [String] {
  let rw = 150, rh = 110, cw = 10
  var grid = [[Character]](repeating: [Character](repeating: " ", count: rw), count: rh)
  for z in 0..<rh {
    for x in 0..<rw {
      let outer = x == 0 || z == 0 || x == rw - 1 || z == rh - 1
      let inner = (x == cw + 1 || x == rw - cw - 2) && z >= cw + 1 && z <= rh - cw - 2
        || (z == cw + 1 || z == rh - cw - 2) && x >= cw + 1 && x <= rw - cw - 2
      let corridor = x <= cw || x >= rw - cw - 1 || z <= cw || z >= rh - cw - 1
      if outer || inner { grid[z][x] = "#" } else if corridor { grid[z][x] = "." }
      if z >= gapFrom && z < gapTo && x <= cw + 1 { grid[z][x] = " " }
    }
  }
  return grid.map { String($0) }
}

if mode == "read" {
  let dir = URL(fileURLWithPath: CommandLine.arguments[2])
  // A room 6 x 5 m with a door 1 m wide into nothing seen.
  var rows = box(31, 26)
  for x in 13...17 { rows[0] = String(rows[0].enumerated().map { $0.offset == x ? "." : $0.element }) }
  rows.insert(String(repeating: " ", count: 13) + "....." , at: 0)
  for (name, cube) in [("old-2cm", Float(0.02)), ("new-4cm", Float(0.04))] {
    // As the collector does: a point goes into the coverage when the cloud keeps it.
    let kept = points(rows, step: 0.02, cube: cube)
    var collector = Coverage()
    for p in kept { collector.add(p) }
    let url = dir.appending(path: "\(name).xyz")
    write(kept, to: url)
    let read = try ScanDisk.coverage(of: [(url, kept.count)])
    let guide = ScanGuide.find(read, phone: ScanGuide.Phone(position: SIMD3(3.1, 0, 2.7), forward: SIMD2(0, -1)))
    print("read \(name) | points=\(kept.count) | same=\(same(read, collector) ? 1 : 0) | open=\(guide.open.count)")
  }
  // Joined: the old ring with its gap, and a new scan that fills the gap's upper half.
  let old = points(ring(), step: 0.04, cube: 0.04)
  let url = dir.appending(path: "ring.xyz")
  write(old, to: url)
  let full = ring(gapFrom: 0, gapTo: 0)
  let upper = full.enumerated().map { z, row in z >= 40 && z < 60 ? String(row.prefix(12)) : "" }
  var hand = Coverage()
  for p in points(upper, step: 0.04, cube: 0.04) { hand.add(p) }
  let phone = ScanGuide.Phone(position: SIMD3(1.1, 0, 10.5), forward: SIMD2(0, 1))
  let alone = ScanGuide.find(hand, phone: phone)
  hand.merge(try ScanDisk.coverage(of: [(url, old.count)]))
  let joined = ScanGuide.find(hand, phone: phone)
  let ends = joined.open.map { String(format: "%.1f", $0.middle.z) }.sorted().joined(separator: ",")
  print("join | alone=\(alone.open.count) | joined=\(joined.open.count) | z=\(ends) | nearest=\(joined.nearest.flatMap { $0.distance }.map { String(format: "%.1f", $0) } ?? "-") | way=\(joined.way?.rawValue ?? "-")")
}

if mode == "time" {
  // A scan of this many points: a floor of points 4 cm apart with walls, written, then read back.
  let url = URL(fileURLWithPath: CommandLine.arguments[2])
  let count = Int(CommandLine.arguments[3])!
  if !FileManager.default.fileExists(atPath: url.path) {
  let handle: FileHandle = {
    FileManager.default.createFile(atPath: url.path, contents: nil)
    return try! FileHandle(forWritingTo: url)
  }()
  var batch = Data(capacity: 12 << 20)
  let side = Int(Double(count).squareRoot())
  for i in 0..<count {
    let p = SIMD3(Float(i % side) * 0.04, floorY + Float((i / side) % 7) * 0.4, Float(i / side) * 0.04)
    withUnsafeBytes(of: p.x) { batch.append(contentsOf: $0) }; withUnsafeBytes(of: p.y) { batch.append(contentsOf: $0) }; withUnsafeBytes(of: p.z) { batch.append(contentsOf: $0) }
    if batch.count >= 12 << 20 { handle.write(batch); batch.removeAll(keepingCapacity: true) }
  }
  handle.write(batch)
  try handle.close()
  print("written")
  exit(0)
  }
  let began = Date()
  let read = try ScanDisk.coverage(of: [(url, count)])
  let seconds = Date().timeIntervalSince(began)
  // What the collector pays once a second: the app keeps a copy for the map and the guide, so
  // the next point the collector adds copies the cell table (copy on write).
  var mine = read
  let kept = read
  let copyBegan = Date()
  mine.add(SIMD3(0.01, floorY, 0.01))
  let copyMs = Date().timeIntervalSince(copyBegan) * 1000
  var merged = Coverage()
  let mergeBegan = Date()
  merged.merge(kept)
  let mergeMs = Date().timeIntervalSince(mergeBegan) * 1000
  print("time | points=\(count) | seconds=\(String(format: "%.2f", seconds)) | cells=\(read.cells.count) | copy-ms=\(String(format: "%.1f", copyMs)) | merge-ms=\(String(format: "%.1f", mergeMs)) | kept=\(kept.cells.count)")
}
