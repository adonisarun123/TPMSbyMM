# Checking the system locally, step by step

Work through the sections in order; later ones reuse the patient and bookings from earlier ones.
Tick each box as you go. Each step says what you should see; if you see something else, note the
step number.

## Before you start

The five local servers must be running (the API, the worker, the scheduler and the two websites).

| What | Where |
|---|---|
| Booking website (what patients use) | http://localhost:5173 |
| PMS (what hospital staff use) | http://localhost:5174 |
| API documentation | http://localhost:8010/docs |

The API runs on port 8010 here, not the 8000 the README shows, because another project on this
computer uses 8000.

Some things to know:

- **No real messages or calls go out.** WhatsApp, SMS and phone calls are stand-ins that only record
  what would have been sent. To see the messages, run this in PowerShell (the newest is at the top):

  ```powershell
  (Invoke-RestMethod http://localhost:8010/dev/outbox) | Select-Object -First 8 at, template, channel, direction, status, provider_message_id | Format-Table -AutoSize
  ```

  `at` is in UTC (India is 5 h 30 min ahead). Keep this window open; you'll use it often. If the
  IDs are cut off, get the latest one of a kind with (change the template name as needed):

  ```powershell
  ((Invoke-RestMethod http://localhost:8010/dev/outbox) | Where-Object template -eq 'booking_confirmation' | Select-Object -First 1).provider_message_id
  ```
- **The sign-in code (OTP) is shown on the booking site's screen**, because no SMS is sent.
- **A phone can ask for at most 3 codes in 10 minutes and 10 a day.** If you hit the limit, use
  another number.
- **Messages go out only between 9 am and 8 pm.** Outside those hours they wait for the morning.
- **In the PMS, pick a staff member to sign in.** There's no password locally. Reloading the page
  signs you out; that's deliberate. After 15 minutes without use you're signed out too (10 for the
  admin and auditor).
- **Use made-up details.** These steps use the patient name *Ravi Kumar* and the mobile number
  *98765 43210*. Any Indian mobile number works.

## 1. A patient books online

On the booking site, http://localhost:5173:

- [ ] 1.1 Choose **General Medicine**, then **Dr. Asha Rao**, then a day and a time.
  *You see a summary of your choice at the top of each next step.*
- [ ] 1.2 Enter the mobile number 98765 43210 and ask for a code.
  *The code appears on the screen.*
- [ ] 1.3 Enter the code. Fill in the name *Ravi Kumar* and a date of birth, and tick
  **Send reminders on WhatsApp** and the SMS box under it (section 2 needs both). Book.
  *A confirmation screen.* Whenever you book Ravi again, use the same name and date of birth: a
  different date of birth on the same phone makes a separate record, as it would for a family member.
- [ ] 1.4 Run the outbox command above.
  *The newest row is `booking_confirmation` on `whatsapp`, status `sent`.*
- [ ] 1.5 Switch the language at the top right to Hindi and go through the first two steps again.
  *The whole site is in Hindi.* Switch back to English.

In the PMS, http://localhost:5174, sign in as **Aarti Agent**:

- [ ] 1.6 Open **Appointments** and move to the booked day with the arrows.
  *Ravi Kumar is listed with source "web" and status "booked". The count "To confirm" includes him.*
- [ ] 1.7 Open **Patients** and search for *Ravi*.
  *He's found, with his hospital number (P1000…) and only the last four digits of his phone, 3210.*
- [ ] 1.8 Open his record.
  *His details, the phone with WhatsApp reminders "On", and the booking in the timeline.*

## 2. Message delivery, and SMS when WhatsApp doesn't arrive

- [ ] 2.1 Copy the `provider_message_id` of Ravi's booking confirmation from the outbox, and tell the
  system it was delivered (put the ID in place of `PASTE-ID`):

  ```powershell
  Invoke-RestMethod -Method Post -Uri http://localhost:8010/dev/simulate/whatsapp -ContentType 'application/json' -Body '{"events": [{"type": "status", "id": "s1", "message_id": "PASTE-ID", "status": "delivered"}]}'
  ```

  *The outbox shows the message as `delivered`. No SMS follows.* (Do this within 15 minutes of
  booking; after that the system has already sent an SMS copy, as in 2.3.)
