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
        elif set(request)=={"data","resolved","confirmation_number"}:
            from server.design_render import render_confirmation_candidate
            pdf=render_confirmation_candidate(request["data"],request["resolved"],request["confirmation_number"])
        else:raise ValueError
        sys.stdout.buffer.write(pdf)
    except Exception:
        # No raw user text, layout, paths or stack traces across the API boundary.
        return 2
    return 0

if __name__=="__main__":
    sys.exit(main())
