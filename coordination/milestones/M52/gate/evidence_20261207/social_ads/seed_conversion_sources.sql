-- synthetic POVU won deals with consented e-mails: the conversion-upload cells need eligible sources (won deal updated in the last 7 days)
insert into crm_records (id, record_type, lead_code, opportunity_code, company_name, contact_person_name, contact_email, status, expected_revenue, currency, company_id)
values (gen_random_uuid(), 'OPPORTUNITY', 'M52-CONV-L1', 'M52-CONV-O1', 'POVU Audience a1', 'POVU Audience a1', 'povu-aud-a1@povu-demo.example.com', 'WON', 1200, 'KES', '0d3167f7-995a-47fd-9edb-a724a0ade8c6'),
       (gen_random_uuid(), 'OPPORTUNITY', 'M52-CONV-L2', 'M52-CONV-O2', 'POVU Audience a2', 'POVU Audience a2', 'povu-aud-a2@povu-demo.example.com', 'WON', 800, 'KES', '0d3167f7-995a-47fd-9edb-a724a0ade8c6')
on conflict do nothing;
