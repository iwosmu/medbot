import ARKit
import Network
import Observation
import SwiftUI

@Observable
final class AppModel {
  // What the person types. Remembered when Start is pressed.
  var host: String
  var port: String
  var rate: Int
  /// Find the laptop by itself over peer-to-peer wifi; the typed address is then for the camera picture only.
  var findsLaptop: Bool
  /// The corridor ahead that counts for "front" (FrontCorridor), in cm: its
  /// width, its top above the floor, and the phone's height above the floor
  /// for when ARKit has not found the floor yet.
  var corridorWidthCm: Int
  var corridorTopCm: Int
  var phoneHeightCm: Int
  /// Also send the camera picture, as H.264 to a MediaMTX on the laptop.
  var sendsVideo: Bool
  var videoPort: String

  let canTrack = Tracking.isSupported
  private(set) var isStreaming = false
  /// Something the person must read, e.g. why streaming stopped.
  private(set) var notice: String?
  private(set) var snapshot = StreamSnapshot()
  /// Pose datagrams the system really took, per second, over the last second.
  private(set) var sentPerSecond = 0.0
  private(set) var secondsSinceSendError: Int?
  /// This phone's address on the wifi; nil when it is on none.
  private(set) var phoneAddress = wifiAddress()
  /// Where the poses go, for the screen.
  private(set) var target = ""
  /// The address the camera picture goes to now, and its port. The picture
  /// follows the laptop address that answers (see refresh()).
  private var videoHost: String?
  private var videoPortNumber: UInt16?
  private var usesPeerToPeer = false
  /// The app went to the background while it streamed: start again when it is back.
  private var startsAgainWhenActive = false
  /// ProcessInfo.systemUptime when the session id last changed, as far as the screen saw it.
  private var sessionBegan: TimeInterval = 0
  /// The saved place on this phone's disk, if there is one.
  private(set) var savedPlace = PlaceStore.info
  private(set) var isSavingPlace = false
  private(set) var video = VideoStreamer.Status()
  /// Pictures the system really took for the laptop, per second.
  private(set) var videoPerSecond = 0.0
  private var videoHistory: [(at: TimeInterval, sent: Int)] = []
  private(set) var scan = ScanCollector.Status()
  /// A PLY file ready for the share sheet.
  var exportedScan: ExportedScan?
  /// "Send scan to laptop": nil before the first press.
  private(set) var scanSend: ScanSend?
  /// The pose port in use, for the scan port (ScanWire.port).
  private var posePort: UInt16 = Wire.defaultPort

  struct ScanSend {
    enum Kind { case working, done, problem }
    var kind: Kind
    var words: String
    var busy: Bool { kind == .working }
  }

  struct ExportedScan: Identifiable {
    let url: URL
    var id: URL { url }
  }

  let session = ARSession()
  private let streamer: PoseStreamer
  private var poll: Task<Void, Never>?
  private var history: [(at: TimeInterval, sent: Int)] = []
  private let defaults = UserDefaults.standard

  init() {
    host = defaults.string(forKey: Key.host) ?? ""
    let savedPort = defaults.integer(forKey: Key.port)
    port = String(savedPort == 0 ? Int(Wire.defaultPort) : savedPort)
    let savedRate = defaults.integer(forKey: Key.rate)
    rate = Wire.rateRange.contains(savedRate) ? savedRate : Wire.defaultRate
    let savedWidth = defaults.integer(forKey: Key.corridorWidth)
    corridorWidthCm = Self.corridorWidthRange.contains(savedWidth) ? savedWidth : 60
    let savedTop = defaults.integer(forKey: Key.corridorTop)
    corridorTopCm = Self.corridorTopRange.contains(savedTop) ? savedTop : 80
    let savedHeight = defaults.integer(forKey: Key.phoneHeight)
    phoneHeightCm = Self.phoneHeightRange.contains(savedHeight) ? savedHeight : 40
    findsLaptop = defaults.bool(forKey: Key.findsLaptop)
    sendsVideo = defaults.bool(forKey: Key.sendsVideo)
    let savedVideoPort = defaults.integer(forKey: Key.videoPort)
    videoPort = String(savedVideoPort == 0 ? Int(VideoStreamer.defaultPort) : savedVideoPort)
    streamer = PoseStreamer(device: Self.deviceModel, app: Self.appVersion)
    session.delegate = streamer
    session.delegateQueue = streamer.delegateQueue
    if !canTrack {
      notice = "This device has no ARKit world tracking. The app cannot track here."
    }
  }

