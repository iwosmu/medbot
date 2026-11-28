import Network

/// Looks for medbot's own announcement (medbot --announce, Wire.laptopType)
/// on every link the phone has: the wifi, the hotspot, the USB cable's
/// link-local network. Each medbot found is handed over once.
final class LaptopFinder {
  private var browser: NWBrowser?
  private let queue = DispatchQueue(label: "medbot.phone.finder")

  /// found: on the main actor, with the service's endpoint and name.
  func start(found: @escaping @MainActor (NWEndpoint, String) -> Void) {
    stop()
    let browser = NWBrowser(for: .bonjour(type: Wire.laptopType, domain: nil), using: .udp)
    browser.browseResultsChangedHandler = { results, _ in
      for result in results {
        guard case .service(let name, let type, let domain, _) = result.endpoint else { continue }
        let endpoint = NWEndpoint.service(name: name, type: type, domain: domain, interface: nil)
        Task { @MainActor in found(endpoint, name) }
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
