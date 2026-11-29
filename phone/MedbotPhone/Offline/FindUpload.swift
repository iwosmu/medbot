import Foundation
import Network
import Synchronization

/// Sends one find to medbot's find listener over TCP ("medbot phone find v1",
/// see FindWire). It tries the laptop's addresses one after another, as the
/// scan's upload does (Net/ScanUpload.swift), and uses the first that takes
/// the find. Every step has a time limit: connecting, each write, each answer.
/// The find stays on the phone whatever happens here.
nonisolated enum FindUpload {
  enum Outcome: Sendable, Equatable {
    /// The laptop has it: the tag it made (nil: none), and what it kept.
    case received(tag: String?, pictures: Int, turns: Int)
    /// The laptop had it already.
    case had
    case refused(String)
    case unreachable(String)
  }

  /// To wait at most for each step, in seconds. The defaults are the app's; the bench runs it faster.
  struct Limits: Sendable {
    var connectS = 3.0
    var answerS = 20.0
    /// For one write: the record, or one picture (2 MB at most). A laptop that says go and then reads nothing
    /// is not waited for longer than this.
    var writeS = 20.0

    init() {}
  }

  enum Problem: Error {
    case timedOut
    case closed
    case rubbish
  }

  /// `hosts`: the laptop's addresses, best first.
  ///
  /// A refusal before the laptop said go is about the way there, not about the find: the usual one is "this
  /// address is not the phone medbot follows", when the poses go over the wifi and this connection came by
  /// the cable. So the next address is tried, and the refusal is the outcome only when no address took the
  /// find. A refusal after the bytes is about the find itself, and the same by every way: it ends the attempt.
  static func send(
    id: String, session: String, record: Data, pictures: [Data], hosts: [String], port: UInt16, limits: Limits = Limits()
  ) async -> Outcome {
    var unreachable = "no laptop address to try"
    var refusal: String?
    for host in hosts {
      switch await one(id: id, session: session, record: record, pictures: pictures, host: host, port: port, limits: limits) {
      case .took(let outcome): return outcome
      case .refusedTheWay(let why): refusal = why
      case .unreachable(let why): unreachable = why
      }
    }
    return refusal.map { .refused($0) } ?? .unreachable(unreachable)
  }

  /// What one address did with the find.
  private enum Tried {
    /// The laptop answered about the find itself: nothing more to try.
    case took(Outcome)
    /// Refused before a byte of the find was sent.
    case refusedTheWay(String)
    case unreachable(String)
  }

  private static func one(id: String, session: String, record: Data, pictures: [Data], host: String, port: UInt16, limits: Limits) async -> Tried {
    guard let line = Line(host: host, port: port) else { return .unreachable("no such port") }
    defer { line.close() }
    do {
      try await line.open(within: limits.connectS)
    } catch {
      return .unreachable("\(host) did not answer")
    }
    do {
      try await line.send(FindWire.header(session: session, id: id, bytes: record.count, pictures: pictures.map(\.count)), within: limits.writeS)
    } catch {
      return .unreachable("the connection to \(host) broke")
    }
    guard let answer = try? await line.answer(id: id, within: limits.answerS) else { return .unreachable("\(host) did not say go") }
    switch answer {
    case .have: return .took(.had)
    case .refused(let why): return .refusedTheWay(why)
    case .received: return .unreachable("\(host) answered out of turn")
    case .go: break
    }
    for part in [record] + pictures {
      do {
        try await line.send(part, within: limits.writeS)
      } catch Problem.timedOut {
        return .unreachable("\(host) did not take the find in time")
      } catch {
        return .unreachable("the connection to \(host) broke")
      }
    }
    guard let done = try? await line.answer(id: id, within: limits.answerS) else { return .unreachable("\(host) did not say it has the find") }
    switch done {
    case .received(let tag, let pictures, let turns): return .took(.received(tag: tag, pictures: pictures, turns: turns))
    case .refused(let why): return .took(.refused(why))
    case .have: return .took(.had)
    case .go: return .unreachable("\(host) answered out of turn")
    }
  }

  /// One TCP connection, with a time limit on every step: when it runs out the connection is cancelled, which
  /// ends the step. The same as ScanUpload.Line, for this wire.
  private final class Line: Sendable {
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "medbot.phone.find", qos: .userInitiated)
    private let buffer = Mutex(Data())

    init?(host: String, port: UInt16) {
      guard let port = NWEndpoint.Port(rawValue: port) else { return nil }
      connection = NWConnection(host: NWEndpoint.Host(host), port: port, using: .tcp)
    }

    func close() { connection.cancel() }

    func open(within seconds: Double) async throws {
      let once = Once()
      let connection = connection
      try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, Error>) in
        connection.stateUpdateHandler = { state in
          switch state {
          case .ready: once.run { done.resume() }
          case .failed(let error), .waiting(let error): once.run { done.resume(throwing: error) }  // refused: the next address, at once
          case .cancelled: once.run { done.resume(throwing: Problem.timedOut) }
          default: break
          }
        }
        connection.start(queue: queue)
        queue.asyncAfter(deadline: .now() + seconds) {
          once.run { done.resume(throwing: Problem.timedOut) }
        }
      }
    }

    /// One write, whole. A laptop that does not read is not waited for: the socket's buffers fill, the write
    /// never completes, and the limit ends it.
    func send(_ data: Data, within seconds: Double) async throws {
      let _: Void = try await limited(seconds) { connection, done in
        connection.send(
          content: data,
          completion: .contentProcessed { error in
            if let error { done(.failure(error)) } else { done(.success(())) }
          })
      }
    }

    /// The laptop's next line. Throws when there is none in time, or it is not a line of this wire.
    func answer(id: String, within seconds: Double) async throws -> FindWire.Answer {
      let deadline = Date().addingTimeInterval(seconds)
      while true {
        let line: Data? = buffer.withLock { buffer in
          guard let newline = buffer.firstIndex(of: 0x0A) else { return nil }
          let line = Data(buffer[buffer.startIndex..<newline])
          buffer = Data(buffer[buffer.index(after: newline)...])
          return line
        }
        if let line {
          guard let answer = FindWire.answer(line, id: id) else { throw Problem.rubbish }
          return answer
        }
        let left = deadline.timeIntervalSinceNow
        guard left > 0 else { throw Problem.timedOut }
        let chunk: Data = try await limited(left) { connection, done in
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
          return buffer.count > FindWire.maxLine
        }
        if tooLong { throw Problem.rubbish }
      }
    }

    private func limited<T: Sendable>(
      _ seconds: Double, _ start: @escaping @Sendable (NWConnection, @escaping @Sendable (Result<T, Error>) -> Void) -> Void
    ) async throws -> T {
      let once = Once()
      let connection = connection
      return try await withCheckedThrowingContinuation { (done: CheckedContinuation<T, Error>) in
        start(connection) { result in once.run { done.resume(with: result) } }
        queue.asyncAfter(deadline: .now() + seconds) {
          once.run {
            connection.cancel()
            done.resume(throwing: Problem.timedOut)
          }
        }
      }
    }
  }

  /// Runs its body the first time only: a continuation is resumed once.
  private final class Once: Sendable {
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
