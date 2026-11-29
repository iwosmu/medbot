@preconcurrency import AVFoundation
import Foundation
import Synchronization

/// The phone's voice for the interview with no connection: the system's own
/// speech synthesizer, which needs no network. `done(true)` when a line was
/// said in whole, `done(false)` when it was cut off or could not be said.
nonisolated final class SpokenVoice: NSObject, FindVoice, AVSpeechSynthesizerDelegate, Sendable {
  private struct State {
    var synthesizer: AVSpeechSynthesizer?
    var done: (@Sendable (Bool) -> Void)?
  }

  let language: String
  private let state = Mutex(State())

  /// `language`: a voice of this language, e.g. "en-GB".
  init(language: String = "en-GB") {
    self.language = language
    super.init()
  }

  private func take() -> (@Sendable (Bool) -> Void)? {
    state.withLock { state -> (@Sendable (Bool) -> Void)? in
      defer { state.done = nil }
      return state.done
    }
  }

  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void) {
    // The synthesizer and its delegate live on the main thread.
    DispatchQueue.main.async { [self] in
      take()?(false)  // a line still being said is cut off by the next
      let synthesizer = state.withLock { state -> AVSpeechSynthesizer in
        if let made = state.synthesizer { return made }
        let made = AVSpeechSynthesizer()
        made.delegate = self
        state.synthesizer = made
        return made
      }
      if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
      let utterance = AVSpeechUtterance(string: text)
      utterance.voice = AVSpeechSynthesisVoice(language: language) ?? AVSpeechSynthesisVoice(language: "en-US")
      utterance.rate = AVSpeechUtteranceDefaultSpeechRate * 0.95  // a little slower than talk: a loudspeaker, a frightened listener
      state.withLock { $0.done = done }
      synthesizer.speak(utterance)
    }
  }

  func stop() {
    DispatchQueue.main.async { [self] in
      let synthesizer = state.withLock { $0.synthesizer }
      if synthesizer?.isSpeaking == true { synthesizer?.stopSpeaking(at: .immediate) }
      take()?(false)
    }
  }

  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { take()?(true) }
  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { take()?(false) }
}
