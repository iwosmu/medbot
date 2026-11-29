import Foundation

/// The floor's height in the AR world, for the front corridor and the "ahead"
/// sectors. Foundation only, so the laptop can compile and test it
/// (phone/Tests/AheadSample).
///
/// It keeps the floor planes ARKit holds **now**, by anchor id, and the floor
/// is the lowest of them. A plane ARKit updates moves with it; a plane it
/// removes, or no longer calls a big floor, drops out. When the world frame
/// jumps (the saved place is found), everything is forgotten and taken again
/// from the planes the session holds then, whose transforms are in the new
/// frame. (Before: the lowest floor ever seen in a run was kept, so a height
/// from the frame before the jump stayed, and the phone was "below the floor".)
nonisolated struct FloorLevel: Sendable, Equatable {
  /// A smaller floor patch can be a low shelf called floor by mistake (m²).
  static let smallestArea: Float = 0.5
  /// The phone's height above the floor is believed only in this range (m).
  static let lowest: Float = 0.05
  static let highest: Float = 2.5

  /// Where the height the sectors used came from.
  enum Source: String, Sendable {
    /// The phone's height above a floor plane ARKit holds now.
    case plane
    /// No floor plane yet: the phone-height setting.
    case setting
    /// A floor plane gives a height outside 0.05 to 2.5 m: it cannot be right, so the setting is used.
    case floorUnknown = "floor_unknown"
  }

  /// One plane as ARKit gives it.
  struct Plane: Sendable, Equatable {
    var id: UUID
    /// Its height in the world frame (m).
    var y: Float
    var isFloor: Bool
    var area: Float
  }

  private(set) var planes: [UUID: Float] = [:]

  init() {}

  /// The floor's height in the world: the lowest floor plane held now. nil: none.
  var y: Float? { planes.values.min() }

  /// A plane was added or updated.
  mutating func update(_ plane: Plane) {
    if plane.isFloor, plane.area >= Self.smallestArea, plane.y.isFinite {
      planes[plane.id] = plane.y
    } else {
      planes[plane.id] = nil
    }
  }

  mutating func remove(_ id: UUID) { planes[id] = nil }

  /// The world frame jumped: forget everything, take the planes held now.
  mutating func reset(to now: [Plane]) {
    planes = [:]
    now.forEach { update($0) }
  }

  /// The phone's height above the floor to use, and where it came from.
  static func height(phoneY: Float, floorY: Float?, setting: Float) -> (metres: Float, source: Source) {
    guard let floorY else { return (setting, .setting) }
    let measured = phoneY - floorY
    guard measured.isFinite, measured >= lowest, measured <= highest else { return (setting, .floorUnknown) }
    return (measured, .plane)
  }
}
