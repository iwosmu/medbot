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

  /// Write a find and its pictures. The record names the pictures it was given, in order. false: the disk refused.
  @discardableResult
  func save(_ record: FindRecord, pictures: [Data]) -> Bool {
    var record = record
    let kept = Array(pictures.prefix(FindWire.maxPictures).filter { !$0.isEmpty && $0.count <= FindWire.maxPictureBytes })
    record.pictures = kept.enumerated().map { index, data in
      FindPicture(name: "p\(index + 1).jpg", wall: index < record.pictures.count ? record.pictures[index].wall : record.started, bytes: data.count)
    }
    let home = place(record.id)
    do {
      try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
      for (picture, data) in zip(record.pictures, kept) {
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

  /// How many finds are on the phone, and how many of them the laptop does not have yet.
  func count() -> (all: Int, unsent: Int) {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    let all = names.filter { FileManager.default.fileExists(atPath: place($0).appendingPathComponent("find.json").path) }.count
    return (all, unsent().count)
  }
}
