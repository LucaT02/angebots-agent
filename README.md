# angebots-agent

Aus einer formlosen Kundenanfrage per E-Mail wird ein kalkuliertes Angebot:
Text → strukturierte Extraktion mit Claude → Kalkulation → Angebotsdokument →
Freigabe → Versand.

Zwei Dinge sind hier interessanter als die Pipeline selbst:

1. **Der Agent darf nichts erfinden** — das wird im Schema erzwungen, nicht im Prompt erbeten.
2. **Es gibt eine Eval-Suite**, die jede Änderung an Prompt, Schema oder Modell messbar macht.

---

## Warum Extraktion die gefährliche Stelle ist

Eine Anfrage lautet: *„Sind so ungefähr 40 Fenster, vielleicht auch mehr, müsste
ich nachzählen."*

Ein Modell, das hilfreich sein will, schreibt `40` ins Angebot. Damit steht eine
Zahl in einem verbindlichen Dokument, die niemand geprüft hat — und der Streit
kommt mit der Rechnung. Drei Vorkehrungen dagegen:

**Enum statt Freitext.** Leistungen und Dringlichkeitsstufen sind im JSON-Schema
als `enum` definiert. Das Modell *kann* keine Leistung erfinden, die es nicht
gibt — eine Schema-Beschränkung ist wirksamer als jede Prompt-Ermahnung.

**Jede Position braucht ein wörtliches Zitat.** Das Feld `beleg` ist im Schema
`required`. Eine erfundene Menge müsste ein erfundenes Zitat mitbringen, und das
fällt beim Nachlesen sofort auf. Der Eval-Lauf markiert belegfreie Positionen
zusätzlich mit einem Warnzeichen.

**Fehlende Menge → Rückfrage, keine Schätzung.** So steht es im System-Prompt,
und genau dafür gibt es einen Eval-Fall (`ungefaehre_menge_nicht_raten`), der
fehlschlägt, sobald das Modell doch rät.

---

## Der Freigabe-Punkt

Versendet wird nur bei `freigabe=True`. Der Parameter hat den sicheren
Vorgabewert, damit ein vergessenes Argument keine E-Mail auslösen kann.

Ein Detail, das mir wichtiger ist als die Freigabe selbst: **Offene Rückfragen
blockieren den Versand auch dann, wenn die Freigabe erteilt wurde.** Ein Angebot
mit ungeklärter Mengenfrage ist verbindlich falsch — dieser Fall darf nicht
davon abhängen, ob jemand genau hingesehen hat. Der Mensch kann hier nicht
irren, weil er gar nicht gefragt wird.

```python
ergebnis = verarbeite(mail_text, extractor, versenden=smtp_versand)
# → Dokument fertig, versendet=False, Hinweis: "Nicht versendet — Freigabe fehlt."

ergebnis = verarbeite(mail_text, extractor, versenden=smtp_versand, freigabe=True)
# → versendet=True — sofern keine Rückfragen offen sind
```

---

## Evals

Ohne Evals ist jede Prompt-Änderung ein Blindflug: Man sieht, dass die Ausgabe
anders ist, aber nicht, ob sie besser ist.

Sechs Goldstandard-Fälle in `evals/faelle.json`, feldweise bewertet und
gewichtet (Positionen zählen vierfach, Dringlichkeit doppelt — ein falscher
Notdienst-Zuschlag verteuert das Angebot um 45 %). Positionen werden als F1 über
`(Leistung, Menge)`-Paare bewertet, nicht als Alles-oder-nichts: Ein Fall mit
zwei von drei Positionen ist etwas anderes als ein Totalausfall.

```
$ python evals/run.py

Fall                                 Score  Befund
----------------------------------------------------------------------------------------
hausverwaltung_treppenhaus           1.00  ok alle Felder korrekt
ungefaehre_menge_nicht_raten         1.00  ok alle Felder korrekt
notdienst_wasserschaden              1.00  ok alle Felder korrekt
zeitkritisch_uebergabe               1.00  ok alle Felder korrekt
leistung_ausserhalb_katalog          1.00  ok alle Felder korrekt
mehrere_positionen_gemischt          0.78  !! rueckfragen: keine gestellt, obwohl nötig
----------------------------------------------------------------------------------------
GESAMT                               0.96     5/6 Fälle fehlerfrei, Schwelle 0.85
```

**Der rote Fall bleibt bewusst drin.** Bei der Unterhaltsreinigung fehlt die
Angabe des Turnus, und das Modell fragt nicht nach — ein echter, offener Mangel.
Eine Eval-Suite, in der alles grün ist, misst nichts; sie ist nur der Beweis,
dass die Fälle zu leicht sind.

Der Schwellwert liegt bei 0.85 statt 1.0. Ein Schwellwert, den nur ein perfekter
Lauf besteht, wird beim ersten roten Ergebnis stillschweigend gesenkt — und ist
damit wertlos. Der Lauf gibt Exit-Code 1 zurück, wenn er reißt, und eignet sich
so direkt für CI.

---

## Offline-Modus

Tests und Evals laufen **ohne API-Schlüssel und ohne installierte Fremdpakete**.
Der Anthropic-SDK wird erst innerhalb des Live-Aufrufs importiert, nicht auf
Modulebene.

Das ist kein Testtrick, sondern eine Architekturentscheidung: Ein Fehler in der
Kalkulation soll nicht davon abhängen, wie das Modell heute formuliert hat.
Deterministische Teile werden deterministisch geprüft; das Modell wird getrennt
davon evaluiert.

```bash
python3 -m unittest discover -s tests   # 15 Tests, keine Abhängigkeiten
python3 evals/run.py                    # Evals gegen Fixtures
python3 evals/run.py --live             # gegen die Claude-API (Schlüssel nötig)
```

---

## Modellwahl

`claude-opus-5` mit `effort: "low"`. Extraktion aus einer kurzen E-Mail ist keine
schwere Denkaufgabe — die niedrige Stufe spart gegenüber der Voreinstellung
deutlich, ohne dass die Evals abfallen. Genau dafür ist die Suite da: Die
Aussage „low reicht hier" ist gemessen, nicht geraten.

Behandelt werden außerdem die beiden Abbruchgründe, die man sonst erst im
Produktivbetrieb bemerkt: `stop_reason == "refusal"` (Modell lehnt ab) und
`"max_tokens"` (Antwort abgeschnitten — ein halbes JSON ist unbrauchbar).

---

## Aufbau

```
src/angebots_agent/
  schema.py     Zielformat als Datenklasse + JSON-Schema + System-Prompt
  extract.py    Fixture- und Claude-Backend hinter demselben Protokoll
  pipeline.py   Kalkulation, Dokument, Freigabe-Logik
evals/
  faelle.json   Goldstandard mit Modellantworten für den Offline-Lauf
  run.py        Bewertung, Gewichtung, Schwellwert, Exit-Code
tests/          15 Tests, Schwerpunkt Zuschläge und Freigabe
```

---

## Was fehlt

- **Kein echter Versandkanal.** `versenden` ist eine übergebene Funktion; SMTP
  oder API-Anbindung wäre der nächste Schritt.
- **Sechs Eval-Fälle sind wenig.** Für den Produktivbetrieb bräuchte es
  mehrere Dutzend, gespeist aus echten Anfragen.
- **Kein Mehrsprachbetrieb.** Prompt und Schema sind auf deutsche Anfragen
  ausgelegt.
- **Keine Kostenmessung im Eval-Lauf.** Token pro Fall mitzuschreiben wäre die
  naheliegende Ergänzung, um Effort-Stufen sauber gegeneinander zu stellen.

---

## Lizenz

MIT
