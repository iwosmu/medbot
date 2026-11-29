import ARKit
import AVFAudio
import Network
import Observation
import SwiftUI
import Synchronization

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
  /// The scans on this phone's disk, the newest first; the scan in hand too, once it has points.
  private(set) var savedScans: [ScanInfo] = []
  private let disk = ScanDisk(folder: ScanDisk.appFolder)
  /// The writes to the disk, one after the other: each waits for the one before.
  private var writing: Task<Void, Never>?
  private var secondsSinceWrite = 0
  /// Laptop addresses that answered, the latest first: one tap to use again.
  private(set) var recentHosts: [String] = []
  /// Addresses Connect tried that were not typed: closed once one answers.
  private var guessed: Set<String> = []
  /// Every address the last Connect tried.
  private(set) var tried: [String] = []
  /// medbot found by its own announcement (medbot --announce).
  private let finder = LaptopFinder()
  /// The scan in hand from above, for the coverage map; once a second.
  private(set) var coverage = Coverage.Picture()
  private(set) var floorArea = 0.0
  /// Scan guide (ScanGuide): where more scanning is needed. Worked out once
  /// a second, off the main thread, from the coverage.
  private(set) var guide = ScanGuide.Result()
  private var guideBusy = false
  /// Goes up at each skip: a result worked out before it is not shown.
  private var guideGeneration = 0
  /// Where the phone has been in the scan in hand, a spot each half metre:
  /// the floor the walker can reach is found from there.
  private var walked: [Coverage.Spot] = []
  private var walkedScan: UUID?
  /// "Go on from the saved scans of this place": how far the read of the
  /// earlier scans is, 0 to 1; nil when none is being read.
  private(set) var goOnRead: Double?
  /// The saved scans whose coverage the scan in hand has (read, or kept from a full scan it goes on from).
  private var goneOn: (scan: UUID, ids: Set<UUID>)?
  /// The pose port in use, for the scan port (ScanWire.port).
  private var posePort: UInt16 = Wire.defaultPort
  /// The cable link to the robot (docs/phone-robot-link.md): the app is its
  /// server from the moment it opens, streaming or not.
  private(set) var robotLink = PhoneLinkServer.Status()
  /// The interview's state the robot reads. "none" until the app runs one.
  let interviewNow: InterviewNow
  private var robotServer: PhoneLinkServer?
  /// The interview without connection (Offline/OfflineRoutine.swift): it runs from the moment the app opens.
  let offline: OfflineRoutine
  /// Where the finds are kept: the routine's store.
  let finds: FindStore
  /// What the routine is doing, as the screen last saw it (twice a second).
  private(set) var interviewStatus = OfflineRoutine.Status()
  /// "Talk to the person when the link is lost": the routine starts the interview by itself when the robot
  /// says its link is lost, and the app does when the laptop's acks stop for lostS. The call card on the laptop
  /// can set it too (its ack's talk_when_lost).
  private(set) var talkWhenLost: Bool
  /// Why the phone cannot run the interview now, in one line; nil: it can. No on-device speech
  /// recognition, no permission, or no questions: then no interview starts, by itself or by hand.
  private(set) var interviewProblem: String?
  /// The finds on this phone's disk, the newest first.
  private(set) var savedInterviews: [FindStore.Info] = []
  /// The last word about the interviews: saved, sent, or why not.
  private(set) var interviewWords: String?
  private(set) var sendingInterviews = false
  /// The running interview began with the link lost: an ack after its start ends it ("The medic is back").
  private var interviewLostLink = false
  private var interviewStartedAt: TimeInterval = 0
  private var linkBackSaid = false
  /// The newest ack when the last interview started by itself: one interview for each loss.
  private var lastAckAtLoss: TimeInterval?
  /// The switch as the laptop's acks last said it: a change there wins, the same value again does not.
  private var laptopSwitch: Bool?
  private var nextAutoSend: TimeInterval = 0
  /// No ack for this long, after acks came: the link is lost. For a phone with no robot on its cable;
  /// on the robot the routine starts sooner, on the robot's own word. ASSUMED.
  static let lostS = 10.0
  static let autoSendRetryS = 30.0
  private var robotPoll: Task<Void, Never>?
  /// The live call's sound (Audio/VoiceLink.swift): the "Voice link" switch, and "Speak in turns".
  private(set) var voiceLinkOn: Bool
  private(set) var speaksInTurns: Bool
  let voice = VoiceLink()
  private(set) var voiceStatus = VoiceLink.Status()
  /// Why the voice link is off, or where it goes, in one line.
  private(set) var voiceWords = "Off."
  /// When the sound last failed to start: it is tried again voiceRetryS later, not four times a second.
  private var voiceFailedAt: TimeInterval?
  static let voiceRetryS = 5.0
  /// Personal Hotspot serves someone on a cable: wrong when that cable is the robot's.
  private(set) var hotspotOn = false
  /// Since when the saved place is being looked for (systemUptime).
  private var lookingForPlaceSince: TimeInterval?
  static let placeHintS = 30.0

  struct ScanSend {
    enum Kind { case working, done, problem }
    var kind: Kind
    var words: String
    /// The scan it is about.
    var scan: UUID
    var busy: Bool { kind == .working }
  }

  struct ExportedScan: Identifiable {
    let url: URL
    var id: URL { url }
  }

  let session: ARSession
  private let streamer: PoseStreamer
  private var poll: Task<Void, Never>?
  private var history: [(at: TimeInterval, sent: Int)] = []
  private let defaults = UserDefaults.standard

  init() {
    // A link-local address (the cable's, 169.254.x.x) changes at every replug:
    // one left in the box or in the list from before is dead. Not kept.
    let savedHost = defaults.string(forKey: Key.host) ?? ""
    let liveHosts = Wire.addresses(savedHost).filter { !Routes.isLinkLocal($0) }
    host = liveHosts.count == Wire.addresses(savedHost).count ? savedHost : liveHosts.joined(separator: ", ")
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
    recentHosts = (defaults.stringArray(forKey: Key.recentHosts) ?? []).filter { !Routes.isLinkLocal($0) }
    sendsVideo = defaults.bool(forKey: Key.sendsVideo)
    let savedVideoPort = defaults.integer(forKey: Key.videoPort)
    videoPort = String(savedVideoPort == 0 ? Int(VideoStreamer.defaultPort) : savedVideoPort)
    let interviewState = InterviewNow()
    interviewNow = interviewState
    let streamer = PoseStreamer(device: Self.deviceModel, app: Self.appVersion, interview: interviewState)
    self.streamer = streamer
    talkWhenLost = defaults.bool(forKey: Key.talkWhenLost)
    voiceLinkOn = defaults.bool(forKey: Key.voiceLink)
    speaksInTurns = defaults.bool(forKey: Key.speaksInTurns)
    let arSession = ARSession()
    session = arSession
    let store = FindStore.inDocuments()
    finds = store
    let server = Self.robotServer(streamer: streamer, interview: interviewState)
    robotServer = server
    let voice = self.voice
    offline = OfflineRoutine(
      tell: {
        interviewState.set($0, reason: $1)
        if $0 == .running { voice.stop(handBack: false) }
      },
      robot: {
        let link = server.status
        guard link.connected, let answer = link.answer, let at = link.answerAt else { return nil }
        return (answer, ProcessInfo.processInfo.systemUptime - at)
      },
      voice: SpokenVoice(), ears: SpeechEars(), eyes: AppEyes(session: arSession, streamer: streamer), store: store,
      session: { streamer.snapshot.session?.uuidString ?? "" }, rule: .byHand, hearing: "apple, on device")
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
    reloadScans()
    reloadInterviews()
    startRobotLink()
    checkInterview()
    steerVoice()
    offline.start()
    guard defaults.bool(forKey: Key.streamsWhenOpened), !isStreaming else { return }
    if startByItself() { notice = "Started by itself: the app was streaming when it last closed." }
  }

  /// Start with what was in use last, the saved place too. false: could not start (notice says why).
  private func startByItself() -> Bool {
    let inPlace = defaults.bool(forKey: Key.usesSavedPlace) && savedPlace != nil
    if start(inSavedPlace: inPlace) { return true }
    // Looking for medbot's announcement: it starts, in the saved place, once found.
    if findingSince != nil { return false }
    // The saved place may be unreadable. A stream in a new frame is better than none.
    return inPlace && start(inSavedPlace: false)
  }

  /// inSavedPlace: load the saved map, so the pose is in the saved place's frame.
  @discardableResult
  func start(inSavedPlace: Bool = false, found: (endpoints: [NWEndpoint], name: String)? = nil) -> Bool {
    guard !isStreaming else { return true }
    guard canTrack else { return false }
    findingSince = nil
    // One address, or several in order of preference: the phone moves on to
    // the next when the laptop does not answer on one (see PathChoice).
    // What is typed, the addresses that answered before, and the cable's: all
    // at once. The first that answers wins; the guesses are then closed.
    let typed = Wire.addresses(host)
    let addresses = findsLaptop ? typed : Wire.candidates(typed: host, recent: recentHosts, cable: cableAddresses())
    let address = typed.first ?? addresses.first ?? ""
    if address.isEmpty, found == nil, !findsLaptop {
      // Nothing known to try: look for medbot's announcement first.
      lookForLaptop(inSavedPlace: inSavedPlace)
      return false
    }
    guard !address.isEmpty || (findsLaptop && !sendsVideo) || found != nil else {
      notice = findsLaptop ? "The camera picture needs the laptop's address." : "No laptop address to try. Type the laptop's address. Or plug the phone into the laptop (not the robot) and switch Personal Hotspot on."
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
    defaults.set(typed.joined(separator: ", "), forKey: Key.host)
    guessed = findsLaptop ? [] : Set(addresses).subtracting(typed)
    let foundNames = found?.endpoints.map(UDPLink.name(of:)) ?? []
    tried = addresses + foundNames
    guessed.formUnion(foundNames)  // one link for each interface medbot was seen on: the others close once one answers
    if !findsLaptop {
      finder.start { [weak self] endpoints, name, words in
        self?.foundWords[name] = words
        self?.foundLaptop(endpoints, name: name)
      }
    }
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
      : addresses.map { .hostPort(host: NWEndpoint.Host($0), port: endpointPort) } + (found?.endpoints ?? [])
    streamer.start(
      to: endpoints, peerToPeer: findsLaptop, peerToPeerOnly: defaults.bool(forKey: Key.peerToPeerOnly),
      rate: rate, corridor: corridor, savedPlace: place?.id)
    writeScan()  // a scan in another frame ended: to the disk
    session.run(Tracking.makeConfiguration(place: place?.map), options: Tracking.freshStart)
    isStreaming = true
    sessionBegan = ProcessInfo.processInfo.systemUptime
    scan = streamer.scan.status
    UIApplication.shared.isIdleTimerDisabled = true  // keep the screen awake
    log("interfaces \(interfaceList()) cable=\(cableInterfaces().joined(separator: ",")) hotspot=\(cableAddresses().isEmpty ? "off" : "on") tailnet=\(phoneHasTailnet())")
    log("start target=\(findsLaptop ? "bonjour\(defaults.bool(forKey: Key.peerToPeerOnly) ? "-awdl-only" : "")" : "\(addresses.joined(separator: ",")):\(number)") rate=\(rate) savedPlace=\(place != nil)")
    target = findsLaptop ? "the laptop it found" : addresses.count > 3 ? "\(addresses.count) addresses" : addresses.joined(separator: " or ")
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
    finder.stop()
    session.pause()
    streamer.stop()
    streamer.video.stop()
    video = streamer.video.status
    videoPerSecond = 0
    isStreaming = false
    UIApplication.shared.isIdleTimerDisabled = robotLink.connected  // on the robot's cable the screen must not lock
    snapshot = streamer.snapshot
    steerVoice()
    streamer.scan.setOn(false)
    scan = streamer.scan.status
    writeScan()
    sentPerSecond = 0
    notice = reason
    log("stop reason=\(reason ?? "button")")
  }

  func resetOrigin() {
    guard isStreaming else { return }
    streamer.resetOrigin()
    defaults.set(false, forKey: Key.usesSavedPlace)
    writeScan()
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
      writeScan()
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
    if !scan.isOn, scan.isFull {
      // "Start a new scan here": the full scan is kept and the new one goes on
      // from it, in the same place; Send joins them into one map.
      let full = scan.id
      streamer.scan.startNew(continuing: true)
      // The new scan keeps the full one's coverage, and so what that one had read.
      let had = goneOn?.scan == full ? goneOn?.ids ?? [] : []
      goneOn = (streamer.scan.status.id, had.union([full]))
      log("scan full: a new scan goes on from it")
    }
    streamer.scan.setOn(!scan.isOn)
    scan = streamer.scan.status
    if !scan.isOn {
      writeScan()
      // The saved place grows to cover what was just scanned, so the robot can
      // find its place anywhere on it. Same id: the same frame (placeIDForSave).
      if snapshot.map == .relocalized, snapshot.mapping.canSave, !isSavingPlace { savePlace() }
    }
    log("scan on=\(scan.isOn) points=\(scan.points)")
  }

  /// Writes the scan's new points, and the points of a scan that ended, to
  /// the disk (ScanDisk), after the writes before. Every few seconds while
  /// streaming, and at every stop, so a scan is never lost.
  @discardableResult
  private func writeScan() -> Task<Void, Never> {
    secondsSinceWrite = 0
    let pieces = streamer.scan.drain()
    let before = writing
    let disk = disk
    let task = Task { [weak self] in
      await before?.value
      guard !pieces.isEmpty else { return }
      var problem: String?
      for piece in pieces {
        do { try await disk.write(piece) } catch { problem = error.localizedDescription }
      }
      let list = await disk.list()
      guard let self else { return }
      self.savedScans = list
      if let problem {
        self.notice = "The scan could not be saved on this phone: \(problem)"
        self.log("scan write failed: \(problem)")
      }
    }
    writing = task
    return task
  }

  private func reloadScans() {
    let disk = disk
    let before = writing
    Task { [weak self] in
      await before?.value
      let list = await disk.list()
      self?.savedScans = list
    }
  }

  /// "Clear scan": the scan in hand ends and a new, empty one begins. The
  /// scan that ended stays in Saved scans unless deleteToo.
  func clearScan(deleteToo: Bool) {
    let id = scan.id
    streamer.scan.startNew()
    scan = streamer.scan.status
    let written = writeScan()
    log("scan cleared deleted=\(deleteToo)")
    guard deleteToo else { return }
    deleteSaved(id, after: written)
  }

  /// Deletes a saved scan. Not the scan in hand: Clear scan is for that.
  func deleteScan(_ id: UUID) {
    guard id != scan.id || scan.points == 0, scanSend?.busy != true || scanSend?.scan != id else { return }
    deleteSaved(id, after: writing)
  }

  private func deleteSaved(_ id: UUID, after before: Task<Void, Never>?) {
    let disk = disk
    writing = Task { [weak self] in
      await before?.value
      do { try await disk.delete(id) } catch { self?.notice = "The scan could not be deleted: \(error.localizedDescription)" }
      let list = await disk.list()
      self?.savedScans = list
      self?.log("scan deleted")
    }
  }

  /// The scan as a PLY file, offered through the share sheet (AirDrop, Files,
  /// a cable: no internet needed). nil: the scan in hand.
  func exportScan(_ id: UUID? = nil) {
    exportScans([id ?? scan.id])
  }

  func exportScans(_ ids: [UUID]) {
    let written = writeScan()
    let disk = disk
    let stamp = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false).timeSeparator(.omitted))
    let url = URL.temporaryDirectory.appending(path: "medbot-scan-\(stamp).ply")
    Task { [weak self] in
      await written.value
      do {
        try await disk.export(ids, to: url)
        self?.exportedScan = ExportedScan(url: url)
        self?.log("scan exported bytes=\((try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)")
      } catch {
        self?.notice = "The scan could not be written: \(error.localizedDescription)"
      }
    }
  }

  /// The laptop takes a scan only from the phone whose poses it hears now
  /// (medbot --phone-scan): so only while streaming, and not over peer-to-peer.
  var canSendScans: Bool {
    isStreaming && !usesPeerToPeer && !(scanSend?.busy ?? false)
  }

  /// Why a saved scan cannot be sent now, in words; nil when it can.
  var whyNoSend: String? {
    if scanSend?.busy == true { return nil }
    if !isStreaming { return "To send: type the laptop's address, press Start, then Send. The laptop takes a scan only from a phone whose poses it hears." }
    if usesPeerToPeer { return "To send: switch off \"Find the laptop by itself\" and type its address. A scan goes over the wifi." }
    return nil
  }

  /// "Send": the scan, as Export writes it, over TCP to medbot's scan port.
  /// The laptop makes the map and says its size. The scan stays here, and
  /// can be sent again, as often as needed. nil: the scan in hand.
  func sendScan(_ id: UUID? = nil) {
    sendScans(chain(of: id ?? scan.id))
  }

  /// The scan and the full scans it goes on from, the oldest first: one map
  /// of the whole floor. Only scans of one saved place (one frame) are joined.
  func chain(of id: UUID) -> [UUID] {
    var ids = [id]
    let first: (follows: UUID?, place: UUID?)? =
      id == scan.id ? (scan.follows, scan.place) : savedScans.first { $0.id == id }.map { ($0.follows, $0.place) }
    guard let place = first?.place else { return ids }
    var follows = first?.follows
    while let before = follows, !ids.contains(before), let info = savedScans.first(where: { $0.id == before }), info.place == place {
      ids.insert(before, at: 0)
      follows = info.follows
    }
    return ids
  }

  /// Scan guide: finds the open edges once a second on a background task.
  /// One at a time: a second that comes while one runs is skipped.
  private func updateGuide(_ seen: Coverage, _ new: StreamSnapshot) {
    if walkedScan != scan.id {
      // A scan that goes on from a full one keeps the full one's coverage, and its walk.
      if scan.follows == nil || scan.follows != walkedScan { walked = [] }
      walkedScan = scan.id
    }
    // The phone's position only when it can be trusted: before the saved place is found it is in another frame.
    let trusted = isStreaming && new.track == .normal && !new.lookingForPlace
    if scan.isOn, trusted, let p = new.position {
      let spot = Coverage.Spot(x: p.x, z: p.z)
      if walked.last.map({ hypot($0.x - spot.x, $0.z - spot.z) >= 0.5 }) ?? true { walked.append(spot) }
    }
    guard !guideBusy else { return }
    guideBusy = true
    let phone = trusted ? new.position.map { ScanGuide.Phone(position: $0, forward: new.forward) } : nil
    let walked = walked
    let skipped = skippedHere
    let generation = guideGeneration
    Task.detached(priority: .utility) { [weak self] in
      let result = ScanGuide.find(seen, phone: phone, walked: walked, skipped: skipped)
      await self?.guideFound(result, generation: generation)
    }
  }

  private func guideFound(_ result: ScanGuide.Result, generation: Int) {
    guideBusy = false
    guard !coverage.isEmpty, generation == guideGeneration else { return }
    guide = result
  }

  /// The scan guide's line: the read of the earlier scans, the saved place
  /// not found yet, or what the guide says.
  var guideWords: String? {
    if let read = goOnRead { return "Reading the earlier scan: \(Int((read * 100).rounded())) %" }
    if scan.isOn, snapshot.lookingForPlace, let place = scan.place, savedScans.contains(where: { $0.place == place && $0.id != scan.id }) {
      return "The phone has not found the saved place yet: walk to where you saved it and look around."
    }
    return guide.words
  }

  /// Saved scans of the place the phone has found again whose coverage the
  /// scan in hand does not have yet. Empty unless the pose is in that place's frame.
  private var earlierScans: [ScanInfo] {
    guard let place = scan.place, snapshot.map == .relocalized, snapshot.place == place else { return [] }
    let done = goneOn?.scan == scan.id ? goneOn?.ids ?? [] : []
    return savedScans.filter { $0.place == place && $0.id != scan.id && !done.contains($0.id) }
  }

  /// A scan that starts in a found saved place goes on from the saved scans of that place by itself.
  private func considerGoingOn() {
    guard scan.isOn, goOnRead == nil else { return }
    let earlier = earlierScans
    if !earlier.isEmpty { goOn(from: earlier) }
  }

  /// Why "Go on from this scan" cannot be pressed for this saved scan; nil: it can.
  func whyNotGoOn(from info: ScanInfo) -> String? {
    if info.id == scan.id { return "This is the scan in hand." }
    guard info.place != nil else { return "Made without a saved place: its frame cannot be found again." }
    guard isStreaming, snapshot.map == .relocalized, snapshot.place == info.place, scan.place == info.place else {
      return "Load this scan's saved place, and let the phone find it first."
    }
    if goOnRead != nil { return "Reading an earlier scan now." }
    if goneOn?.scan == scan.id, goneOn?.ids.contains(info.id) == true { return "The scan in hand already goes on from it." }
    return nil
  }

  /// "Go on from this scan": the scan in hand takes what this one (and the full scans it goes on from) saw.
  func goOn(fromSaved id: UUID) {
    guard let info = savedScans.first(where: { $0.id == id }), whyNotGoOn(from: info) == nil else { return }
    let ids = Set(chain(of: id))
    goOn(from: savedScans.filter { ids.contains($0.id) })
  }

  /// Reads the saved scans' points from the disk on a background task, a
  /// slice at a time, and adds what they saw to the scan in hand's coverage.
  /// The scan in hand then goes on from the newest of them.
  private func goOn(from scans: [ScanInfo]) {
    guard goOnRead == nil, let newest = scans.max(by: { $0.started < $1.started }) else { return }
    let target = scan.id
    let ids = Set(scans.map(\.id))
    goOnRead = 0
    let disk = disk
    log("go on from \(scans.count) saved scans of the place: reading")
    Task { [weak self] in
      let files = await disk.bodies(Array(ids))
      let began = ProcessInfo.processInfo.systemUptime
      let read: Result<Coverage, Error> = await Task.detached(priority: .utility) {
        Result {
          try ScanDisk.coverage(of: files) { done in
            Task { @MainActor in if self?.goOnRead != nil { self?.goOnRead = done } }
          }
        }
      }.value
      guard let self else { return }
      self.goOnRead = nil
      let seconds = ProcessInfo.processInfo.systemUptime - began
      // Marked done even when the read failed: it is not tried again for this scan.
      let before = self.goneOn?.scan == target ? self.goneOn?.ids ?? [] : []
      self.goneOn = (target, before.union(ids))
      switch read {
      case .success(let seen):
        guard self.streamer.scan.goOn(with: seen, follows: newest.id, scan: target) else {
          self.log("go on: the scan in hand changed during the read; not added")
          return
        }
        self.scan = self.streamer.scan.status
        self.log("go on: read \(files.reduce(0) { $0 + $1.points }) points of \(files.count) scans in \(String(format: "%.1f", seconds)) s, \(seen.cells.count) cells")
        // The guide at once, not a second later: the arrow to the old scan's nearest open edge.
        let merged = self.streamer.scan.coverage
        self.coverage = merged.picture()
        self.floorArea = merged.area()
        self.guideBusy = false
        self.guideGeneration += 1
        self.updateGuide(merged, self.snapshot)
      case .failure(let error):
        self.notice = "The earlier scan could not be read: \(error.localizedDescription)"
        self.log("go on failed: \(error.localizedDescription)")
      }
    }
  }

  /// Cells skipped ("I cannot go there") in the scan in hand, in the full
  /// scans it goes on from, and in every saved scan of the same place.
  var skippedHere: [Coverage.Spot] {
    var spots = scan.skipped
    var seen: Set<UUID> = [scan.id]
    var before = scan.follows
    while let id = before, !seen.contains(id), let info = savedScans.first(where: { $0.id == id }) {
      spots += info.skipped ?? []
      seen.insert(id)
      before = info.follows
    }
    if let place = scan.place {
      for info in savedScans where info.place == place && !seen.contains(info.id) { spots += info.skipped ?? [] }
    }
    return spots
  }

  /// "I cannot go there" (a locked door, a glass wall): the nearest open edge
  /// is skipped, saved with the scan, and the guide moves to the next.
  func skipNearest() {
    guard let edge = guide.nearest else { return }
    streamer.scan.skip(edge.cells.map(Coverage.middle))
    scan = streamer.scan.status
    guideGeneration += 1
    guide.open.removeFirst()
    guide.skipped.append(edge)
    // The arrow pointed at the edge just skipped: none until the next second.
    guide.toward = nil
    guide.way = nil
    log("guide skipped an edge of \(String(format: "%.1f", edge.length)) m")
    writeScan()
  }

  /// How full the scan in hand is, for the banner and the haptic.
  enum ScanFill: Equatable { case room, nearly, full }

  var scanFill: ScanFill {
    if scan.isFull { return .full }
    return scan.points > PointCloud.maxPoints * 85 / 100 ? .nearly : .room
  }

  static let fullWords = "This scan is full. Press Stop scan, then Start a new scan here: the two are joined."
  static let nearlyWords = "This scan is 85 % full. When it is full, press Stop scan, then Start a new scan here: the two are joined."

  /// Several saved scans of one saved place, joined into one PLY on the way:
  /// one map of all of them (ScanDisk.upload refuses scans in different frames).
  func sendScans(_ ids: [UUID]) {
    guard let id = ids.first else { return }
    guard canSendScans, let session = snapshot.session else { return }
    if ids.contains(scan.id), scan.isOn { streamer.scan.setOn(false); scan = streamer.scan.status }
    let started = ProcessInfo.processInfo.systemUptime
    scanSend = ScanSend(kind: .working, words: ids.count > 1 ? "Joining \(ids.count) scans…" : "Saving the scan on this phone…", scan: id)
    scanVia = nil
    let written = writeScan()
    let disk = disk
    Task { [weak self] in
      await written.value
      let upload: ScanDisk.Upload
      do { upload = try await disk.upload(ids) } catch {
        self?.scanSent(.unreadable(error.localizedDescription), tried: [], started: started)
        return
      }
      // medbot takes at most 300 MB (phonescan.MAX_BYTES).
      guard upload.bytes <= Self.maxUploadBytes else {
        self?.scanSent(.unreadable(String(format: "%.0f MB is more than the %.0f MB medbot takes; send fewer scans together", Double(upload.bytes) / 1e6, Double(Self.maxUploadBytes) / 1e6)), tried: [], started: started)
        return
      }
      guard let self else { return }
      self.scanSend?.words = "Looking for the laptop on the cable and the wifi…"
      let (routes, interfaces) = await self.scanRoutes(session: session)
      self.log("scan send points=\(upload.points) bytes=\(upload.bytes) routes=\(routes.map(Self.logWords).joined(separator: ","))")
      let outcome = await ScanUpload.send(upload, session: session, to: routes, interfaces: interfaces) { [weak self] event in
        Task { @MainActor in self?.scanProgress(event, started: started) }
      }
      self.scanSent(outcome, tried: routes, started: started)
    }
  }

  /// "cable:169.254.1.2:47851%en2", for the log.
  private static func logWords(_ route: Route) -> String {
    "\(route.via):\(route.address):\(route.port)" + (route.interface.map { "%" + $0 } ?? "")
  }

  /// Every way to the laptop for a scan, best first, looked up now: a replug
  /// gives the laptop a new address on the cable. medbot takes a scan only
  /// from an address that sends it poses, so each route not heard yet gets a
  /// pose link too, and the best one a moment to answer.
  private func scanRoutes(session: UUID, forScan: Bool = true) async -> ([Route], [String: NWInterface]) {
    let found = await Announced.look(within: 2)
    log("scan send found " + (found.isEmpty ? "nothing" : found.map { "\($0.name)@\($0.interface.name)=\($0.address)" }.joined(separator: " ")))
    let saved = defaults.integer(forKey: Key.scanPort)
    let port = (1...65535).contains(saved) ? UInt16(saved) : ScanWire.port(posePort: posePort)
    var interfaces: [String: NWInterface] = [:]
    var announced: [Route] = []
    var poseEndpoints: [String: NWEndpoint] = [:]
    for one in found {
      interfaces[one.interface.name] = one.interface
      let scanPort = one.words.scanPort ?? ScanWire.port(posePort: one.posePort)
      announced.append(Route(address: one.address, port: scanPort, interface: one.interface.name))
      poseEndpoints[one.address] = poseEndpoints[one.address] ?? one.endpoint
    }
    // The laptop's cable addresses it announced (medbot --announce says them
    // again after a replug), when this phone has a cable.
    if let cable = cableInterfaces().first {
      // What the announcement says now; what Connect heard only when it is not seen now.
      let said = found.isEmpty ? Array(foundWords.values) : found.map(\.words)
      var cableRoutes: [Route] = []
      defer { announced = cableRoutes + announced }
      for words in said {
        for address in words.cable {
          cableRoutes.append(Route(address: address, port: words.scanPort ?? port, interface: cable))
          if let pose = words.posePort.flatMap({ NWEndpoint.Port(rawValue: $0) }) {
            poseEndpoints[address] = .hostPort(host: NWEndpoint.Host(address), port: pose)
          }
        }
      }
    }
    let links = snapshot.links
    let heard = links.filter { $0.isHeard(session: session) }
    // A pose link that answers over the cable now: its address, on its interface.
    for link in heard {
      let address = link.remote ?? link.address
      if Routes.isLinkLocal(address), let name = link.interface {
        announced.append(Route(address: address, port: foundWords.values.first?.scanPort ?? port, interface: name))
      }
    }
    let tailnets = found.compactMap(\.words.tailnet) + foundWords.values.compactMap(\.tailnet)
    let known = heard.map { $0.remote ?? $0.address } + Wire.addresses(host) + recentHosts.filter(Wire.isTailnet) + tailnets
    let routes = Routes.order(found: announced, known: known, port: foundWords.values.first?.scanPort ?? port, phoneHasTailnet: phoneHasTailnet())
    let heardAddresses = Set(heard.map { $0.remote ?? $0.address })
    let missing = routes.filter { !heardAddresses.contains($0.address) }
    if !missing.isEmpty, let posePort = NWEndpoint.Port(rawValue: posePort) {
      streamer.addLinks(missing.map { poseEndpoints[$0.address] ?? .hostPort(host: NWEndpoint.Host($0.address), port: posePort) })
      if forScan { scanSend?.words = "Opening the way to the laptop over \(missing.map(\.words).joined(separator: ", "))…" }
      let until = ProcessInfo.processInfo.systemUptime + Self.routeWait
      while ProcessInfo.processInfo.systemUptime < until {
        try? await Task.sleep(for: .milliseconds(200))
        let now = Set(streamer.snapshot.links.filter { $0.isHeard(session: session) }.map { $0.remote ?? $0.address })
        if let best = routes.first, now.contains(best.address) { break }
      }
    }
    return (routes, interfaces)
  }

  /// Seconds a new pose link gets to be heard before the scan is sent.
  static let routeWait: TimeInterval = 3
  /// The route the scan went by, for the screen.
  private(set) var scanVia: String?

  private func scanProgress(_ event: ScanUpload.Event, started: TimeInterval) {
    guard scanSend?.busy == true else { return }
    switch event {
    case .connecting(let route):
      scanSend?.words = "Trying \(route)…"
    case .using(let route):
      scanVia = route
      scanSend?.words = "Sending over \(route)…"
      log("scan send via \(route)")
    case .sending(let sent, let total):
      let mb = { (bytes: Int) in String(format: "%.1f", Double(bytes) / 1_000_000) }
      scanSend?.words = "Sending over \(scanVia ?? "the network"): \(sent * 100 / max(total, 1)) % (\(mb(sent)) of \(mb(total)) MB)"
    case .received(let points):
      scanSend?.words = "The laptop has the scan (\(points.formatted()) points) and makes the map…"
      log("scan send received points=\(points) secs=\(String(format: "%.2f", ProcessInfo.processInfo.systemUptime - started))")
    }
  }

  private func scanSent(_ outcome: ScanUpload.Outcome, tried: [Route], started: TimeInterval) {
    let secs = String(format: "%.2f", ProcessInfo.processInfo.systemUptime - started)
    let id = scanSend?.scan ?? scan.id
    let kept = " The scan is kept on this phone: send it again from Saved scans."
    let via = scanVia.map { " Sent over \($0)." } ?? ""
    switch outcome {
    case .done(let map):
      var words = "Map made: \(ScanWire.size(map)) (\(map.name)). The laptop's page shows it." + via
      if let note = map.note { words += " Note: \(note)" }
      scanSend = ScanSend(kind: .done, words: words, scan: id)
      log("scan send done map=\(map.name) size=\(ScanWire.size(map)) version=\(map.version) secs=\(secs)")
    case .failed(let why):
      scanSend = ScanSend(kind: .problem, words: "The laptop has the scan but made no map: \(why)." + via, scan: id)
      log("scan send failed secs=\(secs) why=\(why)")
    case .refused(let why):
      scanSend = ScanSend(kind: .problem, words: "The laptop refused the scan: \(why)." + via + kept, scan: id)
      log("scan send refused secs=\(secs) why=\(why)")
    case .unreachable(let why):
      // First line: what to do. Then what was tried.
      scanSend = ScanSend(
        kind: .problem,
        words: (scanVia == nil ? "Not sent. " + Routes.advice(tried: tried) : "Sending stopped. Press Send again.")
          + "\nTried: \(why).\n" + kept.trimmingCharacters(in: .whitespaces),
        scan: id)
      log("scan send unreachable secs=\(secs) why=\(why)")
    case .unreadable(let why):
      scanSend = ScanSend(kind: .problem, words: "Not sent: \(why). The scans stay on this phone.", scan: id)
      log("scan send unreadable why=\(why)")
    }
  }

  func scenePhaseChanged(to phase: ScenePhase) {
    log("scene \(phase)")
    if phase == .active { startRobotLink() }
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
    lookingForPlaceSince = new.lookingForPlace ? (lookingForPlaceSince ?? ProcessInfo.processInfo.systemUptime) : nil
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
      let current = new.links.firstIndex { ($0.remote ?? $0.address) == videoHost }
      let heardAt = new.links.map { $0.isHeard(session: new.session, now: now) ? $0.ackAt : nil }
      if let pick = LinkRules.cameraAddress(current: current, heardAt: heardAt, now: now), pick != current {
        let address = new.links[pick].remote ?? new.links[pick].address
        streamer.video.start(host: address, port: port)
        videoHost = address
        videoHistory = []
        log("camera goes to \(address)")
      }
    }
    checkLoss(new, now: now)
    steerVoice(now: now)
    guard everySecond else { return }
    rememberHeard(new)
    watchInterview(new, now: now)
    dropGuesses(new, now: now)
    considerGoingOn()
    let seen = streamer.scan.coverage
    if !seen.cells.isEmpty {
      coverage = seen.picture()
      floorArea = seen.area()
      updateGuide(seen, new)
    } else if !coverage.isEmpty {
      coverage = Coverage.Picture()
      floorArea = 0
      guide = ScanGuide.Result()
    }
    secondsSinceWrite += 1
    if secondsSinceWrite >= Self.writeEvery { writeScan() }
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
        + " guide=\(guide.open.count)open/\(guide.skipped.count)skipped/\(String(format: "%.0f", guide.milliseconds))ms"
        + " video=\(video.isOn ? "\(String(format: "%.1f", videoPerSecond))/s to \(videoHost ?? "-") enc=\(String(format: "%.0f", video.encoder.milliseconds))ms skipped=\(video.encoder.skipped) dropped=\(video.publisher.picturesDropped) [\(video.publisher.state)]" : "off")"
        + " scan=\(scan.isOn ? "on" : "off"):\(scan.points)")
  }

  // MARK: The guide: what to do next, in order

  enum Step: Int, CaseIterable {
    case connect, place, scan, send
    var title: String {
      switch self {
      case .connect: "Connect"
      case .place: "Place"
      case .scan: "Scan"
      case .send: "Send"
      }
    }
  }

  /// A step is done, or the one to do now, or later.
  enum StepState { case done, now, later }

  var steps: [(step: Step, state: StepState)] {
    let done: [Step: Bool] = [
      .connect: isStreaming && headline.hearing == .heard,
      .place: isStreaming && snapshot.map == .relocalized,
      .scan: scan.points > 0 && !scan.isOn,
      .send: scanSend?.kind == .done && scanSend?.scan == scan.id,
    ]
    let now = next.step
    return Step.allCases.map { step in (step, done[step] == true ? .done : step == now ? .now : .later) }
  }

  /// The one big button: the next sensible step.
  enum Next: Equatable {
    case cannotTrack
    case typeAddress
    case finding
    case start
    case lookingForPlace
    /// canSave: ARKit has seen enough to save.
    case savePlace(canSave: Bool)
    case savingPlace
    case startScan
    case stopScan
    case send(can: Bool)
    case sending
    case scanMore
    /// The scan is full: a new one goes on from it.
    case continueScan

    var step: Step {
      switch self {
      case .cannotTrack, .typeAddress, .finding, .start: .connect
      case .lookingForPlace, .savePlace, .savingPlace: .place
      case .startScan, .stopScan, .continueScan: .scan
      case .send, .sending, .scanMore: .send
      }
    }
  }

  var next: Next {
    if !canTrack { return .cannotTrack }
    guard isStreaming else { return findingSince != nil ? .finding : .start }
    if scan.isOn { return .stopScan }
    if scanSend?.busy == true { return .sending }
    if scan.points > 0 {
      if scan.isFull { return .continueScan }
      if scanSend?.kind == .done, scanSend?.scan == scan.id { return .scanMore }
      return .send(can: canSendScans && headline.hearing == .heard)
    }
    if snapshot.lookingForPlace { return .lookingForPlace }
    if snapshot.map != .relocalized {
      return isSavingPlace ? .savingPlace : .savePlace(canSave: snapshot.mapping.canSave)
    }
    return .startScan
  }

  /// Does what the big button says.
  func doNext() {
    switch next {
    case .start:
      notice = nil
      start(inSavedPlace: savedPlace != nil)
    case .savePlace(true): savePlace()
    case .startScan, .stopScan: toggleScan()
    case .send(true): sendScan()
    case .scanMore, .continueScan: toggleScan()
    default: break
    }
  }

  /// The state line: what the app does now, and what to do when something is wrong.
  enum Mood { case good, working, problem }

  var stateLine: (mood: Mood, words: String) {
    if !canTrack { return (.problem, "This phone has no ARKit world tracking. Use an iPhone with LiDAR (Pro).") }
    if let warning = robotWarning { return (.problem, warning) }
    guard isStreaming else {
      if let notice { return (.problem, notice) }
      if findingSince != nil { return (.working, "Looking for the laptop on the cable and the network (medbot --announce)…") }
      return (.working, "Ready. Press Connect: it finds the laptop by itself (cable, wifi, addresses used before).")
    }
    if snapshot.interrupted { return (.problem, "The camera is interrupted. Close other camera apps and come back here.") }
    if let send = scanSend, send.kind == .problem, next.step == .send { return (.problem, send.words) }
    switch headline.hearing {
    case .heard: break
    case .noAnswer, .notHeard, .notSending:
      if scan.isOn {
        return (.working, "Scanning. The laptop does not hear the phone now; that is fine for scanning. Send when it does.")
      }
      return (.problem, laptopProblem)
    }
    if let advice = advice.first { return (.problem, advice) }
    if snapshot.lookingForPlace, let since = lookingForPlaceSince, ProcessInfo.processInfo.systemUptime - since >= Self.placeHintS {
      return (.problem, Self.placeNotFoundWords)
    }
    switch next {
    case .lookingForPlace:
      return (.working, "Connected to the laptop \(connectedWords ?? ""). Finding the saved place: point the phone at the room where you saved it, slowly.")
    case .savePlace(let can):
      let connected = "Connected to the laptop \(connectedWords ?? "")."
      return can
        ? (.working, connected + " Press Save this place here, so the map and the robot share one frame.")
        : (.working, connected + " Look around this room slowly until Save this place lights up.")
    case .savingPlace: return (.working, "Saving this place…")
    case .startScan: return (.good, "Connected \(connectedWords ?? ""), in the saved place. Read the tips, then press Start scan.")
    case .stopScan: return (.good, "Scanning. Walk slowly; watch the map grow. Press Stop scan at the end.")
    case .send: return (.good, "Scan stopped and saved on this phone. Press Send to make the map on the laptop.")
    case .sending: return (.working, scanSend?.words ?? "Sending…")
    case .scanMore: return (.good, scanSend?.words ?? "Map made.")
    case .continueScan: return (.problem, Self.fullWords)
    default: return (.good, headline.words)
    }
  }

  /// What to do when the laptop does not hear the phone, in one sentence.
  private var laptopProblem: String {
    if phoneAddress == nil { return "This phone is on no wifi. Join the same wifi as the laptop." }
    if snapshot.links.isEmpty || !snapshot.links.contains(where: \.ready) {
      return "No way to the laptop. Is wifi on? Is Local Network allowed for Medbot Phone in Settings?"
    }
    if snapshot.links.contains(where: { $0.acks > 0 }) {
      return "The laptop stopped answering. Is medbot still running? Did the laptop change wifi? Then Stop, type its new address, Connect."
    }
    let now = ProcessInfo.processInfo.systemUptime
    if now - sessionBegan <= LinkRules.silence { return "Looking for the laptop at \(tried.count) address\(tried.count == 1 ? "" : "es")…" }
    let cable = tried.filter { $0.hasPrefix("172.20.10.") }.count
    let others = tried.filter { !$0.hasPrefix("172.20.10.") }
    var words = "No answer from " + (others.isEmpty ? "" : others.joined(separator: ", ")) + (others.isEmpty || cable == 0 ? "" : " or ") + (cable > 0 ? "the cable (\(cable) addresses)" : "") + ". "
    words += cable > 0
      ? "Is medbot running on the laptop with --phone-pose \(port)?"
      : "Plug the phone into the laptop (not the robot), switch Personal Hotspot on, then Stop and Connect. Or put both on the same wifi."
    return words
  }

  /// Scanning advice, the most urgent first: what is wrong and what to do.
  var advice: [String] {
    guard isStreaming, !snapshot.interrupted else { return [] }
    var words: [String] = []
    switch snapshot.track {
    case .limitedExcessiveMotion?: words.append("Too fast: slow down and turn slowly.")
    case .limitedInsufficientFeatures?: words.append("Not enough detail: point at a wall with things on it, not a blank wall or the floor. Lights on?")
    case .limitedInitializing?: words.append("Starting: move the phone slowly from side to side.")
    case .limitedRelocalizing?: if !snapshot.lookingForPlace { words.append("Lost its place: go back to where it last tracked and hold still a moment.") }
    case .notAvailable?: words.append("No tracking: hold the phone still, lights on.")
    default: break
    }
    guard scan.isOn else { return words }
    if snapshot.speed > Self.fastWalk { words.append("Walk slower: half your normal pace.") }
    if snapshot.turn > Self.fastTurn { words.append("Turn slower: the map smears when you swing the phone.") }
    if let light = snapshot.light, light < Self.darkLight { words.append("Too dark: switch the lights on.") }
    switch scanFill {
    case .full: words.insert(Self.fullWords, at: 0)  // the most urgent: nothing more is added
    case .nearly: words.append(Self.nearlyWords)
    case .room: break
    }
    return words
  }

  static let fastWalk: Float = 0.8
  static let fastTurn: Float = 60
  static let darkLight: Float = 150

  /// Laptop addresses that answered, remembered for one tap next time.
  private func rememberHeard(_ new: StreamSnapshot) {
    guard !usesPeerToPeer else { return }
    let heard = new.links.filter { $0.isHeard(session: new.session) }.map { $0.remote ?? $0.address }
    // Not a link-local address: the cable's changes at every replug.
    guard let first = heard.first, Wire.addresses(first) == [first], !Routes.isLinkLocal(first), recentHosts.first != first
    else { return }
    recentHosts = Array(([first] + recentHosts.filter { $0 != first }).prefix(4))
    defaults.set(recentHosts, forKey: Key.recentHosts)
  }

  /// When Connect began looking for medbot's announcement, with nothing else to try.
  private(set) var findingSince: TimeInterval?
  /// What each announced medbot said (its TXT: the scan port, its Tailscale address).
  private var foundWords: [String: Announced.Words] = [:]
  private var findingInSavedPlace = false
  static let findFor: TimeInterval = 15
  /// Seconds after Start the cable's link may take to answer before another path wins.
  static let cableGrace: TimeInterval = 3

  private func lookForLaptop(inSavedPlace: Bool) {
    notice = nil
    findingInSavedPlace = inSavedPlace
    let began = ProcessInfo.processInfo.systemUptime
    findingSince = began
    log("looking for medbot's announcement")
    finder.start { [weak self] endpoints, name, words in
      guard let self, self.findingSince == began else { return }
      self.foundWords[name] = words
      self.log("found \(name) by its announcement on \(endpoints.map(UDPLink.name(of:)).joined(separator: ", "))")
      self.start(inSavedPlace: self.findingInSavedPlace, found: (endpoints, name))
    }
    Task { [weak self] in
      try? await Task.sleep(for: .seconds(Self.findFor))
      guard let self, self.findingSince == began else { return }
      self.findingSince = nil
      self.finder.stop()
      self.notice = "Found no laptop by itself. Plug the phone into the laptop with the cable, check that medbot runs with --announce, or type the laptop's address. Then press Connect."
    }
  }

  /// medbot announced itself: send to it too, unless a laptop already answers.
  private func foundLaptop(_ endpoints: [NWEndpoint], name: String) {
    guard isStreaming, !usesPeerToPeer else { return }
    if snapshot.links.contains(where: { $0.isHeard(session: snapshot.session) }) { return }
    let new = endpoints.filter { !tried.contains(UDPLink.name(of: $0)) }
    guard !new.isEmpty else { return }
    let names = new.map(UDPLink.name(of:))
    tried += names
    guessed.formUnion(names)
    streamer.addLinks(new)
    log("found \(name) by its announcement on \(names.joined(separator: ", "))")
  }

  /// A link over the USB cable: medbot found on the cable's interface, or a
  /// link-local or hotspot address.
  private static func onCable(_ link: UDPLink.Status) -> Bool {
    if let interface = link.address.split(separator: " ").last, link.address.contains(" on ") {
      return Routes.rank(interface: String(interface)) == 0
    }
    return Routes.via(link.remote ?? link.address) == .cable
  }

  /// One address answered: close the guessed ones that did not, and show the
  /// winner in the box when no typed address answered.
  private func dropGuesses(_ new: StreamSnapshot, now: TimeInterval) {
    guard !guessed.isEmpty, !usesPeerToPeer else { return }
    let heard = new.links.filter { $0.isHeard(session: new.session, now: now) }.map(\.address)
    guard let winner = heard.first else { return }
    // The cable first: when it is tried too, give it a moment to answer.
    let cableHeard = new.links.contains { $0.isHeard(session: new.session, now: now) && Self.onCable($0) }
    let cableTried = new.links.contains { guessed.contains($0.address) && Self.onCable($0) && !$0.state.hasPrefix("failed") }
    if !cableHeard, cableTried, now - sessionBegan < Self.cableGrace { return }
    let typed = Wire.addresses(host)
    streamer.keepLinks(Set(new.links.map(\.address)).subtracting(guessed).union(heard))
    guessed = []
    let address = new.links.first { $0.address == winner }?.remote ?? winner
    if !heard.contains(where: typed.contains), Wire.addresses(address) == [address], !Routes.isLinkLocal(address) {
      host = address
      defaults.set(address, forKey: Key.host)
    }
    target = Self.describe(address)
    log("connected via \(winner) tried=\(tried.count)")
  }

  /// "over the cable (172.20.10.2)", or "at 192.168.1.10": where the laptop answers from.
  var connectedWords: String? {
    guard isStreaming, let link = snapshot.links.first(where: { $0.isHeard(session: snapshot.session) }) else { return nil }
    let address = link.remote ?? link.address
    if address.hasPrefix("172.20.10.") || address.hasPrefix("169.254.") { return "over the cable (\(address))" }
    return "at \(Self.describe(address))"
  }

  func useRecent(_ address: String) {
    guard !isStreaming else { return }
    host = address
    findsLaptop = false
    notice = nil
  }

  /// One line per second while streaming, on stdout and in a small file in
  /// the app's Documents (StateLog). With the phone on a cable the laptop can
  /// read either. The lines hold the laptop's address, no pose and nothing personal.
  private func log(_ line: String) {
    print("medbot-phone \(line)")
    StateLog.shared.add(line)
  }

  /// Seconds between writes of the scan to the disk while streaming: at most this much is lost if the app dies.
  static let writeEvery = 5
  /// medbot's own limit for one upload (phonescan.MAX_BYTES, 300 MiB).
  static let maxUploadBytes = 300 * 1024 * 1024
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
    static let recentHosts = "recentHosts"
    static let corridorWidth = "corridorWidthCm"
    static let corridorTop = "corridorTopCm"
    static let phoneHeight = "phoneHeightCm"
    static let talkWhenLost = "talkWhenLost"
    static let voiceLink = "voiceLink"
    static let speaksInTurns = "speaksInTurns"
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

