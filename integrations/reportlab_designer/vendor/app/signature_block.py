"""Expand editable blank signature fields into ordinary ReportLab flow elements."""
from html import escape

from .spec import Node, as_bool, parse_number


def signature_parts(node: Node) -> list[Node]:
    props = node.props
    count = int(max(1, min(4, parse_number(props.get("fieldCount"), 2) or 2)))
    height = max(15, min(85, parse_number(props.get("fieldHeight"), 32) or 32))
    gap = max(0, min(36, parse_number(props.get("gap"), 24) or 0))
    in_rows = props.get("layout") == "rows"
    defaults = ("Auftraggeber", "Auftragnehmer", "Weitere Unterschrift", "Weitere Unterschrift")

    def literal(value):
        return escape(str(value or "").strip()[:160]).replace("{", "&#123;").replace("}", "&#125;")

    labels = [literal(props.get(f"label{i + 1}", defaults[i])) for i in range(count)]
    datum = literal(props.get("dateLabel", "Ort, Datum")) if as_bool(props.get("showDate"), False) else ""
    if datum:
        labels = [(label + "<br/>" if label else "") + datum for label in labels]
    data, widths, heights, lines = [], [], [], []

    if in_rows:
        widths = [None]
        for i, label in enumerate(labels):
            if i and gap:
                data.append([""]); heights.append(gap)
            lines.append((len(data), 0))
            data.extend([[""], [label]]); heights.extend([height, None])
    else:
        captions = []
        for i, label in enumerate(labels):
            if i:
                widths.append(gap)
                captions.append("")
            lines.append((0, len(widths)))
            widths.append(None); captions.append(label)
        data = [[""] * len(widths), captions]
        heights = [height, None]

    commands = [{"command": "LINEBELOW", "start": [row, col], "end": [row, col],
                 "values": [0.6, "#8193A1"]} for row, col in lines]
    commands.extend({"command": "LEFTPADDING" if left else "RIGHTPADDING", "start": [0, 0],
                     "end": [-1, -1], "values": [0]} for left in (True, False))
    parts = []
    title = literal(props.get("title", "Unterschriften"))
    if title:
        parts.append(Node(id=node.id + "-title", type="paragraph", props={
            "text": title, "style": str(props.get("style") or "Heading2"), "keepWithNext": True,
        }))
    parts.append(Node(id=node.id + "-fields", type="table", props={
        "data": data, "colWidths": widths, "rowHeights": heights, "commands": commands,
        "cellStyle": str(props.get("cellStyle") or "Normal"), "borders": "none",
        "headerRow": False, "spaceBefore": 0, "spaceAfter": 5,
    }))
    return parts
