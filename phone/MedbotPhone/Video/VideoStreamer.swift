import CoreVideo
import Foundation
import Synchronization

/// The camera picture to the laptop: pictures in, H.264 over RTSP out.
/// It knows nothing of ARKit. PoseStreamer offers it the camera buffer of
/// each frame; offer() returns at once and the pose stream does not wait.
nonisolated final class VideoStreamer: Sendable {
  struct Status: Sendable, Equatable {
    var isOn = false
    var encoder = H264Encoder.Status()
    var publisher = RTSPPublisher.Status()
  }

  static let defaultPort: UInt16 = 8554
  static let path = "phone"

  private struct State {
    var encoder: H264Encoder?
    var publisher: RTSPPublisher?
    var interval = 1.0 / 15
    var nextDue = 0.0
  }

  private let state = Mutex(State())

  var status: Status {
    let (encoder, publisher) = state.withLock { ($0.encoder, $0.publisher) }
    guard let encoder, let publisher else { return Status() }
    return Status(isOn: true, encoder: encoder.status, publisher: publisher.status)
  }

  func start(host: String, port: UInt16, settings: H264Encoder.Settings = .init(), wifiOnly: Bool = true) {
    stop()
    let publisher = RTSPPublisher(host: host, port: port, path: Self.path, wifiOnly: wifiOnly) { [weak self] in
      self?.state.withLock { $0.encoder }?.requestKeyFrame()
    }
    let encoder = H264Encoder(settings: settings) { publisher.send($0) }
    state.withLock { state in
      state.encoder = encoder
      state.publisher = publisher
      state.interval = 1.0 / Double(settings.framesPerSecond)
      state.nextDue = 0
    }
  }

  func stop() {
    let (encoder, publisher) = state.withLock { state in
      defer {
        state.encoder = nil
        state.publisher = nil
      }
      return (state.encoder, state.publisher)
    }
    encoder?.close()
    publisher?.close()
  }

  /// seconds: the picture's time (ARFrame.timestamp).
  func offer(_ buffer: CVPixelBuffer, at seconds: Double) {
    let encoder: H264Encoder? = state.withLock { state in
      guard let encoder = state.encoder, seconds + 0.004 >= state.nextDue else { return nil }
      state.nextDue = seconds - state.nextDue > state.interval ? seconds + state.interval : state.nextDue + state.interval
      return encoder
    }
    encoder?.encode(buffer, at: seconds)
  }
}
