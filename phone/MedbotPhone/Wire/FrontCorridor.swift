import Foundation

/// The robot's path ahead, and the nearest thing in it, from the LiDAR depth
/// picture. Foundation only, so the laptop can compile and test it.
///
/// Each trusted depth pixel becomes a point in space, with the camera's
/// intrinsics and its rotation in ARKit's world (y up along gravity). Only
/// points in a corridor count: straight ahead along the camera's heading on
/// the floor, as wide as the robot, from a little above the floor to a little
/// above the robot. So the floor and the ceiling are never an obstacle, and
/// a tilted phone still looks along the floor.
nonisolated struct FrontCorridor: Sendable, Equatable {
  /// The corridor's width in metres, centred on the camera's heading.
  var width: Float = 0.6
  /// Points lower than this above the floor are floor, not obstacle.
  var bottom: Float = 0.10
  /// Points higher than this above the floor are above the robot.
  var top: Float = 0.80
  /// The phone's height above the floor when ARKit knows no floor plane.
  /// About 0.4 m on the robot, about 1.2 m in a hand.
  var phoneHeight: Float = 0.40
  /// ARKit's confidence per pixel: 0 low, 1 medium, 2 high. Pixels below this are not used.
  var minConfidence: UInt8 = 1
  /// With fewer usable pixels in the corridor than this there is no reading.
  var minUsablePixels = 150
  /// An obstacle needs this share of the corridor's usable pixels, and at
  /// least minObstaclePixels: one noisy pixel must not stop the robot.
  var nearestShare = 0.01
  var minObstaclePixels = 8
  /// With nothing in the corridor, the answer is how far it is seen: the
  /// distance that only this share of its usable pixels (and at least
  /// minObstaclePixels) lies beyond. A few stray far pixels do not count.
  var beyondShare = 0.002

  /// The LiDAR does not measure beyond about 5 m; anything past this is noise.
  static let maxDepth: Float = 10
  private static let binsPerMetre: Float = 100  // 1 cm

  /// The camera for one depth picture.
  struct Camera: Sendable {
    /// The camera's rotation in the world, column-major: the world directions
    /// of the camera's x (right), y (up) and z (back) axes.
    var rotation: [Float]
    /// Focal lengths and centre in pixels of the depth picture.
    var fx: Float
    var fy: Float
    var cx: Float
    var cy: Float
  }

  struct Reading: Sendable, Equatable {
    /// Metres along the floor from the phone to the nearest obstacle; nil: none in the corridor.
    var obstacle: Float?
    /// Metres along the floor that the corridor is seen.
    var seen: Float
    /// What goes out as "front": the obstacle, or how far the way is seen clear.
    var front: Float { obstacle ?? seen }
  }

  /// nil when there is no reading: too few trusted pixels in the corridor,
  /// or the camera looks almost straight up or down.
  /// depth: rows of Float32 metres (along the camera's axis). confidence: rows of UInt8.
  /// height: the phone's height above the floor in metres.
  func reading(
    depth: UnsafeRawPointer, depthBytesPerRow: Int,
    confidence: UnsafeRawPointer, confidenceBytesPerRow: Int,
    width columns: Int, height rows: Int, camera: Camera, phoneHeight height: Float
  ) -> Reading? {
    guard columns > 0, rows > 0, camera.rotation.count == 9, camera.fx > 0, camera.fy > 0 else { return nil }
    let r = camera.rotation
    // The heading: the camera's forward (-z) laid flat on the floor.
    let flatX = -r[6], flatZ = -r[8]
    let flat = (flatX * flatX + flatZ * flatZ).squareRoot()
    guard flat > 0.25 else { return nil }  // more than about 75 degrees up or down
    let aheadX = flatX / flat, aheadZ = flatZ / flat
    let sideX = -aheadZ, sideZ = aheadX  // ahead x up: the robot's right
    let halfWidth = width / 2
    let binCount = Int(Self.maxDepth * Self.binsPerMetre)
    var usable = 0
    return withUnsafeTemporaryAllocation(of: Int32.self, capacity: 2 * binCount) { bins -> Reading? in
      bins.initialize(repeating: 0)
      for row in 0..<rows {
        let depthRow = (depth + row * depthBytesPerRow).assumingMemoryBound(to: Float32.self)
        let confidenceRow = (confidence + row * confidenceBytesPerRow).assumingMemoryBound(to: UInt8.self)
        let up = -(Float(row) - camera.cy) / camera.fy
        for column in 0..<columns where confidenceRow[column] >= minConfidence {
          let metres = depthRow[column]
          guard metres > 0, metres < Self.maxDepth else { continue }  // false for NaN too
          let right = (Float(column) - camera.cx) / camera.fx
          // The point in the camera (x right, y up, z back), then in the world.
          let x = right * metres, y = up * metres, z = -metres
          let worldX = x * r[0] + y * r[3] + z * r[6]
          let worldY = x * r[1] + y * r[4] + z * r[7]
          let worldZ = x * r[2] + y * r[5] + z * r[8]
          let ahead = worldX * aheadX + worldZ * aheadZ
          let side = worldX * sideX + worldZ * sideZ
          let above = height + worldY
          guard ahead > 0, ahead < Self.maxDepth, abs(side) <= halfWidth, above <= top else { continue }
          let bin = Int(ahead * Self.binsPerMetre)
          bins[binCount + bin] += 1  // usable
          usable += 1
          if above >= bottom { bins[bin] += 1 }  // obstacle
        }
      }
      guard usable >= max(1, minUsablePixels) else { return nil }
      func rank(_ share: Double, floor: Int) -> Int { max(floor, Int((Double(usable) * share).rounded(.up))) }
      func centre(_ bin: Int) -> Float { (Float(bin) + 0.5) / Self.binsPerMetre }
      var obstacle: Float?
      let needed = rank(nearestShare, floor: minObstaclePixels)
      var seen = 0
      for bin in 0..<binCount {
        seen += Int(bins[bin])
        if seen >= needed {
          obstacle = centre(bin)
          break
        }
      }
      let beyond = rank(beyondShare, floor: minObstaclePixels)
      seen = 0
      var far: Float = 0
      for bin in stride(from: binCount - 1, through: 0, by: -1) {
        seen += Int(bins[binCount + bin])
        if seen >= beyond {
          far = centre(bin)
          break
        }
      }
      return Reading(obstacle: obstacle, seen: far)
    }
  }
}
