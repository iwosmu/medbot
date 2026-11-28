import ARKit
import Synchronization

/// Collects the LiDAR's points in the AR session's world frame while a person
/// walks the phone through the place. The same frame as the pose: a map made
/// from these points and the pose sent later (after "Save this place" and
/// "Load saved place") need no alignment.
///
/// PoseStreamer offers it frames on the AR session's queue. It reads the
/// depth picture and keeps nothing of the frame.
nonisolated final class ScanCollector: Sendable {
  struct Status: Sendable, Equatable {
    var isOn = false
    var points = 0
    var isFull = false
  }

  private struct State {
    var isOn = false
    var lastTaken: TimeInterval = 0
    /// Goes up at every clear(), so points read under an old origin are not added to a new cloud.
    var origin = 0
    var cloud = PointCloud()
  }

  /// Seconds between frames that are used. Depth frames 1/60 s apart show the same thing.
  private static let interval: TimeInterval = 0.15
  /// Every second pixel each way: 128 x 96 points a frame.
  private static let step = 2
  /// Beyond this the LiDAR's depth is too rough for a map.
  private static let maxDepth: Float = 4.0

  private let state = Mutex(State())

  var status: Status {
    state.withLock { Status(isOn: $0.isOn, points: $0.cloud.count, isFull: $0.cloud.isFull) }
  }

  var cloud: PointCloud { state.withLock { $0.cloud } }

  func setOn(_ isOn: Bool) {
    state.withLock { $0.isOn = isOn }
  }

  /// A new origin: the points collected so far are in another frame.
  func clear() {
    state.withLock { state in
      state.cloud = PointCloud()
      state.origin += 1
      state.lastTaken = 0
    }
  }

  /// Call only for frames whose pose can be trusted (tracking normal, and not
  /// while a saved place is still being looked for).
  func take(_ frame: ARFrame) {
    let timestamp = frame.timestamp
    let origin: Int? = state.withLock { state in
      guard state.isOn, !state.cloud.isFull, timestamp - state.lastTaken >= Self.interval else { return nil }
      state.lastTaken = timestamp
      return state.origin
    }
    guard let origin, let scene = frame.sceneDepth, let confidence = scene.confidenceMap else { return }
    let depth = scene.depthMap
    let width = CVPixelBufferGetWidth(depth)
    let height = CVPixelBufferGetHeight(depth)
    guard CVPixelBufferGetPixelFormatType(depth) == kCVPixelFormatType_DepthFloat32,
      CVPixelBufferGetPixelFormatType(confidence) == kCVPixelFormatType_OneComponent8,
      CVPixelBufferGetWidth(confidence) == width, CVPixelBufferGetHeight(confidence) == height,
      frame.camera.imageResolution.width > 0
    else { return }

    // The intrinsics are for the full camera picture. Scale them to the depth picture.
    let scale = Float(width) / Float(frame.camera.imageResolution.width)
    let intrinsics = frame.camera.intrinsics
    let fx = intrinsics.columns.0.x * scale
    let fy = intrinsics.columns.1.y * scale
    let cx = intrinsics.columns.2.x * scale
    let cy = intrinsics.columns.2.y * scale
    let toWorld = frame.camera.transform
    guard fx > 0, fy > 0 else { return }

    var points: [SIMD3<Float>] = []
    points.reserveCapacity((width / Self.step) * (height / Self.step))
    CVPixelBufferLockBaseAddress(depth, .readOnly)
    CVPixelBufferLockBaseAddress(confidence, .readOnly)
    if let depthBase = CVPixelBufferGetBaseAddress(depth), let confidenceBase = CVPixelBufferGetBaseAddress(confidence) {
      let depthStride = CVPixelBufferGetBytesPerRow(depth)
      let confidenceStride = CVPixelBufferGetBytesPerRow(confidence)
      for row in stride(from: 0, to: height, by: Self.step) {
        let depthRow = (depthBase + row * depthStride).assumingMemoryBound(to: Float32.self)
        let confidenceRow = (confidenceBase + row * confidenceStride).assumingMemoryBound(to: UInt8.self)
        for column in stride(from: 0, to: width, by: Self.step) where confidenceRow[column] >= 2 {  // high only
          let metres = depthRow[column]
          guard metres > 0, metres < Self.maxDepth else { continue }
          // ARKit's camera: x right, y up, looking along -z. The picture's rows go down.
          let inCamera = SIMD4(
            (Float(column) - cx) / fx * metres, -(Float(row) - cy) / fy * metres, -metres, 1)
          let inWorld = toWorld * inCamera
          points.append(SIMD3(inWorld.x, inWorld.y, inWorld.z))
        }
      }
    }
    CVPixelBufferUnlockBaseAddress(confidence, .readOnly)
    CVPixelBufferUnlockBaseAddress(depth, .readOnly)

    state.withLock { state in
      // Not when the origin changed while this frame was read.
      guard state.isOn, state.origin == origin else { return }
      for point in points { state.cloud.add(point) }
    }
  }
}
