#!/usr/bin/env python3
"""Eval-Lauf über den Goldstandard in ``faelle.json``.

Warum überhaupt Evals: Eine Extraktion, die man nur anschaut, ist nicht geprüft.
Sobald am Prompt, am Schema oder am Modell etwas geändert wird, braucht es eine
Zahl, die sagt, ob es besser oder schlechter geworden ist — und einen Schwellwert,
unter dem der Lauf fehlschlägt statt durchzuwinken.

Bewertet wird feldweise statt als Alles-oder-nichts: Ein Fall, bei dem eine von
drei Positionen fehlt, ist etwas anderes als einer, der komplett danebenliegt.

Offline (Vorgabe):  python evals/run.py
Gegen die API:      python evals/run.py --live
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from angebots_agent.schema import Anfrage  # noqa: E402

#: Unter diesem Gesamtwert schlägt der Lauf fehl. Bewusst nicht 1.0 — ein
#: Schwellwert, den nur ein perfekter Lauf besteht, wird beim ersten roten
#: Ergebnis stillschweigend gesenkt und ist damit wertlos.
SCHWELLE = 0.85

GEWICHTE = {"kunde": 1.0, "objekt": 1.0, "dringlichkeit": 2.0,
            "positionen": 4.0, "rueckfragen": 2.0}


def _positionen_score(ist: List[Tuple[str, float]],
                      soll: List[Tuple[str, float]]) -> Tuple[float, str]:
    """F1 über die Menge der (Leistung, Menge)-Paare."""
    ist_menge, soll_menge = set(ist), set(soll)
    if not soll_menge and not ist_menge:
        return 1.0, "korrekt leer"
    if not soll_menge:
        return 0.0, f"{len(ist_menge)} Position(en) erfunden"
    if not ist_menge:
        return 0.0, f"{len(soll_menge)} Position(en) übersehen"

    treffer = len(ist_menge & soll_menge)
    precision = treffer / len(ist_menge)
    recall = treffer / len(soll_menge)
    if treffer == 0:
        return 0.0, "keine Übereinstimmung"
    f1 = 2 * precision * recall / (precision + recall)

    notiz = f"{treffer}/{len(soll_menge)} getroffen"
    fehlend = soll_menge - ist_menge
    zusatz = ist_menge - soll_menge
    if fehlend:
        notiz += f", fehlt: {sorted(fehlend)}"
    if zusatz:
        notiz += f", zu viel: {sorted(zusatz)}"
    return f1, notiz


def bewerte(anfrage: Anfrage, erwartet: Dict[str, Any]) -> Dict[str, Any]:
    """Vergleicht ein Extraktionsergebnis mit dem Goldstandard."""
    teil: Dict[str, float] = {}
    notizen: List[str] = []

    if "kunde" in erwartet:
        treffer = (anfrage.kunde or None) == erwartet["kunde"]
        teil["kunde"] = 1.0 if treffer else 0.0
        if not treffer:
            notizen.append(f"kunde: {anfrage.kunde!r} statt {erwartet['kunde']!r}")

    if "objekt_enthaelt" in erwartet:
        treffer = erwartet["objekt_enthaelt"].lower() in (anfrage.objekt or "").lower()
        teil["objekt"] = 1.0 if treffer else 0.0
        if not treffer:
            notizen.append(f"objekt: {anfrage.objekt!r} ohne "
                           f"{erwartet['objekt_enthaelt']!r}")

    if "dringlichkeit" in erwartet:
        treffer = anfrage.dringlichkeit == erwartet["dringlichkeit"]
        teil["dringlichkeit"] = 1.0 if treffer else 0.0
        if not treffer:
            notizen.append(f"dringlichkeit: {anfrage.dringlichkeit!r} statt "
                           f"{erwartet['dringlichkeit']!r}")

    if "positionen" in erwartet:
        ist = [(p.leistung, float(p.menge)) for p in anfrage.positionen]
        soll = [(l, float(m)) for l, m in erwartet["positionen"]]
        score, notiz = _positionen_score(ist, soll)
        teil["positionen"] = score
        if score < 1.0:
            notizen.append(f"positionen: {notiz}")

    if "rueckfrage_noetig" in erwartet:
        gestellt = bool(anfrage.rueckfragen)
        treffer = gestellt == erwartet["rueckfrage_noetig"]
        teil["rueckfragen"] = 1.0 if treffer else 0.0
        if not treffer:
            notizen.append("rueckfragen: " + (
                "gestellt, obwohl nicht nötig" if gestellt
                else "keine gestellt, obwohl nötig"))

    gewicht = sum(GEWICHTE[k] for k in teil)
    gesamt = sum(teil[k] * GEWICHTE[k] for k in teil) / gewicht if gewicht else 0.0

    # Belege sind kein Punktabzug, aber ein Warnsignal: Eine Position ohne
    # wörtliches Zitat ist der typische Vorbote einer erfundenen Menge.
    ohne_beleg = [p.leistung for p in anfrage.positionen if not p.beleg.strip()]
    if ohne_beleg:
        notizen.append(f"⚠ ohne Beleg: {', '.join(ohne_beleg)}")

    return {"score": gesamt, "teil": teil, "notizen": notizen}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="gegen die Claude-API laufen statt gegen Fixtures")
    parser.add_argument("--schwelle", type=float, default=SCHWELLE)
    args = parser.parse_args()

    faelle = json.loads((Path(__file__).parent / "faelle.json").read_text("utf-8"))

    if args.live:
        from angebots_agent.extract import ClaudeExtractor
        extractor = ClaudeExtractor()
    else:
        def extractor(text: str, _index={f["text"]: f for f in faelle}) -> Anfrage:
            return Anfrage.from_dict(_index[text]["modellantwort"])

    print(f"{'Fall':<34} {'Score':>7}  Befund")
    print("-" * 88)

    scores: List[float] = []
    for fall in faelle:
        ergebnis = bewerte(extractor(fall["text"]), fall["erwartet"])
        scores.append(ergebnis["score"])
        marke = "ok" if ergebnis["score"] >= 0.999 else "!!"
        befund = "; ".join(ergebnis["notizen"]) or "alle Felder korrekt"
        print(f"{fall['name']:<34} {ergebnis['score']:>6.2f}  {marke} {befund}")

    gesamt = sum(scores) / len(scores)
    perfekt = sum(1 for s in scores if s >= 0.999)
    print("-" * 88)
    print(f"{'GESAMT':<34} {gesamt:>6.2f}     "
          f"{perfekt}/{len(scores)} Fälle fehlerfrei, Schwelle {args.schwelle:.2f}")

    if gesamt < args.schwelle:
        print(f"\nFEHLGESCHLAGEN: {gesamt:.2f} < {args.schwelle:.2f}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