  /// The app is on the screen for the first time since it was opened. On the
  /// robot nobody presses Start: if the app was streaming when it last
  /// closed, it streams again, to the same address and with the same switches.
  func opened() {
    log("opened version=\(Self.appVersion) streamsWhenOpened=\(defaults.bool(forKey: Key.streamsWhenOpened)) phone=\(phoneAddress ?? "no-wifi")")
    guard defaults.bool(forKey: Key.streamsWhenOpened), !isStreaming else { return }
    if startByItself() { notice = "Started by itself: the app was streaming when it last closed." }
  }

  /// Start with what was in use last, the saved place too. false: could not start (notice says why).
  private func startByItself() -> Bool {
    let inPlace = defaults.bool(forKey: Key.usesSavedPlace) && savedPlace != nil
    if start(inSavedPlace: inPlace) { return true }
    // The saved place may be unreadable. A stream in a new frame is better than none.
    return inPlace && start(inSavedPlace: false)
  }

  /// inSavedPlace: load the saved map, so the pose is in the saved place's frame.
  @discardableResult
  func start(inSavedPlace: Bool = false) -> Bool {
    guard !isStreaming else { return true }
    guard canTrack else { return false }
    // One address, or several in order of preference: the phone moves on to
    // the next when the laptop does not answer on one (see PathChoice).
    let addresses = Wire.addresses(host)
    let address = addresses.first ?? ""
    guard !address.isEmpty || (findsLaptop && !sendsVideo) else {
      notice = findsLaptop ? "The camera picture needs the laptop's address." : "Type the laptop's address first."
      return false
    }
    guard let number = UInt16(port.trimmingCharacters(in: .whitespaces)), number > 0,
      let endpointPort = NWEndpoint.Port(rawValue: number)
    else {
      notice = "The port must be a number from 1 to 65535."
      return false
    }
    var videoTarget: UInt16?
    if sendsVideo {
      guard let number = UInt16(videoPort.trimmingCharacters(in: .whitespaces)), number > 0 else {
        notice = "The camera picture's port must be a number from 1 to 65535."
        return false
      }
      videoTarget = number
      defaults.set(Int(number), forKey: Key.videoPort)
    }
    defaults.set(sendsVideo, forKey: Key.sendsVideo)
    defaults.set(addresses.joined(separator: ", "), forKey: Key.host)
    defaults.set(Int(number), forKey: Key.port)
    posePort = number
    defaults.set(rate, forKey: Key.rate)
    defaults.set(corridorWidthCm, forKey: Key.corridorWidth)
    defaults.set(corridorTopCm, forKey: Key.corridorTop)
    defaults.set(phoneHeightCm, forKey: Key.phoneHeight)
    var corridor = FrontCorridor()
    corridor.width = Float(corridorWidthCm) / 100
    corridor.top = Float(corridorTopCm) / 100
    corridor.phoneHeight = Float(phoneHeightCm) / 100

    var place: (map: ARWorldMap, id: UUID)?
    if inSavedPlace {
      do { place = try PlaceStore.load() } catch {
        notice = error.localizedDescription
        return false
      }
    }

    notice = nil
    history = []
    videoHistory = []
    videoPerSecond = 0
    videoHost = nil
    videoPortNumber = videoTarget
    if let videoTarget, !address.isEmpty {
      streamer.video.start(host: address, port: videoTarget)
      videoHost = address
    }
    defaults.set(findsLaptop, forKey: Key.findsLaptop)
    let endpoints: [NWEndpoint] =
      findsLaptop
      ? [.service(name: Wire.bonjourName, type: Wire.bonjourType, domain: "local.", interface: nil)]
      : addresses.map { .hostPort(host: NWEndpoint.Host($0), port: endpointPort) }
    streamer.start(
      to: endpoints, peerToPeer: findsLaptop, peerToPeerOnly: defaults.bool(forKey: Key.peerToPeerOnly),
      rate: rate, corridor: corridor, savedPlace: place?.id)
    session.run(Tracking.makeConfiguration(place: place?.map), options: Tracking.freshStart)
    isStreaming = true
    sessionBegan = ProcessInfo.processInfo.systemUptime
    scan = streamer.scan.status
    UIApplication.shared.isIdleTimerDisabled = true  // keep the screen awake
    log("start target=\(findsLaptop ? "bonjour\(defaults.bool(forKey: Key.peerToPeerOnly) ? "-awdl-only" : "")" : "\(addresses.joined(separator: ",")):\(number)") rate=\(rate) savedPlace=\(place != nil)")
    target = findsLaptop ? "the laptop it found" : addresses.joined(separator: " or ")
    usesPeerToPeer = findsLaptop
    // Remembered so the app can start by itself next time (see opened()).
    defaults.set(true, forKey: Key.streamsWhenOpened)
    defaults.set(place != nil, forKey: Key.usesSavedPlace)
    startsAgainWhenActive = false
    phoneAddress = wifiAddress()
    poll = Task { [weak self] in
      var tick = 0
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(250))
        guard let self, !Task.isCancelled else { return }
        tick += 1
        self.refresh(everySecond: tick % 4 == 0)
      }
    }
    return true
  }

  /// The Stop button. The app will not start by itself after this.
  func stopByHand() {
    defaults.set(false, forKey: Key.streamsWhenOpened)
    startsAgainWhenActive = false
    stop()
  }

  func stop(because reason: String? = nil) {
    guard isStreaming else { return }
    poll?.cancel()
    poll = nil
    session.pause()
    streamer.stop()
    streamer.video.stop()
    video = streamer.video.status
    videoPerSecond = 0
    isStreaming = false
    UIApplication.shared.isIdleTimerDisabled = false
    snapshot = streamer.snapshot
    streamer.scan.setOn(false)
    scan = streamer.scan.status
    sentPerSecond = 0
    notice = reason
    log("stop reason=\(reason ?? "button")")
  }

  func resetOrigin() {
    guard isStreaming else { return }
    streamer.resetOrigin()
    defaults.set(false, forKey: Key.usesSavedPlace)
    scan = streamer.scan.status
    session.run(Tracking.makeConfiguration(), options: Tracking.freshStart)
    log("reset origin")
  }

  /// Writes the map of what this session has seen. From then on this
  /// session's frame is the saved place's frame.
  func savePlace() {
    guard isStreaming, !isSavingPlace, let id = snapshot.session else { return }
    isSavingPlace = true
    // The same id when this session is already in the saved place's frame.
    let placeID = streamer.placeIDForSave()
    PlaceStore.save(from: session, id: placeID) { result in
      Task { @MainActor in self.placeSaved(result, in: id, as: placeID) }
    }
  }

  private func placeSaved(_ result: Result<PlaceStore.Info, PlaceStore.Failure>, in id: UUID, as placeID: UUID) {
    isSavingPlace = false
    switch result {
    case .success(let info):
      savedPlace = info
      streamer.placeSaved(in: id, id: placeID)
      defaults.set(true, forKey: Key.usesSavedPlace)
      notice = nil
      log("place saved bytes=\(info.bytes) place=\(placeID.uuidString)")
    case .failure(let failure):
      notice = failure.localizedDescription
      log("place not saved: \(failure.localizedDescription)")
    }
  }

  /// Start, or start again, in the saved place. ARKit must then see the
  /// place again before the pose is in its frame.
  func loadPlace() {
    guard isStreaming else {
      start(inSavedPlace: true)
      return
    }
    do {
      let place = try PlaceStore.load()
      streamer.lookForSavedPlace(id: place.id)
      defaults.set(true, forKey: Key.usesSavedPlace)
      scan = streamer.scan.status
      session.run(Tracking.makeConfiguration(place: place.map), options: Tracking.freshStart)
      notice = nil
      log("load saved place place=\(place.id.uuidString)")
    } catch {
      notice = error.localizedDescription
    }
  }

  func toggleScan() {
    guard isStreaming else { return }
    streamer.scan.setOn(!scan.isOn)
    scan = streamer.scan.status
    log("scan on=\(scan.isOn) points=\(scan.points)")
  }

  /// The points collected so far as a binary PLY file, with the header
  /// comments scripts/scan-to-map.py reads. nil when there are no points.
  private func scanFile() -> (data: Data, points: Int, inSavedPlace: Bool, place: UUID?)? {
    let cloud = streamer.scan.cloud
    guard cloud.count > 0 else { return nil }
    let inSavedPlace = snapshot.map == .relocalized
    let placeID = inSavedPlace ? snapshot.place : nil
    let data = cloud.ply(comments: [
      "medbot phone scan, app \(Self.appVersion), \(Self.deviceModel)",
      "frame: ARKit world, right-handed, y up along gravity, metres",
      "session \(snapshot.session?.uuidString ?? "none")",
      inSavedPlace
        ? "saved_place yes: the same frame as poses sent with map relocalized"
        : "saved_place no: the frame of this session only",
      "points: LiDAR depth, high confidence, at most one in each \(PointCloud.voxel) m cube",
    ] + (placeID.map { ["place \($0.uuidString)"] } ?? []))
    return (data, cloud.count, inSavedPlace, placeID)
  }

  /// Writes the points collected so far as a binary PLY file and offers it
  /// through the share sheet (AirDrop, Files, a cable: no internet needed).
  func exportScan() {
    guard let file = scanFile() else { return }
    let stamp = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false).timeSeparator(.omitted))
    let url = URL.temporaryDirectory.appending(path: "medbot-scan-\(stamp).ply")
    do {
      try file.data.write(to: url, options: .atomic)
      exportedScan = ExportedScan(url: url)
      log("scan exported points=\(file.points) bytes=\(file.data.count) savedPlace=\(file.inSavedPlace) place=\(file.place?.uuidString ?? "none")")
    } catch {
      notice = "The scan could not be written: \(error.localizedDescription)"
    }
  }

  /// The laptop takes a scan only from the phone whose poses it hears now
  /// (medbot --phone-scan): so only while streaming, and not over peer-to-peer.
  var canSendScan: Bool {
    isStreaming && !usesPeerToPeer && !scan.isOn && scan.points > 0 && !(scanSend?.busy ?? false)
  }

  /// "Send scan to laptop": the same file as Export, over TCP to medbot's scan
  /// port. The laptop makes the map and says its size. The scan stays here.
  func sendScan() {
    guard canSendScan, let session = snapshot.session, let file = scanFile() else { return }
    let links = snapshot.links
    let heard = links.filter { $0.isHeard(session: session) }.map(\.address)
    let hosts = heard + links.map(\.address).filter { !heard.contains($0) }
    let saved = defaults.integer(forKey: Key.scanPort)
    let port = (1...65535).contains(saved) ? UInt16(saved) : ScanWire.port(posePort: posePort)
    let started = ProcessInfo.processInfo.systemUptime
    scanSend = ScanSend(kind: .working, words: "Connecting to the laptop…")
    log("scan send points=\(file.points) bytes=\(file.data.count) addresses=\(hosts.count) heard=\(heard.count) port=\(port)")
    Task { [weak self] in
      let outcome = await ScanUpload.send(file.data, session: session, to: hosts, port: port) { event in
        Task { @MainActor in self?.scanProgress(event, started: started) }
      }
      self?.scanSent(outcome, started: started)
    }
  }

  private func scanProgress(_ event: ScanUpload.Event, started: TimeInterval) {
    guard scanSend?.busy == true else { return }
    switch event {
    case .connecting(let host):
      scanSend?.words = "Connecting to \(host)…"
    case .sending(let sent, let total):
      let mb = { (bytes: Int) in String(format: "%.1f", Double(bytes) / 1_000_000) }
      scanSend?.words = "Sending: \(sent * 100 / max(total, 1)) % (\(mb(sent)) of \(mb(total)) MB)"
    case .received(let points):
      scanSend?.words = "The laptop has the scan (\(points.formatted()) points) and makes the map…"
      log("scan send received points=\(points) secs=\(String(format: "%.2f", ProcessInfo.processInfo.systemUptime - started))")
    }
  }

  private func scanSent(_ outcome: ScanUpload.Outcome, started: TimeInterval) {
    let secs = String(format: "%.2f", ProcessInfo.processInfo.systemUptime - started)
    switch outcome {
    case .done(let map):
      var words = "Map made: \(ScanWire.size(map)) (\(map.name)). The laptop's page shows it."
      if let note = map.note { words += " Note: \(note)" }
      scanSend = ScanSend(kind: .done, words: words)
      log("scan send done map=\(map.name) size=\(ScanWire.size(map)) version=\(map.version) secs=\(secs)")
    case .failed(let why):
      scanSend = ScanSend(kind: .problem, words: "The laptop has the scan but made no map: \(why)")
      log("scan send failed secs=\(secs) why=\(why)")
    case .refused(let why):
      scanSend = ScanSend(kind: .problem, words: "The laptop refused the scan: \(why)")
      log("scan send refused secs=\(secs) why=\(why)")
    case .unreachable(let why):
      scanSend = ScanSend(kind: .problem, words: "Not sent: \(why). Does medbot run with --phone-scan?")
      log("scan send unreachable secs=\(secs) why=\(why)")
    }
  }

  func scenePhaseChanged(to phase: ScenePhase) {
    log("scene \(phase)")
    // In the background iOS takes the camera away, so there is no pose.
    // Stop for real, in place of going quiet behind the person's back, and
    // start again when the app is back: on the robot nobody presses Start.
    if phase == .background, isStreaming {
      stop(because: "Streaming stopped: the app went to the background.")
      startsAgainWhenActive = true
    } else if phase == .active, startsAgainWhenActive, !isStreaming {
      startsAgainWhenActive = false
      if startByItself() {
        notice = "The app was in the background and sent nothing meanwhile. It started again by itself: a new session."
      }
    }
  }

  enum Hearing {
    /// The laptop's acks come, for this session.
    case heard
    /// The phone sends; no ack ever came. An old medbot sends none.
    case noAnswer
    /// Acks came before and stopped.
    case notHeard
    case notSending
  }

  /// The one line a person must be able to read from two steps away.
  var headline: (hearing: Hearing, words: String) {
    guard isStreaming else { return (.notSending, "NOT sending: \(notice ?? "stopped. Press Start.")") }
    if snapshot.interrupted { return (.notSending, "NOT sending: the camera is interrupted") }
    let links = snapshot.links
    guard let link = snapshot.link else { return (.notSending, "NOT sending: starting") }
    if usesPeerToPeer {
      if !link.ready {
        return (.notSending, "NOT sending: looking for the laptop. Is mac-bridge running on it? Wi-Fi on, on both? Local Network allowed?")
      }
    } else if !links.contains(where: \.ready) {
      if phoneAddress == nil { return (.notSending, "NOT sending: this phone is on no wifi") }
      return (.notSending, "NOT sending: no way to \(target) (\(link.state)). Wifi on? Local Network allowed?")
    }
    if sentPerSecond < 1 {
      if let error = link.lastError, let seconds = secondsSinceSendError, seconds < 5 {
        return (.notSending, "NOT sending: \(error)" + (error.contains("refused") ? " (nothing listens on the laptop's port)" : ""))
      }
      return (.notSending, "NOT sending: no camera frames yet")
    }
    // One path heard is enough: every pose goes to every address.
    if link.isHeard(session: snapshot.session), let ack = link.ack {
      let via = links.count > 1 ? " via \(Self.describe(link.address))" : ""
      return (.heard, "The laptop hears me: \(ack.heard)/s\(via)")
    }
    // A new session's first acks need a moment.
    let now = ProcessInfo.processInfo.systemUptime
    if now - sessionBegan <= LinkRules.silence { return (.noAnswer, "Sending to \(target): waiting for the laptop's answer") }
    if links.contains(where: { $0.acks > 0 }) { return (.notHeard, "Sending, but the laptop does NOT hear me") }
    return (.noAnswer, "Sending \(Int(sentPerSecond.rounded()))/s to \(target), but no answer from the laptop (old medbot, or the network blocks it)")
  }

  /// "100.101.2.3 (Tailscale)", or the address as typed.
  static func describe(_ address: String) -> String {
    address + (Wire.isTailnet(address) ? " (Tailscale)" : "")
  }

  /// One line per laptop address, for the screen.
  var paths: [String] {
    guard isStreaming else { return [] }
    if usesPeerToPeer, let link = snapshot.link {
      return ["The laptop it found: " + (link.ready ? "ready (\(link.interface ?? "?"))" : link.state)]
    }
    return snapshot.links.map { link in
      let name = Self.describe(link.address)
      if link.isHeard(session: snapshot.session), let ack = link.ack { return "\(name): heard \(ack.heard)/s" }
      if !link.ready { return "\(name): not ready (\(link.state))" }
      if link.acks > 0 { return "\(name): NOT heard (its answers stopped)" }
      return "\(name): no answer"
    }
  }

  private func refresh(everySecond: Bool) {
    let new = streamer.snapshot
    if new.session != snapshot.session { sessionBegan = ProcessInfo.processInfo.systemUptime }
    snapshot = new
    scan = streamer.scan.status
    video = streamer.video.status
    let now = ProcessInfo.processInfo.systemUptime
    if video.isOn {
      videoHistory.append((now, video.publisher.picturesSent))
      videoHistory.removeAll { now - $0.at > 2.2 }
      if let first = videoHistory.first, now - first.at > 1 {
        videoPerSecond = Double(video.publisher.picturesSent - first.sent) / (now - first.at)
      }
    }
    if !new.links.isEmpty {
      // A pose counts as sent when at least one copy went out.
      let sent = new.links.map(\.sent).max() ?? 0
      history.append((now, sent))
      history.removeAll { now - $0.at > 1.3 }
      if let first = history.first, now - first.at > 0.5 {
        sentPerSecond = Double(sent - first.sent) / (now - first.at)
      }
      secondsSinceSendError = new.links.compactMap(\.lastErrorAt).max().map { Int(now - $0) }
    }
    if let failure = new.failure {
      stop(because: failure)
      return
    }
    // The camera picture goes to one address: the one it is on while that is
    // heard, else the first address that is heard (LinkRules.cameraAddress).
    if video.isOn, !usesPeerToPeer, let port = videoPortNumber, !new.links.isEmpty {
      let current = new.links.firstIndex { $0.address == videoHost }
      let heardAt = new.links.map { $0.isHeard(session: new.session, now: now) ? $0.ackAt : nil }
      if let pick = LinkRules.cameraAddress(current: current, heardAt: heardAt, now: now), pick != current {
        let address = new.links[pick].address
        streamer.video.start(host: address, port: port)
        videoHost = address
        videoHistory = []
        log("camera goes to \(address)")
      }
    }
    guard everySecond else { return }
    phoneAddress = wifiAddress()
    streamer.sendHello()
    let links = new.links.map { link in
      "\(link.address):\(link.ready ? "ready" : "notready")/\(link.interface ?? "-")/heard=\(link.isHeard(session: new.session, now: now) ? (link.ack?.heard ?? 0) : -1)"
        + "/acks=\(link.acks)/ackAge=\(link.ackAge.map { String(format: "%.0fms", $0 * 1000) } ?? "-")/sent=\(link.sent)/dropped=\(link.dropped)/reopens=\(link.reopens)/err=\(link.lastError ?? "none")"
    }
    log(
      "state phone=\(phoneAddress ?? "no-wifi") track=\(new.track?.rawValue ?? "-") map=\(new.map.rawValue) place=\(new.place?.uuidString ?? "-") mapping=\(new.mapping) frames=\(new.frames)"
        + " rate=\(String(format: "%.1f", sentPerSecond)) front=\(new.front.map { String(format: "%.2f", $0) } ?? "null")\(new.front != nil && !new.frontIsObstacle ? "clear" : "") floor=\(new.floorY.map { String(format: "%.2f", $0) } ?? "setting")"
        + " hearing=\(headline.hearing) links=[\(links.joined(separator: " "))]"
        + " interrupted=\(new.interrupted)"
        + " video=\(video.isOn ? "\(String(format: "%.1f", videoPerSecond))/s to \(videoHost ?? "-") enc=\(String(format: "%.0f", video.encoder.milliseconds))ms skipped=\(video.encoder.skipped) dropped=\(video.publisher.picturesDropped) [\(video.publisher.state)]" : "off")"
        + " scan=\(scan.isOn ? "on" : "off"):\(scan.points)")
  }

  /// One line per second while streaming, on stdout and in a small file in
  /// the app's Documents (StateLog). With the phone on a cable the laptop can
  /// read either. The lines hold the laptop's address, no pose and nothing personal.
  private func log(_ line: String) {
    print("medbot-phone \(line)")
    StateLog.shared.add(line)
  }

  static let corridorWidthRange = 30...150
  static let corridorTopRange = 30...200
  static let phoneHeightRange = 10...200

  private enum Key {
    static let host = "laptopHost"
    static let port = "laptopPort"
    static let rate = "rate"
    static let findsLaptop = "findsLaptop"
    /// No switch on the screen: a launch argument for measuring (see the README).
    static let peerToPeerOnly = "peerToPeerOnly"
    static let streamsWhenOpened = "streamsWhenOpened"
    static let usesSavedPlace = "usesSavedPlace"
    static let sendsVideo = "sendsVideo"
    static let videoPort = "videoPort"
    /// No field on the screen: a launch argument when medbot's scan port is not the pose port + 1.
    static let scanPort = "scanPort"
    static let corridorWidth = "corridorWidthCm"
    static let corridorTop = "corridorTopCm"
    static let phoneHeight = "phoneHeightCm"
  }

  /// E.g. "iPhone17,2".
  private static var deviceModel: String {
    var info = utsname()
    uname(&info)
    let model = withUnsafeBytes(of: &info.machine) { bytes in
      String(decoding: bytes.prefix { $0 != 0 }, as: UTF8.self)
    }
    return model.isEmpty ? "unknown" : model
  }

  private static var appVersion: String {
    Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
  }
}
