# Outreach verification gate

Preflight for an international paid-media outreach test. This command does **not** send mail or schedule tasks. It holds incomplete, duplicated, risky or unverified prospects.

## Run

Use Python 3.11+ and install `python -m pip install -r requirements.txt`. Keep real contact data and the SQLite database outside the repository. Provide an Emailable production key through `EMAILABLE_API_KEY` in a private process environment; never put credentials in a command argument, commit, workflow input or log.

`python guard.py --db /private/outreach.sqlite --history /private/mail-history.json --queue /private/queue.json --output /private/review.csv`

The history JSON has `sent` and `bounces` lists containing Gmail metadata. Full DSN bodies can be supplied in `body`; snippets alone can omit recipients. Unresolved notices must be reviewed rather than assigned to guessed addresses. Export Gmail sent history and delivery notices through the connected Gmail tool before each batch; this script does not fetch Gmail itself.

The queue schema appears in `example-queue.json`. Evidence booleans are human research decisions, not properties inferred from a domain or a careers page. Check the actual business, exclude adult/OnlyFans businesses, verify paid-media scope, review hiring or service-fit evidence, and record the public address source. No guessed addresses. A role application requires verified international eligibility. An `eligibility_enquiry` may instead explicitly ask about international contractor work; its message must not claim an unconfirmed vacancy, willingness to hire overseas or candidate qualification.

The gate uses open-source **email-validator** with **dnspython** for syntax/DNS prechecks, then Emailable SMTP and accept-all checks. DNS success is not mailbox verification. If local DNS is inconclusive, the live provider must also return MX evidence. Only `deliverable` plus explicit safe flags proceeds to review; risky, unknown, catch-all and missing flags are held. Results expire after 24 hours. Role inboxes are allowed only when actually published and appropriate for the purpose.

Before sending via the Gmail connector, call `reserve(connection, prospect)`. Require `reserved`, then send once with the selected CV and portfolio. Record Gmail's returned message ID using `record_sent`. Ambiguous send attempts remain reserved for reconciliation; do not retry automatically. Re-import bounces after the first five sends and again after delayed notices. `pause_reason` pauses a <=10-recipient pilot at its first permanent failure and implements the user's >20% overall stop rule. Pause decisions must be checked by the caller before sending the next message.

Track A/B messages at company level: 25 conventional role enquiries versus 25 scoped paid-pilot/agency-overflow offers, matched on market and sector. Proposed allocation: Ireland 15, US 15, UAE 10, NZ 5, India 5. Start with 5–10 recipients. Compare qualified human replies and calls after 7–10 days, not auto-replies or opens. Record fees and terms only after agreement; no free campaign management or guaranteed returns.

## Validation and limitations

`python -m unittest -v`

Tests cover suppression, company deduplication, provider outages, catch-all rejection, expired results, send reservation and first-failure pilot stops. Fixtures are synthetic and are not live mailbox-verification results. Emailable verification cannot guarantee zero bounces or inbox placement. This is an implemented gate and connector handoff, not an active end-to-end automation. Existing paused n8n/MAXER schedules remain paused.

Official references: https://emailable.com/docs/api/emails/ and https://github.com/JoshData/python-email-validator . No real contact list, CV, private mail content or credentials belongs in this public code branch.
