"""Preflight job outreach. Verification never sends email; blocked is the default."""
import argparse
import csv
import json
import os
import re
import sqlite3
import urllib.request
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

ADDRESS = re.compile(r'[\w.%+\-]+@[\w.\-]+\.[a-zA-Z]{2,}')
STOPLIST = {'post@creativemill.no', 'hello@simplygood.sg'}
FREE_DOMAINS = {'gmail.com', 'outlook.com', 'yahoo.com', 'hotmail.com'}

def email(value):
    match = ADDRESS.search(value or '')
    return match.group().lower() if match else ''

def stamp():
    return datetime.now(timezone.utc).isoformat()

def db(path):
    c = sqlite3.connect(path, timeout=20)
    c.executescript('''
      CREATE TABLE IF NOT EXISTS sent(email TEXT PRIMARY KEY, domain TEXT, message_id TEXT);
      CREATE TABLE IF NOT EXISTS suppression(email TEXT PRIMARY KEY, kind TEXT, evidence_id TEXT);
      CREATE TABLE IF NOT EXISTS attempts(email TEXT PRIMARY KEY, status TEXT, message_id TEXT, created TEXT);
      CREATE TABLE IF NOT EXISTS verification(email TEXT PRIMARY KEY, result TEXT, checked_at TEXT);
    ''')
    return c

def import_sent(c, records):
    for row in records:
        recipients = row.get('to', [])
        if isinstance(recipients, str): recipients = [recipients]
        for recipient in recipients:
            a = email(recipient)
            if a:
                c.execute('INSERT OR IGNORE INTO sent VALUES (?,?,?)',
                          (a, a.split('@')[-1], row.get('id', '')))
    c.commit()

def import_bounces(c, records):
    unresolved = []
    for row in records:
        text = row.get('snippet', '') + '\n' + row.get('body', '')
        # Avoid the sender's mailbox or a postmaster address in the notification.
        patterns = [r'(?:message to|delivered to|delivering your message to)\s*<?([\w.%+\-]+@[\w.\-]+)',
                    r'(?:Final-Recipient|Original-Recipient):\s*rfc822;\s*([^\s<>]+)']
        addresses = {email(a) for p in patterns for a in re.findall(p, text, re.I)} - {''}
        if not addresses:
            unresolved.append(row.get('id'))
        delayed = bool(re.search('Delivery incomplete|temporary problem|will retry', text, re.I))
        kind = 'temporary_hold' if delayed else 'delivery_failure'
        for a in addresses:
            # A later delay must never downgrade a previous permanent failure.
            c.execute('''INSERT INTO suppression VALUES (?,?,?) ON CONFLICT(email) DO UPDATE SET
                       kind=CASE WHEN suppression.kind='delivery_failure' THEN suppression.kind ELSE excluded.kind END,
                       evidence_id=excluded.evidence_id''', (a, kind, row.get('id', '')))
    c.commit()
    return unresolved

def precheck(c, prospect):
    a = email(prospect.get('email'))
    if not a or a != prospect.get('email', '').strip().lower(): return 'invalid_address'
    if a in STOPLIST: return 'stoplist'
    if c.execute('SELECT 1 FROM suppression WHERE email=?', (a,)).fetchone(): return 'delivery_suppressed'
    if c.execute('SELECT 1 FROM sent WHERE email=?', (a,)).fetchone(): return 'already_contacted'
    if c.execute('SELECT 1 FROM attempts WHERE email=?', (a,)).fetchone(): return 'reserved_or_sent'
    domain = a.split('@')[-1]
    # For free-mail recipients, domain equality does not identify a company.
    if domain not in FREE_DOMAINS and c.execute('SELECT 1 FROM sent WHERE domain=?', (domain,)).fetchone():
        return 'company_already_contacted'
    if domain not in FREE_DOMAINS and c.execute('SELECT 1 FROM attempts WHERE substr(email,instr(email,\'@\')+1)=?', (domain,)).fetchone():
        return 'company_reserved_or_sent'
    if prospect.get('company_checked') is not True: return 'company_review_required'
    if prospect.get('excluded_business') is not False: return 'business_scope_review_required'
    source = urlparse(prospect.get('source_url', ''))
    if source.scheme != 'https' or not source.hostname: return 'published_source_required'
    if prospect.get('published_address') is not True: return 'published_address_required'
    if prospect.get('hiring_signal_checked') is not True: return 'hiring_signal_required'
    # A cold eligibility enquiry must explicitly ask about overseas work rather
    # than claim an unconfirmed location fit or an open vacancy.
    if prospect.get('international_eligible') is not True and prospect.get('outreach_type') != 'eligibility_enquiry':
        return 'location_eligibility_required'
    return None

def dns_check(a):
    try:
        from email_validator import validate_email
        result = validate_email(a, check_deliverability=True, timeout=5)
        # The library may return an inconclusive timeout without raising.
        return 'mx_present' if getattr(result, 'mx', None) else 'dns_unknown'
    except ImportError:
        return 'dependency_missing'
    except Exception:
        return 'dns_invalid_or_unknown'

