import ARKit
import Synchronization

/// Collects the LiDAR's points in the AR session's world frame while a person
/// walks the phone through the place. The same frame as the pose: a map made
/// from these points and the pose sent later (after "Save this place" and
/// "Load saved place") need no alignment.
///
/// PoseStreamer offers it frames on the AR session's queue. It reads the
/// depth picture and keeps nothing of the frame.
///
/// A scan is never thrown away here. When the frame changes (a new origin, a
/// new start) the scan in hand is retired: drain() hands its last points to
/// the app, which writes them to the disk (ScanDisk). A scan in a saved
/// place's frame goes on when a new session finds that same place.
nonisolated final class ScanCollector: Sendable {
  struct Status: Sendable, Equatable {
    var isOn = false
    var points = 0
    var isFull = false
    /// The scan in hand.
    var id = UUID()
    var seconds = 0.0
    /// The saved place the scan's points are in, if any.
    var place: UUID?
    /// The full scan this one goes on from.
    var follows: UUID?
    /// Scan guide: cells of edges skipped in this scan ("I cannot go there").
    var skipped: [Coverage.Spot] = []
  }

  private struct State {
    var isOn = false
    var lastTaken: TimeInterval = 0
    /// Goes up at every new scan, so points read under an old origin are not added to a new cloud.
    var origin = 0
    var cloud = PointCloud()
    var coverage = Coverage()
    var info: ScanInfo
    /// The AR session the points come from now. A scan in a saved place may span several.
    var session: UUID?
    /// Points already handed out by drain().
    var drained = 0
    /// Scans that ended, with the points drain() has not handed out yet.
    var retired: [ScanPiece] = []
  }

  /// Seconds between frames that are used. Depth frames 1/60 s apart show the same thing.
  private static let interval: TimeInterval = 0.15
  /// Every second pixel each way: 128 x 96 points a frame.
  private static let step = 2
  /// Beyond this the LiDAR's depth is too rough for a map.
  private static let maxDepth: Float = 4.0

  private let state: Mutex<State>
  private let app: String
  private let device: String

  init(app: String, device: String) {
    self.app = app
    self.device = device
    state = Mutex(State(info: Self.newInfo(app: app, device: device, session: nil, place: nil)))
  }

  private static func newInfo(app: String, device: String, session: UUID?, place: UUID?, follows: UUID? = nil) -> ScanInfo {
    ScanInfo(
      id: UUID(), started: .now, savedAt: .now, points: 0, seconds: 0, areaM2: 0, session: session, place: place,
      app: app, device: device, follows: follows)
  }

  var status: Status {
    state.withLock {
      Status(
        isOn: $0.isOn, points: $0.cloud.count, isFull: $0.cloud.isFull, id: $0.info.id, seconds: $0.info.seconds,
        place: $0.info.place, follows: $0.info.follows, skipped: $0.info.skipped ?? [])
    }
  }

  /// A copy of what the scan in hand has seen from above. Cheap: the cells, not the points.
  var coverage: Coverage { state.withLock { $0.coverage } }

  func setOn(_ isOn: Bool) {
    state.withLock { $0.isOn = isOn }
  }

  /// A new AR session begins (PoseStreamer.newSession). place: the saved
  /// place it looks for, nil for a new origin. The scan in hand goes on when
  /// its points are in that same place; otherwise it is retired and a new,
  /// empty scan begins.
  func newSession(_ session: UUID, place: UUID?) {
    state.withLock { state in
      state.origin += 1
      state.lastTaken = 0
      state.session = session
      if state.cloud.count > 0, let kept = state.info.place, kept == place { return }
      retire(&state, session: session, place: place)
    }
  }

  /// "Go on from the saved scans of this place": what they saw is added to
  /// the scan in hand's coverage, and the scan goes on from the newest of
  /// them (Send joins them). false when the scan in hand changed meanwhile.
  func goOn(with seen: Coverage, follows: UUID?, scan: UUID) -> Bool {
    state.withLock { state in
      guard state.info.id == scan else { return false }
      state.coverage.merge(seen)
      if state.info.follows == nil, let follows, follows != scan { state.info.follows = follows }
      return true
    }
  }

  /// Scan guide: the walker cannot go to these cells. Saved with the scan's facts.
  func skip(_ spots: [Coverage.Spot]) {
    state.withLock { $0.info.skipped = ($0.info.skipped ?? []) + spots }
  }

  /// The session's world was just saved as a place: its frame is that place's from now on.
  func placeSaved(in session: UUID, id: UUID) {
    state.withLock { state in
      guard state.session == session else { return }
      state.info.place = id
    }
  }

  /// "Clear scan": the scan in hand is retired (and so kept on the disk) and a new, empty one begins.
  /// continuing: the new scan goes on from the old one (it was full); Send joins them.
  func startNew(continuing: Bool = false) {
    state.withLock { state in
      state.origin += 1
      state.lastTaken = 0
      let follows = continuing && state.cloud.count > 0 ? state.info.id : nil
      retire(&state, session: state.session, place: state.info.place, follows: follows)
    }
  }

  private func retire(_ state: inout State, session: UUID?, place: UUID?, follows: UUID? = nil) {
    if state.cloud.count > 0 { state.retired.append(tail(&state)) }
    state.cloud = PointCloud()
    // A scan that goes on from a full one keeps what was seen from above: the
    // scan guide must not ask for the floor the full scan has.
    if follows == nil { state.coverage = Coverage() }
    state.drained = 0
    let skipped = state.info.skipped
    state.info = Self.newInfo(app: app, device: device, session: session, place: place, follows: follows)
    // Skipped edges go on with the coverage, at once (the full scan's facts reach Saved scans only at the next write).
    if follows != nil { state.info.skipped = skipped }
  }

  /// The points not handed out yet, and the scan's facts.
  private func tail(_ state: inout State) -> ScanPiece {
    let xyz = Array(state.cloud.xyz[(state.drained * 3)...])
    let piece = ScanPiece(info: state.info, from: state.drained, xyz: xyz)
    state.drained = state.cloud.count
    return piece
  }

  /// For the disk: the ended scans' last points, then the scan in hand's new
  /// points (with its facts, even when no point is new).
  func drain() -> [ScanPiece] {
    state.withLock { state in
      var pieces = state.retired
      state.retired = []
      if state.cloud.count > 0 {
        state.info.areaM2 = state.coverage.area()
        state.info.savedAt = .now
        pieces.append(tail(&state))
      }
      return pieces
    }
  }

  /// Call only for frames whose pose can be trusted (tracking normal, and not
  /// while a saved place is still being looked for).
  func take(_ frame: ARFrame) {
    let timestamp = frame.timestamp
    let origin: Int? = state.withLock { state in
      guard state.isOn, !state.cloud.isFull, timestamp - state.lastTaken >= Self.interval else { return nil }
      // Time spent scanning: the gaps between frames used, a pause not counted.
      if state.lastTaken > 0, timestamp - state.lastTaken < 1 { state.info.seconds += timestamp - state.lastTaken }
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
      for point in points where state.cloud.add(point) { state.coverage.add(point) }
    }
  }
}
