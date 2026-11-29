import Foundation

/// An interview made without connection, on the phone's disk, in the laptop's
/// own format ("medbot.interview/1", src/medbot/voice/interview.py, the file
/// assess/ reads), with what is the phone's own: "made_without_connection",
/// "recognised_on_device", "ended_why", and for each turn where it starts in
/// the sound file ("audio_s"). Beside it the sound, AAC mono in an .m4a, and
/// a ".sent" mark once the laptop has filed it (voice/offline.py).
/// Foundation only: the laptop tests it (phone/Tests/InterviewSample).
nonisolated struct InterviewStore: Sendable {
  let folder: URL

  static var appFolder: URL {
    FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("Interviews", isDirectory: true)
  }

  struct Info: Identifiable, Equatable, Sendable {
    var id: String
    var started: Date
    var answers: Int
    var questions: Int
    var recognisedOnDevice: Bool
    var ended: String
    var hasAudio: Bool
    var sent: Bool
    var json: URL
    var audio: URL?
  }

  func json(_ id: String) -> URL { folder.appendingPathComponent("\(id).json") }
  func audio(_ id: String) -> URL { folder.appendingPathComponent("\(id).m4a") }
  private func sentMark(_ id: String) -> URL { folder.appendingPathComponent("\(id).sent") }

  /// A new id from the time: "ph_20261128T224512Z".
  static func newID(at date: Date) -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.timeZone = TimeZone(identifier: "UTC")
    f.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
    return "ph_" + f.string(from: date)
  }

  func prepare() throws {
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  /// Whole or not at all, and kept from iCloud backup and from other apps (file protection).
  func save(_ data: Data, id: String) throws {
    try prepare()
    try data.write(to: json(id), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
  }

  func list() -> [Info] {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    var out: [Info] = []
    for name in names where name.hasSuffix(".json") {
      let id = String(name.dropLast(5))
      guard let data = try? Data(contentsOf: json(id)),
        let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
        let started = (object["started"] as? String).flatMap(InterviewFile.date)
      else { continue }
      let qa = object["qa"] as? [[String: Any]] ?? []
      let unanswered = object["unanswered"] as? [Any] ?? []
      let sound = FileManager.default.fileExists(atPath: audio(id).path)
      out.append(
        Info(
          id: id, started: started, answers: qa.filter { !(($0["answer"] as? String) ?? "").isEmpty }.count,
          questions: qa.count + unanswered.count, recognisedOnDevice: object["recognised_on_device"] as? Bool ?? false,
          ended: object["ended_why"] as? String ?? "", hasAudio: sound,
          sent: FileManager.default.fileExists(atPath: sentMark(id).path), json: json(id), audio: sound ? audio(id) : nil))
    }
    return out.sorted { ($0.started, $0.id) > ($1.started, $1.id) }
  }

  func markSent(_ id: String) {
    try? Data().write(to: sentMark(id), options: .atomic)
  }

  func delete(_ id: String) {
    for url in [json(id), audio(id), sentMark(id)] { try? FileManager.default.removeItem(at: url) }
  }
}

nonisolated enum InterviewFile {
  static let schema = "medbot.interview/1"

  /// "2026-11-28T22:45:12.345Z", as the laptop writes times (interview.py iso()).
  static func iso(_ at: Double) -> String {
    let date = Date(timeIntervalSince1970: at)
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.timeZone = TimeZone(identifier: "UTC")
    f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
    let ms = Int((at * 1000).rounded(.down)) % 1000
    return f.string(from: date) + String(format: ".%03dZ", ms)
  }

  static func date(_ text: String) -> Date? {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return f.date(from: text) ?? ISO8601DateFormatter().date(from: text)
  }

  /// The file. Times are unix seconds (wall clock). audioStart: when the sound file began; nil: no sound.
  static func make(
    id: String, logic: InterviewLogic, language: String, recognisedOnDevice: Bool, audioStart: Double?
  ) -> Data {
    let started = logic.startedAt ?? 0
    let ended = max(logic.endedAt ?? started, started)
    let turns: [[String: Any]] = logic.turns.map { turn in
      var t: [String: Any] = ["channel": turn.channel, "started": iso(turn.started), "ended": iso(max(turn.ended, turn.started)), "text": turn.text]
      t["audio_s"] = audioStart.map { (max(0, turn.started - $0) * 100).rounded() / 100 } ?? NSNull()
      return t
    }
    let note =
      "Made by the phone by itself while its link to the laptop was lost. robot is what its voice said (its text). scene is the person"
      + (recognisedOnDevice
        ? ", as the phone's own speech recogniser wrote it: it can mishear."
        : ": nothing was written down (no speech model on the phone for this language); the answers are in the sound file only.")
    let object: [String: Any] = [
      "schema": schema,
      "id": id,
      "started": iso(started),
      "ended": iso(ended),
      "language": language,
      "provider": "phone",
      "note": note,
      // What assess/ reads (assess/src/assess/transcript.py).
      "text": "",
      "qa": logic.asked.compactMap { pair in pair.answer.map { ["question": pair.question, "answer": $0] } },
      "unanswered": logic.asked.filter { $0.answer == nil }.map(\.question),
      "turns": turns.enumerated().map { i, t in t.merging(["id": "t_\(i + 1)"]) { a, _ in a } },
      "made_without_connection": true,
      "recognised_on_device": recognisedOnDevice,
      "ended_why": logic.end?.rawValue ?? InterviewEnd.stopped.rawValue,
      "audio": audioStart == nil ? NSNull() : "\(id).m4a" as Any,
    ]
    return (try? JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])) ?? Data()
  }
}
