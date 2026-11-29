import Foundation

/// Opus in RTP (RFC 7587): one packet holds one 20 ms Opus frame. The clock
/// is 48 kHz, whatever the sound inside was recorded at. Foundation only, so
/// the laptop can compile and test it (phone/Tests/VoiceSample).
///
/// The SDP says "opus/48000/2", as RFC 7587 asks of every Opus stream; the
/// packets themselves say that they hold one channel. medbot's own sender
/// (src/medbot/voice/rtsp.py, Publisher) does the same.
nonisolated struct OpusRTP: Sendable {
  static let payloadType: UInt8 = 111
  static let clockRate = 48_000
  /// 20 ms at 48 kHz.
  static let frameSamples = 960
  /// One Opus packet of 20 ms of silence: the very bytes a browser sends for a
  /// muted microphone (src/medbot/voice/interview.py, SILENCE).
  static let silence = Data([0xFC, 0xFF, 0xFE])

  let ssrc: UInt32
  private(set) var sequence: UInt16
  private(set) var timestamp: UInt32

  init(ssrc: UInt32 = .random(in: 1...UInt32.max), sequence: UInt16 = .random(in: 0...UInt16.max), timestamp: UInt32 = .random(in: 0...UInt32.max)) {
    self.ssrc = ssrc
    self.sequence = sequence
    self.timestamp = timestamp
  }

  /// The RTP packet for the next 20 ms frame. The clock moves on by one frame.
  mutating func packet(_ opus: Data, marker: Bool = false) -> Data {
    var data = Data(capacity: 12 + opus.count)
    data.append(0x80)  // version 2
    data.append((marker ? 0x80 : 0) | Self.payloadType)
    data.append(UInt8(sequence >> 8))
    data.append(UInt8(sequence & 0xFF))
    for shift in [24, 16, 8, 0] { data.append(UInt8((timestamp >> UInt32(shift)) & 0xFF)) }
    for shift in [24, 16, 8, 0] { data.append(UInt8((ssrc >> UInt32(shift)) & 0xFF)) }
    data.append(opus)
    sequence &+= 1
    timestamp &+= UInt32(Self.frameSamples)
    return data
  }

  /// A frame that is not sent (dropped on a slow link): the clock still moves
  /// on, so the receiver hears a gap and not sound out of time.
  mutating func skip(frames: Int = 1) {
    timestamp &+= UInt32(truncatingIfNeeded: frames * Self.frameSamples)
  }

  /// The SDP that describes this stream in ANNOUNCE.
  static func sdp() -> String {
    [
      "v=0",
      "o=- 0 0 IN IP4 127.0.0.1",
      "s=Medbot Phone",
      "c=IN IP4 0.0.0.0",
      "t=0 0",
      "m=audio 0 RTP/AVP \(payloadType)",
      "a=rtpmap:\(payloadType) opus/48000/2",
      "a=fmtp:\(payloadType) sprop-stereo=0",
      "a=control:trackID=0",
    ].joined(separator: "\r\n") + "\r\n"
  }

  /// The first Opus sound track in an SDP (a DESCRIBE answer): its payload
  /// type and its control (an address, or a path to add to the base). nil:
  /// there is no Opus sound in it.
  static func track(inSDP sdp: String) -> (payloadType: UInt8, control: String?)? {
    let lines = sdp.replacingOccurrences(of: "\r", with: "").components(separatedBy: "\n")
    var media: [[String]] = []
    for line in lines {
      if line.hasPrefix("m=") { media.append([line]) } else if !media.isEmpty { media[media.count - 1].append(line) }
    }
    for block in media where block[0].hasPrefix("m=audio") {
      for line in block where line.lowercased().hasPrefix("a=rtpmap:") {
        let words = line.dropFirst("a=rtpmap:".count).split(separator: " ", maxSplits: 1)
        guard words.count == 2, let type = UInt8(words[0]), words[1].lowercased().hasPrefix("opus/48000") else { continue }
        let control = block.first { $0.hasPrefix("a=control:") }.map { String($0.dropFirst("a=control:".count)).trimmingCharacters(in: .whitespaces) }
        return (type, control)
      }
    }
    return nil
  }

  /// The address to SETUP a track at: the control as it is when it is a whole
  /// address, else added to the base (Content-Base, or the address asked).
  static func trackURL(base: String, control: String?) -> String {
    guard let control, !control.isEmpty, control != "*" else { return base }
    if control.lowercased().hasPrefix("rtsp://") { return control }
    return base.hasSuffix("/") ? base + control : base + "/" + control
  }
}

