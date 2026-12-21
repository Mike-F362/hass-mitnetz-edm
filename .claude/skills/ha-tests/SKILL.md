---
name: ha-tests
description: Tests für Home-Assistant-Custom-Integrationen schreiben, erweitern oder reparieren (pytest, pytest-homeassistant-custom-component, HA-freie Modultests, Fixtures, Zeit/DST, Coverage). Verwenden bei jeder Code-Änderung an einer Integration, beim Anlegen neuer Tests, bei roten Tests oder CI-Fehlern im Test-Job.
---

# Tests für HA-Custom-Integrationen

Gilt für HA-Custom-Integrationen mit HA-freiem Kern, z. B. dieses Repo.
Ergänzend (falls verfügbar): Skill `testing-python-libraries` für allgemeines pytest-Handwerk.

## Grundsätze

1. **Jede Verhaltensänderung bekommt einen Test**, jeder Bugfix zuerst einen roten Regressionstest, der den Fehler reproduziert. Der Testname sagt, was erwartet wird (`test_statistics_resume_sum_across_gap`), nicht wie.
2. **Erst die bestehende Suite lesen** (`tests/conftest.py`, ein ähnlicher Test) und deren Muster übernehmen, statt ein zweites Fixture- oder Mock-System zu bauen.
3. **Hermetisch:** kein Netz, kein echtes Gerät, kein echter Bus/Controller/Portal, keine Wanduhr. Live-Tests nur mit Marker (`@pytest.mark.live`) und standardmäßig abgewählt.
4. **Keine persönlichen Daten in Fixtures:** IDs, Namen, IPs, Zählernummern, Tagesabläufe werden erfunden (`NMP_TEST_…`, `hz_1`, `192.0.2.x`). Echte Dumps nur außerhalb des Repos; nur deren *Struktur* übernehmen.
5. **Ein Test prüft ein Verhalten** (Arrange–Act–Assert, eine logische Aussage). Varianten über `@pytest.mark.parametrize` mit sprechenden `ids=`, nicht über Schleifen im Test.
6. **Assertions auf Ergebnis, nicht auf Implementierung:** Zustand der Entität, Rückgabewert, geschriebene Register/Telegramme. Mock-Aufrufe nur prüfen, wenn der Aufruf selbst das Verhalten ist (z. B. „schreibt genau einmal Register 40123“).

## Zwei Test-Ebenen

| Ebene | Wann | Muster |
|---|---|---|
| **HA-frei** (reine Logik) | Protokoll, Parser, Modelle, Mathematik, API-Client | Modul importiert kein `homeassistant`; Tests registrieren das Paket ohne `__init__.py` (siehe `tests/conftest.py`) oder stubben HA. Schnell, versionsunabhängig. |
| **Mit HA** | Setup/Unload, Config-/Options-Flow, Coordinator, Entitäten, Services, Diagnostics, Statistiken | `pytest-homeassistant-custom-component`: Fixture `hass`, `enable_custom_integrations`, `MockConfigEntry`, `aioclient_mock`, `freezer`, `caplog`. |

Logik, die ohne HA testbar sein kann, gehört in ein HA-freies Modul (`api.py`, `models.py`, `protocol.py`, `*_math.py`) — das ist die wichtigste Design-Regel für Testbarkeit.

## Muster mit HA

```python
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def test_setup_creates_sensors(hass, enable_custom_integrations, aioclient_mock):
    aioclient_mock.get(API_URL, json=load_fixture("rooms.json"))
    entry = MockConfigEntry(domain=DOMAIN, data={...}, unique_id="test-unique-id")
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.test_energy_import")
    assert state is not None
    assert state.state == "12.5"
```

