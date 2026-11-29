import ARKit

/// One LiDAR depth picture, ready for FrontCorridor and AheadSectors: the
/// two buffers locked, the camera scaled to the depth picture, and the
/// phone's height above the floor with where it came from (FloorLevel.height:
/// a floor plane, or the setting when there is none or it gives a height that
/// cannot be right).
nonisolated private func withDepth<T>(
  in frame: ARFrame, floorY: Float?, phoneHeight setting: Float,
  _ body: (UnsafeRawPointer, Int, UnsafeRawPointer, Int, Int, Int, FrontCorridor.Camera, Float, FloorLevel.Source) -> T
) -> T? {
  guard let scene = frame.sceneDepth, let confidence = scene.confidenceMap else { return nil }
  let depth = scene.depthMap
  guard CVPixelBufferGetPixelFormatType(depth) == kCVPixelFormatType_DepthFloat32,
    CVPixelBufferGetPixelFormatType(confidence) == kCVPixelFormatType_OneComponent8,
    CVPixelBufferGetWidth(depth) == CVPixelBufferGetWidth(confidence),
    CVPixelBufferGetHeight(depth) == CVPixelBufferGetHeight(confidence)
  else { return nil }
  let width = CVPixelBufferGetWidth(depth)
  let height = CVPixelBufferGetHeight(depth)
  // The intrinsics are for the camera picture; the depth picture is the
  // same view, smaller.
  let image = frame.camera.imageResolution
  guard image.width > 0, image.height > 0 else { return nil }
  let scaleX = Float(width) / Float(image.width)
  let scaleY = Float(height) / Float(image.height)
  let k = frame.camera.intrinsics
  let t = frame.camera.transform
  let camera = FrontCorridor.Camera(
    rotation: [
      t.columns.0.x, t.columns.0.y, t.columns.0.z,
      t.columns.1.x, t.columns.1.y, t.columns.1.z,
      t.columns.2.x, t.columns.2.y, t.columns.2.z,
    ],
    fx: k.columns.0.x * scaleX, fy: k.columns.1.y * scaleY,
    cx: k.columns.2.x * scaleX, cy: k.columns.2.y * scaleY)
  let (phoneHeight, source) = FloorLevel.height(phoneY: t.columns.3.y, floorY: floorY, setting: setting)
  CVPixelBufferLockBaseAddress(depth, .readOnly)
  CVPixelBufferLockBaseAddress(confidence, .readOnly)
  defer {
    CVPixelBufferUnlockBaseAddress(confidence, .readOnly)
    CVPixelBufferUnlockBaseAddress(depth, .readOnly)
  }
  guard let depthBase = CVPixelBufferGetBaseAddress(depth),
    let confidenceBase = CVPixelBufferGetBaseAddress(confidence)
  else { return nil }
  return body(
    depthBase, CVPixelBufferGetBytesPerRow(depth), confidenceBase, CVPixelBufferGetBytesPerRow(confidence),
    width, height, camera, phoneHeight, source)
}

extension FrontCorridor {
  /// The nearest thing ahead in this frame's LiDAR depth. nil without LiDAR.
  /// Reads the two small depth buffers and keeps nothing of the frame.
  /// floorY: the floor's height in the world (an ARKit floor plane), if known;
  /// else the corridor's phoneHeight setting is used.
  nonisolated func reading(in frame: ARFrame, floorY: Float?) -> Reading? {
    withDepth(in: frame, floorY: floorY, phoneHeight: phoneHeight) { depth, depthRow, confidence, confidenceRow, width, height, camera, phoneHeight, _ in
      reading(
        depth: depth, depthBytesPerRow: depthRow, confidence: confidence, confidenceBytesPerRow: confidenceRow,
        width: width, height: height, camera: camera, phoneHeight: phoneHeight)
    } ?? nil
  }
}

extension AheadSectors {
  /// The ahead report of this frame's LiDAR depth; "no_depth" without one.
  nonisolated func report(in frame: ARFrame, floorY: Float?) -> Report {
    withDepth(in: frame, floorY: floorY, phoneHeight: phoneHeight) { depth, depthRow, confidence, confidenceRow, width, height, camera, phoneHeight, source in
      var report = report(
        depth: depth, depthBytesPerRow: depthRow, confidence: confidence, confidenceBytesPerRow: confidenceRow,
        width: width, height: height, camera: camera, phoneHeight: phoneHeight)
      report.height = phoneHeight  // the laptop can check it against the mount's height (--phone-mount)
      report.floor = source
      return report
    } ?? .untrusted(.noDepth, count: count)
  }
}
