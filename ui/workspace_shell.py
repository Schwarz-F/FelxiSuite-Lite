"""One workspace-shell factory for local and server operation."""
def normalize_workspace_mode(mode):
    """Historische, entfernte Oberflächen auf unterstützte Navigation abbilden."""
    return "ribbon" if mode in ("ribbon", "frameless") else "sidebar"


def create_workspace_shell(mode, *, presentation_preferences=None, persist_presentation=True):
    if normalize_workspace_mode(mode) == "ribbon":
        from ui.ribbon import RibbonShell
        return RibbonShell(presentation_preferences=presentation_preferences,
                           persist_presentation=persist_presentation)
    from ui.shell import SidebarShell
    return SidebarShell(persist_presentation=persist_presentation)
