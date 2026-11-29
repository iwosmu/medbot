import Foundation

/// When the voice link runs, and to which laptop address. Foundation only, so
/// the laptop can test it (phone/Tests/VoiceSample).
///
/// The interview without connection wins: while it runs, the voice link is
/// off, so the two never hold the microphone and the loudspeaker together.
/// The voice link goes to the laptop address that hears the phone now, as the
/// camera picture does (LinkRules.cameraAddress).
nonisolated enum VoiceRules {
  struct Facts: Sendable {
    var switchOn = false
    var streaming = false
    var interviewRuns = false
    var peerToPeer = false
    var micAllowed = true
    /// Every pose link: its address and when its last ack came.
    var links: [(address: String, ackAt: TimeInterval?)] = []
    /// Where the voice link is now.
    var current: String?
    var now: TimeInterval = 0
  }

  enum Decision: Sendable, Equatable {
    /// Off, and the words why.
    case off(String)
    /// On, to this address.
    case on(String)
  }

  static func decide(_ facts: Facts) -> Decision {
    guard facts.switchOn else { return .off("Off.") }
    guard !facts.interviewRuns else { return .off("Paused: the phone talks to the person by itself.") }
    guard facts.micAllowed else { return .off("The microphone is not allowed for this app (Settings).") }
    guard facts.streaming else { return .off("Starts with Connect.") }
    guard !facts.peerToPeer else { return .off("Needs the laptop's address: not with Find the laptop by itself.") }
    let heard = facts.links.map(\.ackAt).map { at in at.flatMap { facts.now - $0 <= LinkRules.silence ? $0 : nil } }
    let current = facts.links.firstIndex { $0.address == facts.current }
    if heard.allSatisfy({ $0 == nil }) {
      // Nobody hears the phone: stay where it is, it tries again by itself; else wait.
      if let current = facts.current { return .on(current) }
      return .off("Waits until the laptop hears the phone.")
    }
    guard let pick = LinkRules.cameraAddress(current: current, heardAt: heard, now: facts.now) else {
      return .off("Waits until the laptop hears the phone.")
    }
    return .on(facts.links[pick].address)
  }
}
