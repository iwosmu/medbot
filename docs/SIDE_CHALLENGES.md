# Six partner ideas for MedBot

**Pitch:** Cerber reaches someone a medic cannot yet see. The person speaks to the robot, corrects where they are, and hears a verified medic answer. On the medic's screen, every location detail has a source. After the drill, the team can see exactly how long it took to establish contact.

The best moment for the judges is a correction they choose themselves. Give a volunteer two printed door signs. Let them hold up one, say the other, and then clarify. The audience can hear the original words, see the discrepancy, and watch the medic acknowledge the correction. That gives the robot, the voice interface, and the model a job the audience can verify in the room.

## What Cerber can support

The project uses a DeepRobotics Lite3. At commit `67ccfb6`, the team had seen the camera live on Cerber. MedBot's walking controls and its onboard watchdog had been tested with a stand-in, and the watchdog was awaiting installation. The browser opens a receive-only video track. The local FastAPI server has Host and Origin checks, and the robot's Wi-Fi has no internet. A LiDAR scan exists, but positioning the robot on a processed map is still open. [Project status and issues](PLAN.md) · [Control server](../src/medbot/app.py) · [Browser media and drive controls](../src/medbot/static/app.js)

For a first demonstration, use a stationary Cerber, a consenting adult volunteer, and a phone beside the robot for its microphone, speaker and a picture of the door sign. The phone can use cellular data for the drill conversation. The laptop can keep the existing camera and motion connection local. If the laptop also calls a cloud API, rehearse with a separate internet uplink while it stays on robot Wi-Fi. The remote medic needs access only to the drill conversation and handoff. The proposed features below have not been demonstrated on Cerber.

## 1. Vonage — let the assigned medic claim the incident

Your idea puts the second factor at a meaningful moment. A bystander can request help immediately. A medic who has already signed in with a password sees a pending request and selects **Claim incident**. Keep this distinct from the pre-mission operator login in issue #3. Driving and joining a conversation are separate permissions. Issue #8 leaves the scope of public access open, so a supervised help request is a good first drill.

| Challenge requirement | What the judge sees |
| --- | --- |
| Trigger | A signed-in medic selects the assigned incident. Its private conversation is still locked. |
| Delivery | The backend asks Vonage Verify v2 to send an SMS to the phone enrolled for that medic. |
| Verification | The medic enters the code. The backend checks it with Vonage using the request ID it saved for that user, session and incident. |
| Result | A wrong or expired code keeps the incident locked. A successful check opens that incident and lets the medic reply. |

