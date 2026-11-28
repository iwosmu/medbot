import Foundation
import simd

/// Scan guide: where the scan in hand needs more scanning, from the cells it
/// has seen from above (Coverage). Foundation only, so the laptop can compile
/// and test it (phone/Tests/GuideSample).
///
/// An open edge is floor the walker can reach that touches cells nobody has
/// seen, with no wall between: the scan stops there. A wall end is a wall
/// line that stops with cells not seen beyond it. Both are put in one set
/// and joined into edges. Floor seen through a wall (glass, a window) is not
/// reachable, so it makes no edge.
nonisolated enum ScanGuide {
  /// Edges shorter than this are not shown (ASSUMED): gaps between chair legs, specks.
  static let minEdge: Float = 0.8
  /// Longer edges are cut in pieces of about this length, so the count means something.
  static let piece: Float = 3.0
  /// A hole in the floor seen smaller than this, in m², with seen cells all
  /// round it, counts as seen (ASSUMED): under a chair, a dark spot.
  static let smallHole: Float = 0.5
  /// Walls near the phone seen only up to this height, in metres over the floor, are "seen low".
  static let lowWall: Float = 2.0
  /// "Near the phone", for the walls seen low.
  static let near: Float = 3.0
  /// The arrow points at the path this far on, not at the edge itself, so it
  /// leads round corners.
  static let lead: Float = 1.5
  /// A skipped edge stays skipped while this share of its cells is this close
  /// to a cell skipped before.
  static let skipRadius: Float = 0.4
  static let skipShare: Float = 0.4
  /// The floor must be this big, in m², before the guide says it is closed.
  static let closedFloor: Float = 4
  /// Bigger than this many cells (a floor of about 400 x 400 m) and the guide does nothing.
  static let maxCells = 4_000_000

  enum Way: String, Sendable, Equatable {
    case ahead, left, right, behind
    var words: String {
      switch self {
      case .ahead: "ahead"
      case .left: "to your left"
      case .right: "to your right"
      case .behind: "behind you"
      }
    }
  }

  struct Edge: Sendable, Equatable {
    var cells: [Coverage.Key]
    /// The cell nearest the middle, for the dot.
    var middle: Coverage.Spot
    /// The cell nearest the phone along the floor.
    var nearestCell: Coverage.Spot
    var length: Float
    var hasWallEnd: Bool
    /// Metres to walk to it over the floor seen; nil: no way from the phone over the floor seen.
    var distance: Float?
    /// Metres in a straight line from the phone; nil: no phone position.
    var straight: Float?
  }

  struct Phone: Sendable {
    var position: SIMD3<Float>
    /// Where the camera looks, flat: x and z, length 1; nil: unknown.
    var forward: SIMD2<Float>?
  }

  struct Result: Sendable, Equatable {
    /// The open edges, the nearest first. Skipped edges are not in it.
    var open: [Edge] = []
    /// Edges that match a cell skipped before ("I cannot go there").
    var skipped: [Edge] = []
    /// Open edges shorter than minEdge, of two cells or more: small gaps (a
    /// narrow door, a gap between posts). Not led to, but the floor is not
    /// closed while there are any. A single cell alone is not counted.
    var small: [Edge] = []
    /// Where the arrow at the phone points: the way to the nearest open edge, `lead` metres on.
    var toward: Coverage.Spot?
    var way: Way?
    /// The walls near the phone are seen only low: tilt up.
    var lowWalls = false
    /// Floor the walker can reach, in m².
    var floorM2: Float = 0
    /// Time to compute, for the docs and the log.
    var milliseconds = 0.0

    var nearest: Edge? { open.first }

    /// The line the app shows: the edges, then the hint to tilt up when walls are seen low.
    var words: String? {
      let tilt = lowWalls ? "Walls here are only seen low: tilt up." : nil
      var line: String?
      if let nearest {
        line = "Scan more: \(open.count) open edge\(open.count == 1 ? "" : "s")."
        if let metres = nearest.distance ?? nearest.straight {
          line! += " Nearest: \(max(1, Int(metres.rounded()))) m" + (way.map { ", \($0.words)." } ?? ".")
        }
        if !small.isEmpty { line! += " And \(small.count) small gap\(small.count == 1 ? "" : "s") under 0.8 m." }
      } else if !small.isEmpty {
        line = "\(small.count) small gap\(small.count == 1 ? "" : "s") left (under 0.8 m). Look into them or press Stop scan."
      } else if floorM2 >= ScanGuide.closedFloor, !lowWalls {
        line = "No open edge left: this floor is closed. Press Stop scan."
      }
      let both = [line, tilt].compactMap { $0 }
      return both.isEmpty ? nil : both.joined(separator: " ")
    }
  }

  // The grid's cell kinds.
  private static let unknown: UInt8 = 0
  private static let floorKind: UInt8 = 1
  private static let wallKind: UInt8 = 2
  private static let thingKind: UInt8 = 3

  static func find(
    _ coverage: Coverage, phone: Phone?, walked: [Coverage.Spot] = [], skipped: [Coverage.Spot] = []
  ) -> Result {
    let started = DispatchTime.now().uptimeNanoseconds
    var result = compute(coverage, phone: phone, walked: walked, skipped: skipped)
    result.milliseconds = Double(DispatchTime.now().uptimeNanoseconds - started) / 1e6
    return result
  }

  private static func compute(
    _ coverage: Coverage, phone: Phone?, walked: [Coverage.Spot], skipped: [Coverage.Spot]
  ) -> Result {
    var result = Result()
    guard let floorY = coverage.floor, !coverage.cells.isEmpty else { return result }
    let cell = Coverage.cell

    // 1. The grid, with a border of two cells nobody has seen.
    var minX = Int32.max, maxX = Int32.min, minZ = Int32.max, maxZ = Int32.min
    for key in coverage.cells.keys {
      minX = min(minX, key.x); maxX = max(maxX, key.x)
      minZ = min(minZ, key.z); maxZ = max(maxZ, key.z)
    }
    let x0 = Int(minX) - 2, z0 = Int(minZ) - 2
    let width = Int(maxX) - Int(minX) + 5, height = Int(maxZ) - Int(minZ) + 5
    guard width * height <= maxCells else { return result }
    let count = width * height
    func index(_ key: Coverage.Key) -> Int? {
      let x = Int(key.x) - x0, z = Int(key.z) - z0
      return x >= 0 && x < width && z >= 0 && z < height ? z * width + x : nil
    }
    func key(_ i: Int) -> Coverage.Key { Coverage.Key(x: Int32(i % width + x0), z: Int32(i / width + z0)) }

    let mask = Coverage.wallMask(floor: floorY)
    var kind = [UInt8](repeating: unknown, count: count)
    for (cellKey, span) in coverage.cells {
      guard let i = index(cellKey) else { continue }
      switch Coverage.kind(span, floor: floorY, wallMask: mask) {
      case .wall: kind[i] = wallKind
      case .floor: kind[i] = floorKind
      case .thing: kind[i] = thingKind
      case .overhead: kind[i] = unknown  // the floor under the ceiling seen is not seen
      }
    }
    let straight = [-1, 1, -width, width]
    let around = [-width - 1, -width, -width + 1, -1, 1, width - 1, width, width + 1]
    func inside(_ i: Int, _ step: Int) -> Bool {
      // No wrap from one row's end to the next row: the border is two cells wide, so
      // a step from a cell not on the border never leaves the grid or wraps.
      let x = i % width
      let dx = (step % width + width + 1) % width - 1  // -1, 0, 1
      return x + dx >= 0 && x + dx < width && i + step >= 0 && i + step < count
    }

    // 2. Small holes: cells not seen, with seen cells all round, count as floor.
    var outside = [Bool](repeating: false, count: count)
    var queue: [Int] = []
    queue.reserveCapacity(count / 4)
    for i in 0..<count where (i < width || i >= count - width || i % width == 0 || i % width == width - 1) && kind[i] == unknown {
      outside[i] = true
      queue.append(i)
    }
    var head = 0
    while head < queue.count {
      let i = queue[head]; head += 1
      for step in straight where inside(i, step) {
        let j = i + step
        if !outside[j], kind[j] == unknown { outside[j] = true; queue.append(j) }
      }
    }
    var labelled = outside
    let holeCells = Int((smallHole / (cell * cell)).rounded(.down))
    for start in 0..<count where !labelled[start] && kind[start] == unknown {
      var hole = [start]
      labelled[start] = true
      var h = 0
      while h < hole.count {
        let i = hole[h]; h += 1
        for step in straight where inside(i, step) {
          let j = i + step
          if !labelled[j], kind[j] == unknown { labelled[j] = true; hole.append(j) }
        }
      }
      if hole.count <= holeCells { for i in hole { kind[i] = floorKind } }
    }

    // 3. The floor the walker can reach: from where the phone has been, over floor only.
    func snap(_ spot: Coverage.Spot) -> Int? {
      let centre = Coverage.key(spot.x, spot.z)
      var best: (i: Int, d: Int32)?
      for dz in Int32(-5)...5 {
        for dx in Int32(-5)...5 {
          guard let i = index(Coverage.Key(x: centre.x + dx, z: centre.z + dz)), kind[i] == floorKind else { continue }
          let d = dx * dx + dz * dz
          if d <= 25, best == nil || d < best!.d { best = (i, d) }
        }
      }
      return best?.i
    }
    let phoneSpot = phone.map { Coverage.Spot(x: $0.position.x, z: $0.position.z) }
    var seeds = walked.compactMap(snap)
    if let phoneSpot, let i = snap(phoneSpot) { seeds.append(i) }
    var reach = [Bool](repeating: false, count: count)
    if seeds.isEmpty {
      for i in 0..<count where kind[i] == floorKind { reach[i] = true }
    } else {
      queue.removeAll(keepingCapacity: true)
      for i in seeds where !reach[i] { reach[i] = true; queue.append(i) }
      head = 0
      while head < queue.count {
        let i = queue[head]; head += 1
        for step in straight where inside(i, step) {
          let j = i + step
          if !reach[j], kind[j] == floorKind { reach[j] = true; queue.append(j) }
        }
      }
    }
    result.floorM2 = Float(reach.count { $0 }) * cell * cell

    // 4. The open cells: reachable floor next to a cell not seen, and wall ends.
    var open = [Bool](repeating: false, count: count)
    var wallEnd = [Bool](repeating: false, count: count)
    for i in 0..<count {
      if reach[i] {
        open[i] = straight.contains { inside(i, $0) && kind[i + $0] == unknown }
      } else if kind[i] == wallKind, straight.contains(where: { inside(i, $0) && reach[i + $0] }) {
        let walls = around.filter { inside(i, $0) && kind[i + $0] == wallKind }
        if walls.count == 1, inside(i, -walls[0]), kind[i - walls[0]] == unknown {
          open[i] = true
          wallEnd[i] = true
        }
      }
    }

    // 5. Distances over the reachable floor from the phone (8 ways, no
    // corner cut), in tenths of a cell: 10 straight, 14 across.
    var distance = [Int32](repeating: .max, count: count)
    var parent = [Int32](repeating: -1, count: count)
    var from: Int?
    if let phoneSpot, let i = snap(phoneSpot), reach[i] {
      from = i
      distance[i] = 0
      var heap = Heap()
      heap.push(0, i)
      while let (d, i) = heap.pop() {
        guard d == distance[i] else { continue }
        for step in around where inside(i, step) {
          let j = i + step
          guard reach[j] else { continue }
          let isAcross = step != -1 && step != 1 && step != -width && step != width
          if isAcross {
            // Both cells beside the corner must be floor too.
            let side1 = (step > 0 ? width : -width), side2 = step - side1
            guard inside(i, side1), reach[i + side1], inside(i, side2), reach[i + side2] else { continue }
          }
          let next = d + (isAcross ? 14 : 10)
          if next < distance[j] {
            distance[j] = next
            parent[j] = Int32(i)
            heap.push(next, j)
          }
        }
      }
    }
    // A wall end has no distance of its own: that of the floor beside it.
    func reachDistance(_ i: Int) -> Int32 {
      if reach[i] { return distance[i] }
      return straight.filter { inside(i, $0) && reach[i + $0] }.map { distance[i + $0] }.min() ?? .max
    }
    func floorCell(_ i: Int) -> Int {
      if reach[i] { return i }
      return straight.filter { inside(i, $0) && reach[i + $0] }.min { distance[i + $0] < distance[i + $1] }.map { i + $0 } ?? i
    }

    // 6. Join the open cells into edges (8 ways); drop short ones; cut long ones.
    var skippedKeys = Set<Coverage.Key>()
    let radius = Int32((skipRadius / cell).rounded())
    for spot in skipped {
      let k = Coverage.key(spot.x, spot.z)
      for dz in -radius...radius { for dx in -radius...radius where dx * dx + dz * dz <= radius * radius {
        skippedKeys.insert(Coverage.Key(x: k.x + dx, z: k.z + dz))
      } }
    }
    var joined = [Bool](repeating: false, count: count)
    var edges: [(edge: Edge, isSkipped: Bool, target: Int)] = []
    for start in 0..<count where open[start] && !joined[start] {
      var group = [start]
      joined[start] = true
      var g = 0
      while g < group.count {
        let i = group[g]; g += 1
        for step in around where inside(i, step) {
          let j = i + step
          if open[j], !joined[j] { joined[j] = true; group.append(j) }
        }
      }
      let keys = group.map(key)
      let length = extent(keys) * cell
      guard length >= minEdge - 0.001 else {
        // Two cells or more, and not skipped before.
        if group.count >= 2, Float(keys.count { skippedKeys.contains($0) }) < skipShare * Float(keys.count) {
          let s = Coverage.middle(middleKey(keys))
          result.small.append(Edge(
            cells: keys, middle: s, nearestCell: s, length: length, hasWallEnd: group.contains { wallEnd[$0] },
            distance: nil, straight: phoneSpot.map { hypot(s.x - $0.x, s.z - $0.z) }))
        }
        continue
      }
      for part in cut(keys, length: length) {
        let indices = part.compactMap(index)
        let target = indices.min { reachDistance($0) < reachDistance($1) } ?? indices[0]
        let d = reachDistance(target)
        let nearCell = Coverage.middle(key(target))
        let edge = Edge(
          cells: part, middle: Coverage.middle(middleKey(part)), nearestCell: nearCell,
          length: extent(part) * cell, hasWallEnd: indices.contains { wallEnd[$0] },
          distance: d == .max ? nil : Float(d) / 10 * cell,
          straight: phoneSpot.map { hypot(nearCell.x - $0.x, nearCell.z - $0.z) })
        let hits = part.count { skippedKeys.contains($0) }
        edges.append((edge, Float(hits) >= skipShare * Float(part.count), target))
      }
    }
    func rank(_ e: Edge) -> Float { e.distance ?? (e.straight.map { $0 + 10_000 } ?? .infinity) }
    let sorted = edges.sorted { rank($0.edge) < rank($1.edge) }
    result.open = sorted.filter { !$0.isSkipped }.map(\.edge)
    result.skipped = sorted.filter(\.isSkipped).map(\.edge)

    // 7. The arrow: along the path to the nearest open edge, `lead` metres on.
    if let phone, let phoneSpot, let first = sorted.first(where: { !$0.isSkipped }) {
      var toward = first.edge.nearestCell
      if let from, first.edge.distance != nil {
        var path: [Int] = []
        var i = floorCell(first.target)
        while i >= 0, path.count < count {
          path.append(i)
          if i == from { break }
          i = Int(parent[i])
        }
        if let on = path.reversed().first(where: { j in
          let s = Coverage.middle(key(j))
          return hypot(s.x - phoneSpot.x, s.z - phoneSpot.z) >= lead
        }) {
          toward = Coverage.middle(key(on))
        }
      }
      result.toward = toward
      if let forward = phone.forward, simd_length(forward) > 0.1 {
        let f = simd_normalize(forward)
        let d = SIMD2(toward.x - phoneSpot.x, toward.z - phoneSpot.z)
        // Seen from above with y up, left of the look (x, z) is (z, -x).
        let ahead = simd_dot(d, f), side = simd_dot(d, SIMD2(f.y, -f.x))
        let angle = atan2(side, ahead) * 180 / .pi
        result.way = abs(angle) <= 45 ? .ahead : angle > 135 || angle < -135 ? .behind : angle > 0 ? .left : .right
      }
    }

    // 8. Walls seen low: wall cells near the phone that face the floor
    // reached and have nothing seen behind them (a wall, not a table).
    if let phoneSpot {
      var faces = 0, low = 0
      for (cellKey, span) in coverage.cells {
        let s = Coverage.middle(cellKey)
        guard hypot(s.x - phoneSpot.x, s.z - phoneSpot.z) <= near, let i = index(cellKey), kind[i] == wallKind,
          straight.contains(where: { inside(i, $0) && reach[i + $0] }),
          around.contains(where: { inside(i, $0) && kind[i + $0] == unknown })
        else { continue }
        faces += 1
        if Coverage.wallTop(span, floor: floorY) < lowWall { low += 1 }
      }
      result.lowWalls = faces >= 5 && low * 2 > faces
    }
    return result
  }

  /// The length of a group of cells, in cells: the diagonal of the box round it.
  private static func extent(_ keys: [Coverage.Key]) -> Float {
    guard let first = keys.first else { return 0 }
    var minX = first.x, maxX = first.x, minZ = first.z, maxZ = first.z
    for k in keys {
      minX = min(minX, k.x); maxX = max(maxX, k.x)
      minZ = min(minZ, k.z); maxZ = max(maxZ, k.z)
    }
    return hypot(Float(maxX - minX + 1), Float(maxZ - minZ + 1))
  }

  /// An edge longer than about 4 m goes in pieces of about `piece` metres along its longer side.
  private static func cut(_ keys: [Coverage.Key], length: Float) -> [[Coverage.Key]] {
    guard length > piece * 4 / 3 else { return [keys] }
    let xs = keys.map(\.x), zs = keys.map(\.z)
    let alongX = (xs.max()! - xs.min()!) >= (zs.max()! - zs.min()!)
    let along = alongX ? xs : zs
    let low = along.min()!, span = Float(along.max()! - low + 1)
    let n = max(1, Int((length / piece).rounded()))
    var parts = [[Coverage.Key]](repeating: [], count: n)
    for (k, a) in zip(keys, along) {
      parts[min(n - 1, Int(Float(a - low) / span * Float(n)))].append(k)
    }
    return parts.filter { !$0.isEmpty }
  }

  /// The cell nearest the mean of the cells.
  private static func middleKey(_ keys: [Coverage.Key]) -> Coverage.Key {
    let mx = Float(keys.reduce(0) { $0 + Int($1.x) }) / Float(keys.count)
    let mz = Float(keys.reduce(0) { $0 + Int($1.z) }) / Float(keys.count)
    return keys.min { hypot(Float($0.x) - mx, Float($0.z) - mz) < hypot(Float($1.x) - mx, Float($1.z) - mz) }!
  }

  /// A small binary heap of (distance, cell), the smallest first.
  private struct Heap {
    var items: [(Int32, Int)] = []
    mutating func push(_ d: Int32, _ i: Int) {
      items.append((d, i))
      var c = items.count - 1
      while c > 0 {
        let p = (c - 1) / 2
        guard items[c].0 < items[p].0 else { break }
        items.swapAt(c, p)
        c = p
      }
    }
    mutating func pop() -> (Int32, Int)? {
      guard !items.isEmpty else { return nil }
      let top = items[0]
      let last = items.removeLast()
      if !items.isEmpty {
        items[0] = last
        var p = 0
        while true {
          let l = 2 * p + 1, r = l + 1
          var m = p
          if l < items.count, items[l].0 < items[m].0 { m = l }
          if r < items.count, items[r].0 < items[m].0 { m = r }
          guard m != p else { break }
          items.swapAt(p, m)
          p = m
        }
      }
      return top
    }
  }
}
