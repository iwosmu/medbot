import CoreVideo
import Foundation

// Laptop-side run of the app's video path (VideoStreamer, H264Encoder,
// RTSPPublisher, RTP): made-up camera pictures, encoded by this Mac's
// encoder and published to a MediaMTX. It is not part of the app.
//
//   video-sample <host> <port> <seconds>

let arguments = CommandLine.arguments
guard arguments.count == 4, let port = UInt16(arguments[2]), let seconds = Double(arguments[3]) else {
  print("usage: video-sample <host> <port> <seconds>")
  exit(2)
}

// The size and format of ARFrame.capturedImage on the iPhone.
let width = 1920
let height = 1440

func picture(_ index: Int) -> CVPixelBuffer {
  var made: CVPixelBuffer?
  CVPixelBufferCreate(
    nil, width, height, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
    [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &made)
  let buffer = made!
  CVPixelBufferLockBaseAddress(buffer, [])
  let luma = CVPixelBufferGetBaseAddressOfPlane(buffer, 0)!.assumingMemoryBound(to: UInt8.self)
  let lumaStride = CVPixelBufferGetBytesPerRowOfPlane(buffer, 0)
  let bar = (index * 16) % width
  for row in 0..<height {
    for column in 0..<width {
      // Grey ramp with a white bar that moves 16 pixels a picture.
      luma[row * lumaStride + column] = abs(column - bar) < 40 ? 235 : UInt8(40 + (column * 120) / width + (row * 40) / height)
    }
  }
  let chroma = CVPixelBufferGetBaseAddressOfPlane(buffer, 1)!
  memset(chroma, 128, CVPixelBufferGetBytesPerRowOfPlane(buffer, 1) * (height / 2))
  CVPixelBufferUnlockBaseAddress(buffer, [])
  return buffer
}

let streamer = VideoStreamer()
streamer.start(host: arguments[1], port: port, wifiOnly: false)
let start = ProcessInfo.processInfo.systemUptime
var index = 0
var lastReport = start
// 60 pictures a second, as ARKit gives them. VideoStreamer takes 15.
while ProcessInfo.processInfo.systemUptime - start < seconds {
  let now = ProcessInfo.processInfo.systemUptime
  streamer.offer(picture(index), at: now)
  index += 1
  if now - lastReport >= 1 {
    lastReport = now
    let status = streamer.status
    print(
      "offered \(index) encoded \(status.encoder.encoded) skipped \(status.encoder.skipped)"
        + " sent \(status.publisher.picturesSent) bytes \(status.publisher.bytesSent)"
        + " dropped \(status.publisher.picturesDropped) encoder \(String(format: "%.1f", status.encoder.milliseconds)) ms"
        + " | \(status.publisher.state)"
        + (status.encoder.failure.map { " | encoder: \($0)" } ?? ""))
  }
  let next = start + Double(index) / 60
  let wait = next - ProcessInfo.processInfo.systemUptime
  if wait > 0 { Thread.sleep(forTimeInterval: wait) }
}
let status = streamer.status
print("end encoded \(status.encoder.encoded) sent \(status.publisher.picturesSent) bytes \(status.publisher.bytesSent) live \(status.publisher.isLive)")
streamer.stop()