- [ ] 2.2 Book another appointment on the booking site with a number ending in **0000**
  (for example 98765 40000), ticking both WhatsApp and SMS. The stand-in treats such numbers as
  not on WhatsApp.
  *Within a minute the outbox shows the confirmation as an `sms`.*
- [ ] 2.3 Book once more with a different number, ticking both WhatsApp and SMS, and don't report
  delivery. Wait 15 minutes.
  *An SMS copy of the confirmation appears in the outbox.*

## 3. Reminders and the Confirm and Reschedule buttons

Reminders go 24 hours and 2 hours before a visit. To get one soon:

- [ ] 3.1 On the booking site, book Ravi (98765 43210) so a reminder falls due soon. The seeded doctors
  work 9:30 am–1:30 pm and 4–6 pm, so either book **today** a little over 2 hours from now (the 2-hour
  reminder), or **tomorrow** about 30 minutes later than the time now (the 24-hour reminder).
  *When it falls due, the outbox shows an `appointment_reminder`.*
- [ ] 3.2 Press the reminder's **Confirm** button, using the reminder's `provider_message_id`:

  ```powershell
  Invoke-RestMethod -Method Post -Uri http://localhost:8010/dev/simulate/whatsapp -ContentType 'application/json' -Body '{"events": [{"type": "inbound", "id": "b1", "from": "+919876543210", "button_payload": "confirm", "context_message_id": "PASTE-ID"}]}'
  ```

  *In the PMS, that appointment is now "confirmed", and the outbox shows a reply to Ravi.*
- [ ] 3.3 Book Ravi one more appointment, and press **Reschedule** on its `booking_confirmation`
  (the button works the same on any message about that appointment, so there's no need to wait for
  another reminder): the same command with `"id": "b2"`, `"button_payload": "reschedule"` and that
  message's ID.
  *Ravi appears in the PMS **Call list** as "Asked to reschedule", and in the **WhatsApp inbox**.*
- [ ] 3.4 Send **STOP** from Ravi's phone:

  ```powershell
  Invoke-RestMethod -Method Post -Uri http://localhost:8010/dev/simulate/whatsapp -ContentType 'application/json' -Body '{"events": [{"type": "inbound", "id": "b3", "from": "+919876543210", "text": "STOP"}]}'
  ```

  *On his record, WhatsApp consent is now "Off". Later reminders go by SMS if he agreed to SMS,
  otherwise he lands on the call list.* Turn WhatsApp back on with **Record consent** on his record,
  or by sending the text `START` the same way.

Each simulated event needs its own `"id"`; the system ignores an ID it has already seen.

## 4. A patient writes in on WhatsApp

- [ ] 4.1 Send a free-text message from Ravi:

  ```powershell
  Invoke-RestMethod -Method Post -Uri http://localhost:8010/dev/simulate/whatsapp -ContentType 'application/json' -Body '{"events": [{"type": "inbound", "id": "t1", "from": "+919876543210", "text": "Is the clinic open on Sunday?"}]}'
  ```

  *As Aarti Agent, **WhatsApp inbox** shows the message with "Can reply".*
- [ ] 4.2 Type a reply and send it.
  *It leaves the inbox and the outbox shows the reply.*
- [ ] 4.3 Send another message (`"id": "t2"`) and press **Mark as handled**.
  *It leaves the inbox without a reply.*

## 5. Front-office work in the PMS

As **Aarti Agent**:

- [ ] 5.1 **Patients → New patient**: register *Meera Shah* with a new number.
  *Her record opens. Every consent shows "Off": registering at the desk doesn't record any.*
- [ ] 5.2 Press **Record consent** next to "WhatsApp reminders" (as if she agreed at the desk).
  *It turns "On".* Without this, she gets no messages at all.
