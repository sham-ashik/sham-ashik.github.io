import json
import unittest
from datetime import datetime,timezone,timedelta
import guard

def prospect(a='person@example.com'):
    return dict(email=a,company='Example',company_checked=True,excluded_business=False,
                source_url='https://example.com/careers',published_address=True,
                hiring_signal_checked=True,international_eligible=True)

def result(a='person@example.com',**overrides):
    return dict(email=a,state='deliverable',accept_all=False,disposable=False,mx_record='mx.example.com',
                no_reply=False,mailbox_full=False,**overrides)

class GuardTests(unittest.TestCase):
    def setUp(self): self.c=guard.db(':memory:')
    def test_prior_address_blocked(self):
        guard.import_sent(self.c,[dict(to=['Person@example.com'],id='gmail-1')])
        self.assertEqual(guard.precheck(self.c,prospect()),'already_contacted')
    def test_other_person_same_company_blocked(self):
        guard.import_sent(self.c,[dict(to=['other@example.com'],id='gmail-1')])
        self.assertEqual(guard.precheck(self.c,prospect()),'company_already_contacted')
    def test_free_mail_is_not_one_company(self):
        guard.import_sent(self.c,[dict(to=['other@gmail.com'],id='gmail-1')])
        self.assertIsNone(guard.precheck(self.c,prospect('person@gmail.com')))
    def test_bounce_precedes_duplicate_and_delay_cannot_clear_failure(self):
        guard.import_bounces(self.c,[dict(id='1',snippet='Your message to person@example.com has been blocked.')])
        guard.import_bounces(self.c,[dict(id='2',snippet='Delivery incomplete. Temporary problem delivering your message to person@example.com. Gmail will retry.')])
        self.assertEqual(guard.precheck(self.c,prospect()),'delivery_suppressed')
        self.assertEqual(self.c.execute('SELECT kind FROM suppression').fetchone()[0],'delivery_failure')
    def test_ambiguous_notice_not_guessed(self):
        self.assertEqual(guard.import_bounces(self.c,[dict(id='ambiguous',snippet='Group sales does not exist')]),['ambiguous'])
    def test_missing_company_or_hiring_evidence_blocked(self):
        for key in ['company_checked','hiring_signal_checked','published_address','international_eligible']:
            p=prospect();p[key]=False
            self.assertIsNotNone(guard.precheck(self.c,p))
    def test_unsafe_states_and_unknown_flags_blocked(self):
        for state in ['unknown','risky','undeliverable',None]:
            r=result();r['state']=state
            self.assertNotEqual(guard.provider_decision('person@example.com',r),'eligible_for_review')
        for field in ['accept_all','disposable','no_reply','mailbox_full']:
            for flag in [True,None]:
                r=result();r[field]=flag
                self.assertNotEqual(guard.provider_decision('person@example.com',r),'eligible_for_review')
    def test_mismatch_blocked(self):
        self.assertEqual(guard.provider_decision('person@example.com',result('wrong@example.com')),'verification_address_mismatch')
    def test_provider_outage_fails_closed(self):
        r=guard.evaluate(self.c,prospect(),lambda c,a:({'email':a,'state':'unknown'},guard.stamp()),lambda a:'mx_present')
        self.assertEqual(r['decision'],'verification_unknown')
    def test_safe_path_and_reservation_prevents_repeat(self):
        p=prospect();self.c.execute('INSERT INTO verification VALUES (?,?,?)',(p['email'],json.dumps(result()),guard.stamp()));self.c.commit()
        self.assertEqual(guard.reserve(self.c,p),'reserved')
        self.assertEqual(guard.reserve(self.c,p),'reserved_or_sent')
        self.assertEqual(guard.precheck(self.c,prospect('second@example.com')),'company_reserved_or_sent')
        guard.record_sent(self.c,p['email'],'gmail-real-id')
        self.assertEqual(guard.precheck(self.c,p),'already_contacted')
    def test_no_reservation_without_fresh_provider_verdict(self):
        self.assertEqual(guard.reserve(self.c,prospect()),'fresh_verification_required')
        old=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
        self.c.execute('INSERT INTO verification VALUES (?,?,?)',('person@example.com',json.dumps(result()),old));self.c.commit()
        self.assertEqual(guard.reserve(self.c,prospect()),'verification_expired')
    def test_pilot_stops_at_first_failure(self):
        guard.import_bounces(self.c,[dict(id='1',snippet='Your message to person@example.com has been blocked.')])
        self.assertEqual(guard.pause_reason(self.c,['person@example.com','other@example.org']),'pilot_failure_pause')
    def test_inconclusive_dns_requires_provider_mx(self):
        def no_mx(c,a):
            r=result();r.pop('mx_record');return r,guard.stamp()
        self.assertEqual(guard.evaluate(self.c,prospect(),no_mx,lambda a:'dns_unknown')['decision'],'provider_mx_evidence_required')
    def test_provider_can_resolve_inconclusive_local_dns(self):
        def checked(c,a): return dict(result(),mx_record='mx.example.com'),guard.stamp()
        self.assertEqual(guard.evaluate(self.c,prospect(),checked,lambda a:'dns_unknown')['decision'],'eligible_for_review')
    def test_inquiry_does_not_claim_location_eligibility(self):
        p=prospect();p['international_eligible']=False
        self.assertEqual(guard.precheck(self.c,p),'location_eligibility_required')
        p['outreach_type']='eligibility_enquiry'
        self.assertIsNone(guard.precheck(self.c,p))

if __name__=='__main__':unittest.main()