- HTTP: `aioclient_mock` (nicht `aioresponses`, bricht mit neueren aiohttp-Versionen).
- Zeit: `freezer` (`freezer.move_to(...)`, dann `async_fire_time_changed(hass)`), nie `time.sleep`/echtes Warten.
- Coordinator-Fehler: `UpdateFailed`/`ConfigEntryNotReady`/`ConfigEntryAuthFailed` gezielt provozieren und den Entitätszustand `unavailable` bzw. den Entry-Status prüfen.
- Config-Flow: jeden Schritt inkl. Fehlerpfade (`cannot_connect`, `invalid_auth`, bereits konfiguriert → `abort`) und Reauth/Reconfigure.
- Unload: `await hass.config_entries.async_unload(entry.entry_id)` → Entry `NOT_LOADED`, keine hängenden Listener/Timer (das Harness meldet Thread-/Timer-Lecks).
- Entities über die Entity-Registry anhand der `unique_id` suchen (`er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)`), nicht über eine erratene `entity_id`: bei deutscher Serversprache folgt die `entity_id` neuer Entities der deutschen Übersetzung. Soll eine `entity_id` fest sein (Doku, Migration), mit `hass.config.language = "de"` vor dem Setup testen.
- Geräte im eigenen Config Entry nachschlagen (`async_get_device_by_identifier(..., entry.entry_id)`), nicht mit dem veralteten `async_get_device`; Warnungen zu veralteten Aufrufen in `caplog` als Fehler behandeln. Bei Migrationen prüfen, dass ein zweiter Entry mit derselben Kennung ein eigenes Gerät bekommt.

## Zeit, Zeitzonen, Energie

Energie- und Statistik-Code fällt fast immer an Randfällen um. Immer mit abdecken:
- Sommer-/Winterzeit-Wechsel in `Europe/Berlin` (23- und 25-Stunden-Tag), Zeitstempel ohne Offset.
- Intervallgrenzen (00:00, Viertelstunden, Stundenwechsel), Lücken in Zeitreihen, doppelte/überlappende Werte.
- Werte `None`/`0`/negativ, Zählerrücksprung, Einheitenumrechnung (W/kW, Wh/kWh).

## Schreibende Pfade (Schreibzugriffe auf Geräte)

Schreiben ist das Riskanteste in diesen Integrationen. Tests müssen belegen:
- Grenzen/Validierung *vor* dem Schreiben (Bereich, Raster, Typ); ungültige Werte schreiben **nichts**.
- Exakte Bytes/Register/Payloads, Wortreihenfolge/Byte-Order.
- Fehler beim Schreiben (Timeout, Exception, NACK) → kein inkonsistenter Zustand, verständliche `HomeAssistantError`, Log ohne Secrets.
- Gesperrte Pfade (z. B. SYSTEM-Pläne, nicht freigegebene Telegramme) bleiben gesperrt.

## Ausführen und Abschluss

- Befehle stehen in der `CLAUDE.md` bzw. `pytest.ini`/CI des Repos (Windows: `.venv/Scripts/python.exe -m pytest -q tests`).
- Die Testumgebung installiert man mit den `package_constraints.txt` des installierten Home Assistant (`pip install -r requirements-test.txt -c <constraints>`, wie in der CI): pip ignoriert sie sonst, und ein neueres `habluetooth` bricht die Fixtures von `pytest-homeassistant-custom-component`. Jede Version dieses Pakets bringt genau eine Home-Assistant-Version mit; welche der Lauf wirklich testet, steht in der Ausgabe von `homeassistant.const.__version__`, nicht im Namen des Jobs.
- Repos mit zwei Testordnern: `tests/` (gestubbt, `-p no:homeassistant`) und `tests_integration/` (echtes HA, eigene venv) getrennt ausführen.
- Vor „fertig“: komplette Suite grün, `ruff check .` und `ruff format --check .` sauber, Coverage der geänderten Module mit `--cov=custom_components.<domain> --cov-report=term-missing` ansehen; neue Zweige ohne Test benennen oder abdecken.
- Ein Test, der nach dem Fix ohne Änderung grün war, beweist nichts: Regressionstest einmal gegen den alten Code laufen lassen (oder begründen, warum nicht möglich).
