import Foundation
import Network
import Synchronization

/// Publishes H.264 to an RTSP server (MediaMTX on the laptop) with
/// ANNOUNCE, SETUP, RECORD, and then RTP inside the same TCP connection.
///
/// Why RTSP over TCP and not WebRTC (WHIP) or SRT: it is the one transport
/// MediaMTX takes that this app can speak with Apple's frameworks alone.
/// WHIP needs a whole WebRTC stack (ICE, DTLS, SRTP) and SRT needs libsrt:
/// both are third-party code, which this app does not carry. RTSP needs no
/// internet, no STUN and no certificates, and medbot's camera path is RTSP
/// into MediaMTX already. The price: TCP sends a lost packet again, so on a
/// bad wifi the picture falls behind. When that happens this type drops
/// pictures up to the next key frame; it never queues without limit.
///
/// send() returns at once and may be called from any thread.
nonisolated final class RTSPPublisher: Sendable {
  struct Status: Sendable, Equatable {
    var state = "waiting for the first picture"
    var isLive = false
    var picturesSent = 0
    var bytesSent = 0
    var picturesDropped = 0
    var lastError: String?
  }

  private enum Step {
    case idle, connecting, announcing, settingUp, starting, live, waitingToRetry
  }

  private struct State {
    var connection: NWConnection?
    var generation = 0
    var step = Step.idle
    var sps: Data?
    var pps: Data?
    var cseq = 0
    var session: String?
    var inbox: [UInt8] = []
    var packetizer = RTPPacketizer(ssrc: .random(in: 1...UInt32.max), sequence: .random(in: 0...UInt16.max))
    var firstSeconds: Double?
    var needsKey = true
    var pendingBytes = 0
    var isClosed = false
    var status = Status()
  }

  /// Bytes given to the system and not yet taken by it. About 1.5 s of
  /// picture: more than this and the picture is too old to be worth sending.
  private static let maxPendingBytes = 400_000
  private static let retryDelay: DispatchTimeInterval = .seconds(2)

  private let host: String
  private let port: UInt16
  private let path: String
  private let wifiOnly: Bool
  private let onNeedsKeyFrame: @Sendable () -> Void
  private let queue = DispatchQueue(label: "medbot.phone.rtsp", qos: .userInitiated)
  private let state = Mutex(State())

  init(host: String, port: UInt16, path: String, wifiOnly: Bool = true, onNeedsKeyFrame: @escaping @Sendable () -> Void) {
    self.host = host
    self.port = port
    self.path = path
    self.wifiOnly = wifiOnly
    self.onNeedsKeyFrame = onNeedsKeyFrame
  }

  var status: Status { state.withLock { $0.status } }
  var url: String { "rtsp://\(host.contains(":") ? "[\(host)]" : host):\(port)/\(path)" }

  func send(_ unit: AccessUnit) {
    enum Action { case nothing, connect, askForKey }
    let action: Action = state.withLock { state in
      guard !state.isClosed else { return .nothing }
      if let sps = unit.sps, let pps = unit.pps {
        state.sps = sps
        state.pps = pps
      }
      switch state.step {
      case .idle:
        guard state.sps != nil else { return .askForKey }
        state.step = .connecting
        return .connect
      case .live:
        break
      default:
        return .nothing
      }
      guard let connection = state.connection else { return .nothing }
      if state.pendingBytes > Self.maxPendingBytes { state.needsKey = true }
      if state.needsKey {
        // Start, or start again, only with a picture that needs no earlier one.
        guard unit.isKey, state.pendingBytes <= Self.maxPendingBytes, let sps = state.sps, let pps = state.pps else {
          state.status.picturesDropped += 1
          return .askForKey
        }
        state.needsKey = false
        return write([sps, pps] + unit.nals, of: unit, to: connection, &state)
      }
      return write(unit.nals, of: unit, to: connection, &state)
    }
    switch action {
    case .nothing: break
    case .connect: open()
    case .askForKey: onNeedsKeyFrame()
    }

    func write(_ nals: [Data], of unit: AccessUnit, to connection: NWConnection, _ state: inout State) -> Action {
      let first = state.firstSeconds ?? unit.seconds
      state.firstSeconds = first
      let ticks = ((unit.seconds - first) * RTPPacketizer.clockRate).rounded()
      let timestamp = UInt32(truncatingIfNeeded: Int64(ticks))
      var data = Data()
      for (index, nal) in nals.enumerated() {
        for packet in state.packetizer.packets(nal: nal, timestamp: timestamp, isLastOfPicture: index == nals.count - 1) {
          data.append(RTPPacketizer.interleaved(packet, channel: 0))
        }
      }
      let generation = state.generation
      let count = data.count
      state.pendingBytes += count
      connection.send(
        content: data,
        completion: .contentProcessed { [weak self] error in
          self?.wrote(count, error, generation: generation)
        })
      return .nothing
    }
  }

  func close() {
    let connection = state.withLock { state in
      state.isClosed = true
      state.status.isLive = false
      state.status.state = "off"
      defer { state.connection = nil }
      return state.connection
    }
    connection?.cancel()
  }

  // MARK: The connection

  private func open() {
    let tcp = NWProtocolTCP.Options()
    tcp.noDelay = true
    tcp.connectionTimeout = 5
    let parameters = NWParameters(tls: nil, tcp: tcp)
    // A Tailscale address goes through the Tailscale tunnel (utun), not en0.
    // Never mobile data for a plain address (wifi, or the USB hotspot's bridge
    // are fine). A Tailscale address goes through the Tailscale tunnel (utun).
    if wifiOnly && !Wire.isTailnet(host) { parameters.prohibitedInterfaceTypes = [.cellular] }
    guard let endpointPort = NWEndpoint.Port(rawValue: port) else { return }
    let connection = NWConnection(host: NWEndpoint.Host(host), port: endpointPort, using: parameters)
    let generation: Int? = state.withLock { state in
      guard !state.isClosed else { return nil }
      state.generation += 1
      state.connection = connection
      state.inbox = []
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
        guard !state.isClosed, state.generation == generation, state.step == .connecting,
          let connection = state.connection, let sps = state.sps, let pps = state.pps
        else { return nil }
        state.step = .announcing
        state.status.state = "announcing"
        let sdp = RTPPacketizer.sdp(sps: sps, pps: pps)
        request("ANNOUNCE", url, ["Content-Type: application/sdp"], body: sdp, on: connection, &state)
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
    _ method: String, _ target: String, _ headers: [String], body: String = "", on connection: NWConnection,
    _ state: inout State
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
    enum Outcome { case fine, failed(String), live }
    let outcome: Outcome = state.withLock { state in
      guard !state.isClosed, state.generation == generation, let connection = state.connection else { return .fine }
      state.inbox.append(contentsOf: data)
      while let first = state.inbox.first {
        if first == 0x24 {
          // RTP or RTCP from the server (receiver reports). Not used.
          guard state.inbox.count >= 4 else { return .fine }
          let length = Int(state.inbox[2]) << 8 | Int(state.inbox[3])
          guard state.inbox.count >= 4 + length else { return .fine }
          state.inbox.removeFirst(4 + length)
          continue
        }
        guard let end = Self.endOfHead(state.inbox) else {
          return state.inbox.count > 65_536 ? .failed("The server sent something that is not RTSP.") : .fine
        }
        let head = String(decoding: state.inbox[..<end], as: UTF8.self)
        let lines = head.components(separatedBy: "\r\n")
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
          guard let colon = line.firstIndex(of: ":") else { continue }
          headers[line[..<colon].lowercased()] = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
        }
        let bodyLength = Int(headers["content-length"] ?? "") ?? 0
        guard state.inbox.count >= end + 4 + bodyLength else { return .fine }
        state.inbox.removeFirst(end + 4 + bodyLength)

        let words = lines[0].split(separator: " ", maxSplits: 2)
        guard words.count >= 2, words[0].hasPrefix("RTSP/"), let code = Int(words[1]) else { continue }  // a request from the server: not answered
        let asked = switch state.step {
          case .announcing: "ANNOUNCE"
          case .settingUp: "SETUP"
          case .starting: "RECORD"
          default: ""
        }
        guard !asked.isEmpty else { continue }
        guard code == 200 else {
          let reason = words.count > 2 ? " \(words[2])" : ""
          let hint = code == 401 || code == 403 ? " MediaMTX must allow this phone to publish to \"\(path)\"." : ""
          return .failed("The server answered \(code)\(reason) to \(asked).\(hint)")
        }
        switch state.step {
        case .announcing:
          state.step = .settingUp
          state.status.state = "setting up"
          request(
            "SETUP", "\(url)/trackID=0", ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1;mode=record"],
            on: connection, &state)
        case .settingUp:
          state.session = headers["session"].map { String($0.prefix { $0 != ";" }) }
          state.step = .starting
          state.status.state = "starting"
          request("RECORD", url, ["Range: npt=0.000-"], on: connection, &state)
        case .starting:
          state.step = .live
          state.needsKey = true
          state.status.isLive = true
          state.status.state = "live at \(url)"
          return .live
        default:
          break
        }
      }
      return .fine
    }
    switch outcome {
    case .fine:
      return true
    case .live:
      onNeedsKeyFrame()
      return true
    case .failed(let words):
      fail(words, generation: generation)
      return false
    }
  }

  /// Index of the "\r\n\r\n" that ends a message's head.
  private static func endOfHead(_ bytes: [UInt8]) -> Int? {
    guard bytes.count >= 4 else { return nil }
    for index in 0...(bytes.count - 4)
    where bytes[index] == 13 && bytes[index + 1] == 10 && bytes[index + 2] == 13 && bytes[index + 3] == 10 {
      return index
    }
    return nil
  }

  private func wrote(_ count: Int, _ error: NWError?, generation: Int) {
    let failure: String? = state.withLock { state in
      guard state.generation == generation else { return nil }
      state.pendingBytes -= count
      if let error { return Self.words(error) }
      state.status.picturesSent += 1
      state.status.bytesSent += count
      return nil
    }
    if let failure { fail(failure, generation: generation) }
  }

  /// Give this connection up and try a new one in a moment.
  private func fail(_ words: String, generation: Int) {
    let connection: NWConnection? = state.withLock { state in
      guard !state.isClosed, state.generation == generation, state.step != .waitingToRetry else { return nil }
      state.step = .waitingToRetry
      state.status.isLive = false
      state.status.lastError = words
      state.status.state = "not connected: \(words) Trying again."
      defer { state.connection = nil }
      return state.connection
    }
    guard let connection else { return }
    connection.cancel()
    queue.asyncAfter(deadline: .now() + Self.retryDelay) { [weak self] in
      self?.state.withLock { state in
        // The next picture opens a new connection.
        if !state.isClosed, state.generation == generation, state.step == .waitingToRetry { state.step = .idle }
      }
    }
  }

  private static func words(_ error: NWError) -> String {
    switch error {
    case .posix(let code): String(cString: strerror(code.rawValue)) + "."
    default: error.localizedDescription
    }
  }
}
