import Foundation
import Network

// The app's end of the cable link, on the laptop (tests/test_phone_robot_link_app.py).
//   link-sample frames              the wire: frames, the reader, "ahead" from sectors
//   link-sample serve PORT SECONDS  the server, with a fixed state; prints each new answer from the robot

func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

func report(_ d: [Float?], seen: Float = 5, c: Float = 1, span: Float = 32.6, why: AheadSectors.Why? = nil) -> AheadSectors.Report {
  AheadSectors.Report(left: span, right: -span, distance: d, seen: d.map { _ in seen }, confidence: d.map { _ in c }, why: why)
}

func words(_ a: (PhoneLinkWire.Ahead, Double?)) -> String {
  switch a.0 {
  case .metres(let m): return String(format: "%.2f", m) + " " + PhoneLinkWire.number(a.1, 3)
  case .clear: return "clear " + PhoneLinkWire.number(a.1, 3)
  case .unknown: return "unknown " + PhoneLinkWire.number(a.1, 3)
  }
}

let args = CommandLine.arguments
switch args.count > 1 ? args[1] : "" {
case "frames":
  // The contract's example (docs/phone-robot-link.md).
  let example = PhoneLinkWire.State(
    seq: 42, clock: 812.25, interview: .running, since: 31.5, ahead: .metres(1.27), person: true, aheadAge: 0.08)
  print("example", hex(example.frame()!))
  let ended = PhoneLinkWire.State(seq: 7, clock: nil, interview: .ended, reason: "no_answer", since: 2, ahead: .unknown, person: nil, aheadAge: 0.1)
  print("ended", String(decoding: ended.body(), as: UTF8.self))
  let clear = PhoneLinkWire.State(seq: 4_294_967_295, clock: 1.0005, interview: .none, since: nil, ahead: .clear, person: false, aheadAge: 0.0999)
  print("clear", String(decoding: clear.body(), as: UTF8.self))
  print("odd-reason", String(decoding: PhoneLinkWire.State(seq: 1, interview: .ended, reason: "made up").body(), as: UTF8.self))
  print("crc", String(PhoneLinkWire.crc32(Data("123456789".utf8)), radix: 16))
  // "ahead": 9 sectors over 65 degrees, the phone at the robot's middle line.
  let none: [Float?] = Array(repeating: nil, count: 9)
  var box = none; box[4] = 1.4
  var side = none; side[0] = 0.5  // 0.5 m at 29 deg left: 0.24 m to the side, in the corridor
  var far = none; far[0] = 2.0  // 2 m at 29 deg left: 0.97 m to the side, not
  print("ahead-clear", words(PhoneLinkWire.ahead(from: report(none), age: 0.05, trackingNormal: true)))
  print("ahead-box", words(PhoneLinkWire.ahead(from: report(box), age: 0.05, trackingNormal: true)))
  print("ahead-side", words(PhoneLinkWire.ahead(from: report(side), age: 0.05, trackingNormal: true)))
  print("ahead-far", words(PhoneLinkWire.ahead(from: report(far), age: 0.05, trackingNormal: true)))
  var dark = AheadSectors.Report(left: 32.6, right: -32.6, distance: none, seen: Array(repeating: 5, count: 9), confidence: Array(repeating: 1, count: 9), why: nil)
  dark.confidence[8] = 0.19
  print("ahead-dark", words(PhoneLinkWire.ahead(from: dark, age: 0.05, trackingNormal: true)))
  var zero = none; zero[4] = 0
  print("ahead-zero", words(PhoneLinkWire.ahead(from: report(zero), age: 0.05, trackingNormal: true)))
  print("ahead-old", words(PhoneLinkWire.ahead(from: report(box), age: 0.6, trackingNormal: true)))
  print("ahead-tracking", words(PhoneLinkWire.ahead(from: report(box), age: 0.05, trackingNormal: false)))
  print("ahead-covered", words(PhoneLinkWire.ahead(from: report(box, why: .covered), age: 0.05, trackingNormal: true)))
  print("ahead-none", words(PhoneLinkWire.ahead(from: nil, age: nil, trackingNormal: true)))
  // The reader, on the bytes given as hex on stdin.
  let input = readLine() ?? ""
  var bytes = Data()
  var i = input.startIndex
  while i < input.endIndex, let j = input.index(i, offsetBy: 2, limitedBy: input.endIndex) {
    bytes.append(UInt8(input[i..<j], radix: 16)!)
    i = j
  }
  var reader = PhoneLinkWire.Reader()
  var got: [String] = []
  var k = 0
  while k < bytes.count {  // in pieces of 7 bytes: frames split across reads
    let piece = bytes[k..<min(k + 7, bytes.count)]
    for f in reader.feed(Data(piece)) {
      let a = f.kind == PhoneLinkWire.kindAnswer ? PhoneLinkWire.answer(f.body) : nil  // an unknown kind is skipped
      got.append("\(f.kind):" + (a.map { "\($0.seq.map(String.init) ?? "null")/\($0.heard)/\($0.bad)/\($0.watchdogHears ? "hears" : "silent")/\($0.state)/\($0.leg)" } ?? "-"))
    }
    k += 7
  }
  print("read", reader.good, reader.bad, got.joined(separator: " "))
  print("loopback", PhoneLinkServer.isLoopback(.hostPort(host: "127.0.0.1", port: 1)), PhoneLinkServer.isLoopback(.hostPort(host: "::1", port: 1)),
    PhoneLinkServer.isLoopback(.hostPort(host: "::ffff:127.0.0.1", port: 1)), PhoneLinkServer.isLoopback(.hostPort(host: "192.168.1.5", port: 1)),
    PhoneLinkServer.isLoopback(.hostPort(host: "fe80::1", port: 1)))

case "serve":
  let port = UInt16(args[2])!
  let seconds = Double(args[3])!
  let interview = PhoneLinkWire.Interview(rawValue: args.count > 4 ? args[4] : "running") ?? .unknown
  let ahead: PhoneLinkWire.Ahead = args.count > 5 ? (args[5] == "clear" ? .clear : Float(args[5]).map { .metres($0) } ?? .unknown) : .unknown
  let began = ProcessInfo.processInfo.systemUptime
  let server = PhoneLinkServer(port: port) {
    PhoneLinkWire.State(
      seq: 0, clock: ProcessInfo.processInfo.systemUptime, interview: interview, reason: interview == .ended ? "done" : nil,
      since: ProcessInfo.processInfo.systemUptime - began, ahead: ahead, person: nil, aheadAge: 0.05)
  }
  server.start()
  var last = ""
  let end = Date().addingTimeInterval(seconds)
  while Date() < end {
    Thread.sleep(forTimeInterval: 0.05)
    let s = server.status
    let now = ProcessInfo.processInfo.systemUptime
    let line = "listening=\(s.listening) connected=\(s.connected) hears=\(s.robotHears(now: now))"
      + (s.answer.map { " state=\($0.state) leg=\($0.leg) watchdog=\($0.watchdogHears ? "hears" : "silent") heard>0=\($0.heard > 0)" } ?? "")
    if line != last {
      print(line)
      fflush(stdout)
      last = line
    }
  }
  let s = server.status
  print("end sent>0=\(s.sent > 0) bad=\(s.bad) connections=\(s.connections) refused=\(s.refused)")
  server.stop()

default:
  print("link-sample frames | serve PORT SECONDS [INTERVIEW] [AHEAD]")
  exit(2)
}
