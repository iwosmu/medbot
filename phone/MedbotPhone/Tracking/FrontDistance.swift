import ARKit

extension FrontCorridor {
  /// The nearest thing ahead in this frame's LiDAR depth. nil without LiDAR.
  /// Reads the two small depth buffers and keeps nothing of the frame.
  /// floorY: the floor's height in the world (an ARKit floor plane), if known;
  /// else the corridor's phoneHeight setting is used.
  nonisolated func reading(in frame: ARFrame, floorY: Float?) -> Reading? {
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
    let camera = Camera(
      rotation: [
        t.columns.0.x, t.columns.0.y, t.columns.0.z,
        t.columns.1.x, t.columns.1.y, t.columns.1.z,
        t.columns.2.x, t.columns.2.y, t.columns.2.z,
      ],
      fx: k.columns.0.x * scaleX, fy: k.columns.1.y * scaleY,
      cx: k.columns.2.x * scaleX, cy: k.columns.2.y * scaleY)
    let phoneHeight = floorY.map { t.columns.3.y - $0 } ?? self.phoneHeight
    CVPixelBufferLockBaseAddress(depth, .readOnly)
    CVPixelBufferLockBaseAddress(confidence, .readOnly)
    defer {
      CVPixelBufferUnlockBaseAddress(confidence, .readOnly)
      CVPixelBufferUnlockBaseAddress(depth, .readOnly)
    }
    guard let depthBase = CVPixelBufferGetBaseAddress(depth),
      let confidenceBase = CVPixelBufferGetBaseAddress(confidence)
    else { return nil }
    return reading(
      depth: depthBase, depthBytesPerRow: CVPixelBufferGetBytesPerRow(depth),
      confidence: confidenceBase, confidenceBytesPerRow: CVPixelBufferGetBytesPerRow(confidence),
      width: width, height: height, camera: camera, phoneHeight: phoneHeight)
  }
}
