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

// FrontCorridor on made-up depth pictures: a ray-cast floor, and a box on it.
// The depth picture is 256 x 192 like ARKit's; the LiDAR's reach is 5 m.
let width = 256
let height = 192

struct Scene {
  var phoneHeight: Float = 0.4
  /// The box: metres ahead (-z), to the right (+x), and its height; nil: none.
  var box: (ahead: ClosedRange<Float>, right: ClosedRange<Float>, tall: Float)?
  var reach: Float = 5
}

/// The camera's rotation, column-major, for a camera that looks along -z and
/// is pitched down, then rolled about its own axis (degrees).
func rotation(pitchDown: Float, roll: Float) -> [Float] {
  let p = pitchDown * .pi / 180, r = roll * .pi / 180
  // Pitched: x (1,0,0), y (0,cos,-sin), z (0,sin,cos).
  let x0: [Float] = [1, 0, 0], y0: [Float] = [0, cos(p), -sin(p)], z0: [Float] = [0, sin(p), cos(p)]
  // Roll about z: x' = cos*x + sin*y, y' = -sin*x + cos*y.
  let x = (0..<3).map { cos(r) * x0[$0] + sin(r) * y0[$0] }
  let y = (0..<3).map { -sin(r) * x0[$0] + cos(r) * y0[$0] }
  return x + y + z0
}

func render(_ scene: Scene, _ camera: FrontCorridor.Camera) -> [Float32] {
  var depth = [Float32](repeating: 0, count: width * height)
  let m = camera.rotation
  for row in 0..<height {
    for column in 0..<width {
      // The ray for a depth of 1 along the camera's axis, in the world.
      let c: [Float] = [(Float(column) - camera.cx) / camera.fx, -(Float(row) - camera.cy) / camera.fy, -1]
      let d = (0..<3).map { c[0] * m[$0] + c[1] * m[3 + $0] + c[2] * m[6 + $0] }
      var t = Float.infinity
      if d[1] < 0 { t = -scene.phoneHeight / d[1] }  // the floor at y = -height
      if let box = scene.box {
        // Slabs: x = right, y from the floor up to tall, -z = ahead.
        let lows: [Float] = [box.right.lowerBound, -scene.phoneHeight, -box.ahead.upperBound]
        let highs: [Float] = [box.right.upperBound, -scene.phoneHeight + box.tall, -box.ahead.lowerBound]
        var near: Float = 0, far = Float.infinity
        for axis in 0..<3 {
          if d[axis] == 0 {
            if 0 < lows[axis] || 0 > highs[axis] { far = -1 }
            continue
          }
          let a = lows[axis] / d[axis], b = highs[axis] / d[axis]
          near = max(near, min(a, b))
          far = min(far, max(a, b))
        }
        if near <= far, near > 0 { t = min(t, near) }
      }
      depth[row * width + column] = t < scene.reach ? t : 0
    }
  }
  return depth
}

func front(
  _ scene: Scene, pitchDown: Float = 10, roll: Float = 0, setHeight: Float? = nil, confidence level: UInt8 = 2,
  _ paint: (inout [Float32]) -> Void = { _ in }
) -> String {
  let camera = FrontCorridor.Camera(
    rotation: rotation(pitchDown: pitchDown, roll: roll), fx: 200, fy: 200, cx: 128, cy: 96)
  var depth = render(scene, camera)
  paint(&depth)
  let confidence = [UInt8](repeating: level, count: width * height)
  let reading = depth.withUnsafeBytes { depthBytes in
    confidence.withUnsafeBytes { confidenceBytes in
      FrontCorridor().reading(
        depth: depthBytes.baseAddress!, depthBytesPerRow: width * 4,
        confidence: confidenceBytes.baseAddress!, confidenceBytesPerRow: width,
        width: width, height: height, camera: camera, phoneHeight: setHeight ?? scene.phoneHeight)
    }
  }
  guard let reading else { return "nil" }
  return "\(reading.obstacle.map { String(format: "%.2f", $0) } ?? "clear") \(String(format: "%.1f", reading.seen))"
}

let boxAhead = Scene(box: (1.5...1.8, -0.2...0.2, 0.5))
print("front floor", front(Scene()))
print("front box", front(boxAhead))
print("front tilted", front(boxAhead, pitchDown: 25, roll: 12))
print("front hand", front(Scene(phoneHeight: 1.2, box: (1.5...1.8, -0.2...0.2, 0.5)), pitchDown: 30))
print("front aside", front(Scene(box: (1.5...1.8, 0.5...0.9, 0.5))))
print("front low", front(Scene(box: (1.5...1.8, -0.2...0.2, 0.05))))
print("front speck", front(Scene()) { depth in
  for column in 120..<123 { depth[150 * width + column] = 0.3 }
})
print("front down", front(Scene(), pitchDown: 85))
print("front untrusted", front(boxAhead, confidence: 0))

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

// The place id goes out only while the pose is in the saved place's frame.
let placeID = UUID(uuidString: "6BA7B810-9DAD-11D1-80B4-00C04FD430C8")!
emit(
  PoseMessage(
    seq: 9, session: session, ts: 1, wall: 2, p: [0, 0, 0], q: [0, 0, 0, 1], track: .normal,
    map: .relocalized, place: placeID
  ).encoded())
emit(
  PoseMessage(
    seq: 10, session: session, ts: 1, wall: 2, p: [0, 0, 0], q: [0, 0, 0, 1], track: .limitedRelocalizing,
    map: .none, place: placeID
  ).encoded())

// AckMessage: every further argument is one datagram from the laptop.
for text in CommandLine.arguments.dropFirst(2) {
  if let ack = AckMessage(datagram: Data(text.utf8)) {
    print("ack \(ack.session.uuidString) \(ack.seq) \(ack.heard) \(ack.wall)")
  } else {
    print("ack nil")
  }
}