/// One RTP packet, read. What comes before the payload may be longer than the
/// 12 fixed bytes: a list of sources and a header extension (a browser sends
/// one with every packet). After it there may be padding.
nonisolated struct RTPPacket: Sendable, Equatable {
  var payloadType: UInt8
  var marker: Bool
  var sequence: UInt16
  var timestamp: UInt32
  var ssrc: UInt32
  var payload: Data

  init?(_ bytes: Data) {
    let data = Data(bytes)  // indices from 0
    guard data.count >= 12, data[0] >> 6 == 2 else { return nil }
    var at = 12 + 4 * Int(data[0] & 0x0F)
    if data[0] & 0x10 != 0 {
      guard data.count >= at + 4 else { return nil }
      at += 4 + 4 * (Int(data[at + 2]) << 8 | Int(data[at + 3]))
    }
    var end = data.count
    if data[0] & 0x20 != 0 { end -= Int(data[data.count - 1]) }
    guard at <= end else { return nil }
    payloadType = data[1] & 0x7F
    marker = data[1] & 0x80 != 0
    sequence = UInt16(data[2]) << 8 | UInt16(data[3])
    timestamp = data[4..<8].reduce(0) { $0 << 8 | UInt32($1) }
    ssrc = data[8..<12].reduce(0) { $0 << 8 | UInt32($1) }
    payload = data[at..<end]
  }
}

/// The bytes of one RTSP connection, split into what they hold: answers (and
/// requests) with their heads and bodies, and the "$" frames that carry RTP
/// and RTCP inside the connection (RFC 2326, section 10.12).
nonisolated struct RTSPInbox: Sendable {
  enum Item: Sendable, Equatable {
    /// An answer: its status code, its reason, its headers with lower-case names, its body.
    case answer(code: Int, reason: String, headers: [String: String], body: Data)
    /// A request from the server (it is not answered).
    case request(String)
    case frame(channel: UInt8, data: Data)
  }

  private var bytes: [UInt8] = []
  /// More than this without one whole item: it is not RTSP.
  static let most = 262_144

  var isTooLong: Bool { bytes.count > Self.most }

  mutating func append(_ data: Data) { bytes.append(contentsOf: data) }

  /// The next whole item; nil until more bytes come.
  mutating func next() -> Item? {
    guard let first = bytes.first else { return nil }
    if first == 0x24 {
      guard bytes.count >= 4 else { return nil }
      let length = Int(bytes[2]) << 8 | Int(bytes[3])
      guard bytes.count >= 4 + length else { return nil }
      let item = Item.frame(channel: bytes[1], data: Data(bytes[4..<(4 + length)]))
      bytes.removeFirst(4 + length)
      return item
    }
    guard let end = Self.endOfHead(bytes) else { return nil }
    let head = String(decoding: bytes[..<end], as: UTF8.self)
    let lines = head.components(separatedBy: "\r\n")
    var headers: [String: String] = [:]
    for line in lines.dropFirst() {
      guard let colon = line.firstIndex(of: ":") else { continue }
      headers[line[..<colon].lowercased().trimmingCharacters(in: .whitespaces)] = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
    }
    let bodyLength = Int(headers["content-length"] ?? "") ?? 0
    guard bytes.count >= end + 4 + bodyLength else { return nil }
    let body = Data(bytes[(end + 4)..<(end + 4 + bodyLength)])
    bytes.removeFirst(end + 4 + bodyLength)
    let words = lines[0].split(separator: " ", maxSplits: 2)
    guard words.count >= 2, words[0].hasPrefix("RTSP/"), let code = Int(words[1]) else { return .request(lines[0]) }
    return .answer(code: code, reason: words.count > 2 ? String(words[2]) : "", headers: headers, body: body)
  }

  /// Index of the "\r\n\r\n" that ends a message's head.
  private static func endOfHead(_ bytes: [UInt8]) -> Int? {
    guard bytes.count >= 4 else { return nil }
    for index in 0...(bytes.count - 4)
    where bytes[index] == 13 && bytes[index + 1] == 10 && bytes[index + 2] == 13 && bytes[index + 3] == 10 {
      return index
    }
    return nil
  }
}

