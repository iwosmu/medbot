import Network

/// Looks for medbot's own announcement (medbot --announce, Wire.laptopType)
/// on every link the phone has: the wifi, the hotspot, the USB cable's
/// link-local network. Each medbot found is handed over with its scan port.
final class LaptopFinder {
  private var browser: NWBrowser?
  private let queue = DispatchQueue(label: "medbot.phone.finder")

  /// found: on the main actor, with the service's endpoint, its name and the
  /// scan port it announced (nil: none announced).
  func start(found: @escaping @MainActor (NWEndpoint, String, UInt16?) -> Void) {
    stop()
    let browser = NWBrowser(for: .bonjourWithTXTRecord(type: Wire.laptopType, domain: nil), using: .udp)
    browser.browseResultsChangedHandler = { results, _ in
      for result in results {
        guard case .service(let name, let type, let domain, _) = result.endpoint else { continue }
        var scanPort: UInt16?
        if case .bonjour(let txt) = result.metadata, let words = txt["scan"], let port = UInt16(words), port > 0 {
          scanPort = port
        }
        let endpoint = NWEndpoint.service(name: name, type: type, domain: domain, interface: nil)
        Task { @MainActor in found(endpoint, name, scanPort) }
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
