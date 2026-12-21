---
name: ha-clean-code
description: Clean-Code-Regeln für Home-Assistant-Custom-Integrationen (Python, asyncio, Coordinator, Entitäten, Config-Flow, Fehlerbehandlung, Typisierung, ruff/mypy). Verwenden beim Schreiben, Refactoren oder Reviewen von Python-Code in einer Integration.
---

# Clean Code für HA-Custom-Integrationen

Ergänzend (falls verfügbar): Skills `clean-code` (Robert C. Martin, allgemein) und `improving-python-code-quality` (ruff/mypy). Diese Datei sagt, wie das hier konkret aussieht; bei Widerspruch gilt diese Datei bzw. die `CLAUDE.md` des Repos.

## Sprache und Namen

- Bezeichner, Kommentare, Log-Meldungen, Exceptions: **US-Englisch**. Doku (`docs/`, Notizen) Deutsch, READMEs zweisprachig (`README.md` + `README_de.md`).
- Namen sagen *was*, nicht *wie*: `feed_in_limit_w` statt `val2`, `async_fetch_timeseries` statt `get_data`. Einheiten in den Namen, wo sie nicht aus dem Typ folgen (`_w`, `_kwh`, `_s`).
- Keine Magic Numbers: Register, Grenzwerte, Intervalle als benannte Konstanten in `const.py` (bzw. im Protokollmodul).
- `entity_id`/`unique_id`/Übersetzungs-Keys stabil halten — eine Umbenennung bricht Automationen und Statistiken der Nutzer. Wenn unvermeidbar: Migration (`async_migrate_entry`, Entity-Registry-Update) mit Test.
- Die `entity_id` **neuer** Entities bildet HA aus dem übersetzten Namen in der Serversprache, wenn diese zu `homeassistant.generated.languages.NATIVE_ENTITY_IDS` gehört (u. a. Deutsch), sonst aus dem englischen. Ein neuer `translation_key` ergibt bei deutschem Server also `sensor.<gerät>_<deutscher_name>`. Bestehende Entities behalten ihre ID über die `unique_id`. Code und Doku verlassen sich daher nie auf eine bestimmte `entity_id`; `self.entity_id` setzen rät die HA-Doku ab.

## Geräte (Device Registry, ab HA 2026.8)

- Ein Gerät gehört genau zu **einem** Config Entry. Meldet ein zweiter Entry (auch einer anderen Integration) dieselbe Kennung, entsteht ein eigenes Gerät, kein gemeinsames; `identifiers` und `connections` sind nur je Config Entry eindeutig.
- Nachschlagen deshalb immer im eigenen Entry: `async_get_device_by_identifier(...)`/`async_get_device_by_connection(...)` mit `entry.entry_id`. `device_registry.async_get_device` ist veraltet und meldet das (Entfernung 2027.8).
- In `DeviceInfo` die Felder `name`, `manufacturer`, `model` setzen; `default_name`, `default_manufacturer`, `default_model` sind veraltet (Entfernung 2027.9).

## Struktur

- **HA-freier Kern:** Protokoll, Parser, API-Client, Modelle und Rechenlogik importieren kein `homeassistant` (`api.py`, `models.py`, `protocol.py`, `*_math.py`). HA-Module (`__init__.py`, `coordinator.py`, `sensor.py`, `config_flow.py` …) sind dünne Adapter darauf.
- **Ein Coordinator pro Datenquelle** (`DataUpdateCoordinator`), Entitäten lesen nur aus `coordinator.data`, nie selbst vom Gerät. Laufzeitdaten in `entry.runtime_data` (typisiert: `type MyConfigEntry = ConfigEntry[MyRuntimeData]`), nicht in `hass.data[DOMAIN]`.
- Entitäten deklarativ: `EntityDescription`-Dataclasses (mit `value_fn`) statt vieler fast gleicher Klassen; `_attr_has_entity_name = True`, `translation_key`, `DeviceInfo`.
- Funktionen klein und auf einer Abstraktionsebene; mehr als ~3 Ebenen Verschachtelung → Guard-Clauses oder Hilfsfunktion. Keine Flag-Argumente, die zwei Verhalten in einer Funktion verstecken.
- Keine toten Pfade, auskommentierten Code oder „für später“-Parameter. Duplikate erst beim dritten Auftreten abstrahieren.

