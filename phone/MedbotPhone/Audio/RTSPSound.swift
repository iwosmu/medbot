import Foundation
import Network
import Synchronization

/// One sound path of the laptop's MediaMTX, over RTSP with the RTP inside the
/// same TCP connection: as the sender (ANNOUNCE, SETUP, RECORD; for the
/// phone's microphone) or as a listener (DESCRIBE, SETUP, PLAY; for the
/// operator's voice and the robot's). Opus only (OpusRTP).
///
/// Why RTSP over TCP: see Video/RTSPPublisher.swift. medbot itself reads and
/// sends its sound paths the same way (src/medbot/voice/rtsp.py).
///
/// It keeps trying: a connection that fails, or a path nobody sends on yet,
/// is tried again after retryDelay, until close(). send() returns at once and
/// may be called from any thread; on a slow link it drops sound rather than
/// fall behind.
nonisolated final class RTSPSound: Sendable {
  enum Mode: Sendable { case send, listen }

  struct Status: Sendable, Equatable {
    var state = "off"
    var isLive = false
    var packets = 0
    var bytes = 0
    var dropped = 0
    var lastError: String?
  }

  private enum Step {
    case idle, connecting, announcing, describing, settingUp, starting, live, waitingToRetry
  }

  private struct State {
    var connection: NWConnection?
    var generation = 0
    var step = Step.idle
    var cseq = 0
    var session: String?
    var base = ""
    var payloadType = OpusRTP.payloadType
    var inbox = RTSPInbox()
    var rtp = OpusRTP()
    var pendingBytes = 0
    var isClosed = false
    var keepAlive: DispatchSourceTimer?
    var status = Status()
  }

  /// Bytes given to the system and not yet taken: about a second of sound at 24 kbit/s.
  static let maxPendingBytes = 6_000
  static let retryDelay: DispatchTimeInterval = .seconds(2)
  /// An OPTIONS this often while listening: a session nobody speaks in is closed by the server after a minute.
  static let keepAliveS = 20

  let host: String
  let port: UInt16
  let path: String
  let mode: Mode
  private let wifiOnly: Bool
  /// Each Opus packet that comes, for a listener. On this type's own queue, in order.
  private let heard: @Sendable (RTPPacket) -> Void
  /// The path's sender is gone, or the connection: what waits to be played is old.
  private let lost: @Sendable () -> Void
  private let queue: DispatchQueue
  private let state = Mutex(State())

  init(
    host: String, port: UInt16, path: String, mode: Mode, wifiOnly: Bool = true,
    heard: @escaping @Sendable (RTPPacket) -> Void = { _ in }, lost: @escaping @Sendable () -> Void = {}
  ) {
    self.host = host
    self.port = port
    self.path = path
    self.mode = mode
    self.wifiOnly = wifiOnly
    self.heard = heard
    self.lost = lost
    queue = DispatchQueue(label: "medbot.phone.sound.\(path)", qos: .userInteractive)
  }

  var status: Status { state.withLock { $0.status } }
  var url: String { "rtsp://\(host.contains(":") ? "[\(host)]" : host):\(port)/\(path)" }

  /// Connect, and keep connecting until close().
  func start() {
    queue.async { [self] in
      let go = state.withLock { state in
        guard !state.isClosed, state.step == .idle else { return false }
        state.step = .connecting
        return true
      }
      if go { open() }
    }
  }

  /// One 20 ms Opus frame, for a sender. Dropped while not live, or when the link is slow.
  func send(_ opus: Data) {
    state.withLock { state in
      guard mode == .send, !state.isClosed else { return }
      guard state.step == .live, let connection = state.connection, state.pendingBytes <= Self.maxPendingBytes else {
        state.rtp.skip()
        if state.step == .live { state.status.dropped += 1 }
        return
      }
      let frame = RTPPacketizer.interleaved(state.rtp.packet(opus), channel: 0)
      let generation = state.generation
      state.pendingBytes += frame.count
      connection.send(
        content: frame,
        completion: .contentProcessed { [weak self] error in
          self?.wrote(frame.count, error, generation: generation)
        })
    }
  }

  func close() {
    let (connection, timer) = state.withLock { state in
      state.isClosed = true
      state.status.isLive = false
      state.status.state = "off"
      defer {
        state.connection = nil
        state.keepAlive = nil
      }
      return (state.connection, state.keepAlive)
    }
    timer?.cancel()
    connection?.cancel()
  }

  // MARK: The connection

  private func open() {
    let tcp = NWProtocolTCP.Options()
    tcp.noDelay = true
    tcp.connectionTimeout = 5
    let parameters = NWParameters(tls: nil, tcp: tcp)
    // Never mobile data for a plain address; a Tailscale address goes through its tunnel (utun).
    if wifiOnly && !Wire.isTailnet(host) { parameters.prohibitedInterfaceTypes = [.cellular] }
    guard let endpointPort = NWEndpoint.Port(rawValue: port) else { return }
    let connection = NWConnection(host: NWEndpoint.Host(host), port: endpointPort, using: parameters)
    let generation: Int? = state.withLock { state in
      guard !state.isClosed else { return nil }
      state.generation += 1
      state.connection = connection
      state.inbox = RTSPInbox()
      state.session = nil
      state.cseq = 0
      state.pendingBytes = 0
      state.status.state = "connecting to \(url)"
      return state.generation
    }
    guard let generation else { return }
    connection.stateUpdateHandler = { [weak self] new in
      self?.changed(to: new, generation: generation)
    }
    connection.start(queue: queue)
  }

  private func changed(to new: NWConnection.State, generation: Int) {
    switch new {
    case .ready:
      let connection: NWConnection? = state.withLock { state in
        guard !state.isClosed, state.generation == generation, state.step == .connecting, let connection = state.connection else { return nil }
        switch mode {
        case .send:
          state.step = .announcing
          state.status.state = "announcing"
          request("ANNOUNCE", url, ["Content-Type: application/sdp"], body: OpusRTP.sdp(), on: connection, &state)
        case .listen:
          state.step = .describing
          state.status.state = "asking for the sound"
          request("DESCRIBE", url, ["Accept: application/sdp"], on: connection, &state)
        }
        return connection
      }
      if let connection { receive(on: connection, generation: generation) }
    case .waiting(let error):
      fail(Self.words(error), generation: generation)
    case .failed(let error):
      fail(Self.words(error), generation: generation)
    default:
      break
    }
  }

  private func request(
    _ method: String, _ target: String, _ headers: [String], body: String = "", on connection: NWConnection, _ state: inout State
  ) {
    state.cseq += 1
    var lines = ["\(method) \(target) RTSP/1.0", "CSeq: \(state.cseq)", "User-Agent: MedbotPhone"]
    if let session = state.session { lines.append("Session: \(session)") }
    lines += headers
    if !body.isEmpty { lines.append("Content-Length: \(body.utf8.count)") }
    let text = lines.joined(separator: "\r\n") + "\r\n\r\n" + body
    connection.send(content: Data(text.utf8), completion: .contentProcessed { _ in })
  }

  private func receive(on connection: NWConnection, generation: Int) {
    connection.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { [weak self] data, _, isComplete, error in
      guard let self else { return }
      if let data, !data.isEmpty, !self.received(data, generation: generation) { return }
      if let error {
        self.fail(Self.words(error), generation: generation)
      } else if isComplete {
        self.fail("The server closed the connection.", generation: generation)
      } else {
        self.receive(on: connection, generation: generation)
      }
    }
  }

  /// false: the connection is given up.
  private func received(_ data: Data, generation: Int) -> Bool {
    var packets: [RTPPacket] = []
    var failure: String?
    var becameLive = false
    state.withLock { state in
      guard !state.isClosed, state.generation == generation, let connection = state.connection else { return }
      state.inbox.append(data)
      while failure == nil, let item = state.inbox.next() {
        switch item {
        case .frame(let channel, let bytes):
          // RTCP (channel 1) and, for a sender, what the server sends back: not used.
          guard mode == .listen, channel == 0, state.step == .live, let packet = RTPPacket(bytes),
            packet.payloadType == state.payloadType, !packet.payload.isEmpty
          else { continue }
          state.status.packets += 1
          state.status.bytes += bytes.count
          packets.append(packet)
        case .request:
          continue  // not answered
        case .answer(let code, let reason, let headers, let body):
          failure = answered(code, reason, headers, body, on: connection, &state)
          if failure == nil, state.step == .live, !state.status.isLive {
            state.status.isLive = true
            state.status.lastError = nil
            state.status.state = mode == .send ? "sending to \(url)" : "listening to \(url)"
            becameLive = true
          }
        }
      }
      if failure == nil, state.inbox.isTooLong { failure = "The server sent something that is not RTSP." }
    }
    for packet in packets { heard(packet) }
    if becameLive, mode == .listen { keepAlive(generation) }
    if let failure {
      fail(failure, generation: generation)
      return false
    }
    return true
  }

  /// The next step after an answer; a failure in words, or nil.
  private func answered(
    _ code: Int, _ reason: String, _ headers: [String: String], _ body: Data, on connection: NWConnection, _ state: inout State
  ) -> String? {
    let asked: String
    switch state.step {
    case .announcing: asked = "ANNOUNCE"
    case .describing: asked = "DESCRIBE"
    case .settingUp: asked = "SETUP"
    case .starting: asked = mode == .send ? "RECORD" : "PLAY"
    default: return nil  // the answer to a keep-alive
    }
    guard code == 200 else {
      if mode == .listen, asked == "DESCRIBE", code == 404 { return "Nobody speaks on \"\(path)\" now." }
      let hint =
        code == 401 || code == 403
        ? " MediaMTX must allow this phone to \(mode == .send ? "publish to" : "read") \"\(path)\" (mediamtx.yml)." : ""
      let busy = code == 400 && mode == .send ? " Another sender may hold \"\(path)\"." : ""
      return "The server answered \(code) \(reason) to \(asked).\(hint)\(busy)"
    }
    switch state.step {
    case .announcing:
      state.step = .settingUp
      state.status.state = "setting up"
      request("SETUP", "\(url)/trackID=0", ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1;mode=record"], on: connection, &state)
    case .describing:
      guard let track = OpusRTP.track(inSDP: String(decoding: body, as: UTF8.self)) else {
        return "\"\(path)\" has no Opus sound."
      }
      state.payloadType = track.payloadType
      var base = headers["content-base"] ?? url
      while base.hasSuffix("/") { base.removeLast() }
      state.base = base
      state.step = .settingUp
      state.status.state = "setting up"
      request(
        "SETUP", OpusRTP.trackURL(base: base, control: track.control), ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1"],
        on: connection, &state)
    case .settingUp:
      state.session = headers["session"].map { String($0.prefix { $0 != ";" }) }
      state.step = .starting
      state.status.state = "starting"
      if mode == .send {
        request("RECORD", url, ["Range: npt=0.000-"], on: connection, &state)
      } else {
        request("PLAY", state.base + "/", ["Range: npt=0.000-"], on: connection, &state)
      }
    case .starting:
      state.step = .live
    default:
      break
    }
    return nil
  }

  private func keepAlive(_ generation: Int) {
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + .seconds(Self.keepAliveS), repeating: .seconds(Self.keepAliveS))
    timer.setEventHandler { [weak self] in
      guard let self else { return }
      self.state.withLock { state in
        guard !state.isClosed, state.generation == generation, state.step == .live, let connection = state.connection else { return }
        self.request("OPTIONS", state.base + "/", [], on: connection, &state)
      }
    }
    let old = state.withLock { state in
      defer { state.keepAlive = timer }
      return state.keepAlive
    }
    old?.cancel()
    timer.resume()
  }

  private func wrote(_ count: Int, _ error: NWError?, generation: Int) {
    let failure: String? = state.withLock { state in
      guard state.generation == generation else { return nil }
      state.pendingBytes -= count
      if let error { return Self.words(error) }
      state.status.packets += 1
      state.status.bytes += count
      return nil
    }
    if let failure { fail(failure, generation: generation) }
  }

  /// Give this connection up and try a new one in a moment.
  private func fail(_ words: String, generation: Int) {
    let (connection, timer, wasLive): (NWConnection?, DispatchSourceTimer?, Bool) = state.withLock { state in
      guard !state.isClosed, state.generation == generation, state.step != .waitingToRetry else { return (nil, nil, false) }
      let wasLive = state.status.isLive
      state.step = .waitingToRetry
      state.status.isLive = false
      state.status.lastError = words
      state.status.state = "not connected: \(words) Trying again."
      defer {
        state.connection = nil
        state.keepAlive = nil
      }
      return (state.connection, state.keepAlive, wasLive)
    }
    guard let connection else { return }
    timer?.cancel()
    connection.cancel()
    if wasLive { lost() }
    queue.asyncAfter(deadline: .now() + Self.retryDelay) { [weak self] in
      guard let self else { return }
      let again = self.state.withLock { state in
        guard !state.isClosed, state.generation == generation, state.step == .waitingToRetry else { return false }
        state.step = .connecting
        return true
      }
      if again { self.open() }
    }
  }

  private static func words(_ error: NWError) -> String {
    switch error {
    case .posix(let code): String(cString: strerror(code.rawValue)) + "."
    default: error.localizedDescription
    }
  }
}
