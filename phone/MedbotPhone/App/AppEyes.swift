import ARKit
import CoreImage
import Foundation

/// The phone's eyes for the interview without connection (Offline/OfflineRoutine.swift): a picture of what the
/// camera sees now, and where the phone is. It cannot tell whether a person is ahead: person() is nil, so the
/// routine never uses the rule "only when a person is seen" on this phone.
///
/// The AR session is touched on the main queue only. The routine calls from its own queue, and the main
/// queue never waits for that queue, so the wait in picture() cannot lock.
nonisolated final class AppEyes: FindEyes, @unchecked Sendable {
  private let session: ARSession
  private let streamer: PoseStreamer
  private let context = CIContext()
  /// The picture's long side, in pixels: enough to see a person, small enough to send over a weak link.
  static let longSide: CGFloat = 1280

  init(session: ARSession, streamer: PoseStreamer) {
    self.session = session
    self.streamer = streamer
  }

  func picture() -> Data? {
    let session = session
    nonisolated(unsafe) var image: CIImage?
    DispatchQueue.main.sync {
      image = MainActor.assumeIsolated { session.currentFrame.map { CIImage(cvPixelBuffer: $0.capturedImage) } }
    }
    guard let image, let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
    let scale = min(1, Self.longSide / max(image.extent.width, image.extent.height, 1))
    let small = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
    let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
    return context.jpegRepresentation(of: small, colorSpace: space, options: [quality: 0.7])
  }

  /// Where the phone is now, as the pose stream last saw it. nil while it does not stream.
  func place() -> FindPlace? {
    let seen = streamer.snapshot
    guard let p = seen.position, let q = seen.orientation, let track = seen.track else { return nil }
    return FindPlace(
      p: [p.x, p.y, p.z].map(Double.init), q: [q.x, q.y, q.z, q.w].map(Double.init), map: seen.map.rawValue,
      place: seen.map == .relocalized ? seen.place?.uuidString : nil, track: track.rawValue)
  }

  func person() -> Bool? { nil }
}
