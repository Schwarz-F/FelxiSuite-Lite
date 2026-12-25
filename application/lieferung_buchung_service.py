"""Bestand, Lagerjournal und Lieferscheinregister in einem Commit."""
from core import storage
from application.lagerbewegung_service import LagerbewegungService
from application.beleg_batch_service import BelegBatch


def lieferschein_buchen(items,ort_id,wawi,*,belege=None,record=None,quelle=None,batch=None):
    def lager_register():
        from warenwirtschaft import load_lieferscheine,save_lieferscheine
        liste=load_lieferscheine()
        if any(r.get("nummer")==wawi["nummer"] for r in liste):raise ValueError("Lieferschein bereits gebucht")
        LagerbewegungService()._positionen_buchen(items,ort_id,typ="Lieferschein",
            info=f"{wawi['nummer']} an {(wawi.get('empfaenger') or {}).get('name','')}",benutzer="System")
        save_lieferscheine([*liste,wawi])
    if record is None:
        with storage.transaction():lager_register()
    else:
        if belege is None:raise ValueError("Belegbestand fehlt")
        batch=batch or BelegBatch(belege)
        batch.hinzufuegen(record)
        if quelle is not None:
            nr=quelle.get("rechnungsnummer")
            if sum(r.get("typ")=="Bestellung" and r.get("rechnungsnummer")==nr for r in belege)==1:
                batch.verlauf(nr,f"Lieferung angelegt: Lieferschein {wawi['nummer']}")
        batch.commit(vor_commit=lager_register,pruefe_bestand=True)
