import Foundation

/// One scan as the app keeps it: what is known about it, apart from its points.
/// Saved beside the points as JSON (ScanDisk). Foundation only, so the laptop
/// can compile and test it.
nonisolated struct ScanInfo: Codable, Sendable, Equatable, Identifiable {
  var id: UUID
  var started: Date
  /// The last time points or facts were written.
  var savedAt: Date
  /// Points in the file. ScanDisk.list() reads it from the file's size.
  var points: Int
  /// Seconds spent collecting.
  var seconds: Double
  /// Floor seen from above, in m² (Coverage.area).
  var areaM2: Double
  /// The AR session the scan began in.
  var session: UUID?
  /// The saved place whose frame the points are in. nil: the frame of the
  /// session only, which no later session shares.
  var place: UUID?
  var app: String
  var device: String
  /// Set on a PLY made of several scans of one saved place: how many.
  var joined: Int?
  /// The full scan this one goes on from (Start a new scan here, when a scan
  /// is full): Send sends the two, and those before, as one map.
  var follows: UUID?
  /// Scan guide: cells of open edges the walker said they cannot reach ("I
  /// cannot go there"). Shown grey, and not asked for again, in later scans of the same place.
  var skipped: [Coverage.Spot]?

  /// The PLY header's comments. scripts/scan-to-map.py and medbot
  /// (phonescan.check_ply) read them: keep the words.
  var comments: [String] {
    [
      "medbot phone scan, app \(app), \(device)",
      "frame: ARKit world, right-handed, y up along gravity, metres",
      "session \(session?.uuidString ?? "none")",
      place != nil
        ? "saved_place yes: the same frame as poses sent with map relocalized"
        : "saved_place no: the frame of this session only",
      "points: LiDAR depth, high confidence, at most one in each \(PointCloud.voxel) m cube",
    ] + (place.map { ["place \($0.uuidString)"] } ?? [])
      + (joined.map { ["joined: \($0) scans of this saved place, each found again in its frame"] } ?? [])
  }

  /// The PLY header for this many points: x y z as 32-bit floats, little-endian, follow it.
  func plyHeader(points: Int) -> Data {
    var header = "ply\nformat binary_little_endian 1.0\n"
    for comment in comments {
      header += "comment \(comment.replacing("\n", with: " ").replacing("\r", with: " "))\n"
    }
    header += "element vertex \(points)\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    return Data(header.utf8)
  }
}

/// Points of a scan not yet on the disk: xyz holds the points from number
/// `from` on, x, y, z, x, y, z, ...
nonisolated struct ScanPiece: Sendable {
  var info: ScanInfo
  var from: Int
  var xyz: [Float]
}

