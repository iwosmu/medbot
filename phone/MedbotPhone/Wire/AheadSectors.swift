import Foundation

/// The "ahead" report: the nearest thing in each of `count` sectors across
/// the depth camera's whole width, from one LiDAR depth picture. Foundation
/// only, so the laptop can compile and test it (phone/Tests/WireSample).
///
/// Each trusted depth pixel becomes a point in the world, as in FrontCorridor.
/// Its bearing on the floor, left of the camera's heading, picks its sector.
/// Only points from `bottom` above the floor to `top` count as obstacles:
/// the floor, a low step and the ceiling, or a table top above the robot, are not.
/// The sectors are in the phone's own frame; the laptop turns them into the
/// robot's with the phone's mount.
nonisolated struct AheadSectors: Sendable, Equatable {
  /// Sectors from the left edge of the view to the right edge.
  var count = 9
  /// Points lower than this above the floor are floor (5 cm).
  var bottom: Float = 0.05
  /// Points higher than this above the floor are above the robot: its height and a margin.
  var top: Float = 0.80
  /// The phone's height above the floor when ARKit knows no floor plane.
  var phoneHeight: Float = 0.40
  /// ARKit's confidence per pixel: 0 low, 1 medium, 2 high. Pixels below this are not trusted.
  var minConfidence: UInt8 = 1
  /// A sector with fewer trusted pixels than this is not seen.
  var minPixels = 20
  /// An obstacle needs this share of its sector's trusted pixels, and at least
  /// minObstaclePixels: one noisy pixel must not stop the robot.
  var nearestShare = 0.02
  var minObstaclePixels = 6
  /// A small thing counts too (a can, a shoe, a brick): this wide, reaching this
  /// high above `bottom`. A thing 10 cm tall shows only 5 cm above the 5 cm line.
  var smallWidth: Float = 0.06
  var smallHeight: Float = 0.05
  /// Its pixels must all lie within this depth (10 cm): a small thing has a near
  /// face, scattered noise does not. Half its pixels are enough.
  var smallDepth: Float = 0.10
  var smallShare: Float = 0.5
  /// Nearer than this a pixel is the lens covered (a hand, a sticker), not a thing.
  var covered: Float = 0.12
  /// "Tilted" when even the top of the view meets the floor nearer than this (ASSUMED).
  var tiltedReach: Float = 1.5

  static let maxDepth: Float = 10
  private static let binsPerMetre: Float = 50  // 2 cm

  /// Why a report cannot be trusted.
  enum Why: String, Sendable {
    /// ARKit's tracking is not normal: the heading and the floor are not known.
    case tracking
    /// No depth picture (no LiDAR, or ARKit gave none).
    case noDepth = "no_depth"
    /// Half the picture is nearer than 12 cm, or almost none of it is trusted: the lens is covered.
    case covered
    /// The phone looks almost straight up or down, or so far down that even the
    /// top of the view meets the floor nearer than tiltedReach.
    case tilted
  }

  struct Report: Sendable, Equatable {
    /// Degrees left of the heading: the left edge of the first sector and the right edge of the last (negative).
    var left: Float
    var right: Float
    /// Metres along the floor to the nearest obstacle in each sector; nil: none.
    var distance: [Float?]
    /// Metres along the floor each sector is seen (to its far trusted pixels); 0: not seen.
    var seen: [Float]
    /// The share of each sector's pixels that are trusted, 0 to 1.
    var confidence: [Float]
    /// nil: the report can be trusted.
    var why: Why?
    /// The phone's height above the floor the sectors used (m), and where it came from. nil: not known (an untrusted report).
    var height: Float? = nil
    var floor: FloorLevel.Source? = nil

    static func untrusted(_ why: Why, count: Int) -> Report {
      Report(left: 0, right: 0, distance: Array(repeating: nil, count: count), seen: Array(repeating: 0, count: count),
        confidence: Array(repeating: 0, count: count), why: why)
    }
  }

  func report(
    depth: UnsafeRawPointer, depthBytesPerRow: Int,
    confidence: UnsafeRawPointer, confidenceBytesPerRow: Int,
    width columns: Int, height rows: Int, camera: FrontCorridor.Camera, phoneHeight height: Float
  ) -> Report {
    guard count > 0, columns > 0, rows > 0, camera.rotation.count == 9, camera.fx > 0, camera.fy > 0 else {
      return .untrusted(.noDepth, count: max(count, 1))
    }
    let r = camera.rotation
    let flatX = -r[6], flatZ = -r[8]
    let flat = (flatX * flatX + flatZ * flatZ).squareRoot()
    guard flat > 0.25 else { return .untrusted(.tilted, count: count) }
    let aheadX = flatX / flat, aheadZ = flatZ / flat
    let sideX = -aheadZ, sideZ = aheadX  // the right
    // The view's half width on the floor: the camera's own, from its focal length.
    let half = max(atan(Float(columns) / 2 / camera.fx), atan(Float(rows) / 2 / camera.fy))
    let step = 2 * half / Float(count)
    let binCount = Int(Self.maxDepth * Self.binsPerMetre)
    var all = 0, nearPixels = 0, untrustedPixels = 0
    var report = Report(
      left: half * 180 / .pi, right: -half * 180 / .pi, distance: Array(repeating: nil, count: count),
      seen: Array(repeating: 0, count: count), confidence: Array(repeating: 0, count: count), why: nil)
    withUnsafeTemporaryAllocation(of: Int32.self, capacity: count * binCount) { bins in
      bins.initialize(repeating: 0)
      var inSector = [Int](repeating: 0, count: count)
      var usable = [Int](repeating: 0, count: count)
      var far = [Float](repeating: 0, count: count)
      for row in 0..<rows {
        let depthRow = (depth + row * depthBytesPerRow).assumingMemoryBound(to: Float32.self)
        let confidenceRow = (confidence + row * confidenceBytesPerRow).assumingMemoryBound(to: UInt8.self)
        let up = -(Float(row) - camera.cy) / camera.fy
        for column in 0..<columns {
          all += 1
          let metres = depthRow[column]
          let isTrusted = confidenceRow[column] >= minConfidence && metres > 0 && metres < Self.maxDepth
          if !isTrusted { untrustedPixels += 1 } else if metres < covered { nearPixels += 1 }
          // Where the pixel looks, for its sector, trusted or not.
          let right = (Float(column) - camera.cx) / camera.fx
          let dx = right * r[0] + up * r[3] - r[6]
          let dz = right * r[2] + up * r[5] - r[8]
          let bearing = atan2(-(dx * sideX + dz * sideZ), dx * aheadX + dz * aheadZ)  // left positive
          let sector = Int(((half - bearing) / step).rounded(.down))
          guard sector >= 0, sector < count else { continue }
          inSector[sector] += 1
          guard isTrusted, metres >= covered else { continue }
          let x = right * metres, y = up * metres, z = -metres
          let worldX = x * r[0] + y * r[3] + z * r[6]
          let worldY = x * r[1] + y * r[4] + z * r[7]
          let worldZ = x * r[2] + y * r[5] + z * r[8]
          let ahead = worldX * aheadX + worldZ * aheadZ
          let side = worldX * sideX + worldZ * sideZ
          let along = (ahead * ahead + side * side).squareRoot()
          let above = height + worldY
          guard ahead > 0, along < Self.maxDepth else { continue }
          usable[sector] += 1
          far[sector] = max(far[sector], along)
          if above >= bottom, above <= top {
            bins[sector * binCount + min(binCount - 1, Int(along * Self.binsPerMetre))] += 1
          }
        }
      }
      for s in 0..<count {
        report.confidence[s] = inSector[s] > 0 ? Float(usable[s]) / Float(inSector[s]) : 0
        guard usable[s] >= minPixels else { continue }
        report.seen[s] = far[s]
        let needed = max(minObstaclePixels, Int((Double(usable[s]) * nearestShare).rounded(.up)))
        let window = max(1, Int((smallDepth * Self.binsPerMetre).rounded()))
        var sum = 0, recent = 0
        for bin in 0..<binCount {
          let here = Int(bins[s * binCount + bin])
          sum += here
          recent += here - (bin >= window ? Int(bins[s * binCount + bin - window]) : 0)
          // Big things by their share of the sector, as before; small things by the pixels they show at this distance.
          let small = smallNeeded(at: (Float(bin) + 0.5) / Self.binsPerMetre, camera: camera, cap: needed)
          if sum >= needed || recent >= small {
            report.distance[s] = (Float(bin) + 0.5) / Self.binsPerMetre
            break
          }
        }
      }
    }
    // Covered: half the picture nearer than 12 cm, or almost nothing trusted.
    // An open space far away still has its floor near the robot, so it is not "covered".
    if all == 0 || Float(nearPixels) > 0.5 * Float(all) || Float(untrustedPixels) > 0.95 * Float(all) {
      report.why = .covered
    } else if height > 0 {
      // The floor fills the view: the ray nearest the horizon (a corner) still goes down so
      // steeply that it meets the floor within tiltedReach.
      var highest = -Float.infinity
      for (column, row) in [(0, 0), (columns - 1, 0), (0, rows - 1), (columns - 1, rows - 1)] {
        let right = (Float(column) - camera.cx) / camera.fx, up = -(Float(row) - camera.cy) / camera.fy
        let d = SIMD3(right * r[0] + up * r[3] - r[6], right * r[1] + up * r[4] - r[7], right * r[2] + up * r[5] - r[8])
        highest = max(highest, d.y / (d * d).sum().squareRoot())
      }
      if -highest > sin(atan(height / tiltedReach)) { report.why = .tilted }
    }
    return report
  }

  /// The pixels a small thing (smallWidth by smallHeight) shows at this distance,
  /// times smallShare: at least minObstaclePixels, at most `cap` (the share rule).
  /// About 67 at 1 m, 17 at 2 m, 7 at 3 m with ARKit's depth picture (fx about 212).
  func smallNeeded(at metres: Float, camera: FrontCorridor.Camera, cap: Int) -> Int {
    guard metres > 0 else { return cap }
    let shown = (smallWidth * camera.fx / metres) * (smallHeight * camera.fy / metres) * smallShare
    return min(cap, max(minObstaclePixels, Int(shown.rounded(.up))))
  }
}

