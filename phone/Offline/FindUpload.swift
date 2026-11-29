import Foundation
import Network
import Synchronization

/// Sends one find to medbot's find listener over TCP ("medbot phone find v1",
/// see FindWire). It tries the laptop's addresses one after another and uses
/// the first that answers. The find stays on the phone whatever happens here.
nonisolated enum FindUpload {
  enum Outcome: Sendable, Equatable {
    /// The laptop has it: the tag it made (nil: none), and what it kept.
    case received(tag: String?, pictures: Int, turns: Int)
    /// The laptop had it already.
    case had
    case refused(String)
    case unreachable(String)
  }

  static let connectS = 3.0
  static let answerS = 20.0

  /// `hosts`: the laptop's addresses, best first.
  static func send(id: String, session: String, record: Data, pictures: [Data], hosts: [String], port: UInt16) async -> Outcome {
    var last = "no laptop address to try"
    for host in hosts {
      switch await one(id: id, session: session, record: record, pictures: pictures, host: host, port: port) {
      case .unreachable(let why): last = why
      case let outcome: return outcome
      }
    }
    return .unreachable(last)
  }

  private static func one(id: String, session: String, record: Data, pictures: [Data], host: String, port: UInt16) async -> Outcome {
    guard let nwPort = NWEndpoint.Port(rawValue: port) else { return .unreachable("no such port") }
    let queue = DispatchQueue(label: "medbot.phone.find", qos: .userInitiated)
    let connection = NWConnection(host: NWEndpoint.Host(host), port: nwPort, using: .tcp)
    defer { connection.cancel() }
    let lines = Lines(connection)
    let ready = await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
      let once = Mutex(false)
      @Sendable func finish(_ value: Bool) {
        let first = once.withLock { done -> Bool in
          defer { done = true }
          return !done
        }
        if first { continuation.resume(returning: value) }
      }
      connection.stateUpdateHandler = { update in
        switch update {
        case .ready: finish(true)
        case .failed, .cancelled: finish(false)
        default: break
        }
      }
      connection.start(queue: queue)
      queue.asyncAfter(deadline: .now() + connectS) { finish(false) }
    }
    guard ready else { return .unreachable("\(host) did not answer") }
    guard await write(connection, FindWire.header(session: session, id: id, bytes: record.count, pictures: pictures.map(\.count))) else {
      return .unreachable("the connection to \(host) broke")
    }
    guard let first = await lines.next(within: answerS), let answer = FindWire.answer(first, id: id) else {
      return .unreachable("\(host) did not say go")
    }
    switch answer {
    case .have: return .had
    case .refused(let why): return .refused(why)
    case .received: return .unreachable("\(host) answered out of turn")
    case .go: break
    }
    for part in [record] + pictures {
      guard await write(connection, part) else { return .unreachable("the connection to \(host) broke") }
    }
    guard let last = await lines.next(within: answerS), let done = FindWire.answer(last, id: id) else {
      return .unreachable("\(host) did not say it has the find")
    }
    switch done {
    case .received(let tag, let pictures, let turns): return .received(tag: tag, pictures: pictures, turns: turns)
    case .refused(let why): return .refused(why)
    case .have: return .had
    case .go: return .unreachable("\(host) answered out of turn")
    }
  }

  private static func write(_ connection: NWConnection, _ data: Data) async -> Bool {
    await withCheckedContinuation { continuation in
      connection.send(content: data, completion: .contentProcessed { error in continuation.resume(returning: error == nil) })
    }
  }

  /// The laptop's lines, one at a time.
  private final class Lines: Sendable {
    private let connection: NWConnection
    private let buffer = Mutex(Data())
    private let waiting = Mutex(0)  // which wait is on: a wait that ran out closes the connection, a later one's timer does not

    init(_ connection: NWConnection) { self.connection = connection }

    private func line() -> Data? {
      buffer.withLock { data -> Data? in
        guard let end = data.firstIndex(of: 0x0A) else { return nil }
        let line = Data(data[data.startIndex..<end])
        data = Data(data[data.index(after: end)...])
        return line
      }
    }

    func next(within seconds: Double) async -> Data? {
      let deadline = Date().addingTimeInterval(seconds)
      let mine = waiting.withLock { count -> Int in
        count += 1
        return count
      }
      defer { waiting.withLock { $0 += 1 } }
      // A laptop that never answers: the wait ends by closing the connection, which ends the read below.
      DispatchQueue.global().asyncAfter(deadline: .now() + seconds) { [self] in
        if self.waiting.withLock({ $0 == mine }) { self.connection.cancel() }
      }
      while true {
        if let line = line() { return line }
        guard Date() < deadline, buffer.withLock({ $0.count }) <= FindWire.maxLine else { return nil }
        let more: Data? = await withCheckedContinuation { continuation in
          connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { data, _, complete, error in
            continuation.resume(returning: (data?.isEmpty == false) ? data : (complete || error != nil ? nil : Data()))
          }
        }
        guard let more else { return line() }
        buffer.withLock { $0.append(more) }
      }
    }
  }
}
