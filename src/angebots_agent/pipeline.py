"""Von der Anfrage zum freigabebereiten Angebot.

Ablauf: Text → Extraktion → Kalkulation → Angebotsdokument → Freigabe → Versand.
Der letzte Schritt ist bewusst der einzige, der nach außen wirkt, und er läuft
nur mit ausdrücklicher Freigabe. Ohne sie endet die Pipeline mit einem fertigen
Dokument und dem Vermerk, dass nichts versendet wurde.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .schema import Anfrage

MWST_SATZ = Decimal("0.19")

#: Nettopreise je Einheit. In einer echten Installation aus der Warenwirtschaft.
PREISLISTE: Dict[str, Dict[str, Any]] = {
    "grundreinigung_qm": {"einheit": "m²", "preis": Decimal("2.40")},
    "unterhaltsreinigung_qm": {"einheit": "m²", "preis": Decimal("1.10")},
    "fensterreinigung_element": {"einheit": "Element", "preis": Decimal("6.90")},
    "treppenhausreinigung_qm": {"einheit": "m²", "preis": Decimal("1.60")},
    "anfahrt": {"einheit": "pauschal", "preis": Decimal("45.00")},
    "material_pauschal": {"einheit": "pauschal", "preis": Decimal("35.00")},
}

#: Aufschläge nach Dringlichkeit. Der Notdienstzuschlag ist der Grund, warum die
#: Einstufung im Schema ein Enum mit klarer Definition ist und kein Freitext:
#: Ein falsch gesetztes 'notdienst' verteuert das Angebot um 45 Prozent.
ZUSCHLAG = {
    "normal": Decimal("0.00"),
    "zeitkritisch": Decimal("0.15"),
    "notdienst": Decimal("0.45"),
}


class PipelineFehler(Exception):
    """Die Pipeline kann nicht sinnvoll weiterlaufen."""


@dataclass
class Ergebnis:
    anfrage: Anfrage
    kalkulation: Optional[Dict[str, Any]]
    dokument: Optional[str]
    versendet: bool = False
    hinweise: List[str] = field(default_factory=list)


def _runde(betrag: Decimal) -> Decimal:
    return betrag.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def kalkuliere(anfrage: Anfrage) -> Dict[str, Any]:
    """Rechnet die extrahierten Positionen durch."""
    if not anfrage.positionen:
        raise PipelineFehler(
            "Keine kalkulierbaren Positionen erkannt. "
            f"Offene Rückfragen: {'; '.join(anfrage.rueckfragen) or 'keine'}"
        )

    zeilen: List[Dict[str, str]] = []
    netto = Decimal("0.00")
    for pos in anfrage.positionen:
        eintrag = PREISLISTE.get(pos.leistung)
        if eintrag is None:
            raise PipelineFehler(
                f"Leistung '{pos.leistung}' steht nicht in der Preisliste. "
                "Schema und Preisliste sind auseinandergelaufen."
            )
        if pos.menge <= 0:
            raise PipelineFehler(
                f"Menge {pos.menge} für '{pos.leistung}' ist nicht plausibel."
            )
        menge = Decimal(str(pos.menge))
        summe = _runde(eintrag["preis"] * menge)
        netto += summe
        zeilen.append({
            "leistung": pos.leistung,
            "menge": str(menge),
            "einheit": eintrag["einheit"],
            "einzelpreis": str(eintrag["preis"]),
            "summe": str(summe),
        })

    netto = _runde(netto)
    satz = ZUSCHLAG.get(anfrage.dringlichkeit, Decimal("0.00"))
    zuschlag = _runde(netto * satz)
    zwischensumme = netto + zuschlag
    mwst = _runde(zwischensumme * MWST_SATZ)

    return {
        "zeilen": zeilen,
        "netto": str(netto),
        "zuschlag_satz": str(satz),
        "zuschlag": str(zuschlag),
        "mwst": str(mwst),
        "brutto": str(zwischensumme + mwst),
    }


def baue_dokument(anfrage: Anfrage, kalkulation: Dict[str, Any]) -> str:
    """Erzeugt den Angebotstext, der dem Kunden vorgelegt wird."""
    zeilen = [
        "ANGEBOT",
        "",
        f"Kunde:  {anfrage.kunde or '— nicht genannt —'}",
        f"Objekt: {anfrage.objekt or '— nicht genannt —'}",
        "",
    ]
    for z in kalkulation["zeilen"]:
        menge_einheit = f"{z['menge']} {z['einheit']}"
        zeilen.append(f"  {menge_einheit:<16} {z['leistung']:<28} {z['summe']:>10} EUR")

    zeilen += ["", f"  {'Netto':<44} {kalkulation['netto']:>10} EUR"]
    if Decimal(kalkulation["zuschlag"]) > 0:
        prozent = int(Decimal(kalkulation["zuschlag_satz"]) * 100)
        label = f"Zuschlag {anfrage.dringlichkeit} ({prozent} %)"
        zeilen.append(f"  {label:<44} {kalkulation['zuschlag']:>10} EUR")
    zeilen += [
        f"  {'zzgl. 19 % MwSt.':<44} {kalkulation['mwst']:>10} EUR",
        f"  {'Brutto':<44} {kalkulation['brutto']:>10} EUR",
    ]

    if anfrage.rueckfragen:
        zeilen += ["", "Vor Auftragserteilung zu klären:"]
        zeilen += [f"  - {f}" for f in anfrage.rueckfragen]

    return "\n".join(zeilen)


def verarbeite(
    text: str,
    extractor: Callable[[str], Anfrage],
    versenden: Optional[Callable[[str], None]] = None,
    freigabe: bool = False,
) -> Ergebnis:
    """Führt die Pipeline aus. Versendet nur bei ``freigabe=True``.

    ``freigabe`` ist ein Pflichtargument mit sicherem Vorgabewert: Wer versenden
    will, muss es hinschreiben. Ein vergessener Parameter kann so keine E-Mail
    auslösen.
    """
    anfrage = extractor(text)
    ergebnis = Ergebnis(anfrage=anfrage, kalkulation=None, dokument=None)

    if anfrage.rueckfragen:
        ergebnis.hinweise.append(
            f"{len(anfrage.rueckfragen)} offene Rückfrage(n) — Angebot ist vorläufig."
        )

    try:
        ergebnis.kalkulation = kalkuliere(anfrage)
    except PipelineFehler as e:
        ergebnis.hinweise.append(f"Nicht kalkulierbar: {e}")
        return ergebnis

    ergebnis.dokument = baue_dokument(anfrage, ergebnis.kalkulation)

    if not freigabe:
        ergebnis.hinweise.append(
            "Nicht versendet — Freigabe fehlt. Dokument prüfen und mit "
            "freigabe=True erneut aufrufen."
        )
        return ergebnis

    if anfrage.rueckfragen:
        ergebnis.hinweise.append(
            "Nicht versendet — trotz Freigabe: offene Rückfragen dürfen nicht "
            "in ein verbindliches Angebot übernommen werden."
        )
        return ergebnis

    if versenden is None:
        raise PipelineFehler("Freigabe erteilt, aber kein Versandkanal übergeben.")

    versenden(ergebnis.dokument)
    ergebnis.versendet = True
    return ergebnis
