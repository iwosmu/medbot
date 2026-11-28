import Foundation
import Network
import Synchronization

/// The app's end of the cable link to the robot (docs/phone-robot-link.md,
/// "medbot phone link v1"): a TCP server on port 47810. The robot's Jetson
/// reaches it over the USB cable through usbmuxd, which connects to the
/// phone's loopback address; a connection from any other address is closed at
/// once, so the port says nothing to the wifi. One connection at a time: a new
/// one replaces the old (after a pulled cable the old one may be half dead).
///
/// It sends the phone's state 10 times a second, also when nothing changed:
/// the frame is the robot side's heartbeat. It reads the robot's answers. No
/// answer for 3 s: it closes the connection and waits for the next. The
/// listener starts again by itself when the system takes it away.
nonisolated final class PhoneLinkServer: Sendable {
  struct Status: Equatable, Sendable {
    var listening = false
    var connected = false
    /// The newest answer from the robot, and when it came (systemUptime).
    var answer: PhoneLinkWire.Answer?
    var answerAt: TimeInterval?
    var sent = 0
    /// Frames from the robot that did not check.
    var bad = 0
    /// Connections from an address that is not the phone's own (closed at once).
    var refused = 0
    var connections = 0
    var problem: String?

    /// The robot answers, and hears the phone.
    func robotHears(now: TimeInterval) -> Bool {
      guard connected, let answer, let answerAt else { return false }
      return now - answerAt <= PhoneLinkWire.answerSilenceS && answer.heard > 0
    }
  }

  private struct Inner {
    var listener: NWListener?
    var connection: NWConnection?
    var reader = PhoneLinkWire.Reader()
    var seq: UInt32 = 0
    var openedAt: TimeInterval = 0
    var status = Status()
    var timer: DispatchSourceTimer?
    var running = false
  }

  let port: UInt16
  private let queue = DispatchQueue(label: "medbot.phone.robotlink", qos: .userInitiated)
  private let inner = Mutex(Inner())
  /// What to send: the phone's state without its seq, made fresh for every frame.
  private let state: @Sendable () -> PhoneLinkWire.State

  init(port: UInt16 = PhoneLinkWire.port, state: @escaping @Sendable () -> PhoneLinkWire.State) {
    self.port = port
    self.state = state
  }

  var status: Status { inner.withLock { $0.status } }

  func start() {
    let first = inner.withLock { inner in
      defer { inner.running = true }
      return !inner.running
    }
    guard first else { return }
    queue.async { self.listen() }
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + 0.1, repeating: 1 / PhoneLinkWire.rate, leeway: .milliseconds(10))
    timer.setEventHandler { [weak self] in self?.tick() }
    inner.withLock { $0.timer = timer }
    timer.resume()
  }

  func stop() {
    let (listener, connection, timer) = inner.withLock { inner in
      inner.running = false
      defer {
        inner.listener = nil
        inner.connection = nil
        inner.timer = nil
        inner.status.listening = false
        inner.status.connected = false
      }
      return (inner.listener, inner.connection, inner.timer)
    }
    timer?.cancel()
    connection?.cancel()
    listener?.cancel()
  }

  private func listen() {
    guard inner.withLock({ $0.running && $0.listener == nil }) else { return }
    let parameters = NWParameters.tcp
    parameters.allowLocalEndpointReuse = true
    guard let port = NWEndpoint.Port(rawValue: port), let listener = try? NWListener(using: parameters, on: port) else {
      inner.withLock { $0.status.problem = "cannot listen on port \(self.port)" }
      queue.asyncAfter(deadline: .now() + 1) { self.listen() }
      return
    }
    listener.newConnectionHandler = { [weak self] connection in self?.accept(connection) }
    listener.stateUpdateHandler = { [weak self, weak listener] state in
      guard let self else { return }
      switch state {
      case .ready:
        self.inner.withLock {
          $0.status.listening = true
          $0.status.problem = nil
        }
      case .failed(let error):
        // Taken away (the app was in the background, the network changed): listen again.
        let mine = self.inner.withLock { inner -> Bool in
          guard inner.listener === listener else { return false }
          inner.listener = nil
          inner.status.listening = false
          inner.status.problem = "the robot link's port: \(error.localizedDescription)"
          return true
        }
        listener?.cancel()
        if mine { self.queue.asyncAfter(deadline: .now() + 1) { self.listen() } }
      default: break
      }
    }
    inner.withLock { $0.listener = listener }
    listener.start(queue: queue)
  }

  /// usbmuxd connects to the phone's loopback address. Nothing else is the robot.
  static func isLoopback(_ endpoint: NWEndpoint) -> Bool {
    guard case .hostPort(let host, _) = endpoint else { return false }
    switch host {
    case .ipv4(let address): return address.isLoopback
    case .ipv6(let address):
      if address.isLoopback { return true }
      // ::ffff:127.0.0.1
      let raw = [UInt8](address.rawValue)
      return raw.count == 16 && raw[0..<10].allSatisfy { $0 == 0 } && raw[10] == 0xFF && raw[11] == 0xFF && raw[12] == 127
    case .name(let name, _): return name == "localhost"
    @unknown default: return false
    }
  }

  private func accept(_ connection: NWConnection) {
    guard Self.isLoopback(connection.endpoint) else {
      inner.withLock { $0.status.refused += 1 }
      connection.cancel()
      return
    }
    let old = inner.withLock { inner -> NWConnection? in
      defer {
        inner.connection = connection
        inner.reader = PhoneLinkWire.Reader()
        inner.openedAt = ProcessInfo.processInfo.systemUptime
        inner.status.connected = false
        inner.status.answer = nil
        inner.status.answerAt = nil
        inner.status.connections += 1
      }
      return inner.connection
    }
    old?.cancel()
    connection.stateUpdateHandler = { [weak self, weak connection] state in
      guard let self, let connection else { return }
      switch state {
      case .ready:
        self.inner.withLock { if $0.connection === connection { $0.status.connected = true } }
        self.receive(on: connection)
      case .failed, .cancelled:
        self.drop(connection)
      default: break
      }
    }
    connection.start(queue: queue)
  }

  private func drop(_ connection: NWConnection) {
    inner.withLock { inner in
      guard inner.connection === connection else { return }
      inner.connection = nil
      inner.status.connected = false
    }
    connection.cancel()
  }

  private func receive(on connection: NWConnection) {
    connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self] data, _, isComplete, error in
      guard let self else { return }
      if let data, !data.isEmpty {
        let now = ProcessInfo.processInfo.systemUptime
        self.inner.withLock { inner in
          guard inner.connection === connection else { return }
          let frames = inner.reader.feed(data)
          for frame in frames where frame.kind == PhoneLinkWire.kindAnswer {
            if let answer = PhoneLinkWire.answer(frame.body) {
              inner.status.answer = answer
              inner.status.answerAt = now
            }
          }
          inner.status.bad = inner.reader.bad
        }
      }
      if isComplete || error != nil {
        self.drop(connection)
      } else {
        self.receive(on: connection)
      }
    }
  }

  private func tick() {
    let now = ProcessInfo.processInfo.systemUptime
    let (connection, silent) = inner.withLock { inner -> (NWConnection?, Bool) in
      guard let connection = inner.connection, inner.status.connected else { return (nil, false) }
      let last = max(inner.openedAt, inner.status.answerAt ?? 0)
      return (connection, now - last > PhoneLinkWire.answerSilenceS)
    }
    guard let connection else { return }
    if silent {  // no answer for 3 s: the other end is gone, or is not the robot
      drop(connection)
      return
    }
    var state = state()
    state.seq = inner.withLock { inner in
      defer { inner.seq = inner.seq == .max ? 0 : inner.seq + 1 }
      return inner.seq
    }
    guard let frame = state.frame() else { return }
    connection.send(content: frame, completion: .contentProcessed { [weak self] error in
      guard let self else { return }
      if error != nil {
        self.drop(connection)
      } else {
        self.inner.withLock { $0.status.sent += 1 }
      }
    })
  }
}
