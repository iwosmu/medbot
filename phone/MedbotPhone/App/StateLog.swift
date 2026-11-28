import Foundation
import Synchronization

/// The app's state lines in a file, Documents/medbot-phone.log, so the laptop
/// can read what the app did while nobody watched the screen:
///
///   xcrun devicectl device copy from --device <id> --domain-type appDataContainer \
///     --domain-identifier <bundle id> --source Documents/medbot-phone.log --destination .
///
/// At most about 400 kB: when the file is full, its older half is dropped.
nonisolated final class StateLog: Sendable {
  static let shared = StateLog()
  private static let maxBytes = 400_000

  private let url = URL.documentsDirectory.appending(path: "medbot-phone.log")
  private let handle = Mutex<FileHandle?>(nil)

  func add(_ line: String) {
    let stamp = Date().formatted(.iso8601.time(includingFractionalSeconds: false))
    let data = Data("\(stamp) \(line)\n".utf8)
    handle.withLock { handle in
      if handle == nil {
        if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
        handle = try? FileHandle(forWritingTo: url)
      }
      guard let open = handle else { return }
      do {
        if try open.seekToEnd() > UInt64(Self.maxBytes) {
          try open.close()
          let old = try Data(contentsOf: url)
          try old.suffix(Self.maxBytes / 2).write(to: url, options: .atomic)
          handle = try FileHandle(forWritingTo: url)
          try handle?.seekToEnd()
        }
        try handle?.write(contentsOf: data)
      } catch {
        handle = nil  // open it again at the next line
      }
    }
  }
}
