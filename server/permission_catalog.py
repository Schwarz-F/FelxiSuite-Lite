"""Named server authorization gates. Wildcard and module flags remain separate.
Source coverage is checked by tests rather than deriving access from UI labels.
"""

READ_WRITE = (
    "administration", "archive_mail_send", "cash_cart_draft", "cash_lifecycle_rehearsal", "cash_float_profiles",
    "cash_shortcut_profiles", "company_profile", "confirmed_order", "contract_drafts",
    "creditor_invoice_drafts", "inventory", "invoice_issuance_rehearsal", "mail_association",
    "mail_compose_attachment", "mail_compose_drafts", "mail_compose_send", "mail_inbox", "mail_inbox_move",
    "mail_public_pdf", "order_draft", "payment_terms", "personal_master", "resource",
    "sender_accounts", "travel_drafts", "travel_provider_lists", "travel_clarification_private", "travel_clarification_shared",
)
READ_ONLY = ("cash_cart_prepare", "company_users", "dashboard")
WRITE_ONLY = ("archive_mail_draft", "confirmation_archive")
PERMISSION_CATALOG = tuple(sorted({f"{prefix}.{mode}" for prefix in READ_WRITE for mode in ("read", "write")}
    | {f"{prefix}.read" for prefix in READ_ONLY} | {f"{prefix}.write" for prefix in WRITE_ONLY}))
