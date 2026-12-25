"""Bearbeitbare Startlisten ohne automatische Anbieterwahl."""
STANDARD_ANBIETER = {
    "Hotel": ["Booking.com", "HRS", "Expedia", "Hotels.com", "Accor", "Motel One", "Premier Inn"],
    "Flug": ["Lufthansa", "Eurowings", "SWISS", "Austrian Airlines", "KLM", "Air France",
             "easyJet", "Ryanair", "Condor", "Discover Airlines", "airBaltic"],
    "Mietwagen": ["Sixt", "Europcar", "Hertz", "Avis", "Budget", "Enterprise", "Buchbinder"],
    "Aktivität": ["GetYourGuide", "Viator", "Tiqets", "Musement", "Civitatis"],
    "Transfer": ["Blacklane", "SIXT ride", "Welcome Pickups", "Suntransfers"],
    "Bahn": ["Deutsche Bahn", "ÖBB", "SBB", "SNCF", "Eurostar", "Trenitalia", "Italo", "NS"],
    "Fernbus": ["FlixBus", "RegioJet", "BlaBlaCar Bus"],
    "Fähre": ["DFDS", "Stena Line", "Color Line", "TT-Line", "Scandlines", "Brittany Ferries"],
    "Eintritt / Ticket": ["Tiqets", "GetYourGuide", "Eventim", "Ticketmaster"],
    "Reiseversicherung": ["HanseMerkur", "ERGO Reiseversicherung", "Allianz Travel", "ADAC"],
    "Sonstiges": [],
}


def anbieter_vorschlaege(cfg, art):
    """Liefert eine Kopie der Vorgabe; explizit leere Listen bleiben leer."""
    gruppe = str(art or "").strip().casefold()
    benutzer = (cfg or {}).get("reise_anbieter_vorschlaege")
    if isinstance(benutzer, dict):
        for name, werte in benutzer.items():
            if str(name).strip().casefold() == gruppe and isinstance(werte, (list, tuple)):
                return list(dict.fromkeys(w.strip() for w in werte if isinstance(w, str) and w.strip()))
    return next((list(werte) for name, werte in STANDARD_ANBIETER.items()
                 if name.casefold() == gruppe), [])
