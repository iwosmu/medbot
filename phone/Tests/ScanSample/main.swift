import Foundation
import Synchronization

// Laptop-side check of the app's saved scans. tests/test_phone_scandisk.py
// compiles this file with Scan/ScanDisk.swift, Scan/PointCloud.swift,
// Scan/Coverage.swift, Net/ScanUpload.swift, Net/Routes.swift, Wire/ScanWire.swift
// and Wire/Wire.swift, and reads what it prints and writes. It is not part of the app.
//
//   scan-sample disk <folder>
//   scan-sample send <folder> <points.f32> <session> <port> [<chunk points> [split | dead:<port> | only-dead:<port>]]
//   scan-sample routes <folder>
//   scan-sample follows <folder>

let args = CommandLine.arguments
let folder = URL(fileURLWithPath: args[2])
let disk = ScanDisk(folder: folder)
let id = UUID(uuidString: "6BA7B810-9DAD-11D1-80B4-00C04FD430C8")!
let place = UUID(uuidString: "9B1DEB4D-3B7D-4BAD-9BDD-2B0D7B3DCB6D")!
let info = ScanInfo(
  id: id, started: Date(timeIntervalSince1970: 1_795_875_000), savedAt: .now, points: 0, seconds: 61.5,
  areaM2: 12.25, session: UUID(uuidString: "3F2504E0-4F89-41D3-9A0C-0305E82C3301"), place: place,
  app: "0.1.0", device: "iPhone17,2")

func say(_ words: String) { print(words) }