// MARK: The cable link to the robot

extension AppModel {
  /// Not found in 30 s: what to do, with the way out.
  static let placeNotFoundWords =
    "The saved place is not found after 30 s. Take the phone in your hand, hold it at chest height and look slowly around the place you scanned. Mount it on the robot after the place is found. Still nothing: tap New place here… (it ends the search, and the laptop then needs a new scan)."

  /// The robot link's server and a twice-a-second look at it for the screen. Starts once; again after the background.
  func startRobotLink() {
    robotServer?.start()
    guard robotPoll == nil else { return }
    robotPoll = Task { [weak self] in
      var wasConnected = false
      var tick = 0
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(500))
        guard let self, let server = self.robotServer else { return }
        let status = server.status
        if status != self.robotLink { self.robotLink = status }
        tick += 1
        self.watchOffline()
        if tick % 2 == 0 { self.hotspotOn = !cableAddresses().isEmpty }
        if tick % 20 == 0, self.talkWhenLost { self.checkInterview() }  // a speech model installed meanwhile counts
        if status.connected != wasConnected {
          wasConnected = status.connected
          UIApplication.shared.isIdleTimerDisabled = self.isStreaming || status.connected
          self.log("robot link \(status.connected ? "connected" : "closed") connections=\(status.connections) bad=\(status.bad) refused=\(status.refused)")
        }
      }
    }
  }

  /// The robot link's server: the phone's state, made fresh for every frame. Made once, in init.
  nonisolated private static func robotServer(streamer: PoseStreamer, interview: InterviewNow) -> PhoneLinkServer {
    PhoneLinkServer {
      let now = ProcessInfo.processInfo.systemUptime
      let seen = streamer.snapshot
      let (ahead, age) = PhoneLinkWire.ahead(
        from: seen.ahead, age: seen.aheadAt.map { now - $0 }, trackingNormal: seen.track == .normal)
      let said = interview.read(now: now)
      return PhoneLinkWire.State(
        seq: 0, clock: now, interview: said.interview, reason: said.reason, since: said.since, ahead: ahead, person: nil, aheadAge: age)
    }
  }

  /// The robot link in a few words, for the screen; nil when nothing ever connected.
  var robotWords: String? {
    let link = robotLink
    guard link.connections > 0 || link.problem != nil else { return nil }
    if let problem = link.problem, !link.listening { return "Cable link: \(problem)" }
    let now = ProcessInfo.processInfo.systemUptime
    if link.robotHears(now: now), let answer = link.answer {
      let state = answer.watchdogHears ? Self.robotStateWords[answer.state] ?? answer.state : "the robot's watchdog is silent"
      return "Robot hears the phone: \(answer.heard)/s. \(state)"
    }
    return link.connected ? "Cable link open, no answer from the robot yet" : "Cable link: the robot is not connected"
  }

  static let robotStateWords: [String: String] = [
    "drive": "The laptop drives it.", "back": "Link to the laptop lost: it walks back.", "wait": "It waits for the laptop.",
    "probe": "It looks for the laptop's link.", "listen": "It stands and listens for the laptop.", "hold": "It stays: interview.",
    "unknown": "Its state is not known.",
  ]

  /// What must be fixed for the robot link, or nil.
  var robotWarning: String? {
    guard robotLink.connected, hotspotOn else { return nil }
    return "Personal Hotspot is on while the phone is plugged into the robot. Switch it off in Settings: the robot's computer would use the phone's mobile data and lose its own link."
  }
}

