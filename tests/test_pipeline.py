"""Tests der Pipeline — ohne API, ohne Fremdpakete.

Schwerpunkt liegt auf den Stellen, an denen ein Agent Schaden anrichten kann:
Zuschlagsberechnung, Freigabe vor Versand, und der Umgang mit unvollständigen
Anfragen.
"""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from angebots_agent.pipeline import (  # noqa: E402
    PipelineFehler,
    baue_dokument,
    kalkuliere,
    verarbeite,
)
from angebots_agent.schema import Anfrage, Position  # noqa: E402


def anfrage(dringlichkeit="normal", positionen=None, rueckfragen=None) -> Anfrage:
    return Anfrage(
        kunde="Testkunde GmbH",
        objekt="Teststraße 1",
        dringlichkeit=dringlichkeit,
        positionen=positionen if positionen is not None else
        [Position("grundreinigung_qm", 100, "100 m² grundreinigen")],
        rueckfragen=rueckfragen or [],
    )


class TestKalkulation(unittest.TestCase):
    def test_einfache_summe(self):
        k = kalkuliere(anfrage())
        self.assertEqual(k["netto"], "240.00")      # 100 × 2,40
        self.assertEqual(k["mwst"], "45.60")
        self.assertEqual(k["brutto"], "285.60")

    def test_notdienstzuschlag_wirkt_auf_netto_und_mwst(self):
        k = kalkuliere(anfrage(dringlichkeit="notdienst"))
        self.assertEqual(k["zuschlag"], "108.00")   # 45 % von 240,00
        self.assertEqual(k["brutto"], "414.12")     # (240 + 108) × 1,19

    def test_zeitkritisch_liegt_zwischen_normal_und_notdienst(self):
        normal = Decimal(kalkuliere(anfrage())["brutto"])
        eilig = Decimal(kalkuliere(anfrage(dringlichkeit="zeitkritisch"))["brutto"])
        notfall = Decimal(kalkuliere(anfrage(dringlichkeit="notdienst"))["brutto"])
        self.assertLess(normal, eilig)
        self.assertLess(eilig, notfall)

    def test_ohne_positionen_kein_angebot(self):
        with self.assertRaises(PipelineFehler) as ctx:
            kalkuliere(anfrage(positionen=[], rueckfragen=["Wie viele Fenster?"]))
        self.assertIn("Wie viele Fenster?", str(ctx.exception))

    def test_unplausible_menge_wird_abgelehnt(self):
        with self.assertRaises(PipelineFehler):
            kalkuliere(anfrage(positionen=[Position("anfahrt", 0, "Anfahrt")]))

    def test_leistung_ausserhalb_der_preisliste(self):
        with self.assertRaises(PipelineFehler) as ctx:
            kalkuliere(anfrage(positionen=[Position("raketenstart", 1, "x")]))
        self.assertIn("Preisliste", str(ctx.exception))


class TestDokument(unittest.TestCase):
    def test_zuschlagszeile_nur_wenn_zuschlag_anfaellt(self):
        a = anfrage()
        self.assertNotIn("Zuschlag", baue_dokument(a, kalkuliere(a)))

        e = anfrage(dringlichkeit="notdienst")
        self.assertIn("Zuschlag notdienst (45 %)", baue_dokument(e, kalkuliere(e)))

    def test_rueckfragen_stehen_im_dokument(self):
        a = anfrage(rueckfragen=["In welchem Turnus?"])
        self.assertIn("In welchem Turnus?", baue_dokument(a, kalkuliere(a)))


class TestFreigabe(unittest.TestCase):
    """Der eigentliche Zweck des Repositories: nichts geht ohne Freigabe raus."""

    def setUp(self):
        self.versendet = []

    def _versand(self, dokument: str) -> None:
        self.versendet.append(dokument)

    def test_ohne_freigabe_wird_nicht_versendet(self):
        ergebnis = verarbeite("egal", lambda _: anfrage(), self._versand)
        self.assertIsNotNone(ergebnis.dokument)
        self.assertFalse(ergebnis.versendet)
        self.assertEqual(self.versendet, [])
        self.assertTrue(any("Freigabe fehlt" in h for h in ergebnis.hinweise))

    def test_mit_freigabe_wird_versendet(self):
        ergebnis = verarbeite("egal", lambda _: anfrage(), self._versand, freigabe=True)
        self.assertTrue(ergebnis.versendet)
        self.assertEqual(len(self.versendet), 1)
        self.assertIn("ANGEBOT", self.versendet[0])

    def test_offene_rueckfragen_blockieren_trotz_freigabe(self):
        """Freigabe ist notwendig, aber nicht hinreichend.

        Ein Angebot mit offener Mengenfrage ist verbindlich falsch — die
        Freigabe des Menschen darf diesen Fall nicht überstimmen können.
        """
        unvollstaendig = anfrage(rueckfragen=["Wie viele Fensterelemente genau?"])
        ergebnis = verarbeite("egal", lambda _: unvollstaendig, self._versand,
                              freigabe=True)
        self.assertFalse(ergebnis.versendet)
        self.assertEqual(self.versendet, [])
        self.assertTrue(any("offene Rückfragen" in h for h in ergebnis.hinweise))

    def test_nicht_kalkulierbar_endet_ohne_dokument(self):
        leer = anfrage(positionen=[], rueckfragen=["Wie groß ist die Fläche?"])
        ergebnis = verarbeite("egal", lambda _: leer, self._versand, freigabe=True)
        self.assertIsNone(ergebnis.dokument)
        self.assertFalse(ergebnis.versendet)

    def test_freigabe_ohne_versandkanal_ist_ein_fehler(self):
        with self.assertRaises(PipelineFehler):
            verarbeite("egal", lambda _: anfrage(), versenden=None, freigabe=True)


class TestSchemaKonsistenz(unittest.TestCase):
    def test_jede_katalogleistung_hat_einen_preis(self):
        """Schema und Preisliste dürfen nicht auseinanderlaufen."""
        from angebots_agent.pipeline import PREISLISTE
        from angebots_agent.schema import LEISTUNGEN
        self.assertEqual(set(LEISTUNGEN), set(PREISLISTE))

    def test_jede_dringlichkeit_hat_einen_zuschlag(self):
        from angebots_agent.pipeline import ZUSCHLAG
        from angebots_agent.schema import DRINGLICHKEITEN
        self.assertEqual(set(DRINGLICHKEITEN), set(ZUSCHLAG))


if __name__ == "__main__":
    unittest.main(verbosity=2)
