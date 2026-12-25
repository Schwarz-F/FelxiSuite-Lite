"""One workspace-shell factory for local and server operation."""
def create_workspace_shell(mode, *, presentation_preferences=None, persist_presentation=True):
    if mode in ("ribbon", "frameless"):
        from ui.ribbon import RibbonShell
        return RibbonShell(presentation_preferences=presentation_preferences,
                           persist_presentation=persist_presentation)
    if mode=="browser":
        from ui.browser_shell import BrowserShell
        return BrowserShell()
    from ui.shell import SidebarShell
    return SidebarShell()
