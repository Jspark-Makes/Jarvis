# Phone bridge — auto-reply to incoming calls

JARVIS has two ways to hear about an incoming call. Pick one.

---

## Option A — ADB (Android, best)

JARVIS talks straight to a USB-connected phone. It can read the call state,
send the SMS reply, and hang up.

1. Install **platform-tools** (gives you `adb`): https://developer.android.com/tools/releases/platform-tools
2. On the phone: **Settings → About phone → tap Build number 7 times** to unlock Developer options.
3. **Developer options → USB debugging → on**.
4. Plug the phone in, accept the *Allow USB debugging?* prompt on the phone.
5. Confirm from a terminal:

   ```powershell
   adb devices
   ```

   You should see your phone with the word `device` beside it. `unauthorized`
   means the prompt on the phone was not accepted yet.

JARVIS picks ADB up automatically on next launch. The Calls tab shows
`adb` as the bridge when it worked.

**Limitations:** the SMS intent opens the messaging app and presses send, so the
phone screen must be able to wake. Some vendors block `KEYCODE_ENDCALL`.

---

## Option B — File bridge (Tasker / MacroDroid, any phone)

The phone writes a small JSON file; JARVIS reads it. No USB, no ADB.

JARVIS looks at:

```
data/incoming_call.json      # phone writes this
data/sms_outbox.json         # JARVIS writes the reply here
data/hangup.cmd              # JARVIS writes this to request hang-up
```

### The file format

```json
{
  "state": "ringing",
  "number": "+96565763499",
  "contact": "Mom",
  "ts": 1730000
}
```

`state` must be `"ringing"`. `ts` is a Unix timestamp in seconds — JARVIS
ignores anything older than 90 seconds so a stale file cannot replay forever.
If you cannot compute a timestamp, omit it and JARVIS uses the file's modified
time instead.

### Tasker setup

1. New task → **Event → Phone → Phone Ringing**.
2. Add action **File → Write File**:
   - **File:** `Documents/jarvis/incoming_call.json`
   - **Text:**
     ```json
     {"state":"ringing","number":"%CNUM","contact":"%CNAME","ts":%TIMES}
     ```
   - Make sure *Append* is **off**.
3. Sync that folder to your PC (Syncthing, OneDrive, or a Tasker *File Copy*
   into a shared path) so it lands in the project's `data/` folder as
   `incoming_call.json`.

`%CNUM`, `%CNAME` and `%TIMES` are built-in Tasker variables.

### MacroDroid setup

1. New macro → **Trigger: Call Incoming**.
2. Action **Write file**:
   - **Path:** `Documents/jarvis/incoming_call.json`
   - **Content:**
     ```json
     {"state":"ringing","number":"[call_number]","contact":"[caller_name]","ts":[timestamp]}
     ```
   - Enable **Overwrite**.

### Sending the SMS back

JARVIS writes `data/sms_outbox.json`:

```json
{"to": "+96565763499", "text": "I'll call you back later.", "ts": 1730000}
```

To make the phone actually send it, add a second Tasker **File → File Modified**
profile watching that file, then:

- Action **Phone → Send SMS**: number `%to`, message `%text` — Tasker can read
  the JSON fields with **File → Read File** into a variable first.

Without this second profile JARVIS still *decides* the reply and logs it; it
just never leaves the PC.

### Hanging up

JARVIS writes `data/hangup.cmd`. Watch it with another Tasker profile and
action **Phone → End Call** if your device allows it.

---

## Choosing per-caller messages

Once a bridge is live, just talk to JARVIS:

```
"if Mom calls say I'll call back tonight"
"if the dentist calls tell them I need to reschedule"
"tell all callers I'm in a meeting until 3"
"stop auto-reply"
"what's my call rule"
```

The per-contact rule wins over the default message. Matching is a plain
substring test against the contact name and the number, so
`"if Mom calls…"` matches a contact stored as `Mom` or `Mom Mobile`.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| Calls tab shows `file-bridge` but nothing happens | The phone is not writing `data/incoming_call.json`, or the sync is one-way. |
| Reply is chosen but no arrives | The second Tasker profile watching `sms_outbox.json` is missing. |
| `adb devices` shows `unauthorized` | Accept the prompt on the phone screen. |
| A call repeats every two seconds | `ts` is in milliseconds, not seconds. Divide by 1000. |
