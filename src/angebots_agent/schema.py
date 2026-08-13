"""Das Zielformat der Extraktion — einmal als Datenklasse, einmal als JSON-Schema.

Beides steht bewusst nebeneinander: Das JSON-Schema geht an die Claude-API und
erzwingt dort die Struktur (structured outputs), die Datenklasse ist das, womit
der restliche Code arbeitet. Ein Test hält beide synchron, damit sie nicht
auseinanderlaufen.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

#: Leistungen, die der Betrieb abrechnen kann. Das Modell darf nur aus dieser
#: Liste wählen — ein Enum im Schema ist wirksamer als jede Prompt-Ermahnung.
LEISTUNGEN = [
    "grundreinigung_qm",
    "unterhaltsreinigung_qm",
    "fensterreinigung_element",
    "treppenhausreinigung_qm",
    "anfahrt",
    "material_pauschal",
]

DRINGLICHKEITEN = ["normal", "zeitkritisch", "notdienst"]


@dataclass
class Position:
    """Eine erkannte Leistungsposition."""

    leistung: str
    menge: float
    beleg: str  # wörtliches Zitat aus der Anfrage

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Anfrage:
    """Das strukturierte Ergebnis einer Kundenanfrage."""

    kunde: Optional[str]
    objekt: Optional[str]
    dringlichkeit: str
    positionen: List[Position] = field(default_factory=list)
    rueckfragen: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, roh: Dict[str, Any]) -> "Anfrage":
        return cls(
            kunde=roh.get("kunde"),
            objekt=roh.get("objekt"),
            dringlichkeit=roh.get("dringlichkeit", "normal"),
            positionen=[
                Position(
                    leistung=p["leistung"],
                    menge=float(p["menge"]),
                    beleg=p.get("beleg", ""),
                )
                for p in roh.get("positionen", [])
            ],
            rueckfragen=list(roh.get("rueckfragen", [])),
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "kunde": self.kunde,
            "objekt": self.objekt,
            "dringlichkeit": self.dringlichkeit,
            "positionen": [p.as_dict() for p in self.positionen],
            "rueckfragen": self.rueckfragen,
        }


#: JSON-Schema für ``output_config.format``. ``additionalProperties: false`` und
#: vollständige ``required``-Listen sind Pflicht, sonst lehnt die API ab.
JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "kunde": {
            "type": ["string", "null"],
            "description": "Name des Kunden oder der Firma, falls genannt. Sonst null.",
        },
        "objekt": {
            "type": ["string", "null"],
            "description": "Anschrift oder Bezeichnung des Objekts. Sonst null.",
        },
        "dringlichkeit": {
            "type": "string",
            "enum": DRINGLICHKEITEN,
            "description": (
                "'notdienst' nur bei ausdrücklichem Notfall (Wasserschaden, "
                "Sicherheitsrisiko). 'zeitkritisch' bei genanntem Termindruck. "
                "Sonst 'normal'."
            ),
        },
        "positionen": {
            "type": "array",
            "description": "Erkannte Leistungen. Leer, wenn nichts eindeutig ableitbar ist.",
            "items": {
                "type": "object",
                "properties": {
                    "leistung": {"type": "string", "enum": LEISTUNGEN},
                    "menge": {
                        "type": "number",
                        "description": (
                            "Menge in der Einheit der Leistung (m², Elemente, "
                            "Pauschalen). Nie schätzen — bei fehlender Angabe "
                            "die Position weglassen und stattdessen eine "
                            "Rückfrage stellen."
                        ),
                    },
                    "beleg": {
                        "type": "string",
                        "description": (
                            "Wörtliches Zitat aus der Anfrage, das diese Position "
                            "belegt. Macht die Extraktion prüfbar."
                        ),
                    },
                },
                "required": ["leistung", "menge", "beleg"],
                "additionalProperties": False,
            },
        },
        "rueckfragen": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Was fehlt, um ein belastbares Angebot zu rechnen. Jede Rückfrage "
                "so konkret, dass sie ohne Nachdenken beantwortbar ist."
            ),
        },
    },
    "required": ["kunde", "objekt", "dringlichkeit", "positionen", "rueckfragen"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """\
Du liest eingehende Kundenanfragen eines Gebäudedienstleisters und überführst sie \
in eine strukturierte Form.

Zwei Regeln, die über allem stehen:

1. Erfinde keine Mengen. Wenn die Quadratmeterzahl, die Anzahl der Fenster oder \
die Häufigkeit nicht dasteht, lass die Position weg und stelle stattdessen eine \
Rückfrage. Eine geschätzte Menge wird zu einem falschen Angebot und am Ende zu \
einem Streit über die Rechnung.
2. Jede Position braucht ein wörtliches Zitat aus der Anfrage als Beleg. Findest \
du kein Zitat, gehört die Position nicht ins Ergebnis.

Ordne nur Leistungen aus dem vorgegebenen Katalog zu. Passt eine Anfrage auf \
keine davon, nimm sie als Rückfrage auf.\
"""
