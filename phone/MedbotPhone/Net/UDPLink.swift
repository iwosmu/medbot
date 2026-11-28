import Foundation
import Network
import Synchronization

/// Sends datagrams to one address over wifi, and reads the laptop's acks on
/// the same socket. Every method returns at once:
/// the AR session calls send() for each frame and must never wait for the
/// network. When the network is not ready or is behind, datagrams are dropped
/// and counted, not queued.
nonisolated final class UDPLink: Sendable {
  struct Status: Sendable {
    var sent = 0
    var dropped = 0
    var ready = false
    var state = "connecting"
    var lastError: String?
    /// ProcessInfo.systemUptime at the last error.
    var lastErrorAt: TimeInterval?
    /// The laptop's last "I hear you", and ProcessInfo.systemUptime when it came.
    /// The network interface in use, e.g. "en0" (wifi) or "awdl0" (peer-to-peer).
    var interface: String?
    var ack: AckMessage?
    var ackAt: TimeInterval?
    var acks = 0
    /// Times a new connection was opened because the laptop went silent.
    var reopens = 0
    /// The laptop address in use now, as typed (or the Bonjour name), its
    /// place in the list, the list's length, and how often the phone moved on.
    var address: String?
    var addressIndex = 0
    var addressCount = 1
    var moves = 0
  }

  private struct State {
    var connection: NWConnection?
    var browser: NWBrowser?
    var generation = 0
    var pending = 0
    var closed = false
    /// ProcessInfo.systemUptime when this connection was opened.
    var openedAt: TimeInterval = 0
    /// The index in endpoints of the address in use.
    var current = 0
    var status = Status()
  }

  /// Datagrams handed to the system and not yet processed by it. More than
  /// this means the network is behind: drop, so no old pose arrives late.
  private static let maxPending = 8
  private static let retryDelay: DispatchTimeInterval = .seconds(1)
  /// The laptop answered before and has been silent this long: the path is
  /// dead though the system still calls it ready (seen on a campus wifi after
  /// a roam, and when the cable or the peer-to-peer path goes away). Open a
  /// new connection, which looks the laptop up again. At most this often.
  /// With several addresses the phone moves on to the next one instead (see
  /// PathChoice in Wire.swift for both rules).

  /// The laptop's addresses, most wanted first. The phone sends to one at a
  /// time and moves on when it is not heard there.
  private let endpoints: [NWEndpoint]
  /// true: reach the laptop over Apple's peer-to-peer wifi (AWDL, as AirDrop
  /// does), found by its Bonjour name. Needs no shared access point.
  /// false: a typed address on the wifi both are on.
  private let peerToPeer: Bool
  /// For measuring: use the peer-to-peer interface (awdl0) and no other, even
  /// when the cable or a shared wifi would also reach the laptop. Without
  /// this the system picks peer-to-peer only when nothing better exists.
  private let peerToPeerOnly: Bool
  private let queue = DispatchQueue(label: "medbot.phone.udp", qos: .userInitiated)
  private let state = Mutex(State())

  init(endpoints: [NWEndpoint], peerToPeer: Bool, peerToPeerOnly: Bool = false) {
    precondition(!endpoints.isEmpty, "UDPLink needs at least one address")
    self.endpoints = endpoints
    self.peerToPeer = peerToPeer
    self.peerToPeerOnly = peerToPeer && peerToPeerOnly
    open()
  }

  var status: Status { state.withLock { $0.status } }

  /// counted: false for "hello", so "sent" is the number of poses.
  func send(_ data: Data, counted: Bool = true) {
    var stale: (generation: Int, next: Int)?
    defer { if let stale { queue.async { [weak self] in self?.reopen(after: stale.generation, at: stale.next) } } }
    let target: (NWConnection, Int)? = state.withLock { state in
      let now = ProcessInfo.processInfo.systemUptime
      if !state.closed, state.status.ready {
        let step = PathChoice.step(
          count: endpoints.count, current: state.current, now: now, openedAt: state.openedAt,
          lastAck: state.status.ackAt)
        switch step {
        case .stay: break
        case .reopen:
          state.status.reopens += 1
          stale = (state.generation, state.current)
        case .move(let next):
          state.status.moves += 1
          stale = (state.generation, next)
        }
        // One new connection for this silence, not one for each pose.
        if stale != nil { state.openedAt = now }
      }
      guard !state.closed, state.status.ready, state.pending < Self.maxPending,
        let connection = state.connection
      else {
        if counted { state.status.dropped += 1 }
        return nil
      }
      state.pending += 1
      return (connection, state.generation)
    }
    guard let (connection, generation) = target else { return }
    connection.send(
      content: data,
      completion: .contentProcessed { [weak self] error in
        self?.finished(error, generation: generation, counted: counted)
      })
  }

  func close() {
    let (connection, browser) = state.withLock { state in
      state.closed = true
      state.status.ready = false
      state.status.state = "closed"
      defer {
        state.connection = nil
        state.browser = nil
      }
      return (state.connection, state.browser)
    }
    connection?.cancel()
    browser?.cancel()
  }

  /// peerToPeerOnly: find the laptop's service on the awdl interface first,
  /// then connect to it there.
  private func browse() {
    guard case .service(let name, let type, let domain, _) = endpoints[0] else { return }
    let parameters = NWParameters.udp
    parameters.includePeerToPeer = true
    let browser = NWBrowser(for: .bonjour(type: type, domain: domain), using: parameters)
    let generation: Int? = state.withLock { state in
      guard !state.closed else { return nil }
      state.generation += 1
      state.browser = browser
      state.connection = nil
      state.openedAt = ProcessInfo.processInfo.systemUptime
      state.status.ready = false
      state.status.state = "looking for the laptop on peer-to-peer wifi"
      return state.generation
    }
    guard let generation else { return }
    browser.browseResultsChangedHandler = { [weak self] results, _ in
      for result in results {
        guard case .service(let found, _, _, _) = result.endpoint, found == name,
          let awdl = result.interfaces.first(where: { $0.name.hasPrefix("awdl") })
        else { continue }
        self?.found(.service(name: name, type: type, domain: domain, interface: nil), on: awdl, generation: generation)
        return
      }
    }
    browser.stateUpdateHandler = { [weak self] new in
      if case .failed(let error) = new { self?.browserFailed(Self.words(error), generation: generation) }
    }
    browser.start(queue: queue)
  }

  private func found(_ service: NWEndpoint, on interface: NWInterface, generation: Int) {
    let browser: NWBrowser? = state.withLock { state in
      guard !state.closed, state.generation == generation, state.connection == nil else { return nil }
      defer { state.browser = nil }
      return state.browser
    }
    guard let browser else { return }
    browser.cancel()
    connect(to: service, on: interface)
  }

  private func browserFailed(_ words: String, generation: Int) {
    let again = state.withLock { state in
      guard !state.closed, state.generation == generation else { return false }
      state.status.state = "cannot look for the laptop: (words)"
      state.status.lastError = words
      state.status.lastErrorAt = ProcessInfo.processInfo.systemUptime
      state.browser = nil
      return true
    }
    if again { queue.asyncAfter(deadline: .now() + .seconds(3)) { [weak self] in self?.open() } }
  }

  private func open() {
    if peerToPeerOnly { browse() } else { connect(to: endpoints[state.withLock { $0.current }]) }
  }

  private func connect(to endpoint: NWEndpoint, on interface: NWInterface? = nil) {
    let parameters = NWParameters.udp
    parameters.requiredInterface = interface
    if peerToPeer {
      parameters.includePeerToPeer = true
      parameters.prohibitedInterfaceTypes = [.cellular]
    } else if case .hostPort(let host, _) = endpoint, Wire.isTailnet("\(host)") {
      // A Tailscale address: the packets must go into the Tailscale tunnel
      // (a utun interface), so pin no interface. Tailscale picks its path.
    } else {
      // The laptop is on the same wifi. Never try the mobile network.
      parameters.requiredInterfaceType = .wifi
    }
    let connection = NWConnection(to: endpoint, using: parameters)
    let generation: Int? = state.withLock { state in
      guard !state.closed else { return nil }
      state.generation += 1
      state.connection = connection
      state.openedAt = ProcessInfo.processInfo.systemUptime
      state.pending = 0
      state.status.ready = false
      state.status.address = Self.name(of: endpoint)
      state.status.addressIndex = state.current
      state.status.addressCount = endpoints.count
      return state.generation
    }
    guard let generation else { return }
    connection.stateUpdateHandler = { [weak self] new in
      self?.changed(to: new, generation: generation)
    }
    connection.start(queue: queue)
  }

  private static func name(of endpoint: NWEndpoint) -> String {
    switch endpoint {
    case .hostPort(let host, _): "\(host)"
    case .service(let name, _, _, _): name
    default: "\(endpoint)"
    }
  }

  private func changed(to new: NWConnection.State, generation: Int) {
    var receiving: NWConnection?
    let retry = state.withLock { state in
      guard !state.closed, state.generation == generation else { return false }
      switch new {
      case .ready:
        state.status.ready = true
        state.status.state = "ready"
        state.status.interface = state.connection?.currentPath?.availableInterfaces.first?.name
        receiving = state.connection
        return false
      case .waiting(let error):
        state.status.ready = false
        state.status.state = "waiting: \(Self.words(error))"
        state.status.lastError = Self.words(error)
        state.status.lastErrorAt = ProcessInfo.processInfo.systemUptime
        // Looking for the laptop's service goes on inside this connection:
        // a new one every second would only start the search again.
        return !peerToPeer
      case .failed(let error):
        state.status.ready = false
        state.status.state = "failed: \(Self.words(error))"
        state.status.lastError = Self.words(error)
        state.status.lastErrorAt = ProcessInfo.processInfo.systemUptime
        return true
      case .setup, .preparing:
        state.status.ready = false
        state.status.state = "connecting"
        return false
      case .cancelled:
        return false
      @unknown default:
        return false
      }
    }
    if let receiving { receive(on: receiving, generation: generation) }
    guard retry else { return }
    // Start again with a new connection. This also covers the usual case:
    // the receiver on the laptop is not running yet.
    // With several addresses, a path that fails is left for the next one.
    queue.asyncAfter(deadline: .now() + Self.retryDelay) { [weak self] in
      guard let self else { return }
      let next = self.state.withLock { state in
        guard self.endpoints.count > 1, state.generation == generation else { return state.current }
        state.status.moves += 1
        return (state.current + 1) % self.endpoints.count
      }
      self.reopen(after: generation, at: next)
    }
  }

  /// The laptop answers to the port the poses came from: this socket.
  private func receive(on connection: NWConnection, generation: Int) {
    connection.receiveMessage { [weak self] data, _, _, error in
      guard let self else { return }
      let goesOn = self.state.withLock { state in
        guard !state.closed, state.generation == generation else { return false }
        if let data, let ack = AckMessage(datagram: data) {
          state.status.ack = ack
          state.status.ackAt = ProcessInfo.processInfo.systemUptime
          state.status.acks += 1
        }
        return true
      }
      // An error here ends this connection's reading; changed(to:) handles the connection itself.
      if goesOn, error == nil { self.receive(on: connection, generation: generation) }
    }
  }

  /// at: the index of the address to open next.
  private func reopen(after generation: Int, at next: Int) {
    let old: NWConnection? = state.withLock { state in
      guard !state.closed, state.generation == generation else { return nil }
      defer { state.connection = nil }
      state.current = next
      return state.connection
    }
    guard let old else { return }
    old.cancel()
    open()
  }

  private func finished(_ error: NWError?, generation: Int, counted: Bool) {
    state.withLock { state in
      if state.generation == generation { state.pending -= 1 }
      if let error {
        state.status.lastError = Self.words(error)
        state.status.lastErrorAt = ProcessInfo.processInfo.systemUptime
        if counted { state.status.dropped += 1 }
      } else if counted {
        state.status.sent += 1
      }
    }
  }

  private static func words(_ error: NWError) -> String {
    switch error {
    case .posix(let code):
      String(cString: strerror(code.rawValue))
    default:
      error.localizedDescription
    }
  }
}
