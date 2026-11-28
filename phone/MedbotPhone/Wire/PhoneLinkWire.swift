import Foundation

/// "medbot phone link v1", the app's half (docs/phone-robot-link.md): the
/// phone on the robot and the robot's Jetson, over the USB cable. The app is
/// the server (PhoneLinkServer, TCP port 47810 on the loopback address, where
/// usbmuxd brings the Jetson's connection). The bridge on the Jetson
/// (onboard/phone_bridge.py) passes the phone's state on to the watchdog.
///
/// A frame: "MBPL", version 1, kind, body length (u16 LE, at most 1024), a JSON
/// object, CRC-32 (IEEE, as zlib's) of all that, u32 LE. Kind 1: the phone's
/// state, phone to robot, 10 a second. Kind 2: the robot's answer, twice a second.
/// Foundation only: the laptop compiles and tests it (phone/Tests/LinkSample).
nonisolated enum PhoneLinkWire {
  static let magic = Data("MBPL".utf8)
  static let version: UInt8 = 1
  static let kindState: UInt8 = 1
  static let kindAnswer: UInt8 = 2
  static let maxBody = 1024
  static let headerSize = 8
  static let port: UInt16 = 47810
  /// Frames a second (the contract: 5 to 10).
  static let rate = 10.0
  /// No answer from the robot for this long: close the connection and listen again.
  static let answerSilenceS = 3.0
  /// A depth report older than this is "unknown" (the contract: 0.5 s).
  static let aheadMaxAgeS = 0.5
  /// A sector the phone does not see may hold a thing this near (AheadSectors.covered):
  /// not seen is not clear (as the laptop's corridor check, nav/guard.py).
  static let nearM: Float = 0.12
  /// A sector with less of its pixels trusted is not seen (as nav/guard.py's min_confidence).
  static let minConfidence: Float = 0.2
  /// Half the corridor's width: the robot's body and a margin (the contract: 0.6 m wide).
  static let corridorHalfM: Float = 0.30

  // MARK: frames

  static func frame(kind: UInt8, body: Data) -> Data? {
    guard body.count <= maxBody else { return nil }
    var data = magic
    data.append(version)
    data.append(kind)
    data.append(UInt8(body.count & 0xFF))
    data.append(UInt8(body.count >> 8))
    data.append(body)
    let crc = crc32(data)
    for shift in stride(from: 0, to: 32, by: 8) { data.append(UInt8((crc >> UInt32(shift)) & 0xFF)) }
    return data
  }

  private static let table: [UInt32] = (0..<256).map { n in
    var c = UInt32(n)
    for _ in 0..<8 { c = c & 1 != 0 ? 0xEDB8_8320 ^ (c >> 1) : c >> 1 }
    return c
  }

  /// CRC-32, IEEE, as zlib's crc32.
  static func crc32(_ data: Data) -> UInt32 {
    var c: UInt32 = 0xFFFF_FFFF
    for byte in data { c = table[Int((c ^ UInt32(byte)) & 0xFF)] ^ (c >> 8) }
    return c ^ 0xFFFF_FFFF
  }

  // MARK: the phone's state (kind 1)

  /// The interview's state, as the robot reads it.
  enum Interview: String, Sendable { case none, running, ended, unknown }

  /// The nearest thing ahead.
  enum Ahead: Equatable, Sendable {
    case metres(Float)
    /// Nothing in the corridor as far as it is seen.
    case clear
    /// Not known. Never the same as clear.
    case unknown
  }

  struct State: Equatable, Sendable {
    var seq: UInt32
    /// The phone's monotonic clock when sent (ProcessInfo.systemUptime).
    var clock: Double?
    var interview: Interview = .unknown
    /// With .ended only: done, no_answer, person_left, operator, error, unknown.
    var reason: String?
    /// Seconds since the interview last changed.
    var since: Double?
    var ahead: Ahead = .unknown
    /// The phone has no person detector: nil.
    var person: Bool?
    var aheadAge: Double?

    /// The JSON body, keys in the contract's order.
    func body() -> Data {
      var parts = ["\"seq\":\(seq)", "\"clock\":\(PhoneLinkWire.number(clock, 3))", "\"interview\":\"\(interview.rawValue)\""]
      if interview == .ended { parts.append("\"reason\":\"\(PhoneLinkWire.reason(reason))\"") }
      parts.append("\"since\":\(PhoneLinkWire.number(since, 2))")
      switch ahead {
      case .metres(let m) where m.isFinite && m >= 0: parts.append("\"ahead\":\(PhoneLinkWire.number(Double(m), 2))")
      case .clear: parts.append("\"ahead\":\"clear\"")
      default: parts.append("\"ahead\":\"unknown\"")
      }
      parts.append("\"person\":\(person.map { $0 ? "true" : "false" } ?? "null")")
      let age: Double? = if case .metres = ahead { aheadAge } else if ahead == .clear { aheadAge } else { nil }
      parts.append("\"ahead_age\":\(PhoneLinkWire.number(age, 3))")
      return Data(("{" + parts.joined(separator: ",") + "}").utf8)
    }

    func frame() -> Data? { PhoneLinkWire.frame(kind: PhoneLinkWire.kindState, body: body()) }
  }

  static let reasons: Set<String> = ["done", "no_answer", "person_left", "operator", "error", "unknown"]
  static func reason(_ value: String?) -> String { value.flatMap { reasons.contains($0) ? $0 : nil } ?? "unknown" }

  /// A finite number with at most `digits` decimals, or null. "812.25", not "812.250".
  static func number(_ value: Double?, _ digits: Int) -> String {
    guard let value, value.isFinite else { return "null" }
    let scale = pow(10.0, Double(digits))
    let rounded = (value * scale).rounded() / scale
    if rounded == rounded.rounded(), abs(rounded) < 1e15 { return String(Int64(rounded)) }
    var text = String(format: "%.\(digits)f", rounded)
    while text.hasSuffix("0") { text.removeLast() }
    return text
  }

  /// "ahead" from the newest report: the nearest thing in the corridor straight ahead.
  /// - unknown: no report, the report cannot be trusted (why), the depth is older than
  ///   aheadMaxAgeS, or tracking is not normal.
  /// - a sector the phone does not see counts as a thing at nearM: not seen is not clear.
  /// - clear: every sector seen, nothing in the corridor.
  static func ahead(from report: AheadSectors.Report?, age: Double?, trackingNormal: Bool) -> (Ahead, Double?) {
    guard let report, report.why == nil, let age, age >= 0, age <= aheadMaxAgeS, trackingNormal,
      !report.distance.isEmpty, report.left > report.right
    else { return (.unknown, nil) }
    let n = report.distance.count
    let step = (report.left - report.right) / Float(n) * .pi / 180
    var nearest: Float?
    for i in 0..<n {
      let middle = report.left * .pi / 180 - (Float(i) + 0.5) * step
      let edges = (middle - step / 2, middle + step / 2)
      let seen = report.confidence[i] >= minConfidence && report.seen[i] > 0
      let r: Float
      if !seen {
        r = nearM
      } else if let d = report.distance[i] {
        r = max(d, 0.01)
      } else {
        continue
      }
      // In the corridor: some of the sector's width at r is within corridorHalfM of the middle line.
      let lo = r * sin(edges.0), hi = r * sin(edges.1)
      guard lo <= corridorHalfM && hi >= -corridorHalfM else { continue }
      nearest = min(nearest ?? .infinity, r)
    }
    return (nearest.map { .metres($0) } ?? .clear, age)
  }

  // MARK: the robot's answer (kind 2)

  struct Answer: Equatable, Sendable {
    var seq: UInt32?
    var heard: Int
    var bad: Int
    /// The watchdog answered the bridge in the last 1.5 s.
    var watchdogHears: Bool
    /// drive, back, wait, probe, listen, hold, unknown.
    var state: String
    var leg: Int
  }

  static let states: Set<String> = ["drive", "back", "wait", "probe", "listen", "hold", "unknown"]

  /// A kind 2 body. Unknown keys are ignored; a wrong value is "not known".
  static func answer(_ body: Data) -> Answer? {
    guard let object = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else { return nil }
    func int(_ key: String) -> Int? {
      guard let n = object[key] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
      let d = n.doubleValue
      return d.isFinite && d == d.rounded() && d >= 0 && d < 1e12 ? Int(d) : nil
    }
    let state = (object["state"] as? String).flatMap { states.contains($0) ? $0 : nil } ?? "unknown"
    return Answer(
      seq: int("seq").flatMap { $0 <= Int(UInt32.max) ? UInt32($0) : nil }, heard: int("heard") ?? 0, bad: int("bad") ?? 0,
      watchdogHears: object["watchdog"] as? String == "hears", state: state, leg: int("leg") ?? 0)
  }

  /// Bytes in, frames out, as the bridge's Reader: a frame that does not check is
  /// dropped and counted (bad), and the reader looks for the next magic.
  struct Reader: Sendable {
    private var buffer = Data()
    private(set) var good = 0
    private(set) var bad = 0
    private var skipping = false

    init() {}

    private mutating func skip(_ n: Int) {
      buffer = Data(buffer.dropFirst(n))  // indices from 0 again
      if !skipping {
        bad += 1
        skipping = true
      }
    }

    mutating func feed(_ data: Data) -> [(kind: UInt8, body: Data)] {
      buffer.append(data)
      var out: [(kind: UInt8, body: Data)] = []
      while true {
        guard let at = buffer.range(of: PhoneLinkWire.magic)?.lowerBound else {
          if buffer.count > 3 { skip(buffer.count - 3) }  // keep a magic split across reads
          return out
        }
        if at > 0 { skip(at) }
        skipping = false
        guard buffer.count >= PhoneLinkWire.headerSize else { return out }
        let version = buffer[4], kind = buffer[5]
        let n = Int(buffer[6]) | Int(buffer[7]) << 8
        if version != PhoneLinkWire.version || n > PhoneLinkWire.maxBody {
          skip(1)
          continue
        }
        let end = PhoneLinkWire.headerSize + n + 4
        guard buffer.count >= end else { return out }
        let head = buffer.prefix(PhoneLinkWire.headerSize + n)
        let crc = buffer[(PhoneLinkWire.headerSize + n)..<end].reversed().reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
        if crc != PhoneLinkWire.crc32(Data(head)) {
          skip(1)
          continue
        }
        let body = Data(buffer[PhoneLinkWire.headerSize..<(PhoneLinkWire.headerSize + n)])
        buffer = Data(buffer.dropFirst(end))
        guard (try? JSONSerialization.jsonObject(with: body)) is [String: Any] else {
          bad += 1
          continue
        }
        good += 1
        out.append((kind, body))
      }
    }
  }
}
