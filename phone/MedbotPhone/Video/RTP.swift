import Foundation

/// One coded picture, as the encoder made it.
nonisolated struct AccessUnit: Sendable {
  /// NAL units without start codes or length prefixes. No parameter sets.
  var nals: [Data]
  var isKey: Bool
  /// The parameter sets. Present with every key frame.
  var sps: Data?
  var pps: Data?
  /// The picture's time in seconds (ARFrame.timestamp).
  var seconds: Double
}

/// H.264 NAL units to RTP packets (RFC 6184, packetization-mode 1), and the
/// 4-byte frame that carries a packet inside the RTSP connection (RFC 2326,
/// section 10.12). Foundation only, so the laptop can compile and test it.
nonisolated struct RTPPacketizer: Sendable {
  static let payloadType: UInt8 = 96
  static let clockRate = 90_000.0

  let ssrc: UInt32
  private(set) var sequence: UInt16
  /// The largest RTP payload. With the 12-byte header this stays below a wifi MTU.
  var maxPayload = 1200

  init(ssrc: UInt32, sequence: UInt16) {
    self.ssrc = ssrc
    self.sequence = sequence
  }

  /// isLastOfPicture: this NAL ends the access unit (sets the marker bit).
  mutating func packets(nal: Data, timestamp: UInt32, isLastOfPicture: Bool) -> [Data] {
    guard let first = nal.first else { return [] }
    if nal.count <= maxPayload {
      return [header(timestamp: timestamp, marker: isLastOfPicture) + nal]
    }
    // FU-A: the NAL's first byte is split over an indicator and a header.
    let indicator = (first & 0xE0) | 28
    let type = first & 0x1F
    let body = nal.dropFirst()
    let room = maxPayload - 2
    var out: [Data] = []
    var offset = body.startIndex
    while offset < body.endIndex {
      let end = min(offset + room, body.endIndex)
      let isStart = offset == body.startIndex
      let isEnd = end == body.endIndex
      var packet = header(timestamp: timestamp, marker: isEnd && isLastOfPicture)
      packet.append(indicator)
      packet.append((isStart ? 0x80 : 0) | (isEnd ? 0x40 : 0) | type)
      packet.append(body[offset..<end])
      out.append(packet)
      offset = end
    }
    return out
  }

  private mutating func header(timestamp: UInt32, marker: Bool) -> Data {
    var data = Data(capacity: 12 + maxPayload)
    data.append(0x80)  // version 2
    data.append((marker ? 0x80 : 0) | Self.payloadType)
    data.append(UInt8(sequence >> 8))
    data.append(UInt8(sequence & 0xFF))
    for shift in [24, 16, 8, 0] { data.append(UInt8((timestamp >> UInt32(shift)) & 0xFF)) }
    for shift in [24, 16, 8, 0] { data.append(UInt8((ssrc >> UInt32(shift)) & 0xFF)) }
    sequence &+= 1
    return data
  }

  /// "$", the channel, the length, the packet.
  static func interleaved(_ packet: Data, channel: UInt8) -> Data {
    var data = Data(capacity: 4 + packet.count)
    data.append(0x24)
    data.append(channel)
    data.append(UInt8(packet.count >> 8))
    data.append(UInt8(packet.count & 0xFF))
    data.append(packet)
    return data
  }

  /// The SDP that describes this stream in ANNOUNCE.
  static func sdp(sps: Data, pps: Data) -> String {
    let profile = sps.dropFirst().prefix(3).map { String(format: "%02x", $0) }.joined()
    return [
      "v=0",
      "o=- 0 0 IN IP4 127.0.0.1",
      "s=Medbot Phone",
      "c=IN IP4 0.0.0.0",
      "t=0 0",
      "m=video 0 RTP/AVP \(payloadType)",
      "a=rtpmap:\(payloadType) H264/90000",
      "a=fmtp:\(payloadType) packetization-mode=1;profile-level-id=\(profile);"
        + "sprop-parameter-sets=\(sps.base64EncodedString()),\(pps.base64EncodedString())",
      "a=control:trackID=0",
    ].joined(separator: "\r\n") + "\r\n"
  }
}
