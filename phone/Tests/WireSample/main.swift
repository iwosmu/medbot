import Foundation

// Laptop-side check of the app's encoder. tests/test_phone_wire.py compiles
// this file together with MedbotPhone/Wire/Wire.swift and gives every printed
// line to phone/receiver.py's parser. It is not part of the app.

let session = UUID(uuidString: "3F2504E0-4F89-41D3-9A0C-0305E82C3301")!
let half = Float(0.5).squareRoot()

func emit(_ data: Data?) {
  print(data.map { String(decoding: $0, as: UTF8.self) } ?? "nil")
}

for (seq, track) in TrackState.allCases.enumerated() {
  emit(
    PoseMessage(
      seq: seq, session: session, ts: 81234.567891234, wall: 1_795_875_000.123456,
      p: [1.25, -0.000012345, 12345.678], q: [0, half, 0, half], track: track,
      front: seq == 0 ? 1.2345 : seq == 2 ? .nan : nil
    ).encoded())
}
emit(
  PoseMessage(
    seq: 6, session: session, ts: 1, wall: 2, p: [0, -0.0, 1e-30], q: [0, 0, 0, 1],
    track: .normal, map: .relocalized
  ).encoded())
emit(
  HelloMessage(
    session: session, device: "iPhone17,2", app: "0.1.0 \"quoted\" \\ \u{01}\n", rate: 30,
    mount: .landscapeRight
  ).encoded())
// Not finite: must print "nil", never a datagram.
emit(
  PoseMessage(
    seq: 7, session: session, ts: 1, wall: 2, p: [.nan, 0, 0], q: [0, 0, 0, 1], track: .normal
  ).encoded())
emit(
  PoseMessage(
    seq: 8, session: session, ts: 1, wall: 2, p: [0, 0, 0], q: [0, .infinity, 0, 1], track: .normal
  ).encoded())

// FrontWindow on made-up depth pictures, 90 columns by 60 rows.
let width = 90
let height = 60

func nearest(
  _ window: FrontWindow = FrontWindow(), confidence level: UInt8 = 2,
  _ paint: (inout [Float32]) -> Void
) -> String {
  var depth = [Float32](repeating: 2.0, count: width * height)
  paint(&depth)
  let confidence = [UInt8](repeating: level, count: width * height)
  let result = depth.withUnsafeBytes { depthBytes in
    confidence.withUnsafeBytes { confidenceBytes in
      window.nearest(
        depth: depthBytes.baseAddress!, depthBytesPerRow: width * 4,
        confidence: confidenceBytes.baseAddress!, confidenceBytesPerRow: width,
        width: width, height: height)
    }
  }
  return result.map { String(format: "%.3f", $0) } ?? "nil"
}

func box(_ depth: inout [Float32], columns: Range<Int>, rows: Range<Int>, at metres: Float32) {
  for row in rows { for column in columns { depth[row * width + column] = metres } }
}

let standard = FrontWindow()
print("window \(standard.columns(of: width)) \(standard.rows(of: height))")
print("wall", nearest { _ in })
print("box", nearest { box(&$0, columns: 40..<50, rows: 30..<40, at: 0.8) })
print("outside", nearest { box(&$0, columns: 5..<25, rows: 30..<40, at: 0.8) })
print("speck", nearest { box(&$0, columns: 40..<43, rows: 30..<31, at: 0.3) })
print("low", nearest(confidence: 0) { _ in })
print("far", nearest { depth in
  for index in depth.indices { depth[index] = index % 2 == 0 ? 0 : .nan }
})
var wide = FrontWindow()
wide.widthShare = 1
print("wide", nearest(wide) { box(&$0, columns: 5..<25, rows: 30..<40, at: 0.8) })