// MARK: The interview without connection

extension AppModel {
  /// The switch on the phone.
  func setTalkWhenLost(_ on: Bool) {
    setTalkWhenLost(on, from: "on the phone")
  }

  private func setTalkWhenLost(_ on: Bool, from: String) {
    talkWhenLost = on
    defaults.set(on, forKey: Key.talkWhenLost)
    log("talk when lost \(on) (\(from))")
    checkInterview()
    // Ask for the microphone and speech recognition now, while a person is at the phone, not when the link is lost.
    if on { Task { [weak self] in await self?.askForEars() } }
  }

  /// Can the phone run the interview? Sets interviewProblem and the routine's rule: with a problem it starts nothing.
  func checkInterview() {
    let ears = SpeechEars.ready()
    interviewProblem =
      !OfflineWords.ready
      ? "No interview without connection: the questions are missing from this app."
      : ears.ok ? nil : "No interview without connection: \(ears.words)."
    offline.setRule(talkWhenLost && interviewProblem == nil ? .everyLoss : .byHand)
  }

  private func askForEars() async {
    _ = await withCheckedContinuation { (done: CheckedContinuation<Bool, Never>) in SpeechEars.ask { done.resume(returning: $0) } }
    checkInterview()
  }

  /// The big button: the interview starts now.
  func talkToMe() {
    Task { [weak self] in
      guard let self else { return }
      await self.askForEars()
      if let problem = self.interviewProblem {
        self.interviewWords = problem
        self.log("interview did not start: \(problem)")
        return
      }
      self.voice.stop(handBack: false)  // the interview without connection takes the microphone and the loudspeaker
      self.offline.begin()
    }
  }