## Async und I/O

- Im Event-Loop **nichts Blockierendes**: kein `requests`, `time.sleep`, synchrones Datei-/Socket-I/O. Notfalls `await hass.async_add_executor_job(...)`.
- HTTP über `async_get_clientsession(hass)`, mit Timeouts. Keine eigenen Sessions, die nicht geschlossen werden.
- Alles, was registriert wird (Listener, Timer, Services, Websocket-Commands), wird beim Unload wieder abgemeldet (`entry.async_on_unload(...)`).
- Nebenläufige Schreibzugriffe auf ein Gerät/einen Bus serialisieren (`asyncio.Lock`), nicht hoffen.

## Fehlerbehandlung

- Eigene, spezifische Exceptions im HA-freien Kern (`ApiAuthError`, `DeviceWriteError`); im Adapter übersetzen: Setup → `ConfigEntryNotReady`/`ConfigEntryAuthFailed`, Update → `UpdateFailed`, Service/Aktion → `HomeAssistantError`/`ServiceValidationError` mit `translation_key`.
- Kein nacktes `except Exception:` außer an einer klar kommentierten Systemgrenze; nie Fehler still schlucken. Erwartbare Zustände (Gerät offline) nicht als `error` mit Traceback loggen, sondern einmal `warning`/`info` und beim Wiederkommen `info`.
- Schreibende Pfade: erst validieren, dann schreiben, dann zurücklesen/prüfen. Ungültige Eingaben schreiben nichts.

## Logging und Secrets

- `_LOGGER = logging.getLogger(__name__)`, Lazy-Formatierung (`_LOGGER.debug("Read %s registers", count)`), keine f-Strings in Log-Aufrufen.
- Nie Passwörter, Tokens, Zertifikatsinhalte, Session-Cookies loggen; in Diagnostics `async_redact_data` mit vollständiger Redact-Liste.
- Keine persönlichen Daten (Namen, IPs, Zählernummern, IDs aus echten Anlagen) in Code, Kommentaren, Tests oder Commit-Messages; die Repos können öffentlich sein.

## Typen und Tooling

- Vollständige Typannotationen, `from __future__ import annotations`, moderne Syntax (`X | None`, `list[int]`). `Any` nur an Systemgrenzen (JSON vom Gerät), danach in Dataclasses/TypedDicts überführen.
- ruff-Konfiguration aus `pyproject.toml` ist verbindlich; `ruff check .` und `ruff format --check .` müssen sauber sein. Regel nur mit begründetem `# noqa: XXX` (Kommentar warum) abschalten.
- mypy (falls konfiguriert) sauber halten; `type: ignore` nur mit Fehlercode und Grund.
- `manifest.json`, `strings.json`/`translations/` und `services.yaml` konsistent halten (hassfest in der CI prüft das); jeder neue `translation_key` braucht Einträge in `strings.json` und `translations/en.json` (und `de.json`).

## Kommentare und Commits

- Kommentare erklären **warum** (Geräteeigenheit, Workaround, Protokollquelle), nicht was. Verweise auf Quellen (Registertabelle, Telegramm, Portal-Endpunkt) sind wertvoll.
- Docstrings für öffentliche Funktionen/Klassen im Kern, kurz.
- Commits klein und thematisch, Message im Imperativ auf Englisch („Decode both word orders …“); CHANGELOG pflegen, wo vorhanden.

## Review-Checkliste (vor „fertig“)

- [ ] Logik im HA-freien Kern, Adapter dünn
- [ ] Kein blockierendes I/O im Loop, alles Registrierte wird beim Unload entfernt
- [ ] Fehler spezifisch, richtig übersetzt, nichts verschluckt, keine Secrets im Log
- [ ] Stabile IDs/Keys oder Migration mit Test
- [ ] Tests ergänzt (siehe Skill `ha-tests`), ruff/mypy sauber, Übersetzungen vollständig
