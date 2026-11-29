import Foundation

// "medbot phone pose v1". One UDP datagram is one UTF-8 JSON object.
// The format is fixed in phone/README.md; phone/receiver.py is the reference
// parser. This file uses Foundation only, so the laptop can compile it and
// check it against the parser (tests/test_phone_wire.py).

nonisolated enum Wire {
  static let version = 1
  static let defaultPort: UInt16 = 47800
  static let rateRange = 10...60
  static let defaultRate = 30
  /// The Bonjour service the laptop's bridge (phone/mac-bridge) advertises
  /// for the link that needs no shared wifi.
  static let bonjourType = "_medbot-pose._udp"
  static let bonjourName = "medbot"
  /// The service medbot itself announces with --announce (src/medbot/announce.py):
  /// Connect looks for it beside the addresses it knows.
  static let laptopType = "_medbot-laptop._udp"

  /// True for a Tailscale address: IPv4 in 100.64.0.0/10, IPv6 in
  /// fd7a:115c:a1e0::/48, or a MagicDNS name that ends in ".ts.net".
  /// Packets to it must go through the Tailscale tunnel (a utun interface),
  /// so the app must not pin its sockets to the wifi for such a target.
  static func isTailnet(_ host: String) -> Bool {
    var name = host.trimmingCharacters(in: .whitespaces).lowercased()
    if name.hasPrefix("[") && name.hasSuffix("]") { name = String(name.dropFirst().dropLast()) }
    if let percent = name.firstIndex(of: "%") { name = String(name[..<percent]) }
    if name.hasSuffix(".") { name = String(name.dropLast()) }
    if name.hasSuffix(".ts.net") { return true }
    if name.hasPrefix("fd7a:115c:a1e0:") { return true }
    let parts = name.split(separator: ".", omittingEmptySubsequences: false)
    guard parts.count == 4 else { return false }
    let numbers = parts.compactMap { part -> Int? in
      guard !part.isEmpty, part.count <= 3, part.allSatisfy(\.isASCII), part.allSatisfy(\.isNumber) else { return nil }
      return Int(part).flatMap { (0...255).contains($0) ? $0 : nil }
    }
    guard numbers.count == 4 else { return false }
    return numbers[0] == 100 && (64...127).contains(numbers[1])
  }

  /// The laptop addresses the person typed, in order of preference:
  /// separated by commas, spaces or semicolons, each once.
  static func addresses(_ typed: String) -> [String] {
    var seen = Set<String>()
    return typed.split(whereSeparator: { $0 == "," || $0 == ";" || $0.isWhitespace })
      .map(String.init)
      .filter { seen.insert($0.lowercased()).inserted }
  }

  /// Every address Connect tries at once: what is typed, then the addresses
  /// that answered before, then the laptop's possible addresses over the cable.
  /// Each once, in that order.
  static func candidates(typed: String, recent: [String], cable: [String]) -> [String] {
    addresses((addresses(typed) + recent + cable).joined(separator: ","))
  }
}

