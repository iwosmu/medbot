import Foundation
import Network
import Synchronization

/// Sends one scan to medbot's scan listener over TCP ("medbot phone scan v1",
/// see ScanWire). It tries the routes to the laptop one after another, best
/// first (the cable, the wifi, Tailscale: Routes.order), each with a short time
/// to connect, and uses the first that takes the scan. The scan stays on the
/// phone whatever happens here.
nonisolated enum ScanUpload {
  enum Event: Sendable {
    /// Trying this route (its words: "the cable (169.254.1.2)").
    case connecting(String)
    /// The laptop said go on this route: the scan goes this way.
    case using(String)
    case sending(sent: Int, of: Int)
    /// The laptop has the whole file and has checked it.
    case received(points: Int)
  }

  enum Outcome: Sendable {
    case done(ScanWire.MapMade)
    /// The laptop has the scan but could not make a map of it.
    case failed(String)
    /// The laptop said no, before or after the bytes.
    case refused(String)
    /// No address answered, or the connection broke: the words say which.
    case unreachable(String)
    /// This phone could not read its own scan file.
    case unreadable(String)
  }

  enum Problem: Error {
    case timedOut(String)
    case closed
    case rubbish
  }

  /// To wait at most for each step, in seconds.
  static let connectS = 3.0
  static let answerS = 15.0
  static let chunkS = 30.0
  /// After the bytes: medbot checks the file, then makes the map (its own limit is 300 s).
  static let mapS = 330.0
  static let chunk = 256 * 1024

  /// scan: the PLY's header and the file with its points (ScanDisk), read in
  /// slices as they go: a scan of 150 MB is never whole in memory.
  @concurrent
  static func send(
    _ scan: ScanDisk.Upload, session: UUID, to routes: [Route], interfaces: [String: NWInterface] = [:],
    progress: @escaping @Sendable (Event) -> Void
  ) async -> Outcome {
    var files: [(handle: FileHandle, points: Int)] = []
    defer { files.forEach { try? $0.handle.close() } }
    for body in scan.bodies {
      do { files.append((try FileHandle(forReadingFrom: body.url), body.points)) } catch {
        return .unreadable(error.localizedDescription)
      }
    }
    var problems: [String] = []
    for (index, route) in routes.enumerated() {
      let host = route.words
      progress(.connecting(host))
      let line = Line(route: route, interface: route.interface.flatMap { interfaces[$0] })
      defer { line.close() }
      do {
        try await line.open(within: connectS)
        try await line.send(ScanWire.header(session: session, bytes: scan.bytes), within: answerS)
        switch try await line.answer(within: answerS) {
        case .go: break
        case .refused(let why) where why.contains("sends no pose") && index < routes.count - 1:
          problems.append("\(host): \(why)")
          continue  // the poses may come by another path: try it
        case .refused(let why): return .refused(why)
        default: throw Problem.rubbish
        }
      } catch {
        problems.append("\(host): \(words(error))")
        continue  // nothing sent yet: the next route
      }
      progress(.using(host))
      do {
        try await line.send(scan.header, within: chunkS)
        var sent = scan.header.count
        for file in files {
          var left = file.points * ScanDisk.pointBytes
          try file.handle.seek(toOffset: 0)
          while left > 0 {
            let slice: Data
            do {
              guard let read = try file.handle.read(upToCount: min(left, chunk)), !read.isEmpty else {
                return .unreadable("the scan file ends early")
              }
              slice = read
            } catch {
              return .unreadable(error.localizedDescription)
            }
            try await line.send(slice, within: chunkS)
            left -= slice.count
            sent += slice.count
            progress(.sending(sent: sent, of: scan.bytes))
          }
        }
        switch try await line.answer(within: mapS) {
        case .received(_, let points): progress(.received(points: points))
        case .refused(let why): return .refused(why)
        default: throw Problem.rubbish
        }
        switch try await line.answer(within: mapS) {
        case .done(let map): return .done(map)
        case .failed(let why): return .failed(why)
        default: throw Problem.rubbish
        }
      } catch {
        return .unreachable("\(host): \(words(error))")
      }
    }
    return .unreachable(problems.isEmpty ? "found no way to the laptop" : problems.joined(separator: "; "))
  }

  static func words(_ error: Error) -> String {
    switch error {
    case Problem.timedOut(let what): "no answer while \(what)"
    case Problem.closed: "the laptop closed the connection"
    case Problem.rubbish: "the laptop's answer is not medbot's"
    case NWError.posix(let code): String(cString: strerror(code.rawValue))
    default: error.localizedDescription
    }
  }

  /// One TCP connection, with a time limit on every step: when it runs out
  /// the connection is cancelled, which ends the step with an error.
  final class Line: Sendable {
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "medbot.phone.scan", qos: .userInitiated)
    private let buffer = Mutex(Data())

    /// interface: the phone's interface the route names (the cable's for a
    /// link-local address), when the system knows it.
    init(route: Route, interface: NWInterface? = nil) {
      let parameters = NWParameters.tcp
      // As the poses (UDPLink): never the mobile network; a Tailscale address goes by its tunnel.
      if route.via != .tailnet { parameters.prohibitedInterfaceTypes = [.cellular] }
      parameters.requiredInterface = interface
      connection = NWConnection(
        host: NWEndpoint.Host(route.address), port: NWEndpoint.Port(rawValue: route.port) ?? .any, using: parameters)
    }

    func close() { connection.cancel() }

    func open(within seconds: Double) async throws {
      let once = Once()
      let connection = connection
      try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, Error>) in
        connection.stateUpdateHandler = { state in
          switch state {
          case .ready: once.run { done.resume() }
          case .failed(let error), .waiting(let error): once.run { done.resume(throwing: error) }
          case .cancelled: once.run { done.resume(throwing: Problem.timedOut("connecting")) }
          default: break
          }
        }
        connection.start(queue: queue)
        queue.asyncAfter(deadline: .now() + seconds) {
          once.run { done.resume(throwing: Problem.timedOut("connecting")) }
        }
      }
    }

    func send(_ data: Data, within seconds: Double) async throws {
      let _: Void = try await limited(seconds, "sending") { connection, done in
        connection.send(
          content: data,
          completion: .contentProcessed { error in
            if let error { done(.failure(error)) } else { done(.success(())) }
          })
      }
    }

    /// The laptop's next line.
    func answer(within seconds: Double) async throws -> ScanWire.Answer {
      let deadline = Date.now.addingTimeInterval(seconds)
      while true {
        let line: Data? = buffer.withLock { buffer in
          guard let newline = buffer.firstIndex(of: 10) else { return nil }
          let line = Data(buffer[buffer.startIndex..<newline])
          buffer = Data(buffer[buffer.index(after: newline)...])
          return line
        }
        if let line {
          guard let answer = ScanWire.answer(line) else { throw Problem.rubbish }
          return answer
        }
        let left = deadline.timeIntervalSinceNow
        guard left > 0 else { throw Problem.timedOut("waiting for the laptop") }
        let chunk: Data = try await limited(left, "waiting for the laptop") { connection, done in
          connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { data, _, isComplete, error in
            if let error {
              done(.failure(error))
            } else if let data, !data.isEmpty {
              done(.success(data))
            } else if isComplete {
              done(.failure(Problem.closed))
            } else {
              done(.success(Data()))
            }
          }
        }
        let tooLong = buffer.withLock { buffer in
          buffer.append(chunk)
          return buffer.count > ScanWire.maxLine
        }
        if tooLong { throw Problem.rubbish }
      }
    }

    private func limited<T: Sendable>(
      _ seconds: Double, _ what: String,
      _ start: @escaping @Sendable (NWConnection, @escaping @Sendable (Result<T, Error>) -> Void) -> Void
    ) async throws -> T {
      let once = Once()
      let connection = connection
      return try await withCheckedThrowingContinuation { (done: CheckedContinuation<T, Error>) in
        start(connection) { result in once.run { done.resume(with: result) } }
        queue.asyncAfter(deadline: .now() + seconds) {
          once.run {
            connection.cancel()
            done.resume(throwing: Problem.timedOut(what))
          }
        }
      }
    }
  }

  /// Runs its body the first time only: a continuation is resumed once.
  final class Once: Sendable {
    private let used = Mutex(false)
    func run(_ body: () -> Void) {
      let first = used.withLock { used in
        defer { used = true }
        return !used
      }
      if first { body() }
    }
  }
}
