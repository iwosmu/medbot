import CoreMedia
import CoreVideo
import Foundation
import Synchronization
import VideoToolbox

/// The phone's hardware H.264 encoder (VideoToolbox), set up for a live
/// picture: no reordered frames, a key frame every second. encode() returns
/// at once; the coded picture comes back later on a thread of VideoToolbox.
nonisolated final class H264Encoder: Sendable {
  struct Settings: Sendable, Equatable {
    /// The coded picture. The camera's picture (4:3) is scaled to it.
    var width: Int32 = 960
    var height: Int32 = 720
    var framesPerSecond = 15
    var bitsPerSecond = 2_000_000
  }

  struct Status: Sendable, Equatable {
    var encoded = 0
    /// Pictures not given to the encoder because it was still busy.
    var skipped = 0
    /// Time inside the encoder, in milliseconds, averaged over the last pictures.
    var milliseconds = 0.0
    var failure: String?
  }

  private struct State {
    var session: Session?
    var inFlight = 0
    var wantsKey = true
    var isClosed = false
    var status = Status()
  }

  /// Pictures inside the encoder at one time. Each one holds a camera buffer
  /// of ARKit's; ARKit stalls when too many are held.
  private static let maxInFlight = 2

  private let settings: Settings
  private let output: @Sendable (AccessUnit) -> Void
  private let state = Mutex(State())

  init(settings: Settings, output: @escaping @Sendable (AccessUnit) -> Void) {
    self.settings = settings
    self.output = output
  }

  var status: Status { state.withLock { $0.status } }

  /// The next picture will be a key frame (a viewer can start from it).
  func requestKeyFrame() {
    state.withLock { $0.wantsKey = true }
  }

  func encode(_ buffer: CVPixelBuffer, at seconds: Double) {
    let job: (session: Session, forceKey: Bool)? = state.withLock { state in
      guard !state.isClosed else { return nil }
      guard state.inFlight < Self.maxInFlight else {
        state.status.skipped += 1
        return nil
      }
      if state.session == nil {
        do throws(Failure) { state.session = try makeSession() } catch {
          state.status.failure = error.words
          state.isClosed = true
          return nil
        }
      }
      guard let session = state.session else { return nil }
      defer { state.wantsKey = false }
      state.inFlight += 1
      return (session, state.wantsKey)
    }
    guard let job else { return }
    let began = ProcessInfo.processInfo.systemUptime
    let options = job.forceKey ? [kVTEncodeFrameOptionKey_ForceKeyFrame: kCFBooleanTrue] as CFDictionary : nil
    let status = VTCompressionSessionEncodeFrame(
      job.session.vt, imageBuffer: buffer,
      presentationTimeStamp: CMTime(seconds: seconds, preferredTimescale: 90_000),
      duration: .invalid, frameProperties: options, infoFlagsOut: nil
    ) { [weak self] status, _, sample in
      self?.finished(status, sample, seconds: seconds, began: began)
    }
    if status != noErr {
      // The output handler does not run for a picture that was refused.
      state.withLock { state in
        state.inFlight -= 1
        state.wantsKey = true
        state.status.failure = "The encoder refused a picture (\(status))."
      }
    }
  }

  func close() {
    let session = state.withLock { state in
      state.isClosed = true
      defer { state.session = nil }
      return state.session
    }
    if let session { VTCompressionSessionInvalidate(session.vt) }
  }

  /// VideoToolbox's session may be used from any thread (its calls are
  /// thread-safe), but the type is not marked Sendable.
  private final class Session: @unchecked Sendable {
    let vt: VTCompressionSession
    init(_ vt: VTCompressionSession) { self.vt = vt }
  }

  private struct Failure: Error {
    var words: String
  }

  private func makeSession() throws(Failure) -> Session {
    var made: VTCompressionSession?
    let status = VTCompressionSessionCreate(
      allocator: nil, width: settings.width, height: settings.height,
      codecType: kCMVideoCodecType_H264, encoderSpecification: nil, imageBufferAttributes: nil,
      compressedDataAllocator: nil, outputCallback: nil, refcon: nil, compressionSessionOut: &made)
    guard status == noErr, let session = made else {
      throw Failure(words: "The H.264 encoder could not start (\(status)).")
    }
    let fps = settings.framesPerSecond
    let properties: [(CFString, CFTypeRef)] = [
      (kVTCompressionPropertyKey_RealTime, kCFBooleanTrue),
      // Constrained Baseline: every browser's WebRTC plays it.
      (kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_H264_Baseline_AutoLevel),
      // No B-frames: a picture never waits for a later one.
      (kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse),
      (kVTCompressionPropertyKey_MaxKeyFrameInterval, fps as CFNumber),
      (kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, 1 as CFNumber),
      (kVTCompressionPropertyKey_ExpectedFrameRate, fps as CFNumber),
      (kVTCompressionPropertyKey_AverageBitRate, settings.bitsPerSecond as CFNumber),
    ]
    for (key, value) in properties {
      // A property the encoder does not know is not fatal: it keeps its default.
      VTSessionSetProperty(session, key: key, value: value)
    }
    VTCompressionSessionPrepareToEncodeFrames(session)
    return Session(session)
  }

  private func finished(_ status: OSStatus, _ sample: CMSampleBuffer?, seconds: Double, began: TimeInterval) {
    let took = (ProcessInfo.processInfo.systemUptime - began) * 1000
    let unit = status == noErr ? sample.flatMap { Self.accessUnit(from: $0, seconds: seconds) } : nil
    state.withLock { state in
      state.inFlight -= 1
      if unit != nil {
        state.status.encoded += 1
        state.status.milliseconds = state.status.encoded == 1 ? took : state.status.milliseconds * 0.9 + took * 0.1
      } else if status != noErr {
        state.status.failure = "The encoder failed on a picture (\(status))."
        state.wantsKey = true
      }
    }
    if let unit { output(unit) }
  }

  /// VideoToolbox gives AVCC: each NAL unit behind its length.
  private static func accessUnit(from sample: CMSampleBuffer, seconds: Double) -> AccessUnit? {
    guard CMSampleBufferDataIsReady(sample), let block = CMSampleBufferGetDataBuffer(sample),
      let format = CMSampleBufferGetFormatDescription(sample)
    else { return nil }

    var parameterSets: [Data] = []
    var count = 0
    var lengthSize: Int32 = 4
    CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
      format, parameterSetIndex: 0, parameterSetPointerOut: nil, parameterSetSizeOut: nil,
      parameterSetCountOut: &count, nalUnitHeaderLengthOut: &lengthSize)
    for index in 0..<count {
      var pointer: UnsafePointer<UInt8>?
      var size = 0
      let status = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
        format, parameterSetIndex: index, parameterSetPointerOut: &pointer, parameterSetSizeOut: &size,
        parameterSetCountOut: nil, nalUnitHeaderLengthOut: nil)
      if status == noErr, let pointer, size > 0 { parameterSets.append(Data(bytes: pointer, count: size)) }
    }

    let total = CMBlockBufferGetDataLength(block)
    var bytes = Data(count: total)
    let copied = bytes.withUnsafeMutableBytes { raw in
      CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: total, destination: raw.baseAddress!)
    }
    guard copied == kCMBlockBufferNoErr, total > 0 else { return nil }

    var nals: [Data] = []
    var isKey = false
    let prefix = Int(lengthSize)
    var offset = 0
    while offset + prefix <= total {
      var length = 0
      for index in 0..<prefix { length = length << 8 | Int(bytes[offset + index]) }
      offset += prefix
      guard length > 0, offset + length <= total else { break }
      let type = bytes[offset] & 0x1F
      if type == 5 { isKey = true }
      // Parameter sets travel apart (sps, pps); the rest is the picture.
      if type != 7, type != 8 { nals.append(bytes.subdata(in: offset..<(offset + length))) }
      offset += length
    }
    guard !nals.isEmpty else { return nil }
    let sps = parameterSets.first { $0.first.map { $0 & 0x1F == 7 } ?? false }
    let pps = parameterSets.first { $0.first.map { $0 & 0x1F == 8 } ?? false }
    return AccessUnit(nals: nals, isKey: isKey, sps: isKey ? sps : nil, pps: isKey ? pps : nil, seconds: seconds)
  }
}
