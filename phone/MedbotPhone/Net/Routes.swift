import Foundation

/// One way from this phone to the laptop: an address, the port, and the
/// phone's interface it must leave by. The scan (TCP) tries them best first:
/// the cable, then the wifi, then Tailscale (see Routes.order).
nonisolated struct Route: Sendable, Equatable {
  enum Via: Int, Sendable, Comparable {
    case cable, wifi, tailnet
    static func < (a: Via, b: Via) -> Bool { a.rawValue < b.rawValue }
  }

  var address: String
  var port: UInt16
  /// The phone's interface, e.g. "en2" for the cable. Needed for a link-local
  /// address (169.254.x.x): the route must not be left to the system.
  var interface: String?
  var via: Via

  init(address: String, port: UInt16, interface: String? = nil, via: Via? = nil) {
    self.address = address
    self.port = port
    self.interface = interface
    self.via = via ?? Routes.via(address)
  }

  /// "the cable (169.254.10.20)", for the screen.
  var words: String {
    switch via {
    case .cable: "the cable (\(address))"
    case .wifi: "the wifi (\(address))"
    case .tailnet: "Tailscale (\(address))"
    }
  }
}

nonisolated enum Routes {
  /// 169.254.x.x: the USB cable's own network (or a link with no DHCP). The
  /// laptop's address on it changes at every replug: never remember one.
  static func isLinkLocal(_ address: String) -> Bool { address.hasPrefix("169.254.") }

  /// 172.20.10.0/28: the phone's Personal Hotspot.
  static func isHotspot(_ address: String) -> Bool {
    guard address.hasPrefix("172.20.10."), let last = Int(address.dropFirst(10)) else { return false }
    return (0..<16).contains(last)
  }

  static func via(_ address: String) -> Route.Via {
    if Wire.isTailnet(address) { return .tailnet }
    if isLinkLocal(address) || isHotspot(address) { return .cable }
    return .wifi
  }

  /// The phone's interfaces in the order to try them: the cable's first (en2,
  /// anpi0, bridge100: any name iOS gives it), then the wifi (en0), then a
  /// tunnel, then peer-to-peer wifi and the rest.
  static func rank(interface name: String) -> Int {
    if name == "en0" { return 1 }
    if name.hasPrefix("utun") || name.hasPrefix("ipsec") { return 2 }
    if name.hasPrefix("awdl") || name.hasPrefix("llw") || name.hasPrefix("lo") || name.hasPrefix("pdp_ip") { return 3 }
    return 0
  }

  /// This interface is the USB cable (or the hotspot): not the wifi, not the
  /// mobile network, not a tunnel, and its address is link-local or the
  /// hotspot's. (The cable carries 169.254.x.x even with the hotspot off.)
  static func isCable(interface name: String, address: String) -> Bool {
    rank(interface: name) == 0 && (isLinkLocal(address) || isHotspot(address))
  }

  /// Every route once, best first. found: what medbot's announcement resolved
  /// to just now, on each interface (with the scan port it announced). known:
  /// addresses heard, typed or learned, on the given port. A Tailscale address
  /// only when this phone is in a tailnet; a link-local address only with its
  /// interface (a remembered one is dead after a replug).
  static func order(found: [Route], known: [String], port: UInt16, phoneHasTailnet: Bool) -> [Route] {
    let plain = known.filter { Wire.addresses($0) == [$0] && !isLinkLocal($0) }.map { Route(address: $0, port: port) }
    var seen = Set<String>()
    let all = (found + plain).filter { route in
      if route.via == .tailnet && !phoneHasTailnet { return false }
      if isLinkLocal(route.address) && route.interface == nil { return false }
      return seen.insert(route.address).inserted
    }
    return all.enumerated().sorted { ($0.element.via, $0.offset) < ($1.element.via, $1.offset) }.map(\.element)
  }

  /// One line: what to do when no route took the scan.
  static func advice(tried: [Route]) -> String {
    tried.contains { $0.via == .cable }
      ? "Check that medbot runs with --phone-scan, plug the cable in again and press Send again."
      : "Plug in the cable and press Send again."
  }
}
