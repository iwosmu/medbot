import ARKit
import Network
import Synchronization

/// What the screen shows. A copy; reading it never waits for ARKit.
nonisolated struct StreamSnapshot: Sendable {
  var session: UUID?
  var track: TrackState?
  var frames = 0
  var notFinite = 0
  var position: SIMD3<Float>?
  /// Metres to the nearest thing ahead in the last pose sent; nil = no reading.
  var front: Float?
  var failure: String?
  var interrupted = false
  var link: UDPLink.Status?
}

/// ARKit's frames in, datagrams out. It is the ARSession's delegate and runs
/// on its own queue. For each frame it copies the camera transform, the time
/// and the tracking state, and lets the ARFrame go at once: a frame that is
/// kept stalls the AR session.
///
/// Later work plugs in next to this type, not into it: the camera picture
/// (issue #5) and the audio (issue #6) are other consumers of the session,
/// and a saved ARWorldMap changes only Tracking.makeConfiguration() and the
/// "map" value sent here.
nonisolated final class PoseStreamer: NSObject, ARSessionDelegate, Sendable {
  private struct State {
    var link: UDPLink?
    var session = UUID()
    var seq = 0
    /// Frames with a timestamp up to this belong to the old origin.
    var notBefore: TimeInterval = 0
    var rate = Wire.defaultRate
    var nextDue: TimeInterval = 0
    var window = FrontWindow()
    var snapshot = StreamSnapshot()
  }

  let delegateQueue = DispatchQueue(label: "medbot.phone.arkit", qos: .userInteractive)
  private let state = Mutex(State())
  private let device: String
  private let app: String
  /// The app is locked to this orientation (see project.yml).
  static let mount = Mount.landscapeRight

  init(device: String, app: String) {
    self.device = device
    self.app = app
  }

  var snapshot: StreamSnapshot {
    state.withLock { state in
      var copy = state.snapshot
      copy.link = state.link?.status
      return copy
    }
  }

  /// Call just before ARSession.run with Tracking.freshStart.
  func start(host: NWEndpoint.Host, port: NWEndpoint.Port, rate: Int, window: FrontWindow) {
    let old = state.withLock { state in
      defer { state.link = UDPLink(host: host, port: port) }
      state.rate = rate
      state.window = window
      state.snapshot = StreamSnapshot()
      Self.newSession(&state)
      return state.link
    }
    old?.close()
  }

  func stop() {
    let old = state.withLock { state in
      defer { state.link = nil }
      state.snapshot.track = nil
      state.snapshot.session = nil
      return state.link
    }
    old?.close()
  }

  /// A new origin: new session id, seq from 0. Call just before
  /// ARSession.run with Tracking.freshStart.
  func resetOrigin() {
    state.withLock { Self.newSession(&$0) }
  }

  /// Once a second, from anywhere.
  func sendHello() {
    let out: (UDPLink, Data)? = state.withLock { state in
      guard let link = state.link else { return nil }
      let hello = HelloMessage(
        session: state.session, device: device, app: app, rate: state.rate, mount: Self.mount)
      return (link, hello.encoded())
    }
    if let (link, data) = out { link.send(data, counted: false) }
  }

  private static func newSession(_ state: inout State) {
    state.session = UUID()
    state.seq = 0
    state.nextDue = 0
    // ARFrame.timestamp and systemUptime are the same clock. A frame taken
    // before this moment has a pose in the old origin: it must not go out
    // under the new session id.
    state.notBefore = ProcessInfo.processInfo.systemUptime
    state.snapshot.session = state.session
    state.snapshot.track = nil
    state.snapshot.position = nil
    state.snapshot.front = nil
    state.snapshot.failure = nil
    state.snapshot.interrupted = false
  }

  // MARK: ARSessionDelegate (on delegateQueue)

  func session(_ session: ARSession, didUpdate frame: ARFrame) {
    // Copy what is needed. The frame itself is not stored or passed on.
    let ts = frame.timestamp
    let transform = frame.camera.transform
    let track = TrackState(frame.camera.trackingState)
    let age = ProcessInfo.processInfo.systemUptime - ts
    let wall = Date().timeIntervalSince1970 - age  // the phone's clock when the frame was taken

    let position = SIMD3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z)

    // 1. Is a pose due for this frame? ARKit gives 60 frames a second.
    let due: (session: UUID, window: FrontWindow)? = state.withLock { state in
      guard state.link != nil, ts > state.notBefore else { return nil }
      state.snapshot.frames += 1
      state.snapshot.track = track
      state.snapshot.position = position
      let interval = 1.0 / Double(state.rate)
      guard ts + 0.004 >= state.nextDue else { return nil }
      state.nextDue = ts - state.nextDue > interval ? ts + interval : state.nextDue + interval
      return (state.session, state.window)
    }
    guard let due else { return }

    // 2. The depth picture, outside the lock. Only for frames that go out.
    let front = due.window.nearest(in: frame)

    // 3. Number it and send it, unless the origin changed meanwhile.
    let out: (UDPLink, Data)? = state.withLock { state in
      guard let link = state.link, state.session == due.session else { return nil }
      state.snapshot.front = front
      let message = PoseMessage(
        seq: state.seq, session: state.session, ts: ts, wall: wall, p: position,
        q: simd_normalize(simd_quatf(transform).vector), track: track, front: front)
      guard let data = message.encoded() else {
        state.snapshot.notFinite += 1
        return nil
      }
      // seq counts every pose that should arrive. One the link then drops
      // shows as a loss at the receiver, which is what it is.
      state.seq += 1
      return (link, data)
    }
    if let (link, data) = out { link.send(data) }
  }

  func session(_ session: ARSession, didFailWithError error: any Error) {
    let words =
      if let error = error as? ARError, error.code == .cameraUnauthorized {
        "Camera access is off. Allow it in Settings > Apps > Medbot Phone."
      } else {
        error.localizedDescription
      }
    state.withLock {
      $0.snapshot.failure = words
      $0.snapshot.track = nil
    }
  }

  func sessionWasInterrupted(_ session: ARSession) {
    state.withLock { $0.snapshot.interrupted = true }
  }

  func sessionInterruptionEnded(_ session: ARSession) {
    // The phone may have moved while the camera was away. Do not pretend the
    // old origin still holds: start a new one.
    let streaming = state.withLock { state in
      guard state.link != nil else { return false }
      Self.newSession(&state)
      return true
    }
    if streaming { session.run(Tracking.makeConfiguration(), options: Tracking.freshStart) }
  }

  /// ARKit asks this after an interruption. No: see sessionInterruptionEnded.
  func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool { false }
}
