# Provider onboarding

Everything runs against mock providers until these are done. Credentials go in the
`<name>/providers` secret in AWS Secrets Manager; non-secret settings go in `app_settings` in the
environment's `.tfvars`.

Terraform fills every webhook secret and token with a random value at first apply, so nobody can
forge provider events before the real values are pasted in. Staging and production refuse to
start with a known placeholder or a short secret, and production refuses mock providers unless
`MMPMS_ALLOW_MOCK_PROVIDERS=true` is set for a deliberate partial launch.

## WhatsApp (Meta Business Solution Provider)

1. Choose a BSP and get a WhatsApp Business number verified for the hospital.
2. Register the templates from `backend/src/mmpms/seed.py` (category: Utility), in English and Hindi:
   - `booking_confirmation_v1`: patient first name, hospital, department (public name), date, time
   - `appointment_reminder_v1`: the same, with two quick-reply buttons whose payloads are `confirm`
     and `reschedule`
3. Point the webhook at `https://<api host>/webhooks/whatsapp`. Put the app secret in
   `MMPMS_WHATSAPP_WEBHOOK_SECRET`, the verify token in `MMPMS_META_VERIFY_TOKEN`, the access token
   in `MMPMS_META_ACCESS_TOKEN`; set `MMPMS_META_PHONE_NUMBER_ID` and `MMPMS_WHATSAPP_PROVIDER=meta`.
4. If the BSP has its own API instead of Meta's Cloud API, add an adapter beside
   `providers/meta_whatsapp.py`.

## SMS (DLT)

1. Register the hospital as a Principal Entity on a DLT platform and register a sender header.
2. Register the SMS templates from `seed.py` (variables become `{#var#}`), as Service-Implicit.
   Whitelist any URLs used in messages.
3. Replace the `DLT-PLACEHOLDER-*` IDs through PMS → Message templates (see
   [message-templates.md](message-templates.md)).
4. Send through Exotel, the same account as calls: in Exotel's dashboard, add the hospital's DLT
   entity ID and sender header under SMS settings, and the templates if Exotel asks for them. Then
   set `MMPMS_SMS_PROVIDER=exotel`, `MMPMS_EXOTEL_SMS_SENDER` (the header, e.g. `CTYHSP`) and
   `MMPMS_SMS_DLT_ENTITY_ID`; the API key and token are the Exotel ones. Each SMS carries its
   template's DLT ID, and asks Exotel to report delivery to
   `https://<api host>/webhooks/sms?token=<MMPMS_SMS_WEBHOOK_SECRET>` (Exotel doesn't sign
   reports, so the token is the check). Sign-in codes are sent at high priority.
5. Before go-live, send one of each template to a test phone and check the PMS timeline:
   - the text arrives exactly as registered (a mismatch shows as `FAILED_DLT_TEMPLATE`);
   - which statuses Exotel reports. The PMS reads `delivered` as delivered and treats `failed`,
     `failed-dnd` and `expired` as failures (a reminder that fails puts the patient on the call
     list). It leaves `sent` as sent, because Exotel's documentation doesn't say whether that means
     delivered. If the account only ever reports `sent`, SMS delivery rates in Reports will read
     low; tell the developers and they can map `sent` to delivered.
   To use another gateway instead, write its adapter beside `providers/exotel_sms.py` (send,
   delivery-report check and parsing) and choose it in `providers/factory.py`.

## Exotel (calls)

