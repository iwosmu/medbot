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
  /// The camera's orientation with that position: a unit quaternion, x y z w.
  var orientation: SIMD4<Float>?
  /// Metres to the nearest thing ahead in the last pose sent (or how far the
  /// way is seen clear); nil = no reading.
  var front: Float?
  /// true: front is an obstacle; false: nothing in the corridor, front is how far it is seen.
  var frontIsObstacle = false
  /// The last "ahead" report sent: nil when none; its why when it cannot be trusted.
  var ahead: AheadSectors.Report?
  /// The depth picture's time of that report (systemUptime): for the robot link's "ahead_age".
  var aheadAt: TimeInterval?
  /// The saved place's id while the pose is in its frame (map relocalized).
  var place: UUID?
  /// The floor's height in the world, from an ARKit plane classified as
  /// floor; nil: none known yet, the phone-height setting is used.
  var floorY: Float?
  /// "relocalized": the pose is in the saved place's frame.
  var map = MapState.none
  /// A saved place is loaded and ARKit has not found it yet.
  var lookingForPlace = false
  var mapping = MappingQuality.nothing
  var failure: String?
  var interrupted = false
  /// ARKit's mesh blocks (ARMeshAnchor) in this run: the parts of the world it has meshed.
  var meshBlocks = 0
  /// How fast the phone moves, in m/s, and turns, in degrees a second, smoothed over about half a second.
  var speed: Float = 0
  var turn: Float = 0
  /// ARKit's light estimate in lumen (about 1000 in a lit room); nil: none.
  var light: Float?
  /// Where the camera looks, flat on the floor: x and z of its forward direction.
  var forward: SIMD2<Float>?
  /// One per laptop address, in the order typed. Every pose goes to all.
  var links: [UDPLink.Status] = []
  /// The link to show when one is enough: the first one heard for this
  /// session, else the first.
  var link: UDPLink.Status? {
    links.first { $0.isHeard(session: session) } ?? links.first
  }
}

