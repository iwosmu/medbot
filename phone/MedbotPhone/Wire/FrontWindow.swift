import Foundation

/// The part of the depth picture that is the robot's path ahead, and the
/// nearest thing in it. Foundation only, so the laptop can compile and test it.
///
/// The picture is in the camera's own orientation, which is the app's
/// (landscape_right): columns run left to right, rows top to bottom.
nonisolated struct FrontWindow: Sendable, Equatable {
  /// Share of the picture's width, centred. Default: the middle third.
  var widthShare = 1.0 / 3.0
  /// Share of the picture's height, from the bottom up. Default: the lower two thirds.
  var heightShare = 2.0 / 3.0
  /// ARKit's confidence per pixel: 0 low, 1 medium, 2 high. Pixels below this are not used.
  var minConfidence: UInt8 = 1
  /// With fewer usable pixels than this share of the window there is no answer.
  var minUsableShare = 0.05
  /// The answer is the depth that this share of the usable pixels is nearer
  /// than. Not the single nearest pixel: one noisy pixel must not stop the robot.
  var nearestShare = 0.01

  /// The LiDAR does not measure beyond about 5 m; anything past this is noise.
  static let maxDepth: Float = 10
  private static let binsPerMetre: Float = 100  // 1 cm

  func columns(of width: Int) -> Range<Int> {
    let count = min(width, max(1, Int((Double(width) * widthShare).rounded())))
    let first = (width - count) / 2
    return first..<(first + count)
  }

  func rows(of height: Int) -> Range<Int> {
    let count = min(height, max(1, Int((Double(height) * heightShare).rounded())))
    return (height - count)..<height
  }

  /// Distance in metres along the camera's axis to the nearest thing in the
  /// window, to 1 cm. nil when too few pixels can be trusted: no depth, low
  /// confidence, or nothing within the sensor's range.
  /// depth: rows of Float32 metres. confidence: rows of UInt8.
  func nearest(
    depth: UnsafeRawPointer, depthBytesPerRow: Int,
    confidence: UnsafeRawPointer, confidenceBytesPerRow: Int,
    width: Int, height: Int
  ) -> Float? {
    guard width > 0, height > 0 else { return nil }
    let columns = columns(of: width)
    let rows = rows(of: height)
    let binCount = Int(Self.maxDepth * Self.binsPerMetre)
    var usable = 0
    return withUnsafeTemporaryAllocation(of: Int32.self, capacity: binCount) { bins -> Float? in
      bins.initialize(repeating: 0)
      for row in rows {
        let depthRow = (depth + row * depthBytesPerRow).assumingMemoryBound(to: Float32.self)
        let confidenceRow = (confidence + row * confidenceBytesPerRow).assumingMemoryBound(to: UInt8.self)
        for column in columns where confidenceRow[column] >= minConfidence {
          let metres = depthRow[column]
          guard metres > 0, metres < Self.maxDepth else { continue }  // false for NaN too
          bins[Int(metres * Self.binsPerMetre)] += 1
          usable += 1
        }
      }
      let needed = Int((Double(columns.count * rows.count) * minUsableShare).rounded(.up))
      guard usable >= max(1, needed) else { return nil }
      let rank = max(1, Int((Double(usable) * nearestShare).rounded(.up)))
      var seen = 0
      for bin in 0..<binCount {
        seen += Int(bins[bin])
        if seen >= rank { return (Float(bin) + 0.5) / Self.binsPerMetre }
      }
      return nil
    }
  }
}
