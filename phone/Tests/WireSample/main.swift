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
      p: [1.25, -0.000012345, 12345.678], q: [0, half, 0, half], track: track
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
