import Foundation
import Network
import Synchronization

/// Looks for medbot's own announcement (medbot --announce, Wire.laptopType)
/// on every link the phone has: the wifi, the hotspot, the USB cable's
/// link-local network. One medbot is seen on several interfaces: it is handed
/// over once for each, the cable's first, so each path can be tried.
final class LaptopFinder {
  private var browser: NWBrowser?
  private let queue = DispatchQueue(label: "medbot.phone.finder")

  /// found: on the main actor, with one endpoint for each interface the
  /// service was seen on (the cable's first), its name, and the scan port and
  /// Tailscale address it announced (nil: none).
  func start(found: @escaping @MainActor ([NWEndpoint], String, Announced.Words) -> Void) {
    stop()
    let browser = NWBrowser(for: .bonjourWithTXTRecord(type: Wire.laptopType, domain: nil), using: .udp)
    browser.browseResultsChangedHandler = { results, _ in
      for result in results {
        guard case .service(let name, let type, let domain, _) = result.endpoint else { continue }
        let words = Announced.Words(result.metadata)
        let endpoints = Announced.ranked(result.interfaces).map {
          NWEndpoint.service(name: name, type: type, domain: domain, interface: $0)
        }
        let services = endpoints.isEmpty ? [NWEndpoint.service(name: name, type: type, domain: domain, interface: nil)] : endpoints
        // The cable's address the laptop announced first: this phone's own
        // Bonjour may not look on the cable at all.
        let all = (cableInterfaces().isEmpty ? [] : words.cableEndpoints) + services
        Task { @MainActor in found(all, name, words) }
      }
    }
    browser.start(queue: queue)
    self.browser = browser
  }

  func stop() {
    browser?.cancel()
    browser = nil
  }
}