/// The scans on the phone's disk, one pair of files each in one folder:
/// <id>.xyz, the points as raw little-endian floats, appended as they come,
/// and <id>.json, the ScanInfo. A PLY is made from the two when a scan is
/// sent or exported, so a long scan is never copied whole in memory.
actor ScanDisk {
  nonisolated static let pointBytes = 12
  let folder: URL

  init(folder: URL) {
    self.folder = folder
  }

  nonisolated static var appFolder: URL { URL.documentsDirectory.appending(path: "Scans") }

  private func points(_ id: UUID) -> URL { folder.appending(path: "\(id.uuidString).xyz") }
  private func facts(_ id: UUID) -> URL { folder.appending(path: "\(id.uuidString).json") }

  /// Appends the piece's points and writes its facts. Points already on the
  /// disk (a piece written twice) are not written again.
  func write(_ piece: ScanPiece) throws {
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let url = points(piece.info.id)
    if !FileManager.default.fileExists(atPath: url.path) {
      guard FileManager.default.createFile(atPath: url.path, contents: nil) else {
        throw CocoaError(.fileWriteUnknown)
      }
    }
    let handle = try FileHandle(forWritingTo: url)
    defer { try? handle.close() }
    let onDisk = Int(try handle.seekToEnd()) / Self.pointBytes
    let count = piece.xyz.count / 3
    // The part of the piece the file does not have yet.
    let skip = max(0, min(count, onDisk - piece.from))
    if piece.from > onDisk {
      // A piece before this one was lost: say so in the count, never pad.
      throw CocoaError(.fileWriteUnknown, userInfo: [NSLocalizedDescriptionKey: "points \(onDisk) to \(piece.from) were not written"])
    }
    try handle.seek(toOffset: UInt64(onDisk * Self.pointBytes))
    if skip < count {
      // Little-endian on every iPhone and Mac the app is built for.
      try piece.xyz[(skip * 3)...].withUnsafeBytes { try handle.write(contentsOf: Data($0)) }
    }
    try handle.truncate(atOffset: UInt64(max(onDisk, piece.from + count) * Self.pointBytes))
    var info = piece.info
    info.points = max(onDisk, piece.from + count)
    try JSONEncoder().encode(info).write(to: facts(info.id), options: .atomic)
  }

  /// Every scan on the disk, the newest first. A scan whose facts cannot be read is left out.
  func list() -> [ScanInfo] {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    var scans: [ScanInfo] = []
    for name in names where name.hasSuffix(".json") {
      guard let data = try? Data(contentsOf: folder.appending(path: name)),
        var info = try? JSONDecoder().decode(ScanInfo.self, from: data)
      else { continue }
      info.points = onDisk(info.id)
      if info.points > 0 { scans.append(info) }
    }
    return scans.sorted { $0.started > $1.started }
  }

  private func onDisk(_ id: UUID) -> Int {
    let size = (try? FileManager.default.attributesOfItem(atPath: points(id).path))?[.size] as? Int
    return (size ?? 0) / Self.pointBytes
  }

  /// The body files of these scans and their points, for coverage(of:). A scan with no points is left out.
  func bodies(_ ids: [UUID]) -> [(url: URL, points: Int)] {
    ids.map { (points($0), onDisk($0)) }.filter { $0.points > 0 }
  }

  /// Points read at a time by coverage(of:): about 4 MB.
  nonisolated static let readSlice = 349_525

  /// What saved scans have seen from above (Coverage), read from their body
  /// files a slice of about 4 MB at a time: never a whole file in memory.
  /// The same cells as the collector made: every point in a file went into
  /// its coverage when it was taken, in 2 cm cubes (before 2026-11-28) or
  /// 4 cm cubes alike. progress gets 0 to 1 about every 5 %.
  nonisolated static func coverage(of files: [(url: URL, points: Int)], progress: (Double) -> Void = { _ in }) throws -> Coverage {
    var coverage = Coverage()
    let total = max(1, files.reduce(0) { $0 + $1.points })
    var done = 0, told = -1
    for file in files {
      let input = try FileHandle(forReadingFrom: file.url)
      defer { try? input.close() }
      var left = file.points
      while left > 0 {
        // Each slice is let go before the next is read (the pool), so a big file never piles up in memory.
        let slice: Data? = try autoreleasepool { try input.read(upToCount: min(left, readSlice) * pointBytes) }
        guard let slice, slice.count >= pointBytes else { break }
        let count = slice.count / pointBytes
        slice.withUnsafeBytes { raw in
          for i in 0..<count {
            // Little-endian floats, as ScanDisk.write wrote them.
            let at = i * pointBytes
            let p = SIMD3(
              raw.loadUnaligned(fromByteOffset: at, as: Float.self),
              raw.loadUnaligned(fromByteOffset: at + 4, as: Float.self),
              raw.loadUnaligned(fromByteOffset: at + 8, as: Float.self))
            if p.x.isFinite, p.y.isFinite, p.z.isFinite { coverage.add(p) }
          }
        }
        left -= count
        done += count
        let step = done * 20 / total
        if step != told {
          told = step
          progress(Double(done) / Double(total))
        }
      }
    }
    return coverage
  }

  func delete(_ id: UUID) throws {
    for url in [points(id), facts(id)] where FileManager.default.fileExists(atPath: url.path) {
      try FileManager.default.removeItem(at: url)
    }
  }

  /// What to send: the PLY header, then from each body file its first count points.
  nonisolated struct Upload: Sendable {
    var header: Data
    var bodies: [(url: URL, points: Int)]
    var points: Int { bodies.reduce(0) { $0 + $1.points } }
    var bytes: Int { header.count + points * ScanDisk.pointBytes }
  }

  nonisolated enum JoinError: Error, LocalizedError {
    case notInSavedPlace
    case differentPlaces
    var errorDescription: String? {
      switch self {
      case .notInSavedPlace: "a scan not made in a saved place has a frame of its own: it cannot be joined"
      case .differentPlaces: "these scans are in different saved places, so in different frames"
      }
    }
  }

  /// One scan, or several joined into one PLY. Several must all be in the same
  /// saved place: only then are their points in one frame (each session that
  /// found the place again has the place's origin and axes).
  func upload(_ ids: [UUID]) throws -> Upload {
    var infos: [ScanInfo] = []
    var bodies: [(url: URL, points: Int)] = []
    for id in ids {
      let info = try JSONDecoder().decode(ScanInfo.self, from: Data(contentsOf: facts(id)))
      let count = onDisk(id)
      guard count > 0 else { throw CocoaError(.fileReadNoSuchFile) }
      infos.append(info)
      bodies.append((points(id), count))
    }
    guard let first = infos.first else { throw CocoaError(.fileReadNoSuchFile) }
    if infos.count > 1 {
      guard let place = first.place else { throw JoinError.notInSavedPlace }
      guard infos.allSatisfy({ $0.place == place }) else {
        throw infos.contains { $0.place == nil } ? JoinError.notInSavedPlace : JoinError.differentPlaces
      }
    }
    let total = bodies.reduce(0) { $0 + $1.points }
    var header = first
    if infos.count > 1 { header.joined = infos.count }
    return Upload(header: header.plyHeader(points: total), bodies: bodies)
  }

  func upload(_ id: UUID) throws -> Upload { try upload([id]) }

  /// A PLY file of the scan (or scans joined), for the share sheet. Copied in slices.
  func export(_ id: UUID, to url: URL) throws { try export([id], to: url) }

  func export(_ ids: [UUID], to url: URL) throws {
    let upload = try upload(ids)
    guard FileManager.default.createFile(atPath: url.path, contents: upload.header) else {
      throw CocoaError(.fileWriteUnknown)
    }
    let out = try FileHandle(forWritingTo: url)
    defer { try? out.close() }
    try out.seekToEnd()
    for body in upload.bodies {
      let input = try FileHandle(forReadingFrom: body.url)
      defer { try? input.close() }
      var left = body.points * Self.pointBytes
      while left > 0, let slice = try input.read(upToCount: min(left, 4 << 20)), !slice.isEmpty {
        try out.write(contentsOf: slice)
        left -= slice.count
      }
    }
  }
}