- [ ] 5.3 **Book appointment** on her record: choose a department, doctor and day, click a time, then
  press **Book** under the times.
  *Times are grouped into morning, afternoon and evening, and clicking one only selects it. After
  booking, it shows on Appointments and a `booking_confirmation` is in the outbox.*
- [ ] 5.4 On **Appointments**, press **Reschedule** on her booking, click another time and press
  **Move to**.
  *The picker opens on the appointment's own day. The new time shows, and a fresh
  `booking_confirmation` with the new time is in the outbox.*
- [ ] 5.5 Press **Confirm**, then **Cancel** with a reason.
  *The status changes each time. Cancelling sends no message; it stops the pending reminders.*
- [ ] 5.6 On her record, **Correct details**: change the spelling of her name, giving a reason.
  *The new name shows. The change and its reason are in the audit log (section 10), not the timeline.*
- [ ] 5.7 On her record, **Send message**: pick a template, **Preview**, then send. Reminder-type
  templates need an upcoming appointment; if hers has passed, use a patient booked for later.
  *If there's only one upcoming appointment it's picked for you. The preview shows the wording with
  the details filled in; the outbox shows the message.*

As **Deepak Desk** (front desk):

- [ ] 5.8 If nobody with message consent is booked for later today, book Ravi with any doctor for
  later today. Then on **Appointments** press **Doctor running late**, choose that doctor's
  session and 30 minutes, and send.
  *"Sent to N of N", and the outbox has `doctor_delay` messages.*
- [ ] 5.9 Mark one of today's appointments **Attended**.
  *Its status and the day's counts change.* **No-show** appears only once an appointment's time
  has passed: book one a few minutes ahead, come back after, and mark it.

As **Suresh Supervisor**:

- [ ] 5.10 Register a second *Ravi Kumar* with another number, then on one of the two records use
  **Merge duplicate**: search for the other's hospital number, click it, read the warning, and press
  **Merge into P…**.
  *Nothing merges until that last button. You land on the kept record, which now has both phones
  and both histories.*

## 6. Phone calls

- [ ] 6.1 Sign in as **Aarti Agent** and press **Go available** in the bottom left.
  *The status turns to "Available".*
- [ ] 6.2 Simulate Ravi ringing the hospital, then Aarti answering:

  ```powershell
  Invoke-RestMethod -Method Post -Uri 'http://localhost:8010/webhooks/telephony/incoming?token=dev-telephony-webhook-token' -ContentType 'application/json' -Body '{"events": [{"id": "c1-in", "kind": "incoming", "call_id": "c1", "from": "+919876543210"}]}'
  ```

  ```powershell
  Invoke-RestMethod -Method Post -Uri 'http://localhost:8010/webhooks/telephony/agent?token=dev-telephony-webhook-token' -ContentType 'application/json' -Body '{"events": [{"id": "c1-ans", "kind": "answered", "call_id": "c1", "from": "+919876543210", "agent_phone": "+919800000002"}]}'
  ```

  *A pop-up in the PMS shows Ravi Kumar, with a link to his record and his next appointment.*
- [ ] 6.3 Simulate the call ending:

  ```powershell
  Invoke-RestMethod -Method Post -Uri 'http://localhost:8010/webhooks/telephony/completed?token=dev-telephony-webhook-token' -ContentType 'application/json' -Body '{"events": [{"id": "c1-done", "kind": "completed", "call_id": "c1", "from": "+919876543210", "agent_phone": "+919800000002", "status": "completed", "duration": 95}]}'
  ```

  *The pop-up now says "Call ended" and keeps Ravi's link for wrap-up. Aarti's status is
  "Wrap-up". Press **End wrap-up**: the pop-up closes and she's Available again.*
- [ ] 6.4 On Ravi's record, press **Call** next to his phone.
  *"Calling your phone first. Pick up and you'll be connected to the patient." The API window
  logs "MOCK call: ringing agent …".*
- [ ] 6.5 Leave Aarti's tab open. In a second browser tab, open the PMS, sign in as
  **Suresh Supervisor** and open **Agents**.
  *Aarti shows as Available (or On a call). The page refreshes every 10 seconds.*

## 7. Restricted records (sensitive departments)

