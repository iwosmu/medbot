import ARKit

/// The one saved place: an ARWorldMap on the phone's disk. A session that
/// loads it and finds its place again has the same origin and axes as the
/// session that saved it. So the pose means the same on every run.
nonisolated enum PlaceStore {
  struct Info: Sendable, Equatable {
    var savedAt: Date
    var bytes: Int
  }

  enum Failure: Error, LocalizedError {
    case nothingSaved
    case notAMap
    case arkit(String)
    case disk(String)

    var errorDescription: String? {
      switch self {
      case .nothingSaved: "No place is saved yet."
      case .notAMap: "The saved file is not a world map. Save the place again."
      case .arkit(let words): "ARKit could not make the map: \(words) Look around the place slowly and try again."
      case .disk(let words): "The map could not be written or read: \(words)"
      }
    }
  }

  static var url: URL {
    URL.applicationSupportDirectory.appending(path: "saved-place.arworldmap")
  }

  static var info: Info? {
    guard let values = try? url.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey]),
      let date = values.contentModificationDate, let bytes = values.fileSize
    else { return nil }
    return Info(savedAt: date, bytes: bytes)
  }

  /// Asks ARKit for the map of what this session has seen and writes it.
  /// done runs on a queue of ARKit's choosing.
  static func save(from session: ARSession, done: @escaping @Sendable (Result<Info, Failure>) -> Void) {
    session.getCurrentWorldMap { map, error in
      guard let map else {
        done(.failure(.arkit(error?.localizedDescription ?? "no map.")))
        return
      }
      do {
        let data = try NSKeyedArchiver.archivedData(withRootObject: map, requiringSecureCoding: true)
        try FileManager.default.createDirectory(
          at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: url, options: .atomic)
        done(.success(Info(savedAt: Date(), bytes: data.count)))
      } catch {
        done(.failure(.disk(error.localizedDescription)))
      }
    }
  }

  static func load() throws(Failure) -> ARWorldMap {
    guard FileManager.default.fileExists(atPath: url.path) else { throw .nothingSaved }
    let data: Data
    do { data = try Data(contentsOf: url) } catch { throw .disk(error.localizedDescription) }
    guard let map = try? NSKeyedUnarchiver.unarchivedObject(ofClass: ARWorldMap.self, from: data) else {
      throw .notAMap
    }
    return map
  }
}

/// ARFrame.worldMappingStatus in our words: can this place be saved now?
nonisolated enum MappingQuality: Sendable {
  case nothing, little, growing, mapped

  init(_ status: ARFrame.WorldMappingStatus) {
    self =
      switch status {
      case .notAvailable: .nothing
      case .limited: .little
      case .extending: .growing
      case .mapped: .mapped
      @unknown default: .nothing
      }
  }

  var canSave: Bool { self == .growing || self == .mapped }

  var plainWords: String {
    switch self {
    case .nothing: "Nothing mapped yet"
    case .little: "Little seen. Look around slowly."
    case .growing: "Good enough to save; still growing"
    case .mapped: "This area is mapped. Good to save."
    }
  }
}
