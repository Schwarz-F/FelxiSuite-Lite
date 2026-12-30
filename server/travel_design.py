"""The real native travel plan layout, with bounded safe central design variants."""
from copy import deepcopy
from html import escape,unescape
import re
from pdfs.reisevergleich import reiseplanung_spec

MARKER="_sortware_reiseplanung_template"
CODE="travel_planning"
# Native generated content is read-only in a layout template. Typography and
# local layout presentation may be customized independently of the data.
EDITABLE={"paragraph":{"style","spaceBefore","spaceAfter","keepWithNext"},
          "table":{"cellStyle","spaceBefore","spaceAfter"},
          "spacer":{"height","width"}}
ISSUER_NODE={"id":"reisepreview-issuer","type":"paragraph","props":{"text":"Issuer: {{beleg.bearbeiter}}","style":"travelSmall"},"children":[]}


def _native(record=None):
    spec=reiseplanung_spec(record)
    spec.pop("_sortware_reiseplanung",None)
    spec.pop("_sortwareDocumentBindings",None)
    spec["meta"].pop("keywords",None)
    # Real letterhead comes solely from the exact central output format.
    spec["decorations"]={"all":[],"first":[],"later":[]}
    spec["story"].insert(0,deepcopy(ISSUER_NODE))
    return spec


def baseline():
    spec=_native()
    spec[MARKER]=1
    return spec


def validate_travel_design(spec):
    """No untrusted dynamic rows, static totals, raw table commands or links."""
    from server.portable_design import validate_design,_props,canonical,MAX_BYTES
    if type(spec) is not dict or type(spec.get(MARKER)) is not int or spec[MARKER]!=1:raise ValueError("Invalid native travel layout marker")
    base=baseline()
    if set(spec)!=set(base) or spec.get("decorations")!=base["decorations"]:raise ValueError("Native travel letterhead belongs to output format")
    story=spec.get("story")
    if type(story) is not list or len(story)!=len(base["story"]):raise ValueError("Native travel data layout must stay intact")
    # Standard shared structural and typography validation without allowing
    # dynamic native commands or data into the ordinary portable whitelist.
    stripped=deepcopy(spec);stripped.pop(MARKER);stripped["story"]=[]
    validate_design(stripped,"template")
    for node,original in zip(story,base["story"]):
        if type(node) is not dict or set(node)!=set(original) or any(node[k]!=original[k] for k in ("id","type","children")):raise ValueError("Native travel data blocks must retain order and identity")
        typ=node["type"];props=node["props"];prior=original["props"]
        if type(props) is not dict or {k:v for k,v in props.items() if k not in EDITABLE[typ]}!={k:v for k,v in prior.items() if k not in EDITABLE[typ]}:raise ValueError("Native travel data cannot be replaced by static content")
        editable={k:v for k,v in props.items() if k in EDITABLE[typ]}
        # Validate safe editable keys with the ordinary registry rules.
        _props({"type":typ,"props":editable},"template")
    if len(canonical(spec))>MAX_BYTES:raise ValueError("Native travel layout too large")
    return deepcopy(spec)


def render_spec(template,record,source_links):
    """Use the native data projection, applying only validated layout edits."""
    checked=validate_travel_design(template);base=baseline();current=_native(record)
    current["name"]=checked["name"];current["meta"]=deepcopy(checked["meta"])
    current["build"]=deepcopy(checked["build"]);current["page"]=deepcopy(checked["page"])
    # Native current table widths are calculated from the selected output
    # format; never retain baseline widths from the empty template.
    native_styles=current["styles"]
    current["styles"]={**native_styles,**deepcopy(checked["styles"])}
    def cell_style(markup):
        # The native projection wraps cells in explicit fonts; propagate template
        # typography rather than letting an inline original override the edit.
        font=re.match(r'<font name="([^"]*)" size="([0-9.]+)" color="([^"]*)">',markup)
        if not font:return markup
        for name in ("travelTableHead","travelCell","travelCellBold","travelRight","travelLabel"):
            old=native_styles.get(name)
            if not old or (font[1],float(font[2]),font[3])!=(old["fontName"],float(old["fontSize"]),old["textColor"]):continue
            updated=current["styles"].get(name,old)
            if updated!=old:
                prefix=f'<font name="{updated.get("fontName",old["fontName"])}" size="{updated.get("fontSize",old["fontSize"])}" color="{updated.get("textColor",old["textColor"])}">'
                return prefix+markup[font.end():]
            return markup
        return markup
    overrides={n["id"]:{k:v for k,v in n["props"].items() if k in EDITABLE[n["type"]] and v!=b["props"].get(k)} for n,b in zip(checked["story"],base["story"])}
    for node in current["story"]:
        node["props"].update(overrides.get(node["id"],{}))
        if node["type"]=="table":node["props"]["data"]=[[cell_style(cell) for cell in row] for row in node["props"]["data"]]
        # The local native renderer generates provider hyperlinks. Server
        # drafts intentionally carry only inert, escaped textual source URLs.
        raw=node["props"].get("text")
        if isinstance(raw,str) and "<link" in raw:
            link=re.fullmatch(r'<link href="([^"]*)" color="#1B6848">[^<]*</link>',raw)
            if not link:raise ValueError("Unexpected native travel hyperlink")
            value=unescape(link[1])
            if value not in source_links:raise ValueError("Unverified native travel hyperlink")
            node["props"]["text"]="Quelle: "+escape(value,quote=True).replace("{","&#123;").replace("}","&#125;")
    return current
