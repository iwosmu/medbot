@preconcurrency import AVFoundation
import Foundation

/// The phone's sound for the interview with no connection: one place that
/// sets it up, for the voice and for the ears.
///
/// The interview speaks first and listens after. Left to themselves the two
/// would each find the sound as it happened to be: with the voice link never
/// on, the opening line and the first question would go out under the app's
/// default category, which the phone's silent switch mutes, and only the
/// ears, a line later, would ask for the loudspeaker. So both call `setUp()`
/// before they do anything (SpokenVoice.say, SpeechEars.listen), and it can
/// be called any number of times.
///
/// **The app's other owner of the sound is the voice link**
/// (Audio/VoiceLink.swift): play and record, through the loudspeaker, in the
/// mode `.voiceChat`. The two never run together: the interview wins, and the
/// app stops the voice link before the interview's first line (AppModel: the
/// routine's `tell`, talkToMe, checkLoss, each with `stop(handBack: false)`,
/// which leaves the session active for this). What is set here, so that the
/// two do not fight:
///
/// - the same category and the same options as the voice link's
///   (`.playAndRecord`, `.defaultToSpeaker`): taking over from it changes no
///   route, and the loudspeaker stays the way out;
/// - the mode `.default`, not the voice link's `.voiceChat`. It is the mode
///   the ears set before there was a voice link, and the one the interview
///   was written for: `.voiceChat` is the system's processing for a two-way
///   call, and the interview never listens while it speaks. The voice link
///   sets its own mode again each time it starts (VoiceLink.start), so
///   nothing has to be put back here;
/// - the session is set only when it differs, and it is never made inactive
///   here: when the interview ends the app starts the voice link again at
///   once, and a hand-back in between would cut it.
///
/// **Not run on a phone.** It compiles for iOS (as Mac Catalyst, with the
/// app's settings). That the silent switch does not mute the voice, that it
/// comes out of the loudspeaker and not the earpiece, and that the change
/// of mode after a voice link is as quiet as it should be: none of it has
/// been seen.
nonisolated enum PhoneSound {
  /// Play and record, through the loudspeaker. Throws when the system refuses (a phone call is on, say).
  /// On a Mac there is no audio session to set up, and this does nothing.
  static func setUp() throws {
    #if os(iOS)
      let session = AVAudioSession.sharedInstance()
      // Asked of the session itself each time, not remembered here: the voice link may have changed it.
      if session.category != .playAndRecord || session.mode != .default || !session.categoryOptions.contains(.defaultToSpeaker) {
        // .playAndRecord is not muted by the silent switch; .defaultToSpeaker: not the earpiece.
        try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker])
      }
      try session.setActive(true)
    #endif
  }
}
