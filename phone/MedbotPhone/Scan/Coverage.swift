import Foundation

/// What a scan has seen, from above, in cells of `cell` metres: for each
/// cell the lowest and the highest point in it, and which 10 cm bands of
/// height have a point. Enough to draw the floor scanned so far, to give its
/// area, and to find where more scanning is needed (ScanGuide). Foundation
/// only, so the laptop can compile and test it.
nonisolated struct Coverage: Sendable {
  static let cell: Float = 0.2
  /// A cell is floor when it has a point this close above the floor.
  static let floorBand: Float = 0.25
  /// A cell is a wall or a thing when it has a point this high above the floor
  static let wallAbove: Float = 0.5
  /// ... and not higher than this: a cell with points only above it (the
  /// ceiling, a lamp) is no wall. The floor under it is not seen.
  static let wallBelow: Float = 1.8

  /// Heights in bands of `bandStep` from `bandBase` up, in the world's y.
  /// The world's origin is where the phone was when the session began, so
  /// the floor is about 1 to 1.5 m under it. Points outside go in the end bands.
  static let bandBase: Float = -4.0
  static let bandStep: Float = 0.1

  struct Span: Sendable, Equatable {
    var low: Float
    var high: Float
    /// Bit i: a point in band i (bandBase + i * bandStep and up).
    var bands: UInt64 = 0
  }

  struct Key: Hashable, Sendable {
    var x: Int32
    var z: Int32
  }

  /// A place on the floor, in the world's x and z, metres.
  struct Spot: Codable, Hashable, Sendable {
    var x: Float
    var z: Float
  }

  private(set) var cells: [Key: Span] = [:]
  /// Points in each 5 cm band of height, for the floor (floorHeight).
  private var bands: [Int32: Int] = [:]
  private(set) var lowest: Float?
  static let band: Float = 0.05

  static func key(_ x: Float, _ z: Float) -> Key {
    Key(x: Int32((x / cell).rounded(.down)), z: Int32((z / cell).rounded(.down)))
  }

  static func middle(_ key: Key) -> Spot {
    Spot(x: (Float(key.x) + 0.5) * cell, z: (Float(key.z) + 0.5) * cell)
  }

  static func bandIndex(_ y: Float) -> Int {
    guard y.isFinite else { return 0 }
    return max(0, min(63, Int(((y - bandBase) / bandStep).rounded(.down))))
  }

  /// The bands from the first that starts at or above `from` to the one that holds `to`.
  static func bandMask(from: Float, to: Float) -> UInt64 {
    let first = max(0, min(63, Int(((from - bandBase) / bandStep).rounded(.up))))
    let last = bandIndex(to)
    guard first <= last else { return 0 }
    var mask: UInt64 = 0
    for i in first...last { mask |= 1 << UInt64(i) }
    return mask
  }

  mutating func add(_ point: SIMD3<Float>) {
    let key = Self.key(point.x, point.z)
    let bit: UInt64 = 1 << UInt64(Self.bandIndex(point.y))
    if var span = cells[key] {
      span.low = min(span.low, point.y)
      span.high = max(span.high, point.y)
      span.bands |= bit
      cells[key] = span
    } else {
      cells[key] = Span(low: point.y, high: point.y, bands: bit)
    }
    lowest = min(lowest ?? point.y, point.y)
    bands[Int32((point.y / Self.band).rounded(.down)), default: 0] += 1
  }

  /// Adds what another scan in the same frame has seen: the same cells as
  /// if its points had been added here.
  mutating func merge(_ other: Coverage) {
    for (key, span) in other.cells {
      if var mine = cells[key] {
        mine.low = min(mine.low, span.low)
        mine.high = max(mine.high, span.high)
        mine.bands |= span.bands
        cells[key] = mine
      } else {
        cells[key] = span
      }
    }
    for (band, n) in other.bands { bands[band, default: 0] += n }
    if let low = other.lowest { lowest = min(lowest ?? low, low) }
  }

  /// The floor's height, from the points themselves: the fullest 5 cm band
  /// in the lowest metre. Not ARKit's floor plane: that one is in the frame
  /// of the session running now, which may not be the scan's yet.
  var floor: Float? {
    guard let lowest else { return nil }
    let bottom = Int32((lowest / Self.band).rounded(.down))
    let top = bottom + Int32((1 / Self.band).rounded())
    guard let best = bands.filter({ $0.key <= top }).max(by: { $0.value < $1.value || ($0.value == $1.value && $0.key > $1.key) })
    else { return nil }
    return Float(best.key) * Self.band
  }

  /// Floor seen, in m²: the cells with a point near the floor.
  func area() -> Double {
    guard let floor else { return 0 }
    let n = cells.values.count { $0.low < floor + Self.floorBand }
    return Double(n) * Double(Self.cell * Self.cell)
  }

  enum Kind: Sendable, Equatable {
    /// Points between wallAbove and wallBelow over the floor.
    case wall
    /// Floor seen, nothing at wall height.
    case floor
    /// Something low on the floor whose foot is not seen.
    case thing
    /// Points only higher than wallBelow: the ceiling, a lamp. The floor is not seen.
    case overhead
  }

  static func kind(_ span: Span, floor: Float, wallMask: UInt64) -> Kind {
    if span.bands & wallMask != 0 { return .wall }
    if span.low < floor + floorBand { return .floor }
    if span.high <= floor + wallBelow { return .thing }
    return .overhead
  }

  static func wallMask(floor: Float) -> UInt64 { bandMask(from: floor + wallAbove, to: floor + wallBelow) }

  /// How high a wall cell is seen, in metres above the floor: the top of
  /// the bands that go up without a gap of more than one band from wall height.
  static func wallTop(_ span: Span, floor: Float) -> Float {
    var i = max(0, min(63, Int(((floor + wallAbove - bandBase) / bandStep).rounded(.up))))
    while i < 64, span.bands & (1 << UInt64(i)) == 0 { i += 1 }
    guard i < 64 else { return span.high - floor }
    var top = i
    while top + 1 < 64 {
      if span.bands & (1 << UInt64(top + 1)) != 0 {
        top += 1
      } else if top + 2 < 64, span.bands & (1 << UInt64(top + 2)) != 0 {
        top += 2
      } else {
        break
      }
    }
    return bandBase + Float(top + 1) * bandStep - floor
  }

  /// The cells as drawn: floor, and walls or things.
  struct Picture: Sendable, Equatable {
    var floor: [Key] = []
    var walls: [Key] = []
    var isEmpty: Bool { floor.isEmpty && walls.isEmpty }
  }

  func picture() -> Picture {
    guard let floor else { return Picture() }
    let mask = Self.wallMask(floor: floor)
    var picture = Picture()
    for (key, span) in cells {
      switch Self.kind(span, floor: floor, wallMask: mask) {
      case .wall: picture.walls.append(key)
      case .floor: picture.floor.append(key)
      case .thing, .overhead: break
      }
    }
    return picture
  }
}
