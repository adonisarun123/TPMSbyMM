# Message templates, sending by hand, delay notices and follow-ups

Every message a patient receives, automated or sent by staff, is an approved template. Staff
never type the words a patient reads (the WhatsApp inbox reply inside the 24-hour window is the
one exception, and it only goes to a patient who has just written to us).

## How a template gets into use

1. **Draft (admin).** PMS → Message templates → **New template**, or **New version** next to a
   template in use. Write the wording and insert values with the buttons under the box. Choose
   what it is for (appointment service or follow-up care; the system's own templates have this
   fixed) and which roles may send it by hand from a patient's record.
2. **Send for review (admin).** From then on the wording can't be changed; the database refuses
   it. To change it, discard the version and draft a new one. Versions only move forward: an
   approved or active version can never be reopened, and each submission needs its own review.
3. **Review (auditor).** Message templates shows what is waiting, the wording it replaces, and
   the text exactly as it will be registered. Approve only after checking that it:
   - names no test, result, diagnosis or treatment (preparation describes what to do, such as
     "do not eat for 10 hours", not the test);
   - uses the patient's first name only (family members read shared phones);
   - names a department only through `{department}`, which sends a sensitive department's
     neutral public name;
   - for a follow-up SMS, says how to stop them.

   Or send it back with a note; it returns to the admin as a draft.
4. **Register with the provider (admin, outside the PMS).** Copy the "Registered as" text.
   - WhatsApp: WhatsApp Manager → Message templates → Create, category **Utility**, the same
     language, the body with `{{1}}`, `{{2}}`… in the order shown, and sample values. Use a new
     name for each version (for example `booking_confirmation_v2`).
   - SMS: on your DLT operator's portal, add a content template under the hospital's header
     with the body as shown (`{#var#}` for each value). Ask the operator which content category
     applies; appointment messages to patients who booked are usually service implicit.
5. **Turn on (admin).** Once Meta or DLT approves it, enter the template name (WhatsApp) or the
   DLT template ID (SMS) and press **Turn on**. The version it replaces is retired in the same
   step, so there is always exactly one in use. If the provider rejects it, **Discard** and
   draft again.

The system's own templates (booking confirmation, reminder, delay notice, post-visit follow-up,
inbox follow-up, OTP) can't be retired, only replaced by a newer version. Templates you add can
be retired.

### Placeholder DLT IDs

The seeded SMS templates carry `DLT-PLACEHOLDER-*` IDs. Before SMS goes live, register each one
on DLT, then put the same wording through steps 1–5 (the editor notes that the wording is
unchanged) and turn it on with the issued ID. The WhatsApp names in the seed must match the
templates Meta approved; if they don't, do the same.

### Values a template can use

| Value | What is sent |
|---|---|
| `{patient_first_name}` | First name only |
| `{hospital_name}`, `{hospital_phone}` | From settings |
| `{department}` | The department's public name |
| `{date}`, `{time}` | The appointment's, in the patient's language (Hindi times are 24-hour, e.g. "14:30 बजे") |
| `{delay_minutes}` | Delay notices only |
| `{code}`, `{minutes}` | OTP only |

Doctors' names are not available: a doctor's name can reveal the specialty. In SMS, each value is
cut to 30 characters, the most DLT allows in a `{#var#}` (confirm with your operator); keep the
hospital name in settings within that, or SMS will carry a shortened name.

## Sending a message by hand

Patient record → **Send message**: choose the phone, the message, the channels and, where the
message needs one, the appointment; **Preview** shows the exact text; **Send now** sends it.
The list only offers templates your role may send, and only channels that phone agreed to for
that purpose. Follow-up messages always need a visit marked attended in the last 30 days, even
when the wording doesn't mention it; appointment messages need an upcoming appointment. Sends are refused outside 09:00–20:00 IST and when the
same message went to the same phone in the last 10 minutes. Each send is in the audit log
(`notification.sent_manual`) and on the patient's timeline with the sender's name.

## The doctor is running late

Appointments → **Doctor running late** (front desk and supervisors). It lists today's sessions
that still have appointments ahead, with how many of those patients can be messaged. Choose the
session and the delay; everyone whose appointment is still ahead gets the delay notice by
WhatsApp, or SMS if that is what they agreed to or there is no WhatsApp version in their
language. Appointments outside today's schedule (it changed after they were booked) are listed
together as one session, "outside today's schedule". The result lists the appointment times of
anyone who couldn't be messaged, so the desk can phone them. A session can be told again after
20 minutes (`MMPMS_DELAY_NOTICE_GAP_MINUTES`). Staff with a department on their account only see
that department's doctors. The audit log has one `notification.bulk_sent` entry per notice, with
the counts.

## Follow-up after a visit

Patients agree to follow-ups separately from reminders, per channel: on the booking website (an
unticked box), in My bookings, or by staff on the patient record. When a visit is marked
attended, one follow-up is planned for 3 days after the visit at 11:00 IST
(`MMPMS_FOLLOW_UP_AFTER_DAYS`; 0 turns it off). A visit marked attended after that day gets no
automatic follow-up. Consent is checked when it is due, so a withdrawal in the meantime stops
it; a job skipped with "no active follow-up template" means a template needs turning on, not
that the patient refused. Doctors and supervisors can also send it by hand.
