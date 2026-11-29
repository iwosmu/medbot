import Foundation
import Network

/// Sends one interview made without connection to medbot (src/medbot/voice/offline.py), on the scan
/// listener's port and behind its checks, by the same routes as a scan (the cable, the wifi, Tailscale:
/// Routes.order). The files stay on the phone whatever happens here.
nonisolated enum InterviewUpload {
  enum Outcome: Equatable, Sendable {
    case filed(id: String, answers: Int, again: Bool)
    case refused(String)
    case unreachable(String)
    case unreadable(String)
  }

  @concurrent
  static func send(
    _ info: InterviewStore.Info, session: UUID, to routes: [Route], interfaces: [String: NWInterface] = [:]
  ) async -> Outcome {
    let json: Data
    let audio: Data
    do {
      json = try Data(contentsOf: info.json)
      audio = try info.audio.map { try Data(contentsOf: $0) } ?? Data()
    } catch {
      return .unreadable(error.localizedDescription)
    }
    var problems: [String] = []
    for (index, route) in routes.enumerated() {
      let line = ScanUpload.Line(route: route, interface: route.interface.flatMap { interfaces[$0] })
      defer { line.close() }
      do {
        try await line.open(within: ScanUpload.connectS)
        try await line.send(ScanWire.interviewHeader(session: session, id: info.id, json: json.count, audio: audio.count), within: ScanUpload.answerS)
        switch try await line.answer(within: ScanUpload.answerS) {
        case .go: break
        case .filed(let id, let answers, let again): return .filed(id: id, answers: answers, again: again)
        case .refused(let why) where why.contains("sends no pose") && index < routes.count - 1:
          problems.append("\(route.words): \(why)")
          continue
        case .refused(let why): return .refused(why)
        default: throw ScanUpload.Problem.rubbish
        }
      } catch {
        problems.append("\(route.words): \(ScanUpload.words(error))")
        continue
      }
      do {
        try await line.send(json + audio, within: ScanUpload.chunkS + Double(audio.count) / 100_000)
        switch try await line.answer(within: ScanUpload.answerS) {
        case .filed(let id, let answers, let again): return .filed(id: id, answers: answers, again: again)
        case .refused(let why): return .refused(why)
        default: throw ScanUpload.Problem.rubbish
        }
      } catch {
        return .unreachable("\(route.words): \(ScanUpload.words(error))")
      }
    }
    return .unreachable(problems.isEmpty ? "found no way to the laptop" : problems.joined(separator: "; "))
  }
}