// PointCloud: thinning and the PLY file. The file goes to the path given as
// the first argument.
var cloud = PointCloud()
cloud.add([0.001, 0.001, 0.001])
cloud.add([0.015, 0.019, 0.004])  // the same 2 cm cube: not added
cloud.add([0.021, 0.001, 0.001])  // the next cube along x
cloud.add([-0.001, 0.001, 0.001])  // the cube on the other side of zero
cloud.add([1.5, -2.25, 3.125])
cloud.add([.nan, 0, 0])  // not added
cloud.add([0, .infinity, 0])  // not added
print("cloud \(cloud.count)")
if CommandLine.arguments.count > 1 {
  let file = cloud.ply(comments: ["made by the test", "two\nlines"])
  try file.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
  print("ply \(file.count)")
}

// RTPPacketizer: a small NAL, and one that must be split (FU-A).
func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }
var packetizer = RTPPacketizer(ssrc: 0x1122_3344, sequence: 0xFFFE)
packetizer.maxPayload = 6
for packet in packetizer.packets(nal: Data([0x67, 1, 2, 3]), timestamp: 0x0102_0304, isLastOfPicture: false) {
  print("rtp \(hex(packet))")
}
for packet in packetizer.packets(nal: Data([0x65] + Array(10...18)), timestamp: 90_000, isLastOfPicture: true) {
  print("rtp \(hex(packet))")
}
print("framed \(hex(RTPPacketizer.interleaved(Data([1, 2, 3]), channel: 0)))")
print("sdp \(RTPPacketizer.sdp(sps: Data([0x67, 0x42, 0xC0, 0x1F, 0xAA]), pps: Data([0x68, 0xCE])).split(separator: "\r\n")[7])")

// Wire.isTailnet: which targets may leave the wifi for the Tailscale tunnel.
let hosts = [
  "100.64.0.1", "100.101.2.3", "100.127.255.255", "phone.example-tailnet.ts.net", "Laptop.TS.NET.",
  "fd7a:115c:a1e0::1", "[fd7a:115c:a1e0:ab12::5]",
  "100.63.255.255", "100.128.0.1", "192.168.1.10", "10.0.0.2", "100.64.0", "100.64.0.1.5",
  "100.064x.0.1", "ts.net.example.com", "laptop.local", "",
]
print("tailnet " + hosts.map { Wire.isTailnet($0) ? "1" : "0" }.joined())

// Wire.addresses and PathChoice: the order of laptop addresses, and when to leave one.
print("addresses " + Wire.addresses(" 100.101.2.3, 192.168.1.10;192.168.1.10  laptop.local,,").joined(separator: "|"))
func step(_ count: Int, _ current: Int, now: Double, opened: Double, ack: Double?) -> String {
  switch PathChoice.step(count: count, current: current, now: now, openedAt: opened, lastAck: ack) {
  case .stay: "stay"
  case .reopen: "reopen"
  case .move(let index): "move\(index)"
  }
}
print(
  "path "
    + [
      step(2, 0, now: 104, opened: 100, ack: nil),  // a new path gets 5 s
      step(2, 0, now: 105.5, opened: 100, ack: nil),  // no answer in 5 s: next
      step(2, 1, now: 107, opened: 100, ack: nil),  // the last one: back to the first
      step(2, 0, now: 200, opened: 100, ack: 198),  // heard 2 s ago: stay
      step(2, 0, now: 200, opened: 100, ack: 196.5),  // silent 3.5 s: next
      step(3, 1, now: 106, opened: 100, ack: 99),  // only an earlier path was heard: next
      step(3, 1, now: 106, opened: 100, ack: 105),  // this path answered: stay
      step(1, 0, now: 200, opened: 100, ack: nil),  // one address, old receiver without acks: stay
      step(1, 0, now: 200, opened: 100, ack: 196),  // one address, acks stopped: reopen
      step(1, 0, now: 104, opened: 100, ack: 90),  // reopened 4 s ago: wait
      step(0, 0, now: 200, opened: 100, ack: nil),
    ].joined(separator: ","))

// AckMessage: every further argument is one datagram from the laptop.
for text in CommandLine.arguments.dropFirst(2) {
  if let ack = AckMessage(datagram: Data(text.utf8)) {
    print("ack \(ack.session.uuidString) \(ack.seq) \(ack.heard) \(ack.wall)")
  } else {
    print("ack nil")
  }
}
