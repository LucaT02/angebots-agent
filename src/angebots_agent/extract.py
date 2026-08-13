"""Extraktion einer Kundenanfrage — live über Claude oder offline aus Fixtures.

Beide Backends erfüllen dasselbe Protokoll, deshalb kennt die Pipeline den
Unterschied nicht. Der Anthropic-SDK wird **erst im Live-Aufruf** importiert:
So laufen Tests, Evals und der komplette Offline-Modus ohne installierte
Fremdpakete und ohne API-Schlüssel.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .schema import JSON_SCHEMA, SYSTEM_PROMPT, Anfrage

MODELL = "claude-opus-5"

#: Effort steuert Denktiefe und Tokenverbrauch. Extraktion aus kurzem Text ist
#: keine schwere Denkaufgabe — 'low' ist hier die richtige Wahl und spart
#: gegenüber der Voreinstellung deutlich.
EFFORT = "low"


class ExtraktionsFehler(Exception):
    """Extraktion nicht möglich — mit Grund, der im Log etwas taugt."""


class FixtureExtractor:
    """Liest vorbereitete Antworten von der Platte, statt die API zu rufen.

    Zweck ist nicht nur das Testen ohne Schlüssel: Fixtures machen den
    Pipeline-Teil *deterministisch* prüfbar. Ein Fehler in der Kalkulation soll
    nicht davon abhängen, wie das Modell heute formuliert hat.
    """

    def __init__(self, verzeichnis: Path) -> None:
        self.verzeichnis = Path(verzeichnis)

    @staticmethod
    def schluessel(text: str) -> str:
        """Stabiler Dateiname für einen Anfragetext."""
        return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]

    def __call__(self, text: str) -> Anfrage:
        pfad = self.verzeichnis / f"{self.schluessel(text)}.json"
        if not pfad.exists():
            raise ExtraktionsFehler(
                f"Keine Fixture für diese Anfrage ({pfad.name}). "
                "Entweder den Live-Modus verwenden oder die Fixture mit "
                "'python -m angebots_agent.aufzeichnen' erzeugen."
            )
        return Anfrage.from_dict(json.loads(pfad.read_text(encoding="utf-8")))


class ClaudeExtractor:
    """Ruft Claude mit erzwungenem Ausgabeschema auf."""

    def __init__(self, modell: str = MODELL, effort: str = EFFORT) -> None:
        self.modell = modell
        self.effort = effort

    def __call__(self, text: str) -> Anfrage:
        try:
            import anthropic  # lokal importiert: offline nicht erforderlich
        except ImportError as e:  # pragma: no cover - abhängig von der Umgebung
            raise ExtraktionsFehler(
                "Der Live-Modus braucht das Paket 'anthropic' (pip install anthropic). "
                "Ohne Installation steht der Fixture-Modus zur Verfügung."
            ) from e

        client = anthropic.Anthropic()
        antwort = client.messages.create(
            model=self.modell,
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": JSON_SCHEMA},
            },
            messages=[{"role": "user", "content": text}],
        )

        # Sicherheitsgurte in dieser Reihenfolge: Ablehnung, Abschneiden, Parsen.
        if antwort.stop_reason == "refusal":
            raise ExtraktionsFehler(
                "Die Anfrage wurde vom Modell abgelehnt. Inhalt prüfen und "
                "gegebenenfalls manuell bearbeiten."
            )
        if antwort.stop_reason == "max_tokens":
            raise ExtraktionsFehler(
                "Antwort wurde abgeschnitten (max_tokens). Anfrage kürzen oder "
                "max_tokens erhöhen — ein halbes JSON ist unbrauchbar."
            )

        rohtext = next((b.text for b in antwort.content if b.type == "text"), None)
        if rohtext is None:
            raise ExtraktionsFehler("Antwort ohne Textblock erhalten.")

        try:
            return Anfrage.from_dict(json.loads(rohtext))
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ExtraktionsFehler(f"Antwort passt nicht zum Schema: {e}") from e


def standard_extractor(fixtures: Optional[Path] = None):
    """Wählt das Backend: Fixtures, wenn vorhanden — sonst die Live-API.

    Bewusst so herum. In der Entwicklung und in der CI ist der reproduzierbare
    Lauf der Normalfall; der API-Aufruf ist die Ausnahme, die man aktiv will.
    """
    if fixtures is not None and Path(fixtures).is_dir():
        return FixtureExtractor(fixtures)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise ExtraktionsFehler(
            "Weder Fixture-Verzeichnis noch ANTHROPIC_API_KEY vorhanden."
        )
    return ClaudeExtractor()
