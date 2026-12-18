# Call transcription for Grok Bot

Calls to **+12025550125** enter the **grokbot-bridge** conference. Twilio plays "This call is being recorded." before joining the caller. Twilio records the conference, so Henry can take over and the voice agent can leave or rejoin without restarting the recording.

[Twilio starts recording when it connects the first two participants](https://www.twilio.com/docs/voice/twiml/conference#record). The initial notice, solo wait and hold music are outside that recording. Everyone already in the conference hears a [short tone when another phone line joins](https://www.twilio.com/docs/voice/twiml/conference#beep). Departures are silent. The recording includes all audible participants, including later arrivals, in one mix. A person speaking on an existing line is audible without a new join tone. The bridge keeps leading and trailing silence and stays open while someone remains. When everyone hangs up, the next call starts a new conference and recording.

**Use one conversation at a time.** Anyone calling this number can join the same room. The protected webhook verifies Twilio's signature. It doesn't authenticate the caller. Check for an empty room before starting, and end the room promptly when finished.

## Instructions for Grok Bot and the voice agent

Grok Bot has a native [recorded-calls skill](skills/recorded-calls/SKILL.md). It uses the existing voice integration to call the bridge and the Mac for the remaining commands.

1. Grok Bot runs `~/Developer/call-transcription/bridge status`. If someone is already there, don't start an unrelated call.
2. Tell the voice agent, "Call +12025550125. Listen to the recording notice and wait in the bridge while Grok Bot dials the business. Stay connected during the wait. When the business answers, tell them the call is being recorded and get permission before proceeding. If they decline, end the conversation. Never use transferTo."
3. Once the voice agent is waiting, Grok Bot runs `~/Developer/call-transcription/bridge dial <business-number>` with the actual E.164 number. Outbound participants skip the inbound recording notice. Arrange consent in advance if it must precede recording.
4. When Henry wants to take over, tell him the call is recorded and run `~/Developer/call-transcription/bridge add-henry --conference-sid <CF...>` using the conference SID from `bridge status`. Wait until Henry answers and confirms he can hear the business. The agent can then hang up its own leg. Keep the conference open.
5. To bring the agent back while Henry and the business are connected, have it call +12025550125 again. It rejoins the same room. Use `bridge end` only when the conversation is finished.
6. Check `~/Developer/call-transcription/bridge sync-status` for the conference SID and files. If Twilio is still processing the audio, allow time for another check.

## Commands

Run these from `~/Developer/call-transcription` or use the full path above. Removing `--dry-run` from either dialing command places a real call. A dry run works offline and prints the form body with an account SID placeholder in the URL.

```sh
cd ~/Developer/call-transcription
./bridge status
./bridge dial +12025550123 --dry-run
./bridge add-henry --dry-run
./bridge recordings 5
```

| Command | Effect |
| --- | --- |
| `./bridge dial <E.164> [--dry-run]` | Dials from +12025550125. The participant request also enables conference recording if it starts the room. |
| `./bridge add-henry [--conference-sid CF...] [--dry-run]` | Dials the private `henry_cell` number. With a SID, it requires a connected participant in that exact bridge and never creates a new room. |
| `./bridge status` | Lists the waiting or active conference and participants by call SID, with available status, mute and hold information. |
| `./bridge end` | Immediately disconnects everyone in the active bridge. |
| `./bridge recordings [N]` | Lists the newest N completed recordings for this room (default 5) and downloads the newest completed MP3. |
| `./bridge sync` | Checks for completed calls and processes pending recordings. Respects retry delays. |
| `./bridge sync-status` | Shows the last successful Twilio check, recent files and outstanding work. |

## Automatic post-processing

The Mac saves each call under `~/Developer/call-transcription/call-recordings/`. Each file starts with the same local timestamp and Twilio recording SID.

- `.mp3` holds the mixed conference audio. Twilio also retains a copy.
- `.mp4` holds an audio-only AAC copy for playback. The Mac creates it locally with ffmpeg.
- `.txt` contains the local Whisper transcript. It has no speaker labels.
- `.summary.md` contains excerpts and possible action items selected by Apple's on-device model. Verify commitments and names against the audio. No follow-up happens automatically.

The user LaunchAgent `com.henry.call-transcription` runs at login and every two minutes while the Mac is awake. It asks Twilio for completed conferences named `grokbot-bridge`. After sleep or a network outage it resumes from the last successful check, with a day of overlap. It queues calls before downloading media, retries failures, and skips processed conferences. A room with no recording is checked for up to a week. The queue and file index live in `~/Library/Application Support/call-transcription/sync.json`.

The worker uses the local `whisper` and `ffmpeg` executables, the cached `~/.cache/whisper/base.pt`, Swift and Apple Intelligence. A later step can fail without losing the MP3. Run `./bridge recordings` to fetch the newest completed recording manually. The command preserves existing files.

To install or refresh the job on this Mac, run `/opt/homebrew/bin/python3 -B install_worker.py`. To stop it for this login, run `launchctl bootout gui/$(id -u)/com.henry.call-transcription`. The plist is in `~/Library/LaunchAgents/`. Move that plist out of the directory to keep the job from loading at the next login.

Git ignores the entire `call-recordings/` tree, routing snapshots, personal settings, task notes and execution logs. Keep those files private when copying the project. The worker creates recordings with owner-only permissions. A fresh checkout needs the private number backup, a local login, and a `bridge.local.json` file with the `henry_cell` E.164 string for handoffs.

## Twilio configuration

The protected Function at `https://example.twil.io/voice` accepts a signed POST. Its source is in `voice.js`. The service runs Node.js 24 with account credentials disabled in the Function environment.

| Resource | SID |
| --- | --- |
| Existing number | `PN00000000000000000000000000000000` |
| Service | `ZS00000000000000000000000000000000` |
| Production environment | `ZE00000000000000000000000000000000` |
| Function | `ZH00000000000000000000000000000000` |
| Function version | `ZN00000000000000000000000000000000` |
| Build | `ZB00000000000000000000000000000000` |
| Deployment | `ZD00000000000000000000000000000000` |

Twilio [ignores a number's voice URL while a trunk is assigned](https://www.twilio.com/docs/phone-numbers/api/incomingphonenumber-resource). This number's inbound calls now go to the bridge instead of Retell. The Retell trunk itself remains in place. The only number fields that changed were `trunk_sid`, `voice_url` and Twilio's `date_updated`. The SMS fields, Messaging Service configuration and number membership all matched their pre-deployment values.

## Credentials on this Mac

The two existing API keys are limited to SMS. The bridge uses the existing Twilio account token in the macOS login Keychain item `grokbot-bridge.twilio` for +12025550125. This token grants full account access. No new key was created. Keep the item private. Deleting it from Keychain Access removes the CLI's saved login without revoking the token at Twilio.

For a separate voice key, the CLI can also take a matching `TWILIO_API_KEY_SID` and `TWILIO_API_KEY_SECRET` from the environment. It ignores an unpaired secret. The restore command needs the account login.

## Restore the original voice route

Keep the private, unedited `previous-number-config.json` next to the CLI. It contains all 36 original number fields. The CLI uses it to identify the account.

1. Wait until the bridge is empty. From this directory, run `python3 revert.py` to check the backup against the current Twilio route without making a change.
2. To switch incoming calls back to the original Retell SIP trunk, run `python3 revert.py --apply`. Both commands use the existing login in Keychain.
3. The script restores only the saved voice URL, HTTP method and trunk assignment. It refuses to overwrite a different live voice route. It reads the number back and verifies that all other fields match the state immediately before the restore, except Twilio's update timestamp. The Function and existing recordings remain available.

## Costs and verification

On December 18, 2026 the API reported a full, active account with a positive balance that stayed unchanged during setup. No number was purchased. [Twilio's published US rates](https://www.twilio.com/en-us/voice/pricing/us) list $0.0085/min for a local inbound leg, $0.014/min for a typical US outbound leg, conferencing from $0.0018 per participant per minute, recording at $0.0025/min and storage at $0.0005 per recorded minute per month. Destination, volume and separate voice agent fees can change the total. [Functions pricing](https://www.twilio.com/en-us/serverless/pricing) includes 10,000 invocations per month, then $0.0001 each. Transcription runs locally.

A signed webhook request returned HTTP 200 with the expected TwiML. An unsigned request returned 403. The number, Messaging Service, dry runs and read-only rollback check passed. At setup, Twilio reported no active bridge or completed bridge recordings. No one was called. Live handoffs, join tones, hanging up and downloading real conference audio still need a live call to verify.

Run `python3 -B -m unittest` with Python 3.11 or newer for offline tests. Use `BRIDGE_TEST_AUDIO=1 python3 -B -m unittest` on this Mac to include a synthetic audio test from MP3 to MP4, transcript and action items. Both use temporary directories and make no phone calls.