  func stopInterview() {
    offline.end(.byOperator)
  }

  func reloadInterviews() {
    savedInterviews = finds.list()
  }

  func deleteInterview(_ id: String) {
    finds.delete(id)
    offline.recount()
    log("interview deleted \(id.prefix(8))")
    reloadInterviews()
  }

  /// Twice a second, streaming or not: what the routine does, for the screen, and its start and end.
  /// Counts only in the log, never words.
  fileprivate func watchOffline() {
    let now = ProcessInfo.processInfo.systemUptime
    let new = offline.status
    let was = interviewStatus
    if new == was { return }
    interviewStatus = new
    if new.running && !was.running {
      interviewStartedAt = now
      interviewLostLink = !snapshot.links.contains { $0.isHeard(session: snapshot.session) }
      linkBackSaid = false
      interviewWords = nil
      UIApplication.shared.isIdleTimerDisabled = true
      steerVoice()  // off while the interview runs: it may have been started by the robot
      log("interview started lostLink=\(interviewLostLink) streaming=\(isStreaming) robot=\(robotLink.connected)")
    } else if !new.running && was.running {
      UIApplication.shared.isIdleTimerDisabled = isStreaming || robotLink.connected
      interviewWords = new.words + (new.unsent > 0 ? " It goes to the laptop when the laptop hears the phone." : "")
      steerVoice(now: now)
      log("interview ended finds=\(new.finds) unsent=\(new.unsent)")
      nextAutoSend = 0
      reloadInterviews()
    }
  }

