import Foundation

/// "medbot phone scan v1", the app's half: the scan goes to medbot's scan
/// listener (medbot --phone-scan) over TCP. The laptop's half, and the
/// checks it makes, are in src/medbot/phonescan.py.
///
///     phone  -> {"v":1,"t":"scan","session":"<uuid>","bytes":<n>}\n
///     laptop -> {"v":1,"t":"go"}\n   or {"v":1,"t":"refused","why":"..."}\n
///     phone  -> <n> bytes: the PLY file, as Export writes it
///     laptop -> {"v":1,"t":"received","bytes":<n>,"points":<count>}\n
///     laptop -> {"v":1,"t":"done","map":{"name","version","width_m","height_m",...}}\n
///               or {"v":1,"t":"failed","why":"..."}\n
nonisolated enum ScanWire {
  static let version = 1
  /// The longest line the app reads from the laptop.
  static let maxLine = 16 * 1024
  /// The longest reason from the laptop the screen shows.
  static let maxWords = 300

  /// medbot's scan port, unless the launch argument scanPort says another:
  /// the pose port + 1 (47800 -> 47801).
  static func port(posePort: UInt16) -> UInt16 {
    posePort == .max ? posePort : posePort + 1
  }

  /// The first line, with its newline.
  static func header(session: UUID, bytes: Int) -> Data {
    Data("{\"v\":\(version),\"t\":\"scan\",\"session\":\"\(session.uuidString)\",\"bytes\":\(bytes)}\n".utf8)
  }

  struct MapMade: Equatable, Sendable {
    var name: String
    var version: Int
    var widthM: Double
    var heightM: Double
    /// A note from the map maker, e.g. that the scan was not in a saved place.
    var note: String?
  }

  enum Answer: Equatable, Sendable {
    case go
    case refused(String)
    case received(bytes: Int, points: Int)
    case done(MapMade)
    case failed(String)
    /// An interview made without connection is in the mission folder (again: it was there already).
    case filed(id: String, answers: Int, again: Bool)
  }

  /// An interview's first line (src/medbot/voice/offline.py): then the JSON's bytes, then the sound's.
  static func interviewHeader(session: UUID, id: String, json: Int, audio: Int) -> Data {
    Data("{\"v\":\(version),\"t\":\"interview\",\"session\":\"\(session.uuidString)\",\"id\":\"\(id)\",\"json\":\(json),\"audio\":\(audio)}\n".utf8)
  }

  /// One line from the laptop, without its newline. nil: not a line of this
  /// wire (another version, or rubbish).
  static func answer(_ line: Data) -> Answer? {
    guard line.count <= maxLine,
      let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
      object["v"] as? Int == version, let kind = object["t"] as? String
    else { return nil }
    switch kind {
    case "go":
      return .go
    case "refused":
      return .refused(words(object["why"]))
    case "failed":
      return .failed(words(object["why"]))
    case "filed":
      guard let id = object["id"] as? String, let answers = object["answers"] as? Int else { return nil }
      return .filed(id: clean(id), answers: answers, again: object["again"] as? Bool ?? false)
    case "received":
      guard let bytes = object["bytes"] as? Int, let points = object["points"] as? Int else { return nil }
      return .received(bytes: bytes, points: points)
    case "done":
      guard let map = object["map"] as? [String: Any], let name = map["name"] as? String,
        let version = map["version"] as? Int,
        let width = (map["width_m"] as? NSNumber)?.doubleValue, let height = (map["height_m"] as? NSNumber)?.doubleValue,
        width.isFinite, height.isFinite
      else { return nil }
      let note = object["note"] as? String
      return .done(
        MapMade(
          name: clean(name), version: version, widthM: width, heightM: height,
          note: note.map(clean)))
    default:
      return nil
    }
  }

  /// "14.5 × 12.2 m".
  static func size(_ map: MapMade) -> String {
    String(format: "%.1f × %.1f m", map.widthM, map.heightM)
  }

  private static func words(_ value: Any?) -> String {
    (value as? String).map(clean) ?? "no reason given"
  }

  /// Text from the network, as the screen may show it: no control characters, not too long.
  private static func clean(_ text: String) -> String {
    String(String(text.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }).prefix(maxWords))
  }
}
