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