/// When to play what came: a small store against the unsteady pace of the
/// network. Frames come over TCP, so in order and none lost, but in bursts.
/// After a gap (nothing left to play) it waits for `start` frames, then plays
/// them all at once; more than `most` frames waiting to play are too late,
/// and the new ones are dropped until the store is short again.
///
/// With `keep` set, a quiet frame (a pause, silence) never starts the playing,
/// and is dropped while more than `keep` frames wait: a voice that came late
/// catches up in its own pauses, and no word is lost for it.
nonisolated struct Playout<Frame> {
  /// 3 frames: 60 ms.
  var start = 3
  /// 10 frames: 200 ms.
  var most = 10
  var keep: Int?
  /// Frames given to the player and not yet played.
  private(set) var queued = 0
  private(set) var dropped = 0
  /// Quiet frames left out (`keep`).
  private(set) var skipped = 0
  private var waiting: [Frame] = []

  init(start: Int = 3, most: Int = 10, keep: Int? = nil) {
    self.start = start
    self.most = most
    self.keep = keep
  }

  /// A frame came. What to give the player now, in order.
  mutating func arrived(_ frame: Frame, quiet: Bool = false) -> [Frame] {
    if quiet, let keep, queued > keep || (queued == 0 && waiting.isEmpty) {
      skipped += 1
      return []
    }
    if queued > 0 {
      guard queued < most else {
        dropped += 1
        return []
      }
      queued += 1
      return [frame]
    }
    waiting.append(frame)
    guard waiting.count >= start else { return [] }
    defer { waiting = [] }
    queued += waiting.count
    return waiting
  }

  /// The player is done with one frame.
  mutating func played() { queued = max(0, queued - 1) }

  /// The sender is gone: forget what waits.
  mutating func reset() {
    waiting = []
    queued = 0
  }
}

extension Playout: Sendable where Frame: Sendable {}

/// The robot's voice comes a whole line ahead of its time ("phone-robot-ahead",
/// src/medbot/voice/robot.py): the phone holds the line and plays it evenly,
/// whatever the network does meanwhile. When the line is cut (the medic
/// speaks, the interview ends) the sender's clock jumps forward by 10 s, and
/// what the phone still holds must not be played. This sees the jump.
nonisolated struct FlushWatch: Sendable {
  /// More than this ahead of where the clock should be is a cut: 5 s.
  static let jump: UInt32 = 5 * 48_000
  private var next: UInt32?

  /// One packet's timestamp, in order. true: the sender cut its line before this packet.
  mutating func isFlush(_ timestamp: UInt32, samples: Int = OpusRTP.frameSamples) -> Bool {
    defer { next = timestamp &+ UInt32(samples) }
    guard let next else { return false }
    let ahead = timestamp &- next
    return ahead > Self.jump && ahead < 0x8000_0000
  }

  /// A new sender: its clock starts anywhere.
  mutating func reset() { next = nil }
}
