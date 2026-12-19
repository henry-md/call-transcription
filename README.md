# Call transcription for Grok Bot

Calls to the number configured as `TWILIO_BRIDGE_NUMBER` in the local `.env` file enter the **grokbot-bridge** conference. Twilio plays "This call is being recorded." before joining the caller. Twilio records the conference, so Henry can take over and the voice agent can leave or rejoin without restarting the recording.

[Twilio starts recording when it connects the first two participants](https://www.twilio.com/docs/voice/twiml/conference#record). The initial notice, solo wait and hold music are outside that recording. Everyone already in the conference hears a [short tone when another phone line joins](https://www.twilio.com/docs/voice/twiml/conference#beep). Departures are silent. The recording includes all audible participants, including later arrivals, in one mix. A person speaking on an existing line is audible without a new join tone. The bridge keeps leading and trailing silence and stays open while someone remains. When everyone hangs up, the next call starts a new conference and recording.

**Use one conversation at a time.** Anyone calling this number can join the same room. The protected webhook verifies Twilio's signature. It doesn't authenticate the caller. Check for an empty room before starting, and end the room promptly when finished.

## Private settings

The CLI and the background worker read `.env` beside the `bridge` executable, regardless of the working directory. Git tracks only [the blank example](.env.example). On a new Mac, create the local file once.

```sh
umask 077
cp -n .env.example .env
chmod 600 .env
```

Use one literal `KEY=value` per line. The bridge reads this file directly. You don't need to source it or export its contents.

| Setting | Purpose |
| --- | --- |
| `TWILIO_BRIDGE_NUMBER` | The bridge’s E.164 number, outbound caller ID and Keychain account name. |
| `HENRY_CELL` | Henry’s E.164 mobile number, used by `add-henry` for handoffs. |
| `TWILIO_ACCOUNT_SID`, `TWILIO_NUMBER_SID` | The owning account and incoming number. The CLI checks both against the private routing backup before contacting Twilio. |
| `TWILIO_ORIGINAL_TRUNK_SID`, `TWILIO_VOICE_URL` | The expected original trunk and deployed voice webhook. The restore tool checks them before changing the route. |

The remaining deployment references in `.env.example` are optional. Keep the unedited `previous-number-config.json` beside the CLI. Keep the account token in macOS Keychain. Never paste the private file or the output of `bridge number` into an issue or commit.

## Instructions for Grok Bot and the voice agent

Grok Bot has a native [recorded-calls skill](skills/recorded-calls/SKILL.md). It uses the existing voice integration to call the bridge and the Mac for the remaining commands.

1. Grok Bot runs `~/Developer/call-transcription/bridge status`. If someone is already there, don't start an unrelated call.
2. Run `~/Developer/call-transcription/bridge number` locally. Pass the returned E.164 number to the voice tool as its destination. Stop if the lookup fails. Tell the agent, "Listen to the recording notice and wait in the bridge while Grok Bot dials the business. Stay connected during the wait. When the business answers, tell them the call is being recorded and get permission before proceeding. If they decline, end the conversation. Never use transferTo."
3. Once the voice agent is waiting, check `bridge status` again. Use the new conference SID to run `bridge dial <business-number> --conference-sid <CF...> --name "<recipient>" --label "<one or two words>" --context "<why Henry asked for this call>"` once. Use the actual E.164 number. Outbound participants skip the inbound recording notice. Arrange consent in advance if it must precede recording.
4. When Henry wants to take over, tell him the call is recorded and run `~/Developer/call-transcription/bridge add-henry --conference-sid <CF...>` using the conference SID from `bridge status`. Wait until Henry answers and confirms he can hear the business. The agent can then hang up its own leg. Keep the conference open.
5. To bring the agent back while Henry and the business are connected, use `bridge number` again for the destination. It rejoins the same room. Use `bridge end` only when the conversation is finished.
6. Check `~/Developer/call-transcription/bridge sync-status` for the conference SID and files. If Twilio is still processing the audio, allow time for another check.

## Commands

Run these from `~/Developer/call-transcription` or use the full path above. Both dialing examples are offline previews. They show the request with phone numbers hidden and never contact Twilio or save call details. Removing `--dry-run` requests a real call.

```sh
cd ~/Developer/call-transcription
./bridge status
sid=CF00000000000000000000000000000000  # Example only
./bridge dial +12025550123 --conference-sid "$sid" --dry-run \
  --name "Example Heating" --label "Furnace repair" \
  --context "Confirm the repair date and ask whether Henry needs to be home."
./bridge add-henry --conference-sid "$sid" --dry-run
./bridge sync-status
```

| Command | Effect |
| --- | --- |
| `./bridge number` | Prints only the configured bridge number locally. It makes no request and never reads the Keychain. |
| `./bridge dial <E.164> [--conference-sid CF...] [--dry-run]` | Calls the business from `TWILIO_BRIDGE_NUMBER`. Accepts `--name`, `--label` and `--context`. |
| `./bridge add-henry [--conference-sid CF...] [--dry-run]` | Calls the private `HENRY_CELL` number. |
| `./bridge annotate --conference-sid CF...` | Sets or updates any of `--name`, `--label` and `--context` locally. Never dials or changes the conference. |
| `./bridge status` | Lists the waiting or active conference and participants by call SID, with available status, mute and hold information. |
| `./bridge end` | Immediately disconnects everyone in the active bridge. |
| `./bridge recordings [N]` | Lists the newest N completed recordings for this room (default 5) and saves the newest call with its transcript and notes. |
| `./bridge sync` | Checks for completed calls and processes pending recordings. Respects retry delays. |
| `./bridge sync-status` | Shows the last successful Twilio check, recent files and outstanding work. |

Use `--conference-sid` with both dialing commands for a call already in progress. The CLI verifies that someone is connected to that specific bridge. Without a SID, Twilio can create a new room, and the CLI requests only the mixed recording. Both commands accept `--mix-only` to skip a separate participant recording when using a SID.

## Call details and folders

Once you have a conference SID, you can add context before the business joins or correct it after the call. For example, with `sid` set to the actual conference SID and an existing UTF-8 file on the Mac, run

```sh
./bridge annotate --conference-sid "$sid" --name "Example Heating" \
  --label "Service visit" --context @/path/to/private-notes.txt
```

Both `dial` and `annotate` accept plain text or `@file` for context. Give the recipient's name and why Henry wants to call. The bridge saves the dialed number automatically. Prefer a private file for sensitive text to keep it out of shell history. These details stay on the Mac. Use `annotate` to fix missing details without repeating a dial request. Omitted fields keep their previous values.

The Mac saves each conference under `~/Developer/call-transcription/call-recordings/`. A folder like `2026-12-18_1719_bridge-test/` uses the local recording start time and a one- or two-word label. If you omit the label, the worker looks for a phrase in the summary and falls back to `call`. It adds a numeric suffix to avoid collisions. An additional recording from the same conference goes in a subfolder such as `part-2/`.

- `audio.mp3` is the original mixed conference audio. Twilio retains a copy. `audio.mp4` is an audio-only AAC copy for playback.
- `transcript.md` has timestamps, speaker labels and a note about attribution.
- Open `transcript.html` in a browser beside `audio.mp3`. Select any line to play from that point. The page highlights active lines and can scroll with playback. Search and playback work offline.
- `summary.md` starts with **Context**, including the known participants, numbers, recording time and caller's explanation. **Summary** contains excerpts about the conversation and outcome, followed by **Action items**. Check names and commitments against the recording. No follow-up happens automatically.

After processing, `annotate` rewrites the Context section while keeping the Summary and any reviewed action items. A new label renames the folder and updates the index. If you rename a folder in Finder, keep its hidden `.bridge.json` identifier so the next sync can locate it.

## Search a transcript

Press `/` or click the search box. Search starts with the first character and highlights lines that match all the terms in any order. Try `grk bot`, `gb` or `grokbot` to find Grok Bot. You can skip letters, omit spaces between adjacent words and make small typos. For example, `henyr firday` finds Henry’s lines about Friday. Search ignores case and accents. Numbers use literal substring matching.

Select a result to play it, or press Enter to focus the first result and Enter again to play. Press Escape or click Clear to restore the full transcript. Searching never uploads the call or your query.

New pages include search automatically. To preview upgrades for older pages, run `python3 -B refresh_transcripts.py`. Add `--apply` to update recognized pages in place. This preserves the text, speaker labels and timing from the HTML and leaves audio and Markdown files alone. It skips unrecognized templates.

### Updating the search code

The Python worker embeds the committed `transcript_search.bundle.js` in each page. Generating and reading transcripts requires no npm install. The player uses `fuzzysort` for skipped letters and initials and `damerau-levenshtein` for spelling errors and adjacent swaps.

For development, run `npm ci` to install the pinned packages. Edit `transcript_search.js`, run `npm run build` and commit the generated bundle with the source. The build uses esbuild and includes the dependency licenses. Run `npm test` to check that the bundle matches the source and run the transcript tests. When releasing a new player, add the previous template’s fingerprint to `_PLAYERS` in `refresh_transcripts.py` before upgrading older pages.

## How speaker labels work

For a confirmed SID, the CLI requests [Twilio participant recordings](https://www.twilio.com/docs/voice/api/conference-participant-resource) of audio received from each outbound line. These start at answer, can incur recording and storage charges, and remain at Twilio. The Mac deletes the temporary local copies after transcription. This needs no change to the number or inbound webhook.

Whisper transcribes the conference mix and available participant tracks separately. The worker uses the call SIDs, recording start times and matching words to label the `Business` and `Henry` lines. It can use the clearer separate wording for closely aligned passages. `Grok Bot (likely)` means the agent was expected on the waiting line and the outbound tracks contain no matching speech at that time. None of these labels verifies who was holding the phone.

For missing or ambiguous matches the Mac estimates up to two voices from pitch and frequency patterns using Whisper's NumPy installation. `Speaker 1` and `Speaker 2` are local to the recording. Short or unclear speech may get `Unknown speaker`. Similar voices, people speaking over one another, unexpected arrivals and transcription errors can cause wrong labels.

## Automatic processing

The user LaunchAgent `com.henry.call-transcription` runs at login and every two minutes while the Mac is awake. It asks Twilio for completed conferences named `grokbot-bridge`. After sleep or a network outage it resumes from the last successful check, with a day of overlap. It queues calls before downloading media, retries failures, and skips processed conferences. A room with no recording is checked for up to a week. The queue and file index live in `~/Library/Application Support/call-transcription/sync.json`. Look up the conference SID in `processed` for paths relative to `call-recordings/`, such as `2026-12-18_1719_bridge-test/audio.mp3`. Private files named `CF....json` beside the index store caller details and the role of each outbound line.

The worker uses the local `whisper` and `ffmpeg` executables, the cached `~/.cache/whisper/base.pt`, Swift and Apple Intelligence. If Apple's model is unavailable, the notes identify excerpts chosen by text matching. A later step can fail without losing the MP3. Run `./bridge recordings` to fetch the newest completed recording manually. The command preserves existing files.

To install or refresh the job on this Mac, run `/opt/homebrew/bin/python3 -B install_worker.py`. To stop it for this login, run `launchctl bootout gui/$(id -u)/com.henry.call-transcription`. The plist is in `~/Library/LaunchAgents/`. Move that plist out of the directory to keep the job from loading at the next login.

Git ignores the entire `call-recordings/` tree, routing snapshots, personal settings, task notes and execution logs. Keep those files private when copying the project. The worker creates recordings with owner-only permissions. Private call summaries include the numbers used in that conversation. The former `bridge.local.json` is no longer read. Use `HENRY_CELL` in `.env` for handoffs.

## Twilio configuration

The protected Function at `TWILIO_VOICE_URL` accepts a signed POST. Its source is in `voice.js`. The service runs Node.js 24 with account credentials disabled in the Function environment. Keep the deployment identifiers in the local `.env` file.

Twilio [ignores a number's voice URL while a trunk is assigned](https://www.twilio.com/docs/phone-numbers/api/incomingphonenumber-resource). This number's inbound calls now go to the bridge instead of Retell. The Retell trunk itself remains in place. The only number fields that changed were `trunk_sid`, `voice_url` and Twilio's `date_updated`. The SMS fields, Messaging Service configuration and number membership all matched their pre-deployment values.

## Credentials on this Mac

The bridge looks up the account login in macOS Keychain using service `grokbot-bridge.twilio` and account `TWILIO_BRIDGE_NUMBER`. The stored value is the account SID and token separated by a colon. Keep this item private. Deleting the Keychain item removes the local login without revoking the token at Twilio.

For a separate voice key, the CLI can also take a matching `TWILIO_API_KEY_SID` and `TWILIO_API_KEY_SECRET` from the process environment. The CLI ignores an unpaired secret. Keep API credentials out of `.env`. The restore command needs the account login.

## Restore the original voice route

Keep the private, unedited `previous-number-config.json` next to the CLI. The CLI checks its number, number SID and account SID against the local settings.

1. Wait until the bridge is empty. From this directory, run `python3 revert.py` to check the backup against the current Twilio route without making a change.
2. To switch incoming calls back to the original Retell SIP trunk, run `python3 revert.py --apply`. Both commands use the existing login in Keychain.
3. The script restores only the saved voice URL, HTTP method and trunk assignment. It refuses to overwrite a different live voice route. It reads the number back and verifies that all other fields match the state immediately before the restore, except Twilio's update timestamp. The Function and existing recordings remain available.

## Costs and verification

[Twilio's published US rates](https://www.twilio.com/en-us/voice/pricing/us) list $0.0085/min for a local inbound leg, $0.014/min for a typical US outbound leg, conferencing from $0.0018 per participant per minute, recording at $0.0025/min and storage at $0.0005 per recorded minute per month. Destination, volume and separate voice agent fees can change the total. [Functions pricing](https://www.twilio.com/en-us/serverless/pricing) includes 10,000 invocations per month, then $0.0001 each. Transcription runs locally.

A signed webhook request returned HTTP 200 with the expected TwiML. An unsigned request returned 403. The number, Messaging Service, dry runs and read-only rollback check passed. A December 18 test confirmed that the bridge saved a separate recording of the dialed line. Twilio omitted the track field from the recording list. In that case, the worker uses the inbound recording request saved for that call SID only if a single mono OutboundAPI recording matches and has no conference SID.

Run `python3 -B -m unittest` with Python 3.11 or newer for offline tests. Use `BRIDGE_TEST_AUDIO=1 python3 -B -m unittest` on this Mac to include synthetic audio tests for MP4 export, transcription, speaker matching and action items. Both use temporary directories and make no phone calls.
