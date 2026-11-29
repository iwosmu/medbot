@preconcurrency import AVFoundation
import Foundation
import Synchronization

/// The phone's voice for the interview with no connection: the system's own
/// speech synthesizer, which needs no network. `done(true)` when a line was
/// said in whole, `done(false)` when it was cut off or could not be said.
///
/// The first thing the interview does is speak, so the phone's sound is set
/// up here before every line (PhoneSound.setUp, the same call the ears make),
/// and the synthesizer speaks through the app's audio session, not one of
/// its own. **Not run on a phone**: see PhoneSound.
nonisolated final class SpokenVoice: NSObject, FindVoice, AVSpeechSynthesizerDelegate, Sendable {
  private struct State {
    var synthesizer: AVSpeechSynthesizer?
    /// The line being said (which utterance it is), and whom to tell when it is over.
    var utterance: ObjectIdentifier?
    var done: (@Sendable (Bool) -> Void)?
  }

  let language: String
  private let state = Mutex(State())

  /// `language`: a voice of this language, e.g. "en-GB".
  init(language: String = "en-GB") {
    self.language = language
    super.init()
  }

  /// Whom to tell that the line is over, once. `utterance`: only when it is the line being said now. The
  /// synthesizer says "cancelled" for a line some time after it was stopped, and by then the next line may
  /// be on: its `done` is not that line's to take.
  private func take(_ utterance: AVSpeechUtterance? = nil) -> (@Sendable (Bool) -> Void)? {
    state.withLock { state -> (@Sendable (Bool) -> Void)? in
      if let utterance, state.utterance != ObjectIdentifier(utterance) { return nil }
      defer {
        state.done = nil
        state.utterance = nil
      }
      return state.done
    }
  }

  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void) {
    // Before the first word: play and record, through the loudspeaker. Here, on the caller's thread, and not on
    // the main one below: the system may take a moment over it, and the main thread is the screen's.
    do {
      try PhoneSound.setUp()
    } catch {
      DispatchQueue.main.async { [self] in
        take()?(false)
        done(false)  // a line nobody can hear is not said
      }
      return
    }
    // The synthesizer and its delegate live on the main thread.
    DispatchQueue.main.async { [self] in
      take()?(false)  // a line still being said is cut off by the next
      let synthesizer = state.withLock { state -> AVSpeechSynthesizer in
        if let made = state.synthesizer { return made }
        let made = AVSpeechSynthesizer()
        made.delegate = self
        #if os(iOS)
          made.usesApplicationAudioSession = true  // the session PhoneSound set up, not the synthesizer's own
        #endif
        state.synthesizer = made
        return made
      }
      if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
      let utterance = AVSpeechUtterance(string: text)
      utterance.voice = AVSpeechSynthesisVoice(language: language) ?? AVSpeechSynthesisVoice(language: "en-US")
      utterance.rate = AVSpeechUtteranceDefaultSpeechRate * 0.95  // a little slower than talk: a loudspeaker, a frightened listener
      let line = ObjectIdentifier(utterance)
      state.withLock {
        $0.utterance = line
        $0.done = done
      }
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

  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { take(utterance)?(true) }
  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { take(utterance)?(false) }
}
