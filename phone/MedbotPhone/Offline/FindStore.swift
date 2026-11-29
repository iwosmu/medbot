import Foundation

/// The finds on the phone's disk: Documents/Finds/<id>/find.json and its
/// pictures. A find stays here until the laptop has said it has it, and after
/// (a file named "sent" marks it): nothing gathered about a person is lost
/// because a link was. Words and pictures only; no sound is written.
nonisolated struct FindStore: Sendable {
  let folder: URL

  init(folder: URL) { self.folder = folder }

  /// The app's own: Documents/Finds.
  static func inDocuments() -> FindStore {
    let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first ?? FileManager.default.temporaryDirectory
    return FindStore(folder: documents.appendingPathComponent("Finds", isDirectory: true))
  }

  private func place(_ id: String) -> URL { folder.appendingPathComponent(id.lowercased(), isDirectory: true) }

  /// Can this picture be kept: is it one the laptop takes (FindWire)? An empty one, or one over the limit, is not.
  static func keeps(_ picture: Data) -> Bool { !picture.isEmpty && picture.count <= FindWire.maxPictureBytes }

  /// Write a find and its pictures. `record.pictures` says when each of `pictures` was taken, in the same order.
  /// A picture that cannot be kept (`keeps`) is left out, and so is any after the first FindWire.maxPictures:
  /// the record names the ones written, each with its own time. false: the disk refused.
  @discardableResult
  func save(_ record: FindRecord, pictures: [Data]) -> Bool {
    var record = record
    // Each picture with its own time first, and only then the ones that cannot be kept are left out: the other
    // way round, every picture after one that was left out got the time of the one before it.
    let taken = pictures.enumerated().map { index, data in (data: data, wall: index < record.pictures.count ? record.pictures[index].wall : record.started) }
    let kept = Array(taken.filter { Self.keeps($0.data) }.prefix(FindWire.maxPictures))
    record.pictures = kept.enumerated().map { index, picture in FindPicture(name: "p\(index + 1).jpg", wall: picture.wall, bytes: picture.data.count) }
    let home = place(record.id)
    do {
      try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
      for (picture, data) in zip(record.pictures, kept.map(\.data)) {
        try data.write(to: home.appendingPathComponent(picture.name), options: .atomic)
      }
      try record.encoded().write(to: home.appendingPathComponent("find.json"), options: .atomic)  // last: a find with no record is not one
      return true
    } catch {
      return false
    }
  }

  /// A find as it is sent: the record's bytes and each picture's. nil: it cannot be read whole.
  func load(_ id: String) -> (record: Data, pictures: [Data])? {
    let home = place(id)
    guard let data = try? Data(contentsOf: home.appendingPathComponent("find.json")), let record = FindRecord.decoded(data) else { return nil }
    var pictures: [Data] = []
    for picture in record.pictures {
      guard let bytes = try? Data(contentsOf: home.appendingPathComponent(picture.name)), bytes.count == picture.bytes else { return nil }
      pictures.append(bytes)
    }
    return (data, pictures)
  }

  /// The finds the laptop has not said it has, oldest first.
  func unsent() -> [String] {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    return names.filter { name in
      FileManager.default.fileExists(atPath: place(name).appendingPathComponent("find.json").path)
        && !FileManager.default.fileExists(atPath: place(name).appendingPathComponent("sent").path)
    }.sorted { started($0) < started($1) }
  }

  private func started(_ id: String) -> Double {
    (try? Data(contentsOf: place(id).appendingPathComponent("find.json"))).flatMap(FindRecord.decoded)?.started ?? 0
  }

  func markSent(_ id: String) {
    try? Data().write(to: place(id).appendingPathComponent("sent"))
  }

  /// One find, for the list on the screen: counts only, never the words.
  struct Info: Sendable, Equatable, Identifiable {
    let id: String
    let started: Date
    /// The link's words: done, no_answer, person_left, operator, error.
    let reason: String
    /// The person's turns that have words.
    let answers: Int
    let pictures: Int
    /// The phone knew where it was on the laptop's map.
    let onMap: Bool
    /// The laptop said it has it.
    let sent: Bool
  }

  /// Every find on the phone, the newest first.
  func list() -> [Info] {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    return names.compactMap { name -> Info? in
      let home = place(name)
      guard let data = try? Data(contentsOf: home.appendingPathComponent("find.json")), let record = FindRecord.decoded(data) else { return nil }
      return Info(
        id: name, started: Date(timeIntervalSince1970: record.started), reason: record.reason,
        answers: record.turns.filter { $0.channel == "scene" && !$0.text.isEmpty }.count, pictures: record.pictures.count,
        onMap: record.place?.map == "relocalized", sent: FileManager.default.fileExists(atPath: home.appendingPathComponent("sent").path))
    }.sorted { ($0.started, $0.id) > ($1.started, $1.id) }
  }

  /// Delete one find and its pictures from the phone. false: no such find, or the disk refused.
  @discardableResult
  func delete(_ id: String) -> Bool {
    guard !id.isEmpty, !id.contains("/"), !id.hasPrefix(".") else { return false }
    let home = place(id)
    guard FileManager.default.fileExists(atPath: home.appendingPathComponent("find.json").path) else { return false }
    return (try? FileManager.default.removeItem(at: home)) != nil
  }

  /// How many finds are on the phone, and how many of them the laptop does not have yet.
  func count() -> (all: Int, unsent: Int) {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    let all = names.filter { FileManager.default.fileExists(atPath: place($0).appendingPathComponent("find.json").path) }.count
    return (all, unsent().count)
  }
}