switch args[1] {
case "disk":
  try await disk.write(ScanPiece(info: info, from: 0, xyz: [0, 0, 0, 1, 0, 0, 0, 1, 0]))
  try await disk.write(ScanPiece(info: info, from: 3, xyz: [1.5, -2.25, 3.125, 4, 5, 6]))
  // The same piece again (a write retried): no point twice.
  try await disk.write(ScanPiece(info: info, from: 3, xyz: [1.5, -2.25, 3.125, 4, 5, 6]))
  // A piece after a gap: refused, the file keeps its points.
  do {
    try await disk.write(ScanPiece(info: info, from: 9, xyz: [7, 7, 7]))
    say("gap written")
  } catch {
    say("gap refused")
  }
  let list = await disk.list()
  say("list \(list.count) \(list.first?.points ?? -1) \(list.first?.place?.uuidString ?? "nil")")
  try await disk.export(id, to: folder.appending(path: "export.ply"))
  let upload = try await disk.upload(id)
  say("upload \(upload.bytes) \(upload.points)")
  // Another scan, not in a saved place, then deleted.
  var other = info
  other.id = UUID()
  other.place = nil
  try await disk.write(ScanPiece(info: other, from: 0, xyz: [0, 0, 0]))
  try await disk.export(other.id, to: folder.appending(path: "other.ply"))
  say("scans \(await disk.list().count)")
  try await disk.delete(other.id)
  say("scans \(await disk.list().count)")

  // Coverage: a 1 m x 1 m floor at y = -1.2 seen in 2 cm steps, a wall on one side.
  var coverage = Coverage()
  var cloud = PointCloud()
  for i in 0..<50 {
    for j in 0..<50 {
      let p = SIMD3<Float>(Float(i) * 0.02 + 0.001, -1.2, Float(j) * 0.02 + 0.001)
      if cloud.add(p) { coverage.add(p) }
    }
  }
  for k in 0..<60 {
    let p = SIMD3<Float>(-0.1, -1.2 + Float(k) * 0.03, 0.5)
    if cloud.add(p) { coverage.add(p) }
  }
  // A speck of noise 30 cm under the floor must not move the floor.
  coverage.add([0.3, -1.5, 0.3])
  let picture = coverage.picture()
  say(String(format: "coverage %.2f %.2f %d %d", coverage.area(), coverage.floor ?? .nan, picture.floor.count, picture.walls.count))
  say("candidates " + Wire.candidates(typed: "192.168.1.10, laptop.local", recent: ["192.168.1.10", "100.101.2.3"], cable: ["172.20.10.2", "172.20.10.3"]).joined(separator: ","))

case "send":
  // Points from the test as raw little-endian floats, written in pieces as the app does.
  let raw = try Data(contentsOf: URL(fileURLWithPath: args[3]))
  let floats = raw.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
  let per = (args.count > 6 ? Int(args[6])! : 100_000) * 3
  var from = 0
  while from * 3 < floats.count {
    let end = min(floats.count, from * 3 + per)
    try await disk.write(ScanPiece(info: info, from: from, xyz: Array(floats[(from * 3)..<end])))
    from = end / 3
  }
  // Optional: the points split in two scans of the same place, sent joined.
  var ids = [id]
  if args.count > 7, args[7] == "split" {
    let half = (floats.count / 3 / 2) * 3
    var second = info
    second.id = UUID()
    try await disk.delete(id)
    try await disk.write(ScanPiece(info: info, from: 0, xyz: Array(floats[..<half])))
    try await disk.write(ScanPiece(info: second, from: 0, xyz: Array(floats[half...])))
    ids = [id, second.id]
    var elsewhere = info
    elsewhere.id = UUID()
    elsewhere.place = UUID()
    try await disk.write(ScanPiece(info: elsewhere, from: 0, xyz: [0, 0, 0]))
    do {
      _ = try await disk.upload([id, elsewhere.id])
      say("joined across places")
    } catch {
      say("refused: \(error.localizedDescription)")
    }
  }
  let upload = try await disk.upload(ids)
  let started = Date.now
  // dead:<port>: a cable route first that nobody listens on; the wifi route then takes the scan.
  let live = Route(address: "127.0.0.1", port: UInt16(args[5])!, via: .wifi)
  var routes = [live]
  if args.count > 7, args[7].hasPrefix("dead:") {
    routes = [Route(address: "127.0.0.1", port: UInt16(args[7].dropFirst(5))!, via: .cable), live]
  } else if args.count > 7, args[7].hasPrefix("only-dead:") {
    routes = [Route(address: "127.0.0.1", port: UInt16(args[7].dropFirst(10))!, via: .wifi)]
  }
  let events = Mutex<[String]>([])
  let outcome = await ScanUpload.send(upload, session: UUID(uuidString: args[4])!, to: routes) { event in
    switch event {
    case .connecting(let words): events.withLock { $0.append("trying " + words) }
    case .using(let words): events.withLock { $0.append("using " + words) }
    default: break
    }
  }
  for line in events.withLock({ $0 }) { say(line) }
  let secs = String(format: "%.2f", Date.now.timeIntervalSince(started))
  switch outcome {
  case .done(let map): say("done \(map.name) \(ScanWire.size(map)) \(secs)")
  case .failed(let why): say("failed \(why)")
  case .refused(let why): say("refused \(why)")
  case .unreachable(let why): say("unreachable \(why)")
  case .unreadable(let why): say("unreadable \(why)")
  }

case "follows":
  // A scan that goes on from a full one keeps that one's id on the disk (Send joins them).
  var second = info
  second.id = UUID(uuidString: "11111111-2222-4333-8444-555555555555")!
  second.follows = id
  try await disk.write(ScanPiece(info: info, from: 0, xyz: [0, 0, 0]))
  try await disk.write(ScanPiece(info: second, from: 0, xyz: [1, 1, 1]))
  let saved = await disk.list()
  for one in saved.sorted(by: { $0.id.uuidString < $1.id.uuidString }) {
    say("scan \(one.id.uuidString) follows \(one.follows?.uuidString ?? "nothing")")
  }
  say("voxel \(PointCloud.voxel) max \(PointCloud.maxPoints)")

case "routes":
  // The choosing of the scan's way to the laptop (Routes.swift).
  let found = [
    Route(address: "192.168.1.30", port: 47851, interface: "en0"),
    Route(address: "169.254.20.30", port: 47851, interface: "en2"),
  ]
  let known = ["192.168.1.30", "169.254.9.9", "100.101.2.3", "laptop.local", "a, b"]
  let show = { (routes: [Route]) in routes.map { "\($0.via):\($0.address):\($0.port)" + ($0.interface.map { "%" + $0 } ?? "") }.joined(separator: " ") }
  say("order " + show(Routes.order(found: found, known: known, port: 47801, phoneHasTailnet: true)))
  say("order-no-tailnet " + show(Routes.order(found: found, known: known, port: 47801, phoneHasTailnet: false)))
  say("order-nothing-found " + show(Routes.order(found: [], known: ["169.254.9.9"], port: 47801, phoneHasTailnet: false)))
  let interfaces = [("en0", "192.168.1.28"), ("en2", "169.254.3.4"), ("utun6", "100.100.3.4"), ("pdp_ip0", "100.70.1.2"),
                    ("utun0", "192.0.0.6"), ("bridge100", "172.20.10.1"), ("anpi0", "169.254.1.2"), ("awdl0", "169.254.7.7"), ("en0", "169.254.5.5")]
  say("cable " + interfaces.filter { Routes.isCable(interface: $0.0, address: $0.1) }.map(\.0).joined(separator: ","))
  say("rank " + ["utun6", "en0", "awdl0", "en2", "anpi0"].sorted { Routes.rank(interface: $0) < Routes.rank(interface: $1) }.joined(separator: ","))
  // The TXT of medbot --announce, as the app reads it (LaptopFinder.swift).
  let words = Announced.Words(scan: "47851", pose: "47850", cable: "169.254.10.20,192.168.1.5,172.20.10.3,x", tail: "100.100.1.2")
  say("words \(words.scanPort ?? 0) \(words.posePort ?? 0) \(words.cable.joined(separator: ",")) \(words.tailnet ?? "-") \(words.cableEndpoints.count)")
  let none = Announced.Words(scan: "0", pose: nil, cable: nil, tail: "192.168.1.5")
  say("words-none \(none.scanPort ?? 0) \(none.cable.count) \(none.tailnet ?? "-") \(none.cableEndpoints.count)")
  say("advice-wifi " + Routes.advice(tried: [Route(address: "192.168.1.30", port: 1)]))
  say("advice-cable " + Routes.advice(tried: [Route(address: "169.254.1.2", port: 1, interface: "en2")]))

default:
  say("usage")
}