- [ ] 7.1 As **Aarti Agent**, book Meera Shah into **Psychiatry** with Dr. Sameer Joshi.
  *On Appointments the row shows "Restricted" instead of the doctor and department.*
- [ ] 7.2 Open Meera's record.
  *It's locked. You're asked for a reason to open it in an emergency ("break glass"). No reason is
  chosen for you, and the button stays off until you choose one and write a note.*
- [ ] 7.3 Choose a reason, write a note, and open it.
  *The record opens, for 30 minutes. A notice at the top says when the access ends, and turns amber
  in the last five minutes. When it ends, the record closes and the locked screen says so. If you're
  asked to sign in again, sign out and back in as Aarti and repeat.*
- [ ] 7.4 Sign in as **Dr. Sameer Joshi** (Psychiatry) and open Meera's record.
  *It opens without asking: he's a doctor in that department.*
- [ ] 7.5 Sign in as **Ishaan Auditor**, open **Break-glass reviews**.
  *Aarti's access is waiting. Mark it Justified or Not justified; it moves to that tab.*
- [ ] 7.6 On the booking site, open **My bookings** and sign in with Meera's number.
  *Her visit shows under "Wellness Clinic", not Psychiatry: anyone holding a shared phone can open
  this page, so it names the department as messages do.*

## 8. Patients' own requests (booking site)

- [ ] 8.1 On the booking site, open **My bookings**, sign in with 98765 43210 and its code.
  *Ravi's bookings are listed.*
- [ ] 8.2 Cancel one of them.
  *It shows as cancelled here and in the PMS.*
- [ ] 8.3 Under **Your data and privacy**, choose **See my information**, and send the request.
  *"Request sent", with a reference (DR10…).*
- [ ] 8.4 As **Ishaan Auditor**, open **Data requests**.
  *The request, with its due date. Write a resolution and press **Release data**.*
- [ ] 8.5 Back on the booking site's **My bookings** (sign in again if needed).
  *The resolution shows under your requests, with a **View the information** button that shows
  what the hospital holds about Ravi.*

## 9. Administration

As **Anita Admin**:

- [ ] 9.1 **Staff → Add staff member**: add an agent with a made-up but ordinary-looking email, such
  as kavya@cityhospital.example.in. (Addresses ending in `.local` or `.test` are refused as reserved.)
  *They're in the list as "Never signed in", and in the PMS sign-in list.*
- [ ] 9.2 **Disable** them.
  *They're marked disabled and are gone from the sign-in list. Enable them again.*
- [ ] 9.3 **Departments and doctors**: change a department's public name and save. Open a doctor's
  **Hours**, add a block and save.
  *Messages and My bookings now use the new public name (the booking site's department list keeps
  their own names, so patients can find them).
  The booking site offers the new hours.* Put both back afterwards.
- [ ] 9.4 **Message templates → New template**: give it a key, write a WhatsApp wording, tick who may
  send it by hand (say, Agents), save it as a draft, then **Send for review**.
  *It shows under "Being worked on" as "Waiting for review".*
- [ ] 9.5 As **Ishaan Auditor**, open **Message templates**, tick the check, and **Approve** it.
  *It now says "Approved, register with Meta / DLT".*
- [ ] 9.6 As Anita Admin again, enter any template name in the box and press **Turn on**.
  *It moves to "In use". Agents now see it under **Send message** on a patient's record.*

## 10. Reports and the audit log

- [ ] 10.1 As **Suresh Supervisor**, open **Reports** and try 7, 30 and 90 days.
  *Counts of calls, messages and appointments for the period; no patient names.*
- [ ] 10.2 As **Ishaan Auditor**, open **Audit log**, filter on the action `patient.viewed`.
  *Every time someone opened a record, with the staff member's name. The view from section 7 has a
  "Break-glass" badge. Click the arrow on a row to see its details.* Locally each view appears twice,
  because React loads every page twice in development; a deployed build records it once.

## When you're done

Stop the servers by pressing Ctrl+C in each of their terminal windows. Your test data stays in the
local database for next time.
