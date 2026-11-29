import AVFoundation
import Foundation

// Laptop-side run of the app's voice link path (Audio/): Opus in RTP, Apple's
// Opus coder, and RTSPSound as a sender and as a listener against a real
// MediaMTX. It is not part of the app. No microphone and no loudspeaker: the
// sound is a made-up tone. One JSON object per line on stdout.
//
//   voice-sample units                          the pieces, with no network
//   voice-sample send <url> <seconds> <hertz>   a tone, coded here, onto one path
//   voice-sample listen <url> <seconds>         what comes on one path, decoded here

nonisolated func say(_ object: [String: Any]) {
  let data = try! JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
  print(String(decoding: data, as: UTF8.self))
  fflush(stdout)
}

nonisolated func tone(_ hertz: Double, from start: Int, count: Int = OpusRTP.frameSamples) -> [Float] {
  (0..<count).map { Float(0.3 * sin(2 * Double.pi * hertz * Double(start + $0) / 48_000)) }
}

/// The tone's pitch, from how often the sound crosses zero.
nonisolated func pitch(_ samples: [Float]) -> Double {
  guard samples.count > 1 else { return 0 }
  var crossings = 0
  for index in 1..<samples.count where (samples[index - 1] < 0) != (samples[index] < 0) { crossings += 1 }
  return Double(crossings) / 2 / (Double(samples.count) / 48_000)
}

nonisolated func parts(_ url: String) -> (host: String, port: UInt16, path: String) {
  let address = URL(string: url)!
  return (address.host!, UInt16(address.port ?? 554), String(address.path.dropFirst()))
}

nonisolated func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