  /// Every second while streaming: the laptop's switch, the link's return, and the sending.
  private func watchInterview(_ new: StreamSnapshot, now: TimeInterval) {
    guard let session = new.session else { return }
    let acked = new.links.filter { $0.ack?.session == session }
    if let said = acked.filter({ $0.isHeard(session: session, now: now) }).compactMap({ $0.ack?.talkWhenLost }).first, said != laptopSwitch {
      laptopSwitch = said
      if said != talkWhenLost { setTalkWhenLost(said, from: "from the laptop") }
    }
    let lastAck = acked.compactMap(\.ackAt).max()
    if interviewStatus.running {
      if interviewLostLink, !linkBackSaid, let lastAck, lastAck > interviewStartedAt {
        linkBackSaid = true
        log("interview: the laptop hears the phone again")
        offline.linkBack()
      }
      return
    }
    if let lastAck, now - lastAck <= LinkRules.silence, !sendingInterviews, now >= nextAutoSend, interviewStatus.unsent > 0 {
      sendInterviews()
    }
  }

  /// Four times a second while streaming: no ack for lostS? Then the interview starts, once for each loss.
  /// On the robot the routine starts sooner by itself, when the robot says it walks back.
  private func checkLoss(_ new: StreamSnapshot, now: TimeInterval) {
    guard talkWhenLost, interviewProblem == nil, !interviewStatus.running, let session = new.session,
      let lastAck = new.links.filter({ $0.ack?.session == session }).compactMap(\.ackAt).max(), lastAckAtLoss != lastAck
    else { return }
    let silent = now - lastAck
    guard silent >= Self.lostS else { return }
    lastAckAtLoss = lastAck
    log("interview starts by itself: no ack for \(String(format: "%.1f", silent)) s")
    voice.stop(handBack: false)
    offline.begin(why: "no answer from the laptop for \(Int(Self.lostS)) s")
  }