/// The rules for the links to the laptop. The phone sends every pose to
/// every laptop address at once, one UDP link each, so a path that dies
/// costs no gap while another one lives. (A Tailscale path that switched from
/// direct to its relay was seen to drop 5 s of poses, 2026-11-28.)
/// "Heard" means an ack from the laptop for this session (AckMessage).
nonisolated enum LinkRules {
  /// Acks came and stopped this long ago: that path is not heard.
  static let silence: TimeInterval = 3
  /// The least time between two new connections on one link.
  static let reopenEvery: TimeInterval = 5

  /// A link whose acks stopped opens a new connection, which looks the
  /// laptop up again. No ack ever: an old receiver that sends none, or a
  /// dead address; keep sending, open nothing.
  static func reopens(now: TimeInterval, openedAt: TimeInterval, lastAck: TimeInterval?) -> Bool {
    guard let lastAck else { return false }
    return now - lastAck > silence && now - openedAt > reopenEvery
  }

  /// The wait before a new connection after failures in a row: 1 s, 2 s,
  /// 4 s, then 5 s.
  static func retryDelay(afterFailures failures: Int) -> TimeInterval {
    min(reopenEvery, pow(2, Double(max(0, failures - 1))))
  }

  /// Which address the camera picture goes to. heardAt: per address, when
  /// its last ack for this session came (nil: none). The picture stays where
  /// it is while that address is heard, else goes to the first address that
  /// is heard; with none heard it stays (or starts on the first).
  static func cameraAddress(current: Int?, heardAt: [TimeInterval?], now: TimeInterval) -> Int? {
    guard !heardAt.isEmpty else { return nil }
    func heard(_ index: Int) -> Bool { heardAt[index].map { now - $0 <= silence } ?? false }
    if let current, heardAt.indices.contains(current), heard(current) { return current }
    if let first = heardAt.indices.first(where: heard) { return first }
    if let current, heardAt.indices.contains(current) { return current }
    return 0
  }
}

nonisolated enum TrackState: String, Sendable, CaseIterable {
  case normal
  case limitedInitializing = "limited:initializing"
  case limitedExcessiveMotion = "limited:excessive_motion"
  case limitedInsufficientFeatures = "limited:insufficient_features"
  case limitedRelocalizing = "limited:relocalizing"
  case notAvailable = "not_available"
}

/// .relocalized: the pose is in the saved place's frame (PlaceStore).
nonisolated enum MapState: String, Sendable {
  case none
  case relocalized
}

nonisolated enum Mount: String, Sendable {
  case landscapeLeft = "landscape_left"
  case landscapeRight = "landscape_right"
  case portrait
}

