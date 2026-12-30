"""Bind explicitly supported server commands to the original Sortware ribbon.

The shared ribbon registry owns icons, labels, size and grouping; no local
settings or local command callback is loaded for a server session.
"""
from ui.ribbon import _default_config

# Old controller command names are internal; the visible ribbon uses the
# exact original action keys from the shared registry.
ALIASES = {
    "artikel.neu": "products.neu",
    "artikel.speichern": "products.save",
    "lieferant.neu": "suppliers.neu",
    "firma.speichern": "company.save",
    "artikel.refresh": "shared.refresh",
    "lieferant.refresh": "shared.refresh",
    "wws.bestand_refresh": "shared.refresh",
}

# These operations already exist in the server UI and must not disappear
# until their original native interaction path has the same capability.
EXTRA_GROUPS = {
    "kunden.speichern": "Kunden",
    "suppliers.save": "Lieferanten",
    "auftraege.vorschau": "Ausgabe",
    "auftraege.ausgabe_pruefen": "Ausgabe",
    "auftraege.anlagen": "Verknüpfungen",
    "auftraege.intern_bestaetigen": "Workflow",
    "company.sender_accounts": "Firmenprofile",
    "shared.refresh": "Ansicht",
    "kunden.retry": "Server",
}


def bind_standard_ribbon(server_config, server_actions):
    """Reuse default definitions, bind only known callbacks, preserve server safety."""
    default = _default_config()
    actions = dict(server_actions)
    actions["server.command_unavailable"] = lambda: False
    def server_spec(item):
        """An absent declared guard must not produce an enabled server command."""
        result=dict(item);result["server_guarded"]=True
        enabled=result.get("enabled_key");visible=result.get("sichtbar_key")
        if not callable(actions.get(result["key"])) or (enabled and not callable(actions.get(enabled))) or (visible and not callable(actions.get(visible))):
            result["server_unavailable"]=True
            result["enabled_key"]="server.command_unavailable"
            if visible:result["sichtbar_key"]="server.command_unavailable"
            result.pop("menu_key",None)
        return result
    result = {}
    for page, pilot in server_config.items():
        if page not in default:
            result[page] = [server_spec(item) for item in pilot]
            continue
        by_key = {spec["key"]: spec for spec in pilot}
        consumed = set()
        specs = []
        for original in default[page]:
            spec = dict(original)
            key = spec["key"]
            spec["server_guarded"] = True
            mapped = ALIASES.get(key,key)
            binding = by_key.get(mapped)
            if binding is not None and callable(actions.get(mapped)):
                actions[key] = actions[mapped]
                consumed.add(mapped)
                spec["enabled_key"] = binding.get("enabled_key")
                spec["sichtbar_key"] = binding.get("sichtbar_key")
                spec["checked_key"] = binding.get("checked_key")
                if binding.get("server_test_label"):spec["label"]=binding["server_test_label"]
                spec = server_spec(spec)
            else:
                # Missing command: no callback or live local authority. Let Qt
                # disable the button; hide conditional actions absent a context.
                spec["server_unavailable"] = True
                spec["enabled_key"] = "server.command_unavailable"
                spec.pop("menu_key",None)
                if spec.get("sichtbar_key"):
                    spec["sichtbar_key"] = "server.command_unavailable"
                spec["checked_key"] = None
            specs.append(spec)
        # Keep server-only supported commands (e.g. reconciliation) in the
        # closest original group instead of creating a replacement ribbon.
        for item in pilot:
            if item["key"] in consumed:
                continue
            spec = server_spec(item)
            spec["group"] = EXTRA_GROUPS.get(spec["key"],"Server")
            matching = [i for i, current in enumerate(specs) if current.get("group")==spec["group"]]
            specs.insert(matching[-1]+1 if matching else len(specs),spec)
        result[page] = specs
    return result,actions