  /// Sends one find (Send again), or every one the laptop does not have yet, to medbot's find port
  /// (--phone-find, the pose port + 2). medbot takes a find only from the address that sends it poses.
  func sendInterviews(_ id: String? = nil) {
    guard !sendingInterviews else { return }
    let now = ProcessInfo.processInfo.systemUptime
    guard isStreaming, let session = snapshot.session else {
      interviewWords = "Press Start first: the laptop takes an interview only from the phone that sends it poses."
      return
    }
    var hosts: [String] = []
    for link in snapshot.links where link.isHeard(session: session) {
      let address = link.remote ?? link.address
      if !hosts.contains(address) { hosts.append(address) }
    }
    guard !hosts.isEmpty else {
      interviewWords = "The laptop does not hear the phone now. The interviews stay on this phone."
      nextAutoSend = now + Self.autoSendRetryS
      return
    }
    sendingInterviews = true
    interviewWords = "Sending to the laptop…"
    let port = FindWire.port(posePort: posePort)
    Task { [weak self] in
      guard let self else { return }
      let lines = await self.offline.upload(hosts: hosts, port: port, only: id)
      for line in lines { self.log(line) }
      self.sendingInterviews = false
      self.nextAutoSend = ProcessInfo.processInfo.systemUptime + Self.autoSendRetryS
      self.interviewWords = lines.isEmpty ? "Nothing to send." : lines.joined(separator: "\n")
      self.interviewStatus = self.offline.status
      self.reloadInterviews()
    }
  }
}

