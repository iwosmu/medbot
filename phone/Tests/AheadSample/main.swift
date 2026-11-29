import Foundation

// Laptop-side check of the "ahead" report. tests/test_phone_ahead.py compiles
// this file with Wire/Wire.swift, Wire/FrontCorridor.swift and
// Wire/AheadSectors.swift, and reads what it prints. It is not part of the app.
//
// Depth pictures are ray-cast: a floor 0.4 m under the phone and boxes on it
// or above it. 256 x 192 pixels like ARKit's, fx = fy = 200 (a view about
// 65 degrees wide), the LiDAR's reach 5 m.

let width = 256
let height = 192

struct Box {
  /// Metres ahead (-z), to the right (+x), and from/to height above the floor.
  var ahead: ClosedRange<Float>
  var right: ClosedRange<Float>
  var from: Float
  var to: Float
}

func rotation(pitchDown: Float) -> [Float] {
  let p = pitchDown * .pi / 180
  return [1, 0, 0] + [0, cos(p), -sin(p)] + [0, sin(p), cos(p)]
}

func render(_ boxes: [Box], _ camera: FrontCorridor.Camera, phoneHeight: Float = 0.4, reach: Float = 5) -> [Float32] {
  var depth = [Float32](repeating: 0, count: width * height)
  let m = camera.rotation
  for row in 0..<height {
    for column in 0..<width {
      let c: [Float] = [(Float(column) - camera.cx) / camera.fx, -(Float(row) - camera.cy) / camera.fy, -1]
      let d = (0..<3).map { c[0] * m[$0] + c[1] * m[3 + $0] + c[2] * m[6 + $0] }
      var t = Float.infinity
      if d[1] < 0 { t = -phoneHeight / d[1] }
      for box in boxes {
        let lows: [Float] = [box.right.lowerBound, -phoneHeight + box.from, -box.ahead.upperBound]
        let highs: [Float] = [box.right.upperBound, -phoneHeight + box.to, -box.ahead.lowerBound]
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
      depth[row * width + column] = t < reach ? t : 0
    }
  }
  return depth
}

func report(
  _ boxes: [Box], pitchDown: Float = 10, level: UInt8 = 2, sectors: AheadSectors = AheadSectors(), floorAt: Float = 0.4,
  _ paint: (inout [Float32]) -> Void = { _ in }
) -> AheadSectors.Report {
  let camera = FrontCorridor.Camera(rotation: rotation(pitchDown: pitchDown), fx: 200, fy: 200, cx: 128, cy: 96)
  var depth = render(boxes, camera, phoneHeight: floorAt)
  paint(&depth)
  let confidence = [UInt8](repeating: level, count: width * height)
  return depth.withUnsafeBytes { d in
    confidence.withUnsafeBytes { c in
      sectors.report(
        depth: d.baseAddress!, depthBytesPerRow: width * 4, confidence: c.baseAddress!, confidenceBytesPerRow: width,
        width: width, height: height, camera: camera, phoneHeight: 0.4)
    }
  }
}

func show(_ name: String, _ r: AheadSectors.Report) {
  let d = r.distance.map { $0.map { String(format: "%.2f", $0) } ?? "-" }.joined(separator: ",")
  let c = r.confidence.map { String(format: "%.2f", $0) }.joined(separator: ",")
  print("sectors \(name) | d=\(d) | c=\(c) | why=\(r.why?.rawValue ?? "-") | span=\(String(format: "%.1f,%.1f", r.left, r.right))")
}

show("floor", report([]))
// A box from the floor to 0.5 m, 1.2 m ahead, at the left edge of the view.
show("left-box", report([Box(ahead: 1.2...1.5, right: -0.9 ... -0.6, from: 0, to: 0.5)]))
// A step 4 cm high across the whole way, 1 m ahead.
show("low-step", report([Box(ahead: 1.0...1.3, right: -2...2, from: 0, to: 0.04)]))
// A table top from 0.9 to 0.95 m over the floor, 1 m ahead: above the robot.
show("overhang", report([Box(ahead: 1.0...1.8, right: -1...1, from: 0.9, to: 0.95)]))
// A table edge at body height, 0.6 m to 0.7 m over the floor, 1 m ahead: an obstacle.
show("table-edge", report([Box(ahead: 1.0...1.8, right: -0.3...0.3, from: 0.6, to: 0.7)]))
// A hand over the lens.
show("covered", report([]) { depth in for i in depth.indices { depth[i] = 0.03 } })
// Looking down so far that the floor fills the view.
show("tilted", report([], pitchDown: 60))
show("down", report([], pitchDown: 85))

// A drink can (6.6 cm wide, 12 cm tall) on the floor straight ahead, and the rule before 2026-11-29
// (only the share of the sector), which missed it at 2 m on the robot.
func can(_ ahead: Float) -> Box { Box(ahead: ahead...(ahead + 0.066), right: -0.033...0.033, from: 0, to: 0.12) }
let before = AheadSectors(smallShare: 1e6)  // the small-thing rule off: capped at the share rule
for metres: Float in [1, 2, 3] {
  show("can-\(Int(metres))m", report([can(metres)]))
  show("can-\(Int(metres))m-before", report([can(metres)], sectors: before))
}
// The floor not quite where the phone thinks: 4 cm higher (the phone sits 0.36 m above it, and counts 0.40).
show("floor-4cm-off", report([], floorAt: 0.36))
// LiDAR noise: every depth off by up to 2 %, the same each run.
show("noisy-floor", report([]) { depth in
  var seed: UInt32 = 1
  for i in depth.indices where depth[i] > 0 {
    seed = seed &* 1_664_525 &+ 1_013_904_223
    depth[i] *= 1 + (Float(seed >> 8) / Float(1 << 24) - 0.5) * 0.04
  }
})
print("small-needed " + [0.5, 1, 2, 3, 5].map { m -> String in
  "\(m)=\(AheadSectors().smallNeeded(at: Float(m), camera: FrontCorridor.Camera(rotation: rotation(pitchDown: 0), fx: 212, fy: 212, cx: 128, cy: 96), cap: 100))"
}.joined(separator: ","))

// The message as it goes out in a pose.
let session = UUID(uuidString: "3F2504E0-4F89-41D3-9A0C-0305E82C3301")!
var left = report([Box(ahead: 1.2...1.5, right: -0.9 ... -0.6, from: 0, to: 0.5)])
left.height = 0.4  // what FrontDistance sets on the phone: the height the sectors used, and where it came from
left.floor = .plane
let pose = PoseMessage(
  seq: 1, session: session, ts: 10, wall: 20, p: [0, 0, 0], q: [0, 0, 0, 1], track: .normal, front: 1.5,
  ahead: AheadMessage(report: left, age: 0.0425))
print(String(decoding: pose.encoded()!, as: UTF8.self))
var bad = AheadSectors.Report.untrusted(.tracking, count: 9)
bad.distance[0] = .nan
print(String(decoding: PoseMessage(
  seq: 2, session: session, ts: 10, wall: 20, p: [0, 0, 0], q: [0, 0, 0, 1], track: .limitedExcessiveMotion,
  ahead: AheadMessage(report: bad, age: 0.2)).encoded()!, as: UTF8.self))
var unknown = report([])
unknown.height = 0.4
unknown.floor = .floorUnknown
print(String(decoding: PoseMessage(
  seq: 3, session: session, ts: 10, wall: 20, p: [0, 0, 0], q: [0, 0, 0, 1], track: .normal,
  ahead: AheadMessage(report: unknown, age: 0.1)).encoded()!, as: UTF8.self))

// The floor's height (FloorLevel). Lines "floorlevel NAME | y=... | h=... | from=...", the phone at y = 0.
func level(_ name: String, _ floor: FloorLevel, setting: Float = 0.4) {
  let (h, from) = FloorLevel.height(phoneY: 0, floorY: floor.y, setting: setting)
  print("floorlevel \(name) | y=\(floor.y.map { String(format: "%.2f", $0) } ?? "-") | h=\(String(format: "%.2f", h)) | from=\(from.rawValue)")
}
let a = UUID(), b = UUID(), c = UUID()
var floor = FloorLevel()
level("none", floor)
floor.update(.init(id: a, y: -0.4, isFloor: true, area: 4))
level("one-plane", floor)
floor.update(.init(id: b, y: -0.2, isFloor: true, area: 0.3))  // a small patch: maybe a low shelf
level("small-patch", floor)
// The robot's evening (2026-11-29): a floor plane from the frame before the saved place was found sits 1.3 m
// lower in the new frame's numbers. The old rule (the lowest ever) kept it; ARKit moving the plane must win.
floor.update(.init(id: a, y: -1.3, isFloor: true, area: 4))
level("stale", floor)
floor.update(.init(id: a, y: -0.4, isFloor: true, area: 4))
level("moved-back", floor)
// The frame jumps: only the planes held now count, in the new frame.
// What the robot showed: the only floor plane 0.26 m above the phone, so the phone "below the floor".
level("below", { var f = FloorLevel(); f.update(.init(id: c, y: 0.26, isFloor: true, area: 4)); return f }())
floor.update(.init(id: c, y: 0.26, isFloor: true, area: 4))
floor.reset(to: [.init(id: a, y: -0.41, isFloor: true, area: 4), .init(id: c, y: -0.39, isFloor: false, area: 4)])
level("after-jump", floor)
floor.remove(a)
level("removed", floor)
level("too-high", { var f = FloorLevel(); f.update(.init(id: a, y: -3, isFloor: true, area: 4)); return f }())
level("too-near", { var f = FloorLevel(); f.update(.init(id: a, y: -0.02, isFloor: true, area: 4)); return f }())
