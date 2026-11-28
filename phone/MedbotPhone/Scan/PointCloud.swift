import Foundation

/// Points in one world frame, thinned so that each small cube of space holds
/// at most one. Foundation only, so the laptop can compile and test it.
nonisolated struct PointCloud: Sendable {
  /// The cube's edge in metres. scripts/scan-to-map.py wants 3 or more points
  /// in a 5 cm cell; 2 cm cubes give a flat floor about 6.
  static let voxel: Float = 0.02
  /// About 72 MB of points. Past this nothing is added.
  static let maxPoints = 6_000_000

  /// x, y, z, x, y, z, ... in metres.
  private(set) var xyz: [Float] = []
  private var taken: Set<UInt64> = []

  var count: Int { xyz.count / 3 }
  var isFull: Bool { count >= Self.maxPoints }

  mutating func add(_ point: SIMD3<Float>) {
    guard !isFull, point.x.isFinite, point.y.isFinite, point.z.isFinite else { return }
    let cell = (point / Self.voxel).rounded(.down)
    // 21 bits for each axis: 20 km each way from the origin.
    guard abs(cell.x) < 1_000_000, abs(cell.y) < 1_000_000, abs(cell.z) < 1_000_000 else { return }
    let key =
      UInt64(Int64(cell.x) + 1_048_576) << 42 | UInt64(Int64(cell.y) + 1_048_576) << 21
      | UInt64(Int64(cell.z) + 1_048_576)
    guard taken.insert(key).inserted else { return }
    xyz.append(point.x)
    xyz.append(point.y)
    xyz.append(point.z)
  }

  /// A binary PLY file: x y z as 32-bit floats, little-endian.
  /// comments: one header line each; no line breaks in them.
  func ply(comments: [String]) -> Data {
    var header = "ply\nformat binary_little_endian 1.0\n"
    for comment in comments {
      header += "comment \(comment.replacing("\n", with: " ").replacing("\r", with: " "))\n"
    }
    header += "element vertex \(count)\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    var data = Data(header.utf8)
    data.reserveCapacity(data.count + xyz.count * 4)
    #if _endian(little)
      xyz.withUnsafeBytes { data.append(contentsOf: $0) }
    #else
      for value in xyz { withUnsafeBytes(of: value.bitPattern.littleEndian) { data.append(contentsOf: $0) } }
    #endif
    return data
  }
}