/// ARKit's frames in, datagrams out. It is the ARSession's delegate and runs
/// on its own queue. For each frame it copies the camera transform, the time
/// and the tracking state, and lets the ARFrame go at once: a frame that is
/// kept stalls the AR session.
///
/// The scan (ScanCollector) and the camera picture (VideoStreamer) are fed
/// from here, because an ARSession has one delegate. Each takes what it
/// needs from the frame and returns at once. Audio (issue #6) will not need
/// the AR session at all.
nonisolated final class PoseStreamer: NSObject, ARSessionDelegate, Sendable {
  private struct State {
    /// One per laptop address. Empty: not streaming.
    var links: [UDPLink] = []
    var session = UUID()
    var seq = 0
    /// Frames with a timestamp up to this belong to the old origin.
    var notBefore: TimeInterval = 0
    var rate = Wire.defaultRate
    var nextDue: TimeInterval = 0
    var corridor = FrontCorridor()
    /// The last "ahead" report and its depth picture's time; a new one each 0.1 s.
    var ahead: (report: AheadSectors.Report, ts: TimeInterval)?
    /// The id of the saved place this session loaded or saved; it is the
    /// place's frame only once place == .found.
    var placeID: UUID?
    /// The floor planes ARKit holds now; their lowest is StreamSnapshot.floorY.
    var floor = FloorLevel()
    var place = Place.none
    var snapshot = StreamSnapshot()
    /// The last frame's time, position and look, for speed and turn.
    var lastMotion: (ts: TimeInterval, position: SIMD3<Float>, look: SIMD2<Float>)?
    var meshAnchors: Set<UUID> = []
  }

  private enum Place {
    /// A fresh origin. "map":"none".
    case none
    /// A saved map is loaded; ARKit has not found the place yet. The pose is
    /// not in the saved frame: "map":"none", track "limited:relocalizing".
    case looking
    /// The world frame is the saved place's. "map":"relocalized".
    case found
  }

  let delegateQueue = DispatchQueue(label: "medbot.phone.arkit", qos: .userInteractive)
  private let state = Mutex(State())
  /// The point cloud for the floor map. Fed from here, with trusted frames only.
  let scan: ScanCollector
  /// The camera picture to the laptop. Off until AppModel starts it.
  let video = VideoStreamer()
  private let device: String
  private let app: String
  /// The interview without connection's state, for the pose's "interview".
  private let interview: InterviewNow
  /// The app is locked to this orientation (see project.yml).
  static let mount = Mount.landscapeRight

  init(device: String, app: String, interview: InterviewNow) {
    self.device = device
    self.app = app
    self.interview = interview
    scan = ScanCollector(app: app, device: device)
  }

  private func interviewMessage(wall: Double) -> InterviewMessage {
    let said = interview.read(now: ProcessInfo.processInfo.systemUptime)
    return InterviewMessage(state: said.interview.rawValue, why: said.reason, since: wall - said.since)
  }

  var snapshot: StreamSnapshot {
    state.withLock { state in
      var copy = state.snapshot
      copy.links = state.links.map(\.status)
      return copy
    }
  }

  /// Call just before ARSession.run with Tracking.freshStart.
  /// savedPlace: that run loads the saved map with this id.
  func start(
    to endpoints: [NWEndpoint], peerToPeer: Bool, peerToPeerOnly: Bool, rate: Int, corridor: FrontCorridor, savedPlace: UUID?
  ) {
    let old = state.withLock { state in
      defer {
        state.links = endpoints.map { UDPLink(endpoint: $0, peerToPeer: peerToPeer, peerToPeerOnly: peerToPeerOnly) }
      }
      state.rate = rate
      state.corridor = corridor
      state.snapshot = StreamSnapshot()
      newSession(&state, place: savedPlace == nil ? .none : .looking, id: savedPlace)
      return state.links
    }
    old.forEach { $0.close() }
  }

  /// More addresses to send to, e.g. medbot found by its announcement. Not
  /// while stopped, and not an address already sent to.
  func addLinks(_ endpoints: [NWEndpoint]) {
    state.withLock { state in
      guard !state.links.isEmpty else { return }
      let have = Set(state.links.map(\.status.address))
      for endpoint in endpoints where !have.contains(UDPLink.name(of: endpoint)) {
        state.links.append(UDPLink(endpoint: endpoint, peerToPeer: false))
      }
    }
  }

  /// Keeps the links to these addresses and closes the others: the guesses
  /// that did not answer once one address did.
  func keepLinks(_ keep: Set<String>) {
    let gone = state.withLock { state in
      let gone = state.links.filter { !keep.contains($0.status.address) }
      state.links.removeAll { !keep.contains($0.status.address) }
      return gone
    }
    gone.forEach { $0.close() }
  }

  func stop() {
    let old = state.withLock { state in
      defer { state.links = [] }
      state.snapshot.track = nil
      state.snapshot.session = nil
      return state.links
    }
    old.forEach { $0.close() }
  }

  /// A new origin: new session id, seq from 0. Call just before
  /// ARSession.run with Tracking.freshStart.
  func resetOrigin() {
    state.withLock { newSession(&$0, place: .none, id: nil) }
  }

  /// A new session that looks for the saved place. Call just before
  /// ARSession.run with the saved map and Tracking.freshStart.
  func lookForSavedPlace(id: UUID) {
    state.withLock { newSession(&$0, place: .looking, id: id) }
  }

  /// The id to save the place under now: the same id when this session is
  /// already in the saved place's frame, else a new one (a new frame).
  func placeIDForSave() -> UUID {
    state.withLock { state in
      if state.place == .found, let id = state.placeID { return id }
      return UUID()
    }
  }

  /// This session's map was just saved, so its frame is now the saved
  /// place's frame. Not when the origin changed while the map was written.
  func placeSaved(in session: UUID, id: UUID) {
    state.withLock { state in
      guard !state.links.isEmpty, state.session == session else { return }
      state.place = .found
      state.placeID = id
      scan.placeSaved(in: session, id: id)
      state.snapshot.place = id
      state.snapshot.map = .relocalized
      state.snapshot.lookingForPlace = false
    }
  }

  /// Once a second, from anywhere.
  func sendHello() {
    let out: ([UDPLink], Data)? = state.withLock { state in
      guard !state.links.isEmpty else { return nil }
      let hello = HelloMessage(
        session: state.session, device: device, app: app, rate: state.rate, mount: Self.mount)
      return (state.links, hello.encoded())
    }
    if let (links, data) = out { links.forEach { $0.send(data, counted: false) } }
  }

  private func newSession(_ state: inout State, place: Place, id: UUID?) {
    state.session = UUID()
    // Its points are in the old origin's frame: the scan goes on only in the same saved place.
    scan.newSession(state.session, place: id)
    state.place = place
    state.placeID = id
    state.snapshot.place = nil
    state.snapshot.map = .none
    state.snapshot.lookingForPlace = place == .looking
    state.snapshot.mapping = .nothing
    state.seq = 0
    state.nextDue = 0
    // ARFrame.timestamp and systemUptime are the same clock. A frame taken
    // before this moment has a pose in the old origin: it must not go out
    // under the new session id.
    state.notBefore = ProcessInfo.processInfo.systemUptime
    state.snapshot.session = state.session
    state.snapshot.track = nil
    state.snapshot.position = nil
    state.snapshot.orientation = nil
    state.snapshot.front = nil
    state.snapshot.frontIsObstacle = false
    // The new run forgets its anchors (Tracking.freshStart), the floor too.
    state.meshAnchors = []
    state.snapshot.meshBlocks = 0
    state.lastMotion = nil
    state.ahead = nil
    state.snapshot.speed = 0
    state.snapshot.turn = 0
    state.floor = FloorLevel()
    state.snapshot.floorY = nil
    state.snapshot.failure = nil
    state.snapshot.interrupted = false
  }

  // MARK: ARSessionDelegate (on delegateQueue)

  func session(_ session: ARSession, didUpdate frame: ARFrame) {
    // Copy what is needed. The frame itself is not stored or passed on.
    let ts = frame.timestamp
    let transform = frame.camera.transform
    let seen = TrackState(frame.camera.trackingState)
    let mapping = MappingQuality(frame.worldMappingStatus)
    let age = ProcessInfo.processInfo.systemUptime - ts
    let wall = Date().timeIntervalSince1970 - age  // the phone's clock when the frame was taken

    let position = SIMD3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z)
    // The camera looks along its -z.
    let look = SIMD2(-transform.columns.2.x, -transform.columns.2.z)
    let light = frame.lightEstimate.map { Float($0.ambientIntensity) }

    // 1. Is a pose due for this frame? ARKit gives 60 frames a second.
    let now: (session: UUID, corridor: FrontCorridor, floorY: Float?, track: TrackState, map: MapState, isDue: Bool, isLooking: Bool, aheadDue: Bool)? = state.withLock { state in
      guard !state.links.isEmpty, ts > state.notBefore else { return nil }
      var track = seen
      if state.place == .looking {
        if seen == .normal {
          // With a saved map loaded, ARKit says "normal" only after it has found the place.
          state.place = .found
          // The world frame jumped to the saved place's: a floor height from before means nothing now.
          // Take the floor again from the planes the session holds, whose transforms are in the new frame.
          state.floor.reset(to: Self.floorPlanes(frame.anchors))
          state.snapshot.floorY = state.floor.y
        } else if seen != .notAvailable {
          // Until then the pose is in no agreed frame. Say so in one way.
          track = .limitedRelocalizing
        }
      }
      let map = state.place == .found ? MapState.relocalized : .none
      state.snapshot.frames += 1
      state.snapshot.track = track
      state.snapshot.map = map
      state.snapshot.place = map == .relocalized ? state.placeID : nil
      state.snapshot.lookingForPlace = state.place == .looking
      state.snapshot.mapping = mapping
      if let last = state.lastMotion, ts > last.ts, ts - last.ts < 0.5 {
        let dt = Float(ts - last.ts)
        let speed = simd_distance(position, last.position) / dt
        var turn: Float = 0
        if simd_length(look) > 0.2, simd_length(last.look) > 0.2 {
          let cosine = simd_dot(simd_normalize(look), simd_normalize(last.look))
          turn = acos(min(1, max(-1, cosine))) * 180 / .pi / dt
        }
        // About half a second at 60 frames a second.
        let k: Float = min(1, dt / 0.5)
        state.snapshot.speed += (speed - state.snapshot.speed) * k
        state.snapshot.turn += (turn - state.snapshot.turn) * k
      }
      state.lastMotion = (ts, position, look)
      state.snapshot.forward = simd_length(look) > 0.2 ? simd_normalize(look) : state.snapshot.forward
      state.snapshot.light = light
      state.snapshot.position = position
      state.snapshot.orientation = simd_normalize(simd_quatf(transform).vector)
      let interval = 1.0 / Double(state.rate)
      let isDue = ts + 0.004 >= state.nextDue
      if isDue {
        state.nextDue = ts - state.nextDue > interval ? ts + interval : state.nextDue + interval
      }
      // The ahead report about 10 a second, on a frame that goes out.
      let aheadDue = isDue && ts - (state.ahead?.ts ?? 0) >= 0.095
      return (state.session, state.corridor, state.floor.y, track, map, isDue, state.place == .looking, aheadDue)
    }
    guard let due = now else { return }

    // The camera picture goes its own way. It takes the pixel buffer, not the frame.
    video.offer(frame.capturedImage, at: ts)

    // The pose first; the scan must not delay it. The scan takes its own
    // share of the frames, and only poses it can trust.
    defer { if due.track == .normal, !due.isLooking { scan.take(frame) } }
    guard due.isDue else { return }

    // 2. The depth picture, outside the lock. Only for frames that go out.
    let reading = due.corridor.reading(in: frame, floorY: due.floorY)
    let front = reading?.front
    var report: AheadSectors.Report?
    if due.aheadDue {
      let sectors = AheadSectors(top: due.corridor.top, phoneHeight: due.corridor.phoneHeight)
      report = sectors.report(in: frame, floorY: due.floorY)
      // Without normal tracking the heading and the floor are not known.
      if seen != .normal { report?.why = .tracking }
    }

    // 3. Number it and send it, unless the origin changed meanwhile.
    let out: ([UDPLink], Data)? = state.withLock { state in
      guard !state.links.isEmpty, state.session == due.session else { return nil }
      state.snapshot.front = front
      state.snapshot.frontIsObstacle = reading?.obstacle != nil
      if let report { state.ahead = (report, ts) }
      state.snapshot.ahead = state.ahead?.report
      state.snapshot.aheadAt = state.ahead?.ts
      let ahead = state.ahead.map { AheadMessage(report: $0.report, age: ProcessInfo.processInfo.systemUptime - $0.ts) }
      let message = PoseMessage(
        seq: state.seq, session: state.session, ts: ts, wall: wall, p: position,
        q: simd_normalize(simd_quatf(transform).vector), track: due.track, map: due.map, front: front,
        place: due.map == .relocalized ? state.placeID : nil, ahead: ahead, interview: interviewMessage(wall: wall))
      guard let data = message.encoded() else {
        state.snapshot.notFinite += 1
        return nil
      }
      // seq counts every pose that should arrive. One the link then drops
      // shows as a loss at the receiver, which is what it is.
      state.seq += 1
      return (state.links, data)
    }
    // The same datagram, same seq, to every address. The receiver keeps the
    // first copy of a seq. Each send returns at once (UDPLink).
    if let (links, data) = out { links.forEach { $0.send(data) } }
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

  // The floor, for the front corridor: the lowest plane ARKit calls floor.
  func session(_ session: ARSession, didAdd anchors: [ARAnchor]) {
    floorSeen(in: anchors)
    meshes(added: anchors, removed: [])
  }
  func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { floorSeen(in: anchors) }
  func session(_ session: ARSession, didRemove anchors: [ARAnchor]) {
    floorGone(anchors)
    meshes(added: [], removed: anchors)
  }

  private func meshes(added: [ARAnchor], removed: [ARAnchor]) {
    let new = added.compactMap { ($0 as? ARMeshAnchor)?.identifier }
    let gone = removed.compactMap { ($0 as? ARMeshAnchor)?.identifier }
    guard !new.isEmpty || !gone.isEmpty else { return }
    state.withLock { state in
      state.meshAnchors.formUnion(new)
      state.meshAnchors.subtract(gone)
      state.snapshot.meshBlocks = state.meshAnchors.count
    }
  }

  /// The horizontal planes among these anchors, as FloorLevel takes them.
  private static func floorPlanes(_ anchors: [ARAnchor]) -> [FloorLevel.Plane] {
    anchors.compactMap { anchor -> FloorLevel.Plane? in
      guard let plane = anchor as? ARPlaneAnchor, plane.alignment == .horizontal else { return nil }
      return FloorLevel.Plane(
        id: plane.identifier, y: plane.transform.columns.3.y, isFloor: plane.classification == .floor,
        area: plane.planeExtent.width * plane.planeExtent.height)
    }
  }

  private func floorSeen(in anchors: [ARAnchor]) {
    let planes = Self.floorPlanes(anchors)
    guard !planes.isEmpty else { return }
    state.withLock { state in
      // Anchors of an old run do not come here (freshStart removes them).
      planes.forEach { state.floor.update($0) }
      state.snapshot.floorY = state.floor.y
    }
  }

  private func floorGone(_ anchors: [ARAnchor]) {
    let gone = anchors.compactMap { ($0 as? ARPlaneAnchor)?.identifier }
    guard !gone.isEmpty else { return }
    state.withLock { state in
      gone.forEach { state.floor.remove($0) }
      state.snapshot.floorY = state.floor.y
    }
  }

  func sessionWasInterrupted(_ session: ARSession) {
    state.withLock { $0.snapshot.interrupted = true }
  }

  func sessionInterruptionEnded(_ session: ARSession) {
    // The phone may have moved while the camera was away. With a saved place
    // ARKit finds its place again by itself (see below) and says
    // "limited:relocalizing" until it has. Without one, do not pretend the
    // old origin still holds: start a new one.
    let startAgain = state.withLock { state in
      state.snapshot.interrupted = false
      guard !state.links.isEmpty, state.place == .none else { return false }
      newSession(&state, place: .none, id: nil)
      return true
    }
    if startAgain { session.run(Tracking.makeConfiguration(), options: Tracking.freshStart) }
  }

  /// ARKit asks this after an interruption. Only a saved place is worth finding again.
  func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool {
    state.withLock { $0.place != .none }
  }
}
