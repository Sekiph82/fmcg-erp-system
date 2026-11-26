# M52.S01.T006 authorization route inventory

Routes (path, method sets): 3946
Methods total: 3948

## Tiers
- body_check: 201
- helper_check: 110
- login_only: 174
- permission_dep: 3288
- public: 137
- realm: 36

## Flags (candidates, each manually reviewed; see authz_review.md)
- callback_no_signature_seen: 3
- company_scope_not_visible_in_handler: 226
- export_without_export_permission: 50
- helper_level_check_only: 311
- impersonation: 6
- login_only_unchecked: 174
- mobile_field: 90
- mutating_view_only: 15
- mutating_view_only_checked_in_body: 62
- signed_callback: 11
