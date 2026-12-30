"""Darstellung der echten Lagerpilot-Snapshots im vorhandenen WWS-Widget."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import QTreeWidgetItem


def fill_sites(owner):
    source = owner._server_inventory_source
    combo = owner.bestand_loc
    current = combo.currentData()
    with QSignalBlocker(combo):
        combo.clear()
        combo.addItem("Alle Lagerorte", "all")
        for site in source.sites():
            combo.addItem(site["name"], site["id"])
        combo.setCurrentIndex(max(0, combo.findData(current)))


def _qty(value):
    return format(value, "f").replace(".", ",")


def render_balances(owner):
    source = owner._server_inventory_source
    query = owner.e_search.text().strip().casefold()
    site_id = owner.bestand_loc.currentData() or "all"
    tree = owner.t_bestand
    revisions = {p["id"]:p["revision"] for p in source.products()}
    with QSignalBlocker(tree):
        tree.clear()
        for row in source.balances():
            if site_id != "all" and row["site_id"] != site_id:
                continue
            if query not in (row["product_name"] + " " + row["site_name"]).casefold():
                continue
            title = row["product_name"] + " / " + row["site_name"]
            item = QTreeWidgetItem([title, _qty(row["on_hand"]), _qty(row["reserved"]),
                                    _qty(row["available"]), "", "", "", ""])
            item.setData(0,Qt.UserRole,row["product_id"]);item.setData(0,Qt.UserRole+1,revisions.get(row["product_id"]))
            tree.addTopLevelItem(item)
    from wws.server_inventory_bulk_binding import sync
    sync(owner)
    owner.lbl_wert.setText("Server-Lagerbestand · Lesen")


def render_sites(owner):
    source = owner._server_inventory_source
    query = owner.loc_suche.text().strip().casefold()
    with QSignalBlocker(owner.t_locs):
        owner.t_locs.clear()
        for site in source.sites():
            if query not in site["name"].casefold():
                continue
            item = QTreeWidgetItem([site["name"], "", "Aktiv" if site["active"] else "Inaktiv"])
            item.setData(0, Qt.UserRole, site["id"])
            owner.t_locs.addTopLevelItem(item)
    from wws.server_site_details_binding import clear
    clear(owner)