def verify(c, a):
    cached = c.execute('SELECT result,checked_at FROM verification WHERE email=?', (a,)).fetchone()
    if cached:
        when = datetime.fromisoformat(cached[1])
        if datetime.now(timezone.utc)-when < timedelta(hours=24): return json.loads(cached[0]), cached[1]
    key = os.environ.get('EMAILABLE_API_KEY')
    if not key: return {'email': a, 'state': 'unknown', 'reason': 'credential_unavailable'}, stamp()
    # Official API supports a GET JSON body. Secrets never enter the URL or logs.
    body = json.dumps(dict(email=a, api_key=key, smtp=True, accept_all=True, timeout=10)).encode()
    req = urllib.request.Request('https://api.emailable.com/v1/verify', data=body,
                                 headers={'Content-Type':'application/json'}, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            if response.status != 200: raise ValueError('Incomplete verification')
            result = json.load(response)
    except Exception:
        return {'email': a, 'state': 'unknown', 'reason': 'provider_error'}, stamp()
    # Retain only operational flags, never the full provider payload or key.
    allowed = ('email','state','reason','score','accept_all','disposable','no_reply','mailbox_full','mx_record')
    result = {k:result.get(k) for k in allowed}
    when = stamp()
    c.execute('INSERT OR REPLACE INTO verification VALUES (?,?,?)', (a,json.dumps(result),when));c.commit()
    return result, when

def provider_decision(a, result):
    if email(result.get('email')) != a: return 'verification_address_mismatch'
    if result.get('state') != 'deliverable': return 'verification_' + str(result.get('state', 'unknown'))
    for flag in ('accept_all','disposable','no_reply','mailbox_full'):
        if result.get(flag) is not False: return flag + '_unsafe_or_unknown'
    if not result.get('mx_record'): return 'provider_mx_evidence_required'
    return 'eligible_for_review'

def evaluate(c, prospect, verifier=verify, resolver=dns_check):
    reason = precheck(c, prospect)
    when = ''; state = ''
    if not reason:
        reason = resolver(prospect['email'])
        if reason in ('mx_present','dns_unknown'):
            local_dns_unknown = reason == 'dns_unknown'
            result, when = verifier(c, prospect['email'])
            state = result.get('state','unknown')
            reason = provider_decision(prospect['email'], result)
            if reason == 'eligible_for_review' and local_dns_unknown and not result.get('mx_record'):
                reason = 'provider_mx_evidence_required'
    return dict(email=prospect.get('email',''), company=prospect.get('company',''),
                market=prospect.get('market',''), arm=prospect.get('arm',''),
                decision=reason, verification_state=state, checked_at=when)

def reserve(c, prospect):
    # Recheck all gates immediately before the caller invokes Gmail.
    c.execute('BEGIN IMMEDIATE')
    reason = precheck(c, prospect)
    cached = c.execute('SELECT result,checked_at FROM verification WHERE email=?', (prospect['email'],)).fetchone()
    if not reason:
        if not cached: reason = 'fresh_verification_required'
        elif datetime.now(timezone.utc)-datetime.fromisoformat(cached[1]) > timedelta(hours=24): reason = 'verification_expired'
        else: reason = provider_decision(prospect['email'],json.loads(cached[0]))
    if reason != 'eligible_for_review':
        c.rollback();return reason
    c.execute('INSERT INTO attempts VALUES (?,?,?,?)',(prospect['email'],'reserved','',stamp()));c.commit()
    return 'reserved'

def record_sent(c, a, message_id):
    if not message_id: raise ValueError('Gmail message ID required; ambiguous attempts remain held')
    c.execute('UPDATE attempts SET status=?,message_id=? WHERE email=?',('sent',message_id,a))
    c.execute('INSERT OR IGNORE INTO sent VALUES (?,?,?)',(a,a.split('@')[-1],message_id));c.commit()

def pause_reason(c, sent_addresses):
    recipients = set(sent_addresses)
    if not recipients: return None
    failed = sum(bool(c.execute("SELECT 1 FROM suppression WHERE email=? AND kind='delivery_failure'",(a,)).fetchone()) for a in recipients)
    # Pilot is deliberately stricter than the user's overall >20% stop rule.
    if failed >= 1 and len(recipients) <= 10: return 'pilot_failure_pause'
    if failed / len(recipients) > .20: return 'bounce_threshold_pause'
    return None

def main():
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);p.add_argument('--history');p.add_argument('--queue',required=True);p.add_argument('--output',required=True)
    args=p.parse_args();c=db(args.db)
    if args.history:
        h=json.load(open(args.history));import_sent(c,h.get('sent',[]));unresolved=import_bounces(c,h.get('bounces',[]))
    else: unresolved=[]
    queue=json.load(open(args.queue));results=[evaluate(c,x) for x in queue]
    with open(args.output,'w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(results[0]) if results else ['email','decision']);w.writeheader();w.writerows(results)
    print(json.dumps({'checked':len(results),'eligible':sum(x['decision']=='eligible_for_review' for x in results),
                      'sent_by_this_command':0,'unresolved_delivery_notices':len(unresolved)}))

if __name__=='__main__': main()