let arguments = CommandLine.arguments
switch arguments.count > 1 ? arguments[1] : "" {
case "units":
  // RTP: the bytes of one packet, and the clock.
  var rtp = OpusRTP(ssrc: 0x0102_0304, sequence: 0xFFFF, timestamp: 0xFFFF_FF00)
  let first = rtp.packet(Data([0xAA, 0xBB]))
  let second = rtp.packet(OpusRTP.silence, marker: true)
  rtp.skip(frames: 2)
  say(["case": "rtp", "first": hex(first), "second": hex(second), "sequence": Int(rtp.sequence), "timestamp": Int(rtp.timestamp)])
  // Reading a packet: plain; with a source list, an extension and padding (as a browser may send).
  let plain = RTPPacket(first)!
  var dressed = Data([0x80 | 0x20 | 0x10 | 0x01, 111 | 0x80, 0x00, 0x07, 0, 0, 0x03, 0xC0, 9, 9, 9, 9])
  dressed += Data([1, 1, 1, 1])  // one more source
  dressed += Data([0xBE, 0xDE, 0x00, 0x01, 0x10, 0xFF, 0x00, 0x00])  // an extension of one word
  dressed += Data([0x11, 0x22, 0x33])  // the payload
  dressed += Data([0, 0, 3])  // padding of 3
  let read = RTPPacket(dressed)
  say([
    "case": "parse", "plain_payload": hex(plain.payload), "plain_sequence": Int(plain.sequence), "plain_type": Int(plain.payloadType),
    "dressed_payload": read.map { hex($0.payload) } ?? "nil", "dressed_marker": read?.marker ?? false,
    "dressed_timestamp": Int(read?.timestamp ?? 0), "short": RTPPacket(Data([0x80, 111])) == nil,
    "not_v2": RTPPacket(Data(repeating: 0, count: 12)) == nil,
  ])
  // SDP: what MediaMTX says about a path a browser sends on, and ours.
  let browser = [
    "v=0", "o=- 0 0 IN IP4 127.0.0.1", "s=Stream", "c=IN IP4 0.0.0.0", "t=0 0",
    "m=video 0 RTP/AVP 96", "a=control:trackID=0", "a=rtpmap:96 VP8/90000",
    "m=audio 0 RTP/AVP 111", "a=control:trackID=1", "a=rtpmap:111 opus/48000/2", "a=fmtp:111 sprop-stereo=1", "",
  ].joined(separator: "\r\n")
  let pcmu = "v=0\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:trackID=0\r\n"
  let ours = OpusRTP.track(inSDP: OpusRTP.sdp())
  let theirs = OpusRTP.track(inSDP: browser)
  say([
    "case": "sdp", "ours_type": Int(ours?.payloadType ?? 0), "ours_control": ours?.control ?? "nil",
    "browser_type": Int(theirs?.payloadType ?? 0), "browser_control": theirs?.control ?? "nil",
    "pcmu": OpusRTP.track(inSDP: pcmu) == nil,
    "url_relative": OpusRTP.trackURL(base: "rtsp://h:1/p", control: "trackID=1"),
    "url_slash": OpusRTP.trackURL(base: "rtsp://h:1/p/", control: "trackID=1"),
    "url_whole": OpusRTP.trackURL(base: "rtsp://h:1/p", control: "rtsp://h:1/p/x"),
    "url_none": OpusRTP.trackURL(base: "rtsp://h:1/p", control: nil),
    "sdp": OpusRTP.sdp(),
  ])
  // The inbox: an answer with a body, a frame and a request, given in bits of 5 bytes.
  var stream = Data("RTSP/1.0 200 OK\r\nCSeq: 2\r\nContent-Length: 4\r\nSession: abc;timeout=60\r\n\r\nbody".utf8)
  stream += RTPPacketizer.interleaved(Data([1, 2, 3]), channel: 1)
  stream += Data("OPTIONS * RTSP/1.0\r\nCSeq: 9\r\n\r\n".utf8)
  stream += Data("RTSP/1.0 404 Not Found\r\nCSeq: 3\r\n\r\n".utf8)
  var inbox = RTSPInbox()
  var items: [String] = []
  var offset = 0
  while offset < stream.count {
    inbox.append(stream[offset..<min(offset + 5, stream.count)])
    offset += 5
    while let item = inbox.next() {
      switch item {
      case .answer(let code, let reason, let headers, let body):
        items.append("answer \(code) \(reason) session=\(headers["session"] ?? "") body=\(String(decoding: body, as: UTF8.self))")
      case .frame(let channel, let data): items.append("frame \(channel) \(hex(data))")
      case .request(let line): items.append("request \(line)")
      }
    }
  }
  say(["case": "inbox", "items": items])
  // Playout: waits for 3 after a gap, holds at most 5.
  var playout = Playout<Int>(start: 3, most: 5)
  var given: [[Int]] = []
  for frame in 1...3 { given.append(playout.arrived(frame)) }
  for frame in 4...6 { given.append(playout.arrived(frame)) }
  let dropped = playout.dropped
  for _ in 0..<5 { playout.played() }
  let afterGap = [playout.arrived(7), playout.arrived(8), playout.arrived(9)]
  say(["case": "playout", "given": given, "dropped": dropped, "after_gap": afterGap, "queued": playout.queued])
  // Playout with keep 2: a quiet frame never starts the playing, and is left out while more than 2 wait.
  var calm = Playout<Int>(start: 2, most: 6, keep: 2)
  var calmGiven: [[Int]] = [calm.arrived(1, quiet: true), calm.arrived(2), calm.arrived(3, quiet: true), calm.arrived(4), calm.arrived(5, quiet: true)]
  calm.played()
  calmGiven.append(calm.arrived(6, quiet: true))
  say(["case": "playout_keep", "given": calmGiven, "skipped": calm.skipped, "dropped": calm.dropped, "queued": calm.queued])
  // The cut of a line sent ahead: a jump of the sender's clock by more than 5 s forward, and nothing else.
  var watch = FlushWatch()
  var clock: UInt32 = 0xFFFF_F000  // the clock wraps round on the way
  var cuts: [Bool] = []
  for step: UInt32 in [0, 960, 960, 480_960, 960, 96_000] {
    clock &+= step
    cuts.append(watch.isFlush(clock))
  }
  let back = watch.isFlush(clock &- 1_000_000)
  watch.reset()
  say(["case": "flush", "cuts": cuts, "back": back, "after_reset": watch.isFlush(clock &+ 2_000_000)])
  // When the voice link runs, and where.
  func rule(_ change: (inout VoiceRules.Facts) -> Void) -> String {
    var facts = VoiceRules.Facts(switchOn: true, streaming: true, links: [("laptop.wifi", 99.5), ("laptop.tailnet", 99.8)], now: 100)
    change(&facts)
    switch VoiceRules.decide(facts) {
    case .on(let host): return "on \(host)"
    case .off(let words): return "off \(words)"
    }
  }
  say([
    "case": "rules",
    "first_heard": rule { _ in },
    "stays": rule { $0.current = "laptop.tailnet" },
    "moves": rule {
      $0.current = "laptop.tailnet"
      $0.links[1].ackAt = 90
    },
    "switch_off": rule { $0.switchOn = false },
    "interview": rule { $0.interviewRuns = true },
    "no_mic": rule { $0.micAllowed = false },
    "stopped": rule { $0.streaming = false },
    "peer": rule { $0.peerToPeer = true },
    "nobody_hears": rule { $0.links = [("laptop.wifi", 90), ("laptop.tailnet", nil)] },
    "nobody_hears_stays": rule {
      $0.links = [("laptop.wifi", 90)]
      $0.current = "laptop.wifi"
    },
  ])
  // The coder: a tone through Opus and back.
  let encoder = OpusEncoder()!
  let decoder = OpusDecoder()!
  var sizes: [Int] = []
  var decoded: [Float] = []
  for index in 0..<50 {
    guard let packet = encoder.encode(tone(440, from: index * OpusRTP.frameSamples)) else { continue }
    sizes.append(packet.count)
    if let buffer = decoder.decode(packet) {
      decoded += UnsafeBufferPointer(start: buffer.floatChannelData![0], count: Int(buffer.frameLength))
    }
  }
  let silence = decoder.decode(OpusRTP.silence)
  let tail = Array(decoded.suffix(24_000))
  say([
    "case": "coder", "packets": sizes.count, "largest": sizes.max() ?? 0, "samples": decoded.count,
    "pitch": pitch(tail), "level": Double(OpusCoder.level(tail)),
    "silence_samples": Int(silence?.frameLength ?? 0),
    "silence_level": Double(silence.map { OpusCoder.level(UnsafeBufferPointer(start: $0.floatChannelData![0], count: Int($0.frameLength))) } ?? -1),
    "wrong_size": encoder.encode([Float](repeating: 0, count: 100)) == nil,
  ])

case "send" where arguments.count == 5:
  let (host, port, path) = parts(arguments[2])
  let seconds = Double(arguments[3])!
  let hertz = Double(arguments[4])!
  let sender = RTSPSound(host: host, port: port, path: path, mode: .send, wifiOnly: false)
  sender.start()
  let encoder = OpusEncoder()!
  let began = Date()
  var index = 0
  var firstLive: Double?
  // At the sound's own pace: one frame each 20 ms, as the microphone gives them.
  while Date().timeIntervalSince(began) < seconds {
    let due = began.addingTimeInterval(Double(index) * 0.02)
    let wait = due.timeIntervalSinceNow
    if wait > 0 { Thread.sleep(forTimeInterval: wait) }
    if firstLive == nil, sender.status.isLive { firstLive = Date().timeIntervalSince(began) }
    if let packet = encoder.encode(tone(hertz, from: index * OpusRTP.frameSamples)) { sender.send(packet) }
    index += 1
  }
  Thread.sleep(forTimeInterval: 0.3)
  let status = sender.status
  sender.close()
  say([
    "case": "send", "frames": index, "packets": status.packets, "dropped": status.dropped, "live": status.isLive,
    "live_after": firstLive ?? -1, "state": status.state, "error": status.lastError ?? "",
  ])

case "listen" where arguments.count == 4:
  let (host, port, path) = parts(arguments[2])
  let seconds = Double(arguments[3])!
  final class Heard: @unchecked Sendable {
    // @unchecked: touched on the listener's queue only, and read after close().
    var samples: [Float] = []
    var packets = 0
    var types: Set<Int> = []
    var gaps = 0
    var last: UInt16?
    var losses = 0
    let decoder = OpusDecoder()!
  }
  let heard = Heard()
  let listener = RTSPSound(
    host: host, port: port, path: path, mode: .listen, wifiOnly: false,
    heard: { packet in
      heard.packets += 1
      heard.types.insert(Int(packet.payloadType))
      if let last = heard.last, packet.sequence != last &+ 1 { heard.gaps += 1 }
      heard.last = packet.sequence
      if let buffer = heard.decoder.decode(packet.payload) {
        heard.samples += UnsafeBufferPointer(start: buffer.floatChannelData![0], count: Int(buffer.frameLength))
      }
    },
    lost: { heard.losses += 1 })
  listener.start()
  let began = Date()
  var firstLive: Double?
  var states: [String] = []
  while Date().timeIntervalSince(began) < seconds {
    Thread.sleep(forTimeInterval: 0.05)
    let status = listener.status
    if firstLive == nil, status.isLive { firstLive = Date().timeIntervalSince(began) }
    if states.last != status.state { states.append(status.state) }
  }
  let status = listener.status
  listener.close()
  Thread.sleep(forTimeInterval: 0.2)
  let tail = Array(heard.samples.suffix(24_000))
  say([
    "case": "listen", "packets": heard.packets, "types": heard.types.sorted(), "gaps": heard.gaps, "samples": heard.samples.count,
    "pitch": pitch(tail), "level": Double(OpusCoder.level(tail)), "live_after": firstLive ?? -1, "losses": heard.losses,
    "states": states, "error": status.lastError ?? "",
  ])

default:
  print("usage: voice-sample units | send <url> <seconds> <hertz> | listen <url> <seconds>")
  exit(2)
}
