# M52.S01.T006 authorization route inventory

Routes (path, method sets): 4223
Methods total: 4225

## Tiers
- body_check: 249
- helper_check: 133
- login_only: 191
- permission_dep: 3420
- public: 166
- realm: 64

## Flags (candidates, each manually reviewed; see authz_review.md)
- company_scope_not_visible_in_handler: 246
- export_without_export_permission: 57
- helper_level_check_only: 382
- impersonation: 6
- login_only_unchecked: 191
- mobile_field: 99
- mutating_view_only: 16
- mutating_view_only_checked_in_body: 72
- signed_callback: 21
