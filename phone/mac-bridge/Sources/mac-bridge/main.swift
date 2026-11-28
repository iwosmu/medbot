import Foundation
import Network

// The laptop's end of the link that needs no shared wifi.
//
// It advertises the Bonjour service "_medbot-pose._udp" with peer-to-peer
// allowed (AWDL, what AirDrop uses), so the Medbot Phone app finds this Mac
// with no access point between them and no typed address. Every datagram the
// phone sends is passed on unchanged to UDP 127.0.0.1:47800, where medbot (or
// phone/receiver.py) listens; what that sends back (the acks) is passed on to
// the phone. medbot needs no change.
//
//   swift run mac-bridge                     # from phone/mac-bridge
//   swift run mac-bridge --forward 127.0.0.1:47800 --name medbot --no-peer-to-peer

struct Options: Sendable {
  var name = "medbot"
  var forwardHost = "127.0.0.1"
  var forwardPort: UInt16 = 47800
  var peerToPeer = true

  init(_ words: [String]) {
    var arguments = words
    while !arguments.isEmpty {
      let argument = arguments.removeFirst()
      switch argument {
      case "--name" where !arguments.isEmpty:
        name = arguments.removeFirst()
      case "--forward" where !arguments.isEmpty:
        let parts = arguments.removeFirst().split(separator: ":")
        guard parts.count == 2, let port = UInt16(parts[1]), port > 0 else {
          print("--forward wants host:port")
          exit(2)
        }
        forwardHost = String(parts[0])
        forwardPort = port
      case "--no-peer-to-peer":
        peerToPeer = false
      default:
        print("usage: mac-bridge [--name medbot] [--forward 127.0.0.1:47800] [--no-peer-to-peer]")
        exit(argument == "--help" ? 0 : 2)
      }
    }
  }
}

let options = Options(Array(CommandLine.arguments.dropFirst()))

setvbuf(stdout, nil, _IOLBF, 0)
let queue = DispatchQueue(label: "medbot.mac-bridge")

/// One phone. Everything in it runs on "queue".
final class Relay: @unchecked Sendable {
  private let phone: NWConnection
  private let medbot: NWConnection
  private var toMedbot = 0
  private var toPhone = 0
  private var lastHeard = Date()
  private var timer: DispatchSourceTimer?
  private var isOver = false

  init(phone: NWConnection, forwardTo host: String, port: UInt16) {
    self.phone = phone
    // A socket of its own for this phone: medbot answers to it, and the answer goes to this phone.
    medbot = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: .udp)
  }

  func start() {
    phone.stateUpdateHandler = { [self] state in
      switch state {
      case .ready:
        print("phone connected from \(phone.endpoint) over \(interface)")
      case .failed(let error):
        end("phone link failed: \(error)")
      case .cancelled:
        end("phone link closed")
      default:
        break
      }
    }
    medbot.stateUpdateHandler = { [self] state in
      if case .failed(let error) = state { end("no way to medbot: \(error)") }
    }
    phone.start(queue: queue)
    medbot.start(queue: queue)
    receiveFromPhone()
    receiveFromMedbot()
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + 1, repeating: 1)
    timer.setEventHandler { [self] in
      print("\(interface): \(toMedbot) from the phone, \(toPhone) back to it, in the last second")
      toMedbot = 0
      toPhone = 0
      // UDP has no "closed". A phone that went away is silent.
      if Date().timeIntervalSince(lastHeard) > 10 { end("phone silent for 10 s") }
    }
    timer.resume()
    self.timer = timer
  }

  /// "awdl0" is the peer-to-peer wifi; "en0" is the ordinary wifi.
  private var interface: String {
    phone.currentPath?.availableInterfaces.first?.name ?? "?"
  }

  private func receiveFromPhone() {
    phone.receiveMessage { [self] data, _, _, error in
      if let data, !data.isEmpty {
        toMedbot += 1
        lastHeard = Date()
        medbot.send(content: data, completion: .idempotent)  // unchanged
      }
      if error == nil, !isOver { receiveFromPhone() }
    }
  }

  private func receiveFromMedbot() {
    medbot.receiveMessage { [self] data, _, _, error in
      if let data, !data.isEmpty {
        toPhone += 1
        phone.send(content: data, completion: .idempotent)
      }
      // "Connection refused" comes here when nothing listens on the port. Keep trying.
      if !isOver {
        if error == nil { receiveFromMedbot() } else { queue.asyncAfter(deadline: .now() + 1) { [self] in receiveFromMedbot() } }
      }
    }
  }

  private func end(_ why: String) {
    guard !isOver else { return }
    isOver = true
    print(why)
    timer?.cancel()
    phone.cancel()
    medbot.cancel()
  }
}

let parameters = NWParameters.udp
parameters.includePeerToPeer = options.peerToPeer
let listener: NWListener
do {
  listener = try NWListener(using: parameters)
} catch {
  print("cannot listen: \(error)")
  exit(1)
}
listener.service = NWListener.Service(name: options.name, type: "_medbot-pose._udp")
listener.stateUpdateHandler = { state in
  switch state {
  case .ready:
    print("listening on UDP port \(listener.port.map { "\($0)" } ?? "?"), peer-to-peer \(options.peerToPeer ? "on" : "off"); forwarding to \(options.forwardHost):\(options.forwardPort)")
  case .waiting(let error):
    print("waiting: \(error). Is Wi-Fi on? Is Local Network allowed for this terminal (System Settings > Privacy & Security)?")
  case .failed(let error):
    print("failed: \(error)")
    exit(1)
  default:
    break
  }
}
listener.serviceRegistrationUpdateHandler = { change in
  switch change {
  case .add(let endpoint): print("advertised as \(endpoint)")
  case .remove(let endpoint): print("no longer advertised as \(endpoint)")
  @unknown default: break
  }
}
listener.newConnectionHandler = { connection in
  Relay(phone: connection, forwardTo: options.forwardHost, port: options.forwardPort).start()
}
listener.start(queue: queue)
dispatchMain()
