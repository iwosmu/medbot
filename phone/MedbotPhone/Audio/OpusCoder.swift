@preconcurrency import AVFoundation
import Foundation

/// 20 ms of sound to one Opus packet and back, with Apple's own Opus coder
/// (AVAudioConverter, kAudioFormatOpus): no third-party code. 48 kHz, one
/// channel, Float32 samples from -1 to 1.
///
/// Each one keeps state from frame to frame, so use one from one thread at a
/// time (the microphone's tap; a listener's own queue).
nonisolated enum OpusCoder {
  static let pcm = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000, channels: 1, interleaved: false)!
  static let opus: AVAudioFormat = {
    var description = AudioStreamBasicDescription(
      mSampleRate: 48_000, mFormatID: kAudioFormatOpus, mFormatFlags: 0, mBytesPerPacket: 0,
      mFramesPerPacket: AVAudioFrameCount(OpusRTP.frameSamples), mBytesPerFrame: 0, mChannelsPerFrame: 1,
      mBitsPerChannel: 0, mReserved: 0)
    return AVAudioFormat(streamDescription: &description)!
  }()

  /// How loud: the root mean square of the samples, from 0 to 1.
  static func level(_ samples: UnsafeBufferPointer<Float>) -> Float {
    guard !samples.isEmpty else { return 0 }
    var sum: Float = 0
    for sample in samples { sum += sample * sample }
    return (sum / Float(samples.count)).squareRoot()
  }

  static func level(_ samples: [Float]) -> Float { samples.withUnsafeBufferPointer { level($0) } }
}

/// Sound to Opus packets.
nonisolated final class OpusEncoder: @unchecked Sendable {
  // @unchecked: the converter is used from one thread at a time (see OpusCoder).
  private let converter: AVAudioConverter
  private let input: AVAudioPCMBuffer
  private let output: AVAudioCompressedBuffer

  /// 24 kbit/s is plenty for one voice, and small on a weak wifi.
  init?(bitRate: Int = 24_000) {
    guard let converter = AVAudioConverter(from: OpusCoder.pcm, to: OpusCoder.opus),
      let input = AVAudioPCMBuffer(pcmFormat: OpusCoder.pcm, frameCapacity: AVAudioFrameCount(OpusRTP.frameSamples))
    else { return nil }
    converter.bitRate = bitRate
    self.converter = converter
    self.input = input
    output = AVAudioCompressedBuffer(format: OpusCoder.opus, packetCapacity: 1, maximumPacketSize: max(converter.maximumOutputPacketSize, 1_500))
  }

  /// One frame: exactly OpusRTP.frameSamples samples. nil: the coder failed.
  func encode(_ samples: UnsafeBufferPointer<Float>) -> Data? {
    guard samples.count == OpusRTP.frameSamples, let base = samples.baseAddress, let channel = input.floatChannelData?[0] else { return nil }
    channel.update(from: base, count: samples.count)
    input.frameLength = AVAudioFrameCount(samples.count)
    output.packetCount = 0
    output.byteLength = 0
    var given = false
    let input = self.input
    var error: NSError?
    _ = converter.convert(to: output, error: &error) { _, status in
      if given {
        status.pointee = .noDataNow
        return nil
      }
      given = true
      status.pointee = .haveData
      return input
    }
    guard error == nil, output.packetCount > 0, let description = output.packetDescriptions?[0] else { return nil }
    return Data(bytes: output.data + Int(description.mStartOffset), count: Int(description.mDataByteSize))
  }

  func encode(_ samples: [Float]) -> Data? { samples.withUnsafeBufferPointer { encode($0) } }
}

/// Opus packets to sound. A packet with two channels in it (a browser may
/// send one) comes out as one.
nonisolated final class OpusDecoder: @unchecked Sendable {
  // @unchecked: the converter is used from one thread at a time (see OpusCoder).
  private let converter: AVAudioConverter
  private let input: AVAudioCompressedBuffer

  init?() {
    guard let converter = AVAudioConverter(from: OpusCoder.opus, to: OpusCoder.pcm) else { return nil }
    self.converter = converter
    input = AVAudioCompressedBuffer(format: OpusCoder.opus, packetCapacity: 1, maximumPacketSize: 4_000)
  }

  /// One packet to a new buffer of up to 120 ms. nil: it could not be read.
  func decode(_ packet: Data) -> AVAudioPCMBuffer? {
    guard !packet.isEmpty, packet.count <= input.maximumPacketSize,
      let output = AVAudioPCMBuffer(pcmFormat: OpusCoder.pcm, frameCapacity: 5_760)
    else { return nil }
    packet.withUnsafeBytes { input.data.copyMemory(from: $0.baseAddress!, byteCount: packet.count) }
    input.byteLength = UInt32(packet.count)
    input.packetCount = 1
    input.packetDescriptions?[0] = AudioStreamPacketDescription(mStartOffset: 0, mVariableFramesInPacket: 0, mDataByteSize: UInt32(packet.count))
    var given = false
    let input = self.input
    var error: NSError?
    _ = converter.convert(to: output, error: &error) { _, status in
      if given {
        status.pointee = .noDataNow
        return nil
      }
      given = true
      status.pointee = .haveData
      return input
    }
    guard error == nil, output.frameLength > 0 else { return nil }
    return output
  }
}
