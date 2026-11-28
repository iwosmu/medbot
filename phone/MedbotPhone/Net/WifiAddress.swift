import Foundation

/// This phone's own IPv4 address on wifi (interface en0), or nil when it has none.
/// For the person at the laptop: it is the address the datagrams come from.
nonisolated func wifiAddress() -> String? {
  var list: UnsafeMutablePointer<ifaddrs>?
  guard getifaddrs(&list) == 0, let first = list else { return nil }
  defer { freeifaddrs(list) }
  for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
    let interface = entry.pointee
    guard let address = interface.ifa_addr, address.pointee.sa_family == UInt8(AF_INET),
      String(cString: interface.ifa_name) == "en0"
    else { continue }
    var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
    guard
      getnameinfo(
        address, socklen_t(address.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0
    else { continue }
    return String(decoding: host.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
  }
  return nil
}

/// The laptop's possible addresses over the cable: when this phone's Personal
/// Hotspot serves a Mac over USB (or wifi), the phone is 172.20.10.1 on a
/// bridge interface and its clients get 172.20.10.2 to .14 (a /28). Empty when
/// the hotspot serves no one: then no packet goes to these addresses.
nonisolated func cableAddresses() -> [String] {
  var list: UnsafeMutablePointer<ifaddrs>?
  guard getifaddrs(&list) == 0, let first = list else { return [] }
  defer { freeifaddrs(list) }
  var own: [UInt8] = []
  for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
    let interface = entry.pointee
    // Any interface: its name differs by iOS version and by USB or wifi.
    guard let address = interface.ifa_addr, address.pointee.sa_family == UInt8(AF_INET) else { continue }
    let ip = address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr.s_addr }
    let bytes = withUnsafeBytes(of: ip) { Array($0) }  // network order: 172, 20, 10, x
    if bytes.count == 4, bytes[0] == 172, bytes[1] == 20, bytes[2] == 10, bytes[3] < 16 { own.append(bytes[3]) }
  }
  guard !own.isEmpty else { return [] }
  return (2...14).filter { !own.contains(UInt8($0)) }.map { "172.20.10.\($0)" }
}

/// Every IPv4 interface of this phone and its address, lo0 left out.
nonisolated func phoneInterfaces() -> [(name: String, address: String)] {
  var list: UnsafeMutablePointer<ifaddrs>?
  guard getifaddrs(&list) == 0, let first = list else { return [] }
  defer { freeifaddrs(list) }
  var found: [(name: String, address: String)] = []
  for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
    let interface = entry.pointee
    guard let address = interface.ifa_addr, address.pointee.sa_family == UInt8(AF_INET) else { continue }
    var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
    guard getnameinfo(address, socklen_t(address.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0
    else { continue }
    let name = String(cString: interface.ifa_name)
    guard name != "lo0" else { continue }
    found.append((name, String(decoding: host.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)))
  }
  return found
}

/// "en0=192.168.1.20 en2=169.254.3.4", for the log.
nonisolated func interfaceList() -> String {
  phoneInterfaces().map { $0.name + "=" + $0.address }.joined(separator: " ")
}

/// The interfaces that are the USB cable (or the hotspot), e.g. ["en2"]; see Routes.isCable.
nonisolated func cableInterfaces() -> [String] {
  phoneInterfaces().filter { Routes.isCable(interface: $0.name, address: $0.address) }.map(\.name)
}

/// This phone has a Tailscale address: a laptop's Tailscale address can be tried.
nonisolated func phoneHasTailnet() -> Bool {
  phoneInterfaces().contains { Wire.isTailnet($0.address) }
}