/// The report as it goes out in the pose: "ahead", version 1 (phone/README.md).
nonisolated struct AheadMessage: Sendable, Equatable {
  static let version = 1
  var report: AheadSectors.Report
  /// Seconds from the depth picture to this pose's sending.
  var age: Double

  /// The JSON object; numbers that are not finite go out as null.
  var json: String {
    func number(_ v: Float?, _ scale: Float = 100) -> String {
      guard let v, v.isFinite else { return "null" }
      return "\((v * scale).rounded() / scale)"
    }
    let why = report.why.map { "\"\($0.rawValue)\"" } ?? "null"
    let age = age.isFinite ? "\((max(0, age) * 1000).rounded() / 1000)" : "null"
    return #"{"v":\#(Self.version),"age":\#(age),"span":[\#(number(report.left, 10)),\#(number(report.right, 10))],"#
      + #""d":[\#(report.distance.map { number($0) }.joined(separator: ","))],"#
      + #""seen":[\#(report.seen.map { number($0) }.joined(separator: ","))],"#
      + #""c":[\#(report.confidence.map { number($0) }.joined(separator: ","))],"#
      + #""ok":\#(report.why == nil),"why":\#(why)"#
      + (report.height.map { #","h":\#(number($0))"# } ?? "")
      + (report.floor.map { #","floor":"\#($0.rawValue)""# } ?? "") + "}"
  }
}
