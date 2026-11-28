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
  /// The lowest point seen: the floor when ARKit has not named one.
  private(set) var lowest: Float?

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
  }

  /// The floor's height to use: ARKit's when it has one.
  func floor(_ floorY: Float?) -> Float? { floorY ?? lowest }

  /// Floor seen, in m²: the cells with a point near the floor.
  func area(floorY: Float?) -> Double {
    guard let floor = floor(floorY) else { return 0 }
    let n = cells.values.count { $0.low < floor + Self.floorBand }
    return Double(n) * Double(Self.cell * Self.cell)
  }

  /// The cells as drawn: floor, and walls or things.
  struct Picture: Sendable, Equatable {
    var floor: [Key] = []
    var walls: [Key] = []
    var isEmpty: Bool { floor.isEmpty && walls.isEmpty }
  }

  func picture(floorY: Float?) -> Picture {
    guard let floor = floor(floorY) else { return Picture() }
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
