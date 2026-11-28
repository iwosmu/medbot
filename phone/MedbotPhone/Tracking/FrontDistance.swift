import ARKit

extension FrontWindow {
  /// The nearest thing ahead in this frame's LiDAR depth. nil without LiDAR.
  /// Reads the two small depth buffers and keeps nothing of the frame.
  nonisolated func nearest(in frame: ARFrame) -> Float? {
    guard let scene = frame.sceneDepth, let confidence = scene.confidenceMap else { return nil }
    let depth = scene.depthMap
    guard CVPixelBufferGetPixelFormatType(depth) == kCVPixelFormatType_DepthFloat32,
      CVPixelBufferGetPixelFormatType(confidence) == kCVPixelFormatType_OneComponent8,
      CVPixelBufferGetWidth(depth) == CVPixelBufferGetWidth(confidence),
      CVPixelBufferGetHeight(depth) == CVPixelBufferGetHeight(confidence)
    else { return nil }
    CVPixelBufferLockBaseAddress(depth, .readOnly)
    CVPixelBufferLockBaseAddress(confidence, .readOnly)
    defer {
      CVPixelBufferUnlockBaseAddress(confidence, .readOnly)
      CVPixelBufferUnlockBaseAddress(depth, .readOnly)
    }
    guard let depthBase = CVPixelBufferGetBaseAddress(depth),
      let confidenceBase = CVPixelBufferGetBaseAddress(confidence)
    else { return nil }
    return nearest(
      depth: depthBase, depthBytesPerRow: CVPixelBufferGetBytesPerRow(depth),
      confidence: confidenceBase, confidenceBytesPerRow: CVPixelBufferGetBytesPerRow(confidence),
      width: CVPixelBufferGetWidth(depth), height: CVPixelBufferGetHeight(depth))
  }
}
