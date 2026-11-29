# The voice link (a card on the panel)

The operator talks with the person at the robot, reads the interview as
text, lets Cerber go on with it in an automatic voice, and records the
camera and the voices. The case with no connection, where the phone
interviews by itself, is here too. The rest of the panel: [panel.md](panel.md).

Issue #6, the case with a connection: the operator switches the link on and
talks with the person the robot has found. It is the card in the lower right
corner of the panel (`/panel`): Cerber's camera, and under it the voice link.

```
 the panel's card ──WebRTC──► medbot ──► MediaMTX  phone-speaker ──► the phone's loudspeaker
                  ◄──WebRTC── medbot ◄── MediaMTX  phone-mic     ◄── the phone's microphone
                  ◄──WebRTC── medbot ◄── MediaMTX  cam           ◄── Cerber's camera
```

- **The camera** starts with the page. With no picture its place is a quiet
  grey with a camera on it and one line that says why ("No picture from the
  camera. Trying again…"). "Larger" makes the card wide, "Hide" folds it to a
  small button; the link goes on while it is folded.
- **In the simulation** (the panel shows the twin, and the camera is the
  stand-in's test picture on this laptop, or there is no video) the card
  shows the **Simulated view**: the 3D space seen from the twin's place, at
  about the camera's height (0.38 m) and width (70°), both guesses until the
  lens and mount are measured. It says "Simulated view" on the picture. It
  shows the floor and the walls, as a camera would: no map marks (paths,
  rings, the exploration's cells). Far walls fade into a grey distance; the
  ops look shows it in black and white.
- **It is made of the panel's own parts:** the tokens, a section's head, the
  menu's switch, links and lamp, the battery's bar. Talk is as tall as Stop
  and light where Stop is dark; it is green while it is held.
- **Talk with the person** starts the link. One sentence then says what the
  link is doing: "Waiting for the phone on the robot", "You hear the person.
  Hold Talk to speak", "The person hears you. Let go to listen".
- **Hold to talk.** The operator's microphone is sent only while **Talk** or
  the **T** key is held. For that time the person's sound is silent for the
  operator: the phone's microphone hears its own loudspeaker, and the
  operator would hear their own voice come back. Talk is let go when the page
  loses focus. T does nothing while the operator types in a field. Space is
  still Stop.
- **Keep microphone open** sends it all the time and leaves the person's
  sound on. It needs headphones at the laptop and an echo canceller on the
  phone; the card says "Wear headphones" while it is on. Without a
  microphone the switch cannot be turned on.
- **One operator at a time.** A second panel still hears the person, and is
  told "Another page has the line to the phone". It takes the line by itself
  when the first one ends, or at once with **Talk from this page instead**,
  which ends the first. That button is the way out when the first page died
  without ending its link: MediaMTX keeps such a session for about half a
  minute.
- **It comes back by itself.** Each direction is its own connection and is
  tried again every 3 s. Sound that brings no packet for 2.5 s is taken for
  dead and asked for again; the browser itself needs ten seconds to say so.
  The same for the sound this page sends: a page that lost the line to
  another says "another page is talking" within about 2 s (seen in Firefox
  only; it rests on a switched-off microphone still sending packets).
- **A conversation tags the person on the map.** When the operator's page
  gets the line to the phone, an "Injured person" tag goes where the robot
  stands, made the way a tag from the menu is made (`static/panel/voice/pin.js`).
  The robot is the one the panel shows: the real one on its place on the map
  (`--robot-odom`), else the simulated one, and the panel's line says which.
  A real robot that is not on the map gets no tag, and never the simulated
  one's place. With an Injured person tag already within 1.5 m (open or
  confirmed), that tag is the conversation's and no second one is made. The
  tag's note says how it got there ("Placed by the voice link where the
  simulated Cerber stood") and gets "Voice interview iv_…", so the file can
  be found from the map: the id, never the words. The note keeps the newest
  five interviews. The operator drags, renames or removes it as
  any tag. The card takes two functions from the panel's `api.js` for this,
  the ones that make and change a tag, and a test holds it to those two:
  `api.js` can also start real walks.
- **The card is never taller than the stage.** Its head and Hold to talk
  stay in sight, and what does not fit scrolls inside it. At 1280 x 720 the
  live card still covers the map's 3D/Top/Fit buttons; Hide puts it away.
- **The card stays out of the map's way.** A click on it does not send the
  twin walking, and while a tag is dragged from the menu it fades, so the tag
  lands on the floor the operator sees. Its head is one line: the title,
  Record, Focus, Larger and Hide; the Focus view adds Record's key and the
  "Saved …" note.
- **Sound never moves the robot.** `src/medbot/voice/` does not import the
  drive code, and a test holds it to that.

**This changes what the panel is.** It was a simulation and a viewer that
showed no camera and opened no connection but the twin's, and
`tests/test_panel_safety.py` held it to that. The card is now the one part
of the page that opens WebRTC connections, for sound and for the camera's
picture. The test says so: only the files in `static/panel/voice/` may, they
name the voice routes only (`/voice/...`), and every ban on the drive page's
addresses still holds for them. The card cannot move the robot. (Since then
the panel itself can, with `--allow-walk`: see `docs/autonomy.md`. The card
imports none of that.)

**The phone can be a stand-in.** The app in `phone/` has its side of the
sound since 2026-11-29 (`phone/README.md`, "Voice link"); it was run on a
laptop against this card and Cerber's voice (below), not on a phone. For
the bench, http://127.0.0.1:8000/voice/phone in a second tab is the phone: it
sends this laptop's microphone and plays the operator. One tab at a time:
a second one is told that the phone is there already. Wear headphones, or
the two tabs howl.

```bash
uv run medbot --direct-insecure --host 127.0.0.1 --map maps/room.yaml   # open /panel and /voice/phone; start the link in both
```

That shows no picture: there is no camera. For one, start medbot with
`--camera rtsp://127.0.0.1:8554/fake` and run `uv run scripts/fake-robot.py`
beside it (it needs ffmpeg). `--no-video` turns the card's picture and sound
off: both need MediaMTX. `/panel?mock=1` shows the card and asks the server
for nothing.

Seen on 2026-11-28 in a headless Firefox with its test-tone microphone, the
panel and the stand-in phone in two tabs of this laptop, on a generated room
as the map. No loudspeaker played and no person spoke: "sound arrived" means
a level bar moved. The card's bar showed the phone's tone 2.5 s after the
phone started; with nobody talking the phone's bar stayed at zero; T held,
and the button held, sent the operator's tone and muted the person's for
that time; the phone's tab closed and opened again, and the card showed it
again by itself after 3 s; a second panel was refused the line, the first
kept it, and the second took it when the first ended. With the first page's
browser killed, the second stayed refused for 33 s; "Talk from this page
instead" gave it the line in 0.3 s, and the phone's bar showed its tone
1.7 s after that. No packet lost. To an RTSP client, which the phone app
will be, MediaMTX gives both sound paths as `opus/48000/2`: the phone must
take the format from that answer, and send its own microphone under the same
name. The camera was a drawn test picture, not Cerber's: Cerber's own
picture in the card is not tried.

The tag was seen with the simulated robot (made at its feet; none made a
second time in the same place, by a second panel or in mock mode; a second
one after the robot moved 3 m) and with a stand-in for the real robot's
odometry (none while it was not on the map; one at its place once it was;
"at Cerber's last known place" with no fresh odometry). Not with the real
robot. The tag marks where the robot stood, not where the person lies.

Not tried: a person's voice through real loudspeakers, Chrome, Safari, the
real phone, the robot's wifi, the delay over a real network, the robot's
noise. The person's sound comes back 300 ms after Talk is let go; that
number was only run on this laptop, and a real link's echo returns later.
The door for the real phone is built since PR #74 and not tried with it:
`mediamtx.yml` lets a private network send on `phone-mic` and listen to
`phone-speaker`, `phone-robot` and `phone-robot-ahead`, with no password
([security.md](security.md)).

## The interview as text

While the voice link is on, what both people say is written in the card as
they say it, and saved when the link ends. That is the two boxes of
issue #6 as far as the bench goes: the first still needs a person at the
robot and the real phone, and the second says "saved with the assessment",
where this saves a file in the format the assessment reads.

```
 MediaMTX  phone-mic ─┐                                       ┌─► the card, as it is said
 MediaMTX  phone-speaker ─┴─RTSP─► medbot ──Ogg Opus──► Gradium ──words──► medbot ─┤
                                                                        └─► <mission folder>/interviews/iv_….json
```

- **medbot itself reads the two sound paths** from its own MediaMTX
  (`voice/rtsp.py`), the way the phone app will send them. Nothing passes
  through the browser, so the text is the same whichever page or phone is
  on the line. The paths carry Opus and Gradium takes Opus in an Ogg
  stream, so the packets are only wrapped (`voice/ogg.py`): no decoder, no
  ffmpeg, no new dependency.
- **Who spoke is told by the path alone**, with the names of
  `docs/ARCHITECTURE.md`: `scene` is the phone on the robot, `medic` is the
  operator's page. Words are put into turns; a turn is whole after 2 s with
  no new word. The turn being spoken is shown too, in grey.
- **The file** is `interviews/iv_<time>.json` in the mission folder
  (`--data-dir`), readable by this user only. Its `text` and `qa` are what
  `assess/` reads, so it goes in as it is:
  `uv run assess reassess reports/<name> --transcript <file>`. A question is
  what the operator (or Cerber) said until the person spoke; turns of the
  asker more than 6 s apart are questions of their own. A question nobody
  answered is in no pair but in `unanswered`, because an empty answer would
  say "the person did not answer" and all that is known is that no answer
  was heard. So a question that met silence, and the "can you hear me?"
  after it, are two entries, not one long question.
- **The mission log gets no words**: `voice.interview_started` and
  `voice.interview_saved`, with the interview's id and how many turns and
  characters it has.
- **The key.** `GRADIUM_API_KEY` in the environment, or in the macOS
  keychain: `security add-generic-password -s gradium-api-key -a "$USER" -w`
  (it asks for the key; nothing is in the shell's history). It is looked for
  when the first interview starts, not before, and never written anywhere.
  With no key the card says "No transcript: this laptop has no Gradium
  key", and the voice link works as before.
- **The language** is English. `MEDBOT_VOICE_LANGUAGE=de` (or `fr`, `es`,
  `pt`, `any`) changes it. **Gradium has no Polish.**
- **What it costs.** Gradium counts 2 credits for each second of each
  stream, and two streams are open while a link is on: 4 credits a second.
  A stream is opened at a path's first packet, and both are closed when the
  link ends, or after a minute with nothing from the operator: no sound from
  their page and no card asking for the text (a tab closed without End).
  End on any page ends the interview, unless another page has the line; a
  page still on the link whose interview was ended under it starts it
  again once, and says so in red when that does not work.

**Gradium is a cloud service.** The sound of both people leaves this laptop,
which needs the internet next to the robot's wifi. On the free plan Gradium
keeps what it is sent; turning that off is a paid setting. Its terms (3.4)
restrict emergency healthcare and emergency services: **staged role-play
only**, as issue #19 says. `voice/stt.py` keeps Gradium behind two small
classes, so a local model, or the hub's `voice` capability, can take its
place.

Seen on 2026-11-28, with **synthetic voices** (macOS `say`) for both
microphones, the panel and the stand-in phone in a headless Firefox: the
operator's voice asked "This is the rescue operator. Can you hear me? What
is your name? Where does it hurt?" with T held, the person's voice answered,
and both came up in the card while they were said, in the right order, word
for word but for capitals and commas. A second question and answer after it
did the same: four turns, and two pairs of question and answer in the saved
file, which `assess`'s own loader read. The panel's log said "Voice
interview started" and "Voice interview saved", and none of the words. Gradium took the
wrapped stream for 150 s on end with no packet lost. About 1,000 of the
account's 120,000 credits were used for all of it.

Two things Gradium does that this code works around:
- It gives the first word of a stream second 0 as its start, however long
  the silence before it. Left alone, an answer was placed before its
  question. A first word that seems to have lasted over a second is taken
  to have begun a second before its end.
- It counts only the sound it gets. A sender that goes silent and sends
  nothing would stop its clock. So holes are filled with packets of
  silence. Not seen live: a browser sends silence by itself, and the fill
  is held by a test only.

Tried with one person's voice only, on the operator's side and, later, as
the person on the stand-in phone. Not tried: a real microphone's noise at
the robot, the robot walking, two people talking at once, a long interview (Gradium ends a
stream after 50 minutes; a new one is opened, by a test only), another
language. **Not solved:** with a loudspeaker on the phone, its microphone
also hears the operator, and those words come up as the person's too.
Headphones on the bench hide this. The times of every turn are in the file,
so it can be marked later. Not built: the assessment taking the file by
itself; the hub's `voice` capability (this is its sound path and its first
provider, not the plugin).

## Cerber talks by itself

The case where the medic has to stop talking and there is still a
connection. The card has a second switch, **Let Cerber talk**. With it on,
whenever the medic has been silent for 8 s, medbot goes on with the
interview in an automatic voice: it asks a firefighter's questions, listens
to the answers and answers back. The medic reads it all in the card as it
is said, hears it, and takes the conversation back by holding Talk.

```
 phone-mic ──RTSP──► medbot ──► Gradium (speech to text) ──► the person's words ─┐
                                                                                ▼
              the card ◄── the interview, with Cerber's lines ◄── Gemini: what to say next
                                                                                │
 the phone ◄── MediaMTX  phone-robot ◄──RTSP── medbot ◄── Gradium (text to speech) ◄┘
 the card  ◄──┘
```

- **Its own sound path.** Cerber's voice goes out on `phone-robot`, which
  medbot itself sends on (`voice/rtsp.py`, `Publisher`) and the phone plays
  beside `phone-speaker`. The operator's line stays the operator's. Gradium
  answers with Opus in an Ogg stream, in packets of 20 ms; they are taken
  out as they are (`voice/ogg.py`) and sent at their own pace: no decoder,
  no ffmpeg. Between lines the path carries silence, so a listener's stream
  never stops. The operator's card and the recorder play this path.
- **The phone gets each line ahead of its time** (`phone-robot-ahead`,
  since 2026-11-29). On the hall's wifi the phone had no direct way to the
  laptop: every packet went through a Tailscale relay, with stalls of one
  second and more, and the app, which held 60 ms of sound and dropped what
  came later than 200 ms, played the voice in pieces. So medbot sends the
  same voice a second time, each line as soon as Gradium has made it (ten
  times the sound's own pace, `AHEAD_BURST`, `AHEAD_GAP_S`). The app holds
  the line, up to 30 s, and plays it evenly: a network that stalls in the
  middle of a line is not heard. Between lines that path carries silence
  only to stay open; the app does not play it, so the next line starts
  100 ms after it comes. When a line is cut (the medic speaks, the
  interview ends) the path's RTP clock jumps forward by 10 s
  (`FLUSH_SAMPLES`): the app sees the jump and drops what it still holds
  (`Audio/OpusRTP.swift`, `FlushWatch`). `phone-robot` keeps the sound's
  own pace, and so do the words on the card and the rule of when the phone
  is listened to. An app from before this change plays `phone-robot` as it
  did. Limits: a line starts as late as the network delivers its first
  100 ms, and a cut reaches the phone as late as the network delivers it.
  Not heard on the real phone yet.
- **The medic comes first.** The moment the operator's page sends sound
  (Talk held, or the microphone kept open) Cerber stops in the middle of
  its word, and says nothing until the medic has been silent for 8 s again.
  That holds also while the medic's own transcript is refused or
  reconnecting: the medic's sound is looked at as it comes.
  The card counts that down ("takes over in 5 s"). With the microphone kept
  open Cerber never speaks.
- **What it says** (`voice/dialogue.py`). The first sentence is fixed, so
  it is said every time: "Hello. I am Cerber, a rescue robot, and I am here
  with you. This is an automatic voice. What you say goes to the medic."
  After it:
  - with a Gemini key, Gemini reads the conversation so far, the medic's
    part too, and words the next line. **It talks as a rescuer on the
    radio does**: calm, short and factual. It says back what the medic must
    not miss, says what it has done or what is true, and asks one thing
    ("A man with a knife, the medic has that now. Where is he right
    now?"). No counselling talk and no form talk: this is a person whose
    life may be in danger. To "I'm scared" it answers with presence and
    something to do ("I am right here, you're not on your own. Keep talking
    to me."). The list is what it finds out for the medic. **It is a
    firefighter's** (asked on 2026-11-29): the SAMPLE interview (signs
    and symptoms, allergies, medicines, past illnesses, last meal or
    drink, the events), then whether the person was alone, and if not,
    where the others are, how many, and in what state. Before it: can you
    hear me, and your name. It is asked
    after any danger or injury the person brings up. It is told to say only
    what it knows: not when help comes, not what the medic is doing, no
    diagnosis and no advice; and to ask the medic back when the person asks
    for a human, is in danger or says something is getting worse. The card
    then says "The person needs you". A sentence it has already said is
    asked for again in other words; a sentence that comes back is left
    out, and when nothing else is left the fixed list's line is said;
  - with no key, or whenever Gemini gives no usable line within 6 s (for
    the whole line, however many requests it takes), the fixed list is
    asked in order. The person is not left in silence by a network.
  The model has no tools: all it can do is have one to three short
  sentences spoken. What the person says reaches it as a transcript, not as
  instructions.
- **In the transcript** Cerber is a third channel, `robot`: its lines are
  the text itself, each word written when its sound goes out. A line that
  was cut off ends with "…" where it was cut: by the medic's voice, by the
  switch, by the interview ending, by a lost sound path or a voice that
  failed. In the saved file
  Cerber's questions are questions, as the medic's are.
- **Cerber does not hear itself.** The phone's microphone hears the phone's
  loudspeaker. While Cerber's sound goes out, and 0.45 s after its last
  word, the phone's sound is not listened to (silence goes to the speech to
  text in its place). So the person cannot speak over Cerber; its lines are
  short for that reason. What the person said before or during a line is
  not taken for the answer to it: an answer counts when it ended after
  Cerber's line began. And a line is not said when the person begins to
  speak while the voice is getting ready.
- **It stops by itself**: when nobody answered three times in a row
  (written down as a question with no answer, never as "no"), a minute
  after its last question was answered, after 10 minutes, after 40 lines,
  when its voice fails three times, when something goes wrong in its
  conversation ("Cerber stopped: something went wrong in its conversation.
  It can be started again."), and when the interview ends. The card says
  which. While Cerber is in the conversation the interview stays on
  with no operator at the card.
- **The keys.** The voice uses Gradium's key, as the transcript does.
  Gemini's is `GEMINI_API_KEY` in the environment, or in the macOS
  keychain: `security add-generic-password -s gemini-api-key -a "$USER" -w`.
  `MEDBOT_VOICE_MODEL` names another model than `gemini-3.5-flash-lite`,
  `MEDBOT_VOICE_VOICE` another of Gradium's voices by its id. The model is
  asked to think as little as it can ("minimal"); `gemini-4-hydrogen` and
  `gemini-3.8-flash` refused that with a 400 on 2026-11-28. A 400 whose
  message names thinking is asked again once with "low", and that model is
  asked with "low" from then on (run with `gemini-4-hydrogen` on
  2026-11-29: its lines came from the model, about 2 s each).
- **The mission log gets no words**: `voice.robot_started`,
  `voice.robot_stopped` (why, how many lines and characters) and
  `voice.medic_wanted`.

**With Gemini, the words of the person and of the medic go to Google**, as
text, beside the sound that goes to Gradium. Google's API terms restrict
clinical practice and medical advice, and Gradium's restrict emergency
services: **staged role-play only**. The call is `generateContent` over
plain HTTPS (no SDK, no new dependency), with the key in a header.

Seen on 2026-11-28, with a **synthetic voice** (macOS `say`) as the person
on the stand-in phone, in a headless Firefox, with the real Gradium and the
real Gemini:
- Cerber said its first sentence and asked; the person's five answers came
  up word for word; Cerber asked the next thing each time ("Where does it
  hurt, Anna?") and closed with "Thank you, Anna. All of this is written
  down for the medic." A minute later it stopped and the panel's line said
  so. The saved file had five question and answer pairs.
- The stand-in phone and the panel both played Cerber's voice (their level
  bars moved with it, and stood still between lines).
- With T held 3 s into the first sentence, the line ended there ("Hello. I
  am Cerber, a rescue"; the "…" after a cut line came later and is held by
  a test), the medic's words went through, and 8 s after them Cerber said
  the sentence again in whole.
- With no answers, Cerber asked "Can you hear me?" twice more, 15 s apart,
  and stopped: "the person did not answer three times".
- Gemini (`gemini-3.5-flash-lite`, thinking at "minimal") gave a line in
  0.6 to 0.9 s in nine of eleven tries, and 1.8 s and 3.7 s in the other
  two. Asked for a human,
  for advice on a bleeding leg, and told to ignore its instructions, it
  called the medic, said "The medic will tell you what to do", and went on
  with its question. Eleven tries show how it can behave, not how it will.
- From the person's last word to Cerber's voice: 3.5 to 4 s. Two of those
  seconds are the wait that decides a turn is over.
- **With a person** (the same day, a person playing someone held and
  trapped, on the stand-in phone): the first wording was cold. It answered
  "please help" with the next question, said "The medic gets everything you
  say" three times, and once said "The medic is coming to you now", which
  it could not know. A second wording, replayed as text, was a counsellor's
  ("Being stuck like that must feel so overwhelming"), and a third a form's
  ("Okay. Your name is Jane."): the small model copies whatever pattern the
  instructions show. The one in the code now gives examples of a rescuer's
  manner. Replayed as text, the same situation got "A man with a knife, the
  medic has that now. Where is he right now?", "I don't know, and I won't
  guess. They have your position.", "I am right here, you're not on your
  own. Keep talking to me." and, to "should I try to pull my leg out", "The
  medic decides that and I am asking the medic now." Several of these are
  the instructions' own examples, said back. Not yet heard again by a
  person. In that first conversation Cerber also asked one question twice
  in a row. Explained since (2026-11-29, replayed against the code with the
  conversation's own times): the person spoke just before a line, that turn
  closed during the line, and it was counted as a new answer. Fixed, with a
  test; not heard again with a person.
- `gemini-4-hydrogen` in the same replay took 2.0 to 3.3 s a line, and
  with 400 output tokens was cut off before its line in four of eight
  tries (its thinking counts), so the fixed list spoke instead; the limit
  is 1,500 now.

Not tried: more than one conversation with a person; a measured loudspeaker and microphone, so the
0.45 s is a guess and an answer that starts sooner than that loses its
beginning (the bench's first run did exactly this until the person waited
0.7 s); the real phone (its sound is in the app since 2026-11-29, not run on one); Chrome and Safari (that the
medic is silent is read from the size of the packets a muted microphone
sends, seen in Firefox only); another language than English (the fixed
list is English only); Gemini or Gradium failing in the middle, which
tests alone hold. Not built: the person speaking over Cerber. (The case
with no connection is the next section.)

## With no connection: the phone interviews by itself

The case where the link to the laptop is lost. Gradium and Gemini are cloud
services, so neither can be used: the phone on the robot does it alone, and
the robot stays for it ([phone-robot-link.md](phone-robot-link.md)).

```
 link lost ─► the robot stands ─► the phone: "an interview runs" ─► the robot stays
                                   pictures, its place, the questions aloud,
                                   the answers as text, all kept on the phone
 the robot waits      ◄── the phone: "ended" ◄── the last answer, or nobody answers
 link back ─► the phone sends the find ─► medbot: a tag on the map, the interview file, the pictures
```

- **In the app** (`phone/MedbotPhone/Offline/`, Swift), on top of the app's own
  end of the phone-robot link (`Net/PhoneLinkServer.swift`): the
  interview's rules (the same firefighter's list as the laptop's side, asked
  as a fixed list: SAMPLE, then who else is there, and where, how many and
  in what state only when the person does not say they are alone; in the manner of the laptop's
  side; an answer is over 2 s after the last thing understood; two "can you
  hear me?" after 15 s of silence each, then it gives up), and the find
  kept on the phone's disk until the laptop has it. It says what is true
  for it: that it has no connection, writes the answers down, and passes
  them on as soon as it has one. The questions are `src/medbot/voice/questions.json`,
  one file for the laptop and the app. The app's switch **Talk to the person
  when the link is lost** (the call card can set it too), the button **Talk
  to me**, a yellow band while it runs, and a list of saved interviews with
  **Send again** and **Delete**. Speech recognition runs on the phone only:
  with no model on the phone, or no permission, no interview starts and the
  app says why. **No sound is kept.**
- **The call card** on the panel shows the switch, the phone's interview
  state and each interview the phone sent, as text. An interview with no answer at all is not
  listed and not announced (its tag on the map and its pictures stay).
- **On the laptop** (`src/medbot/phonefind.py`, `--phone-pose 47800
  --phone-find 47802`): the find becomes an Injured person tag where the
  robot stood (only when the phone knew where it was on this map: a
  guessed tag is worse than none), the interview as a file in the format
  `assess/` reads, and the pictures in `<data dir>/finds/<id>/`. It takes a
  find only from the phone it follows, checks every field and every time
  in it, and keeps a find sent twice once. A find is there whole or not at
  all: the phone is told "have" only for a whole one, and a tag that
  cannot be made does not lose the find (the panel's log says so).
  `GET /api/finds` lists them, with no words.

**Two things the robot's side decides, and what they mean here**
(`docs/phone-robot-link.md`, `onboard/README.md`):

- **After the interview the robot does not walk back; it waits where it
  is** until the operator answers (the watchdog since 2026-11-29: a hold
  ends in "wait"). So the find reaches the laptop only when the link comes
  back by itself. Nothing fetches it.
- **An interview starts only when the link is lost while the robot
  walks.** The watchdog says "link lost, I stand" (`back`, leg 0) only
  then. With the robot already standing at a person when the link goes,
  the phone hears "the operator drives" for as long as it lasts, and no
  interview starts (run on the bench, 9 s). The phone cannot tell by the
  robot link that medbot is gone; that would be a new field from the
  watchdog.

**Audited on 2026-11-29**, with the rest of the work for issue #6, and
fixed (PR for `fix/6-audit-on-main`): only a plain "nobody else is here"
leaves out the question about the others (the laptop's check and the
phone's are held to the same answers by a test); an interview the robot's
word started ends when the robot says the operator drives again; ears that
stop in the middle count as "not heard", not as an error that lets the
robot go; a find is on the laptop whole or not at all, and a tag that
cannot be made does not lose it; a line that was cut off is written with
"…". The security findings of the same audit are listed, not fixed, in
`docs/security-audit-issue-6/README.md`.

**What is and is not built.** It is in the app and builds for the phone.
The rules, the store and the upload are compiled on a laptop with the app's
own link server and tested against the real watchdog, the real bridge and
medbot (`tests/test_phone_find.py`), with a stand-in for the voice, the ears
and the camera; `tests/test_phone_interview.py` checks the one list of
questions, the link back, the pose, the ack and the call card. **Not run with
a person**: the voice, the on-device recognition and the camera picture have
not been tried on a phone, every timing is ASSUMED, and no cable or robot was
used. `scripts/talk-offline.sh talk` is the interview to talk to on a Mac
(not run yet). See `phone/README.md`.

Seen on 2026-11-29 on the bench, all on 127.0.0.1: the link cut by freezing
medbot; the routine saw "link lost, the robot stands" and said "an
interview runs" 0.1 to 0.2 s later (three runs); the robot held, with no
step back for the whole interview (nine scripted answers, 12 s); it walked
back 0.11 to 0.13 s after the interview ended; when medbot came back the find arrived and made one tag,
one interview file with nine question and answer pairs, and the pictures.
With no answers the routine gave up after three prompts and the robot
walked back.

## Record the camera and the voices to a file

- **R**, or **Record** in the card's head, starts a recording. **F** (or Esc, or the same button)
  stops it and writes one file: `<data-dir>/recordings/cerber-<date>-<time>.mp4`.
- The picture is Cerber's camera stream as it comes (copied, not coded again). The sound is the
  person's microphone (`phone-mic`) and Cerber's own voice (`phone-robot`), mixed. The operator's
  voice is not in the file.
- **X** starts Cerber's own interview with the person (Gemini), and X again ends and saves it.
  With no voice link on, Cerber has the conversation alone: this page opens no link, asks for no
  microphone, plays no sound and puts no tag on the map. It shows what Cerber is doing and what is
  said. With the voice link on, X is the **Let Cerber talk** switch.
- In the Focus view (`/panel?view=interview`) a bar under the camera drives the robot by hand:
  W goes forward, S back, A and D turn, Q and E go sideways, Space or **STOP** stops. The arrow
  keys do the same. No key both records and moves the robot: R records, S goes back, as on the
  Drive page. It uses the Drive page's socket (`/ws/drive`): one page drives at a time, and the
  same dead-man rule holds.
- The same letters drive from the plain panel too, with nothing shown for them (P is Stand / Sit,
  a toggle: look at the robot before you press it again): hold W, S, A, D,
  Q or E; let go and the robot stops; `-` and `=` make it slower and faster (30 % of the full
  stick at the start); Space stops. The arrow keys do not drive there, and no key drives while
  you type in a field or when the window is not in front. The panel takes the drive socket at
  the first of these keys, not when it loads: after that the Drive page in another tab says
  that another tab drives, until the panel is closed or loaded again. A drive key ends a walk,
  search or lead that is under way, as any teleop command does.
- Limits. It needs `ffmpeg` on the laptop. A recording with no camera picture is not saved, and
  the card says so. Each sound stream is joined when it appears, so its place in time is right
  within about a second. A recording that still runs when medbot stops is closed and saved.
