"""Use Sortware's multi-resolution ICO for the actual native application window."""
import sys
from pathlib import Path


def set_taskbar_icon(window, designer=False):
    if sys.platform!='win32':return
    from integrations.reportlab_designer.vendor.desktop import icons
    # The isolated designer has its own interpreter. In the host interpreter
    # these helpers must answer WM_GETICON with the Sortware icon instead.
    if designer:
        icons.SYMBOLDATEI=Path(icons.__file__).with_name('app.ico')
    else:
        icons.SYMBOLDATEI=Path(__file__).resolve().parents[1]/'assets'/'icon.ico'
    from PySide6.QtGui import QIcon
    window.setWindowIcon(QIcon(str(icons.SYMBOLDATEI)))
    hwnd=int(window.winId())
    icons.klassensymbol_setzen(hwnd)
    icons.symbolantwort_setzen(hwnd)

    if designer:
        # A per-window identity keeps the editor separate from Sortware's group.
        try:
            from win32com.propsys import propsys,pscon
            store=propsys.SHGetPropertyStoreForWindow(hwnd,propsys.IID_IPropertyStore)
            store.SetValue(pscon.PKEY_AppUserModel_ID,propsys.PROPVARIANTType('Sortware.DocumentEditor'))
            store.Commit()
        except ImportError:
            pass  # Native ICO is still installed without the optional pywin32.
