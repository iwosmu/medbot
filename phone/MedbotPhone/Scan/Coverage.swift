import Foundation

/// What a scan has seen, from above, in cells of `cell` metres: for each
/// cell the lowest and the highest point in it. Enough to draw the floor
/// scanned so far and to give its area. Foundation only, so the laptop can
/// compile and test it.
nonisolated struct Coverage: Sendable {
  static let cell: Float = 0.2
  /// A cell is floor when it has a point this close above the floor.
  static let floorBand: Float = 0.25
  /// A cell is a wall or a thing when it has a point this high above the floor.
  static let wallAbove: Float = 0.5

  struct Span: Sendable, Equatable {
    var low: Float
    var high: Float
  }

  struct Key: Hashable, Sendable {
    var x: Int32
    var z: Int32
  }

  private(set) var cells: [Key: Span] = [:]
  /// Points in each 5 cm band of height, for the floor (floorHeight).
  private var bands: [Int32: Int] = [:]
  private(set) var lowest: Float?
  static let band: Float = 0.05

  mutating func add(_ point: SIMD3<Float>) {
    let key = Key(x: Int32((point.x / Self.cell).rounded(.down)), z: Int32((point.z / Self.cell).rounded(.down)))
    if var span = cells[key] {
      span.low = min(span.low, point.y)
      span.high = max(span.high, point.y)
      cells[key] = span
    } else {
      cells[key] = Span(low: point.y, high: point.y)
    }
    lowest = min(lowest ?? point.y, point.y)
    bands[Int32((point.y / Self.band).rounded(.down)), default: 0] += 1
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

  /// The cells as drawn: floor, and walls or things.
  struct Picture: Sendable, Equatable {
    var floor: [Key] = []
    var walls: [Key] = []
    var isEmpty: Bool { floor.isEmpty && walls.isEmpty }
  }

  func picture() -> Picture {
    guard let floor else { return Picture() }
    var picture = Picture()
    for (key, span) in cells {
      if span.high > floor + Self.wallAbove {
        picture.walls.append(key)
      } else if span.low < floor + Self.floorBand {
        picture.floor.append(key)
      }
    }
    return picture
  }
}
