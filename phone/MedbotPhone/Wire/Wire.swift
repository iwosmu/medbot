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
}

nonisolated enum TrackState: String, Sendable, CaseIterable {
  case normal
  case limitedInitializing = "limited:initializing"
  case limitedExcessiveMotion = "limited:excessive_motion"
  case limitedInsufficientFeatures = "limited:insufficient_features"
  case limitedRelocalizing = "limited:relocalizing"
  case notAvailable = "not_available"
}

/// v1 always sends .none. .relocalized is for the saved ARWorldMap (later).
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

  /// nil when a number is not finite: JSON cannot carry it, and a receiver
  /// must never get an invented pose in its place.
  func encoded() -> Data? {
    let numbers = [ts, wall] + (0..<3).map { Double(p[$0]) } + (0..<4).map { Double(q[$0]) }
    guard numbers.allSatisfy(\.isFinite) else { return nil }
    let ahead = front.flatMap { $0.isFinite && $0 >= 0 ? "\(($0 * 100).rounded() / 100)" : nil } ?? "null"
    let text =
      #"{"v":\#(Wire.version),"t":"pose","seq":\#(seq),"session":"\#(session.uuidString)","#
      + #""ts":\#(ts),"wall":\#(wall),"p":[\#(p.x),\#(p.y),\#(p.z)],"#
      + #""q":[\#(q.x),\#(q.y),\#(q.z),\#(q.w)],"track":"\#(track.rawValue)","map":"\#(map.rawValue)","#
      + #""front":\#(ahead)}"#
    return Data(text.utf8)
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
