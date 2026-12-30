"""Bounded one-shot renderer; receives only an authorized snapshot on stdin."""
import json
import sys

MAX_REQUEST = 2*1024*1024


def main():
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(15,15))
        # Headless PDF generation, not an unrestricted design execution environment.
        resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
    try:
        raw=sys.stdin.buffer.read(MAX_REQUEST+1)
        if len(raw)>MAX_REQUEST:raise ValueError
        request=json.loads(raw)
        if type(request) is not dict:raise ValueError
        if set(request)=={"data","resolved"}:
            from server.design_render import render_followup
            pdf=render_followup(request["data"],request["resolved"])
        elif set(request)=={"data","resolved","linked_invoice_draft"} and request["linked_invoice_draft"] is True:
            from server.design_render import render_followup
            if request["data"].get("status")!="travel_contract_invoice_draft":raise ValueError
            pdf=render_followup(request["data"],request["resolved"])
        elif set(request)=={"data","resolved","creditor_draft"} and request["creditor_draft"] is True:
            from server.creditor_preview_render import render_creditor_preview
            pdf=render_creditor_preview(request["data"],request["resolved"])
        elif set(request)=={"data","resolved","travel_draft"} and request["travel_draft"] is True:
            from server.travel_preview_render import render_travel_preview
            pdf=render_travel_preview(request["data"],request["resolved"])
        elif set(request)=={"data","resolved","contract_draft"} and request["contract_draft"] is True:
            from server.contract_preview_render import render_contract_preview
            pdf=render_contract_preview(request["data"],request["resolved"])
        elif set(request)=={"data","resolved","confirmation_number"}:
            from server.design_render import render_confirmation_candidate
            pdf=render_confirmation_candidate(request["data"],request["resolved"],request["confirmation_number"])
        elif set(request)=={"data","resolved","invoice_candidate_number"}:
            from server.design_render import render_invoice_archive_candidate
            pdf=render_invoice_archive_candidate(request["data"],request["resolved"],request["invoice_candidate_number"])
        else:raise ValueError
        sys.stdout.buffer.write(pdf)
    except Exception:
        # No raw user text, layout, paths or stack traces across the API boundary.
        return 2
    return 0

if __name__=="__main__":
    sys.exit(main())