Settings: `MMPMS_TELEPHONY_PROVIDER=exotel`, `MMPMS_EXOTEL_SID`, `MMPMS_EXOTEL_SUBDOMAIN`
(`api.in.exotel.com` for the Mumbai cluster), `MMPMS_EXOTEL_USERS_HOST` (`ccm-api.in.exotel.com`
for Mumbai; Exotel's Users API, used to switch agents on and off), `MMPMS_EXOTEL_CALLER_ID` (the ExoPhone),
`MMPMS_EXOTEL_REMINDER_FLOW_URL`, `MMPMS_RECORDING_URL_PREFIXES`; secrets `MMPMS_EXOTEL_API_KEY`
and `MMPMS_EXOTEL_API_TOKEN`. Every webhook URL below ends with
`?token=<MMPMS_TELEPHONY_WEBHOOK_TOKEN>` (it's in the `<name>/app` secret).

**Inbound flow** (the hospital number):
1. Greeting that announces the emergency option first.
2. Key 9, from any menu, connects straight to the emergency department line. This is configured in
   Exotel and never depends on our servers.
3. Passthru → `https://<api host>/webhooks/telephony/incoming`. Make **both** branches continue the
   call, so an outage on our side can't stop a patient getting through.
4. Language and department menu, then Connect to the agents' group (record the call). In the
   Connect applet's **Create popup** box, enter `https://<api host>/webhooks/telephony/agent`.
   Exotel calls it for each agent it rings (`EventType` Dial, Ringing, Answered, Terminal, with the
   agent's number in `DialWhomNumber`): Answered drives the screen pop; Terminal puts the agent
   who took the call into wrap-up. An agent counts as having missed a call, and is set to away,
   only when their phone rang for the applet's full ring time (Dial to Terminal) without being
   answered: a shorter ring ended because a colleague answered or the caller hung up. Set
   `MMPMS_AGENT_RING_SECONDS` to the applet's ring time per agent (default 20). **Ask Exotel
   support to enable Answered and Terminal events for the account**: without Answered there is no
   screen pop (the agent who talked is still found from the Passthru below, for wrap-up).
5. Passthru straight after the Connect applet → `/webhooks/telephony/completed` (sends
   `DialCallStatus`, `DialCallDuration` and `RecordingUrl`). A Passthru after Connect runs when the
   conversation has ended, so it can't drive the screen pop.

**Reminder flow** (outbound; its URL goes in `MMPMS_EXOTEL_REMINDER_FLOW_URL`):
1. Greeting with dynamic text from `https://<api host>/webhooks/telephony/script` (we return the
   words in the patient's language: hospital, date and time only).
2. Gather one digit → Passthru `/webhooks/telephony/keypress?step=menu`.
3. If 2: connect to the agents' group, with the same **Create popup** URL as the inbound flow
   (so they get a screen pop).
4. If 3: say "Press 3 again to cancel", gather → Passthru `/webhooks/telephony/keypress?step=confirm_cancel`.
5. Status callback (set by us when placing the call, as JSON; Exotel's default multipart is
   refused with a logged error) reports no-answer and busy: we retry once after 30 minutes, then
   send an SMS.

**Agents:** create each agent in Exotel as a user with their desk or mobile number as a verified
phone device, then in PMS Staff → Edit set the same number and their **Exotel user ID** (shown in
Exotel's user list, or returned by the Users API). When an agent goes available in the PMS, the
worker switches that phone on in Exotel (and their other phones off, since Exotel allows one on);
away, offline or on a call switches it off. The Connect applet only rings phones that are on, so
don't switch agents in the Exotel dashboard. SIP softphones can't be switched through Exotel's
API; give agents a phone-number device. If a softphone is left on, the worker logs
`EXOTEL_SOFTPHONE_ON` and can't switch the agent on until it is switched off in Exotel. Changing an
agent's number or Exotel user ID in Staff updates Exotel at once (the old user is switched off). A
failed switch is retried by the queue and logged.

**Recordings:** set Exotel's recording retention to its minimum; the platform copies each
recording into encrypted S3 straight after the call. Exotel has no per-call delete API.

**Network:** once Exotel confirms the IP ranges its webhooks come from, set
`telephony_webhook_cidrs` in Terraform so the WAF blocks those paths from anywhere else.

The parameter names in `providers/telephony.py` follow Exotel's documentation for Passthru, the
Connect popup, status callbacks and the Users API. Run a test call through each path before
go-live: an inbound call answered by an agent (screen pop, then wrap-up), one nobody answers, a
click-to-call, a reminder call where the patient presses 1, 2 and 3, and an agent going available
and away (check the phone's status in Exotel).

## Staff sign-in (Cognito)

Create staff from the PMS (Staff → Add staff member). Cognito emails a temporary password; the
first sign-in sets a password and an authenticator app. To switch to the hospital's own Microsoft
or Google accounts, add it as an identity provider in the Cognito user pool.