The SMS establishes possession of an enrolled phone. The team must assign the medic role separately. For judging, have the medic try a wrong code and then complete a real verification. Frame the screen so the phone number and live code stay private. Trial accounts restrict SMS destinations, so enroll the demo phone ahead of time. [Vonage Verify walkthrough](https://developer.vonage.com/en/verify/getting-started) · [Session binding](https://developer.vonage.com/en/verify/guides/verify-security-best-practices) · [Trial numbers](https://api.support.vonage.com/hc/en-us/articles/204014853-How-do-I-add-test-numbers-during-my-Vonage-API-trial)

## 2. Gradium — let the person correct the robot and hear the medic

Issue #6 calls for a rescue interview. Use Gradium's realtime speech-to-text for the person's words and its realtime text-to-speech to play a question or a medic-authored reply at the scene. The person can participate without holding a device or reading the operator's screen. The plan mentions **Gradio**, a UI tool. The sponsor integration for this idea is **Gradium**, the voice service. [Speech-to-text](https://docs.gradium.ai/guides/speech-to-text) · [Text-to-speech](https://docs.gradium.ai/guides/text-to-speech)

**Stage exchange:** The robot asks, “What sign can you see?” The volunteer answers and then corrects themselves. The medic sees both turns and types “I heard the correction. I'm here with you.” The volunteer hears that reply from the phone on Cerber. Use push-to-talk in the noisy venue if it improves turn-taking. Have a text option if a person cannot speak or hear the prompt. Judge success by whether the volunteer hears and can correct what reached the medic.

## 3. Google DeepMind — reconcile the spoken location with the sign in view

Use Gemini in the live path from a completed Gradium turn to the medic's handoff. Give it the volunteer's words and one staged image of a sign. Ask it to return the **reported location**, **visible sign**, **points of disagreement**, and **one clarification question**, with the turn or frame behind each observation. If the volunteer says “B” while the sign reads “D,” show both observations and ask which door the medic should use. A sign in the camera's view alone cannot locate the person. After clarification, mark the detail as reported by the volunteer and let the medic confirm it.

This draws on the camera and interview envisioned in issue #5. For the competition, use a staged logistics exercise with an adult. Google's Gemini Developer API terms prohibit clinical practice and medical advice and require Paid Services for API clients made available to users in the EEA. A model-generated diagnosis or injury assessment is outside this proposal. A suitable candidate from the brief is `gemini-4-hydrogen`, which accepts images and text. Verify access in the team's billing-enabled project. [Model card](https://aistudio.google.com/docs/models/gemini-4-hydrogen) · [Gemini API terms](https://ai.google.dev/gemini-api/terms)

**Judging evidence:** Let the judge change the sign or spoken correction live. Record the model ID, inputs, output format, what happens when evidence is missing, and a redacted example. The supplied brief calls for core logic written during the November 28–29 Berlin sprint, a public GitHub repo, clean history, model documentation, and zero exposed keys. The project plan describes MedBot as private. Agree with the owners on a publishable submission and identify the pre-existing robot work separately from sprint commits.

## 4. Tavily — look up the missing public part of the location

A volunteer might say “CODE campus, by door B.” That helps someone inside the building. An arriving colleague also needs the street address. Let the medic select the venue and ask **What address and floor does the venue publish?** Use Tavily Search restricted to the venue's official domain. Show the supporting passage, clickable source and retrieval time. For a Berlin rehearsal, CODE's own directions give Donaustraße 44 and the first floor. The door label comes from the volunteer and stays separately attributed. [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) · [CODE's published directions](https://code.berlin/en/university/directions/)

**Judging evidence:** Run the lookup live and open the cited page. Then ask whether door B is open right now. If the source does not say, display “Needs on-site confirmation.” Send only the selected public venue and the access question to Tavily. This makes search useful even when the person's name, transcript and exact position stay private.

## 5. ClickHouse — measure the wait until someone answers

Ask a question the rescue team can act on after every rehearsal: **How long did the person wait from asking for help until they heard a verified medic's first reply, and which step took longest?** Use one random drill ID and timestamped events for help requested, verification started, medic verified, reply sent, and reply playback started at the scene. The phone can acknowledge playback start. That measures when audio began playing. A separate spoken acknowledgment can establish that the volunteer heard it.

Show a ClickHouse-backed timeline for the live drill, followed by a comparison of the same intervals across rehearsals. Use a common server clock for received events, label playback acknowledgment as a network-inclusive estimate, include the number of runs, and show incomplete drills as incomplete. Queue analytics outside the control and conversation paths. These metrics need event names, times and drill IDs only. [ClickHouse Python client](https://clickhouse.com/integrations/python) · [ClickHouse Cloud dashboards](https://clickhouse.com/docs/products/cloud/features/sql-console-features/dashboards)

**Judging evidence:** Ask the medic to wait a few seconds before accepting a second drill. Query both timelines live. Judges can see whether the difference came from the wait for a medic, verification, or delivery of the reply. This uses signals MedBot could actually observe. Its current `applied` sticks are commands, and a successful UDP send does not establish the robot's measured speed. [Driver](../src/medbot/drive.py) · [Hardware limitations](../README.md)

## 6. Aikido — show what the team found and fixed before the handoff

Treat the security entry as evidence about the same product. Start with a baseline scan of the authorized MedBot repository. Its Python dependency lockfile, web backend, browser client and future sponsor credentials give the team a concrete scope. Pick a real finding, explain its impact on a user, fix it during the sprint, and rescan the submission revision. Keep a baseline with no findings if that is what the scanner reports. Record the scanned scope and remaining findings accurately. [Aikido issue views](https://help.aikido.dev/getting-started/core-functionalities/main-feed)

**Submission evidence:** The brief asks for a screenshot of the final Aikido report showing the number **and categories** of remaining vulnerabilities. Use the full findings view, capture the completed scan time, and identify the corresponding commit in the submission. Check rescan access early. Aikido documents a three-day scan interval and no manual rescan on free workspaces, which can outlast the event. [Scan frequencies by plan](https://help.aikido.dev/code-scanning/miscellaneous/scanning-frequencies)

## A two-minute rehearsal

| Time | On stage |
| --- | --- |
| 0:00–0:20 | Show Cerber and the person beside it. The volunteer requests help and answers Gradium's first question. |
| 0:20–0:50 | Show the sign and transcript side by side. Gemini flags the mismatch. Let the volunteer correct it in their own words. |
| 0:50–1:20 | The medic claims the incident with Vonage, reviews the corrected location and sends a reply. The audience hears it at Cerber. Start the SMS challenge earlier if venue delivery is slow. |
| 1:20–1:40 | The medic opens Tavily's source for the venue address. Show which details came from the venue and which came from the volunteer. |
| 1:40–2:00 | Open the ClickHouse timeline at the first reply, compare it with a labeled rehearsal, and show the final Aikido report with its scan revision. |

If rehearsal time gets tight, prioritize the spoken correction and the medic's audible reply. Those two moments demonstrate the whole reason for sending Cerber. Start Aikido early, keep Tavily to one useful lookup, and give ClickHouse one metric the team can explain. Ask a rescuer from issue #4 which location detail they usually have to ask twice, then use that wording in the drill. The organizer lists **Sunday, November 29 at 14:00 CET** for competition opt-in and **15:30** for live demos. Check prize-stacking eligibility in the submission form. [Organizer's event page](https://hackathons.techeurope.io/events/big-berlin-hack-350-builders-from-all-over-europe)
