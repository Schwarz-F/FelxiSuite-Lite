"""Qt-freie Breitenberechnung für immer erreichbare Ribbon-Register.

Die Tab-Namen/Identitäten werden nicht verändert; nur die sichtbaren
Beschriftungen werden im GUI bei Platzmangel mit Ellipse verkürzt.
"""
from __future__ import annotations


def tab_breiten(natuerlich, platz, minimum=34):
    """Verteile verfügbare logische Pixel ohne Überlauf.

    Kleine Register erhalten zuerst ihre natürliche Breite; breite
    Register teilen sich den Rest. Auch bei extrem schmalen Fenstern
    bleibt jedes Tab anklickbar (notfalls 12 px).
    """
    breite = [max(12, int(w)) for w in natuerlich]
    if not breite:
        return []
    platz = max(0, int(platz))
    if sum(breite) <= platz:
        return breite
    if platz < 12 * len(breite):
        return [max(0, platz // len(breite))] * len(breite)
    min_w = min(int(minimum), platz // len(breite))
    result = [min_w] * len(breite)
    rest = platz - len(breite) * min_w
    offenen = {i for i, w in enumerate(breite) if w > result[i]}
    while rest and offenen:
        # Gleichverteilung der verbleibenden Breite: verhindert, dass
        # ein einziges sehr langes Register alle anderen verschluckt.
        anteil = max(1, rest // len(offenen))
        wurde_verteilt = 0
        for i in sorted(offenen):
            mehr = min(rest - wurde_verteilt, anteil, breite[i] - result[i])
            if mehr > 0:
                result[i] += mehr
                wurde_verteilt += mehr
        if not wurde_verteilt:
            break
        rest -= wurde_verteilt
        offenen = {i for i in offenen if result[i] < breite[i]}
    return result