/// The interview's state for the robot link: one clean value (docs/phone-robot-link.md, kind 1).
/// Read on the link's queue, set on the main actor.
nonisolated final class InterviewNow: Sendable {
  private let value = Mutex((interview: PhoneLinkWire.Interview.none, reason: String?.none, at: ProcessInfo.processInfo.systemUptime))

  func set(_ interview: PhoneLinkWire.Interview, reason: String? = nil) {
    value.withLock { value in
      guard value.interview != interview || value.reason != reason else { return }
      value = (interview, interview == .ended ? reason : nil, ProcessInfo.processInfo.systemUptime)
    }
  }

  /// The state, its reason, and seconds since it last changed.
  func read(now: TimeInterval) -> (interview: PhoneLinkWire.Interview, reason: String?, since: Double) {
    value.withLock { ($0.interview, $0.reason, max(0, now - $0.at)) }
  }
}

// MARK: The voice link

extension AppModel {
  /// The "Voice link" switch. On: asks for the microphone first, while a person is at the phone.
  func setVoiceLink(_ on: Bool) {
    voiceLinkOn = on
    defaults.set(on, forKey: Key.voiceLink)
    log("voice link \(on)")
    guard on, AVAudioApplication.shared.recordPermission == .undetermined else {
      steerVoice()
      return
    }
    Task { [weak self] in
      _ = await AVAudioApplication.requestRecordPermission()
      self?.steerVoice()
    }
  }

