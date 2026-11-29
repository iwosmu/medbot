import Foundation

// A find: what the phone gathered about a person while there was no
// connection. Where it was, pictures, and the interview as text. It is
// written on the phone (FindStore) and goes to the laptop when the link is
// back ("medbot phone find v1"; the laptop's half is src/medbot/phonefind.py):
//
//     phone  -> {"v":1,"t":"find","session":"<uuid>","id":"<uuid>","bytes":<n>,"pictures":[<n1>,<n2>,...]}\n
//     laptop -> {"v":1,"t":"go"}\n   or {"v":1,"t":"have","id":"<uuid>"}\n   or {"v":1,"t":"refused","why":"..."}\n
//     phone  -> <n> bytes: the record (the JSON below), then each picture's bytes, in order
//     laptop -> {"v":1,"t":"received","id":"<uuid>","tag":"<name>" or null,"pictures":<k>,"turns":<m>}\n
//
// "have": the laptop has this find already (an upload whose last answer was
// lost): the phone marks it sent and sends nothing.
//
// No sound is kept or sent: the words only.
//
// Foundation only, so the laptop can compile it (tests/test_phone_find.py).

/// Where the phone was, in the frame of its AR session.
nonisolated struct FindPlace: Sendable, Equatable, Codable {
  /// Position, metres: x, y, z.
  var p: [Double]
  /// Orientation, a unit quaternion: x, y, z, w.
  var q: [Double]
  /// "relocalized": the frame is the saved place's, and the laptop's map shares it. Anything else: the frame
  /// is this session's own, and the position says nothing on the map.
  var map: String
  /// The saved place's id, with "relocalized" only.
  var place: String?
  var track: String
}

nonisolated struct FindPicture: Sendable, Equatable, Codable {
  var name: String
  /// The phone's clock when it was taken, seconds since 1970.
  var wall: Double
  var bytes: Int
}

nonisolated struct FindRecord: Sendable, Equatable, Codable {
  var v = FindWire.version
  var id: String
  /// The pose stream's session: the laptop takes a find only from the phone it follows.
  var session: String
  /// The phone's clock, seconds since 1970.
  var started: Double
  var ended: Double
  /// Why the interview ended, in the link's words: done, no_answer, person_left, operator, error.
  var reason: String
  var language: String
  /// What turned the person's speech into text, e.g. "apple, on device".
  var hearing: String
  /// nil: the phone did not know where it was.
  var place: FindPlace?
  var turns: [InterviewTurn]
  var pictures: [FindPicture]

  func encoded() -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    return (try? encoder.encode(self)) ?? Data("{}".utf8)
  }

  static func decoded(_ data: Data) -> FindRecord? { try? JSONDecoder().decode(FindRecord.self, from: data) }
}

nonisolated enum FindWire {
  static let version = 1
  static let maxLine = 16 * 1024
  static let maxWords = 300
  /// What the laptop takes at most (src/medbot/phonefind.py): more is not sent.
  static let maxPictures = 8
  static let maxPictureBytes = 2 * 1024 * 1024

  /// medbot's find port: the pose port + 2 (47800 -> 47802), after the scan's.
  static func port(posePort: UInt16) -> UInt16 { posePort >= .max - 1 ? posePort : posePort + 2 }

  /// The first line, with its newline.
  static func header(session: String, id: String, bytes: Int, pictures: [Int]) -> Data {
    let sizes = pictures.map(String.init).joined(separator: ",")
    return Data("{\"v\":\(version),\"t\":\"find\",\"session\":\"\(session)\",\"id\":\"\(id)\",\"bytes\":\(bytes),\"pictures\":[\(sizes)]}\n".utf8)
  }

  enum Answer: Equatable, Sendable {
    case go
    /// The laptop has this find already.
    case have
    case refused(String)
    /// The laptop has it: the tag it made on the map (nil: none, the place was not known), and what it kept.
    case received(tag: String?, pictures: Int, turns: Int)
  }

  /// One line from the laptop, without its newline. nil: not a line of this wire.
  static func answer(_ line: Data, id: String) -> Answer? {
    guard line.count <= maxLine,
      let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
      object["v"] as? Int == version, let kind = object["t"] as? String
    else { return nil }
    switch kind {
    case "go": return .go
    case "refused": return .refused((object["why"] as? String).map(clean) ?? "no reason given")
    case "have": return (object["id"] as? String)?.lowercased() == id.lowercased() ? .have : nil
    case "received":
      guard (object["id"] as? String)?.lowercased() == id.lowercased(),
        let pictures = object["pictures"] as? Int, let turns = object["turns"] as? Int
      else { return nil }
      return .received(tag: (object["tag"] as? String).map(clean), pictures: pictures, turns: turns)
    default: return nil
    }
  }

  /// Text from the network, as the screen may show it: no control characters, not too long.
  static func clean(_ text: String) -> String {
    String(String(text.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }).prefix(maxWords))
  }
}
