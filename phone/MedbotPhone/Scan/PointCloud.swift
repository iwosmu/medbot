import Foundation

/// Points in one world frame, thinned so that each small cube of space holds
/// at most one. Foundation only, so the laptop can compile and test it.
nonisolated struct PointCloud: Sendable {
  /// The cube's edge in metres. The map and the model use 5 cm cells, so 2 cm
  /// cubes (until 2026-11-28) were finer than needed: one scan held only about
  /// 800 m² of floor. 4 cm cubes keep 29 % of the points (measured on the two
  /// real floor scans of 2026-11-28) and give the same map and model;
  /// scripts/scan-to-map.py reads the cube from the PLY header and lets a floor
  /// cell count with 1 point (see floor_points there).
  static let voxel: Float = 0.04
  /// About 96 MB of points, a floor of about 4,000 m². Past this nothing is added.
  static let maxPoints = 8_000_000

  /// x, y, z, x, y, z, ... in metres.
  private(set) var xyz: [Float] = []
  private var taken: Set<UInt64> = []

  var count: Int { xyz.count / 3 }
  var isFull: Bool { count >= Self.maxPoints }

  /// true: the point was added (its cube had none yet).
  @discardableResult
  mutating func add(_ point: SIMD3<Float>) -> Bool {
    guard !isFull, point.x.isFinite, point.y.isFinite, point.z.isFinite else { return false }
    let cell = (point / Self.voxel).rounded(.down)
    // 21 bits for each axis: 20 km each way from the origin.
    guard abs(cell.x) < 1_000_000, abs(cell.y) < 1_000_000, abs(cell.z) < 1_000_000 else { return false }
    let key =
      UInt64(Int64(cell.x) + 1_048_576) << 42 | UInt64(Int64(cell.y) + 1_048_576) << 21
      | UInt64(Int64(cell.z) + 1_048_576)
    guard taken.insert(key).inserted else { return false }
    xyz.append(point.x)
    xyz.append(point.y)
    xyz.append(point.z)
    return true
  }
}