/// medbot's announcement, looked up afresh: the laptop's link-local address
/// on the cable changes at every replug, so the scan send asks again each time.
nonisolated enum Announced {
  /// What the announcement's TXT record says.
  struct Words: Sendable {
    var scanPort: UInt16?
    var posePort: UInt16?
    /// The laptop's addresses on the USB cable (TXT "cable"): its link-local
    /// address changes at every replug, and medbot announces it again.
    var cable: [String] = []
    /// The laptop's Tailscale address (TXT "tail"), when medbot found one.
    var tailnet: String?

    init(_ metadata: NWBrowser.Result.Metadata) {
      guard case .bonjour(let txt) = metadata else {
        self.init(scan: nil, pose: nil, cable: nil, tail: nil)
        return
      }
      self.init(scan: txt["scan"], pose: txt["pose"], cable: txt["cable"], tail: txt["tail"])
    }

    init(scan: String?, pose: String?, cable: String?, tail: String?) {
      if let scan, let port = UInt16(scan), port > 0 { scanPort = port }
      if let pose, let port = UInt16(pose), port > 0 { posePort = port }
      self.cable = (cable ?? "").split(separator: ",").map(String.init).filter {
        Wire.addresses($0) == [$0] && Routes.via($0) == .cable
      }
      if let tail, Wire.isTailnet(tail), Wire.addresses(tail) == [tail] { tailnet = tail }
    }

    /// Pose links to the laptop's cable addresses, when it said its pose port.
    var cableEndpoints: [NWEndpoint] {
      guard let posePort, let port = NWEndpoint.Port(rawValue: posePort) else { return [] }
      return cable.map { .hostPort(host: NWEndpoint.Host($0), port: port) }
    }
  }

  /// One medbot on one interface, resolved to the IPv4 address it has there.
  struct Found: Sendable {
    var name: String
    var interface: NWInterface
    var address: String
    var posePort: UInt16
    var words: Words
    /// The same service, scoped to this interface: a pose link to it looks it
    /// up again on this interface every time it reopens.
    var endpoint: NWEndpoint
  }

  static func ranked(_ interfaces: [NWInterface]) -> [NWInterface] {
    interfaces.enumerated().sorted {
      (Routes.rank(interface: $0.element.name), $0.offset) < (Routes.rank(interface: $1.element.name), $1.offset)
    }.map(\.element)
  }

  /// Every medbot seen within the time, on every interface, each resolved
  /// there. Waits at most `seconds` for the first one and a moment more for
  /// the other interfaces, then at most `seconds` again to resolve.
  static func look(within seconds: Double) async -> [Found] {
    let queue = DispatchQueue(label: "medbot.phone.look")
    let seen = Mutex<[String: (NWEndpoint, [NWInterface], Words)]>([:])
    let browser = NWBrowser(for: .bonjourWithTXTRecord(type: Wire.laptopType, domain: nil), using: .udp)
    browser.browseResultsChangedHandler = { results, _ in
      seen.withLock { seen in
        for result in results {
          guard case .service(let name, _, _, _) = result.endpoint else { continue }
          seen[name] = (result.endpoint, result.interfaces, Words(result.metadata))
        }
      }
    }
    browser.start(queue: queue)
    let deadline = Date.now.addingTimeInterval(seconds)
    var firstAt: Date?
    while Date.now < deadline {
      try? await Task.sleep(for: .milliseconds(100))
      if firstAt == nil, !seen.withLock({ $0.isEmpty }) { firstAt = .now }
      if let firstAt, Date.now.timeIntervalSince(firstAt) > 0.6 { break }
    }
    browser.cancel()
    let services = seen.withLock { $0 }
    return await withTaskGroup(of: (Int, Found?).self) { group in
      var index = 0
      for (name, (endpoint, interfaces, words)) in services.sorted(by: { $0.key < $1.key }) {
        guard case .service(_, let type, let domain, _) = endpoint else { continue }
        for interface in ranked(interfaces) {
          let scoped = NWEndpoint.service(name: name, type: type, domain: domain, interface: interface)
          let order = index
          index += 1
          group.addTask {
            guard let (address, port) = await resolve(scoped, on: interface, within: seconds) else { return (order, nil) }
            return (order, Found(name: name, interface: interface, address: address, posePort: port, words: words, endpoint: scoped))
          }
        }
      }
      var found: [(Int, Found)] = []
      for await (order, one) in group { if let one { found.append((order, one)) } }
      return found.sorted { $0.0 < $1.0 }.map(\.1)
    }
  }

  /// The IPv4 address and port a service resolves to on one interface; nil
  /// when it does not within the time. A UDP "connection" sends nothing.
  static func resolve(_ endpoint: NWEndpoint, on interface: NWInterface, within seconds: Double) async -> (String, UInt16)? {
    let parameters = NWParameters.udp
    parameters.requiredInterface = interface
    // medbot listens on IPv4 only; the name also resolves to IPv6 link-local addresses.
    if let ip = parameters.defaultProtocolStack.internetProtocol as? NWProtocolIP.Options { ip.version = .v4 }
    let connection = NWConnection(to: endpoint, using: parameters)
    let queue = DispatchQueue(label: "medbot.phone.resolve")
    let once = ScanUpload.Once()
    return await withCheckedContinuation { (done: CheckedContinuation<(String, UInt16)?, Never>) in
      connection.stateUpdateHandler = { state in
        switch state {
        case .ready:
          var resolved: (String, UInt16)?
          if case .hostPort(let host, let port)? = connection.currentPath?.remoteEndpoint,
            let address = "\(host)".split(separator: "%").first.map(String.init)
          {
            resolved = (address, port.rawValue)
          }
          once.run { done.resume(returning: resolved) }
          connection.cancel()
        case .failed, .cancelled:
          once.run { done.resume(returning: nil) }
        default: break  // waiting: the lookup goes on until the time runs out
        }
      }
      connection.start(queue: queue)
      queue.asyncAfter(deadline: .now() + seconds) {
        once.run { done.resume(returning: nil) }
        connection.cancel()
      }
    }
  }
}