  func setSpeaksInTurns(_ on: Bool) {
    speaksInTurns = on
    defaults.set(on, forKey: Key.speaksInTurns)
    voice.setInTurns(on)
    log("voice in turns \(on)")
  }

  /// Four times a second while streaming, and at each change: on or off, and to which laptop address.
  func steerVoice(now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
    var facts = VoiceRules.Facts()
    facts.switchOn = voiceLinkOn
    facts.streaming = isStreaming
    facts.interviewRuns = offline.status.running || interviewNow.read(now: now).interview == .running
    facts.peerToPeer = usesPeerToPeer
    facts.micAllowed = AVAudioApplication.shared.recordPermission != .denied
    facts.links = snapshot.links.map { (address: $0.remote ?? $0.address, ackAt: $0.isHeard(session: snapshot.session, now: now) ? $0.ackAt : nil) }
    facts.current = voice.host
    facts.now = now
    switch VoiceRules.decide(facts) {
    case .off(let words):
      voiceFailedAt = nil
      if voice.host != nil || voiceStatus.problem != nil {
        voice.stop(handBack: !facts.interviewRuns)
        log("voice link off: \(words)")
      }
      voiceStatus = voice.status
      voiceWords = words
    case .on(let host):
      if voice.host != host, voiceFailedAt.map({ now - $0 >= Self.voiceRetryS }) ?? true {
        if voice.start(host: host, inTurns: speaksInTurns) {
          voiceFailedAt = nil
          log("voice link to \(host)")
        } else {
          voiceFailedAt = now
          log("voice link failed: \(voice.status.problem ?? "")")
        }
      }
      voiceStatus = voice.status
      voiceWords = voiceStatus.problem ?? Self.voiceWords(voiceStatus)
    }
  }

  /// The voice link's state in one line, for the side panel.
  static func voiceWords(_ status: VoiceLink.Status) -> String {
    guard status.isOn else { return "Off." }
    guard status.mic.isLive else {
      return "Connecting to the laptop's sound: \(status.mic.lastError ?? status.mic.state)"
    }
    let operatorLine = status.operatorLine.isLive ? "the operator's line is open" : "no operator on the line"
    let robot = status.robot.isLive ? "the robot's voice is on" : "the robot's voice is off"
    return "The laptop hears this phone; \(operatorLine); \(robot)."
  }
}