nonisolated struct PoseMessage: Sendable {
  var seq: Int
  var session: UUID
  /// ARFrame.timestamp, seconds.
  var ts: Double
  /// Unix time on the phone, seconds.
  var wall: Double
  /// Position in metres.
  var p: SIMD3<Float>
  /// Rotation as a unit quaternion: x, y, z, w.
  var q: SIMD4<Float>
  var track: TrackState
  var map: MapState = .none
  /// Added after the first v1 (receivers ignore unknown keys): metres to the
  /// nearest thing ahead, or nil (sent as null) when there is no reading.
  var front: Float?
  /// Added after the first v1: the saved place's id. Sent only while "map"
  /// is "relocalized", so a receiver can tell one saved place from another.
  var place: UUID? = nil
  /// Added after the first v1: the "ahead" report (AheadSectors), about 10
  /// a second; the newest one goes with every pose, its age grown. nil: left out.
  var ahead: AheadMessage? = nil
  /// Added after the first v1: the phone's own interview without connection
  /// (Offline/OfflineRoutine.swift; medbot shows it in the call card). nil: left out.
  var interview: InterviewMessage? = nil

  /// nil when a number is not finite: JSON cannot carry it, and a receiver
  /// must never get an invented pose in its place.
  func encoded() -> Data? {
    let numbers = [ts, wall] + (0..<3).map { Double(p[$0]) } + (0..<4).map { Double(q[$0]) }
    guard numbers.allSatisfy(\.isFinite) else { return nil }
    let frontText = front.flatMap { $0.isFinite && $0 >= 0 ? "\(($0 * 100).rounded() / 100)" : nil } ?? "null"
    let text =
      #"{"v":\#(Wire.version),"t":"pose","seq":\#(seq),"session":"\#(session.uuidString)","#
      + #""ts":\#(ts),"wall":\#(wall),"p":[\#(p.x),\#(p.y),\#(p.z)],"#
      + #""q":[\#(q.x),\#(q.y),\#(q.z),\#(q.w)],"track":"\#(track.rawValue)","map":"\#(map.rawValue)","#
      + #""front":\#(frontText)"#
    let placeText: String = map == .relocalized ? place.map { #","place":"\#($0.uuidString)""# } ?? "" : ""
    let aheadText: String = ahead.map { #","ahead":"# + $0.json } ?? ""
    let interviewText: String = interview.map { #","interview":"# + $0.json } ?? ""
    return Data((text + placeText + aheadText + interviewText + "}").utf8)
  }
}

/// The pose's "interview": {"state":"none|running|ended","why":"done"|null,"since":<unix s>}.
/// why only with "ended": the end's reason in the cable link's words (InterviewEnd.robotReason).
nonisolated struct InterviewMessage: Sendable, Equatable {
  var state: String
  var why: String?
  /// Unix seconds when the state last changed.
  var since: Double

  var json: String {
    let whyText = state == "ended" ? why.map(jsonString) ?? "null" : "null"
    let sinceText = since.isFinite ? String(format: "%.1f", since) : "null"
    return #"{"state":\#(jsonString(state)),"why":\#(whyText),"since":\#(sinceText)}"#
  }
}

nonisolated struct HelloMessage: Sendable {
  var session: UUID
  var device: String
  var app: String
  var rate: Int
  var mount: Mount

  func encoded() -> Data {
    let text =
      #"{"v":\#(Wire.version),"t":"hello","session":"\#(session.uuidString)","#
      + #""device":\#(jsonString(device)),"app":\#(jsonString(app)),"rate":\#(rate),"mount":"\#(mount.rawValue)"}"#
    return Data(text.utf8)
  }
}

/// Laptop to phone, once a second while poses arrive: "I hear you".
/// Sent to the address and port the pose datagrams came from.
nonisolated struct AckMessage: Sendable, Equatable {
  /// The session id the laptop heard last.
  var session: UUID
  /// The newest seq it heard.
  var seq: Int
  /// Poses it heard in the last second.
  var heard: Int
  /// The laptop's unix time, seconds.
  var wall: Double
  /// The call card's switch "Talk to the person when the link is lost"; nil:
  /// the laptop leaves it to the phone (src/medbot/phonepose.py).
  var talkWhenLost: Bool?

  /// nil for anything that is not a v1 ack. Unknown keys are ignored.
  init?(datagram: Data) {
    guard let object = try? JSONSerialization.jsonObject(with: datagram) as? [String: Any],
      // NSNumber also holds true and false; they are not numbers on the wire.
      let numbers = Optional(object.compactMapValues { value -> Double? in
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
        return number.doubleValue
      }),
      numbers["v"] == Double(Wire.version), object["t"] as? String == "ack",
      let session = (object["session"] as? String).flatMap(UUID.init(uuidString:)),
      let seq = numbers["seq"], let heard = numbers["heard"], let wall = numbers["wall"],
      seq >= 0, seq == seq.rounded(), seq < 1e15, heard >= 0, heard == heard.rounded(), heard < 1e9, wall.isFinite
    else { return nil }
    self.session = session
    self.seq = Int(seq)
    self.heard = Int(heard)
    self.wall = wall
    if let flag = object["talk_when_lost"] as? NSNumber, CFGetTypeID(flag) == CFBooleanGetTypeID() {
      talkWhenLost = flag.boolValue
    }
  }
}

/// A JSON string literal, quotes included.
nonisolated func jsonString(_ value: String) -> String {
  var out = "\""
  for scalar in value.unicodeScalars {
    switch scalar {
    case "\"": out += "\\\""
    case "\\": out += "\\\\"
    case "\n": out += "\\n"
    case "\r": out += "\\r"
    case "\t": out += "\\t"
    default:
      if scalar.value < 0x20 {
        let hex = String(scalar.value, radix: 16)
        out += "\\u" + String(repeating: "0", count: 4 - hex.count) + hex
      } else {
        out.unicodeScalars.append(scalar)
      }
    }
  }
  return out + "\""
}
