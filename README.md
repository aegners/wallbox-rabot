# Wallbox-Rabot

Python-Bibliothek für preisabhängiges Wallboxladen. Das Beispiel liest Rabot-Tarife aus Home Assistant und verwendet dort den bestehenden Modusschalter einer SENEC-Wallbox.

## Demo

Python 3.9 oder neuer mit Zeitzonendaten installieren. Im Checkout ausführen.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
wallbox-rabot demo
```

Die Demo nutzt synthetische Preise und protokolliert einen simulierten Start und Stopp. Das Standardfenster liegt zwischen 18 und 7 Uhr in `Europe/Berlin`. Der Planer sucht vier zusammenhängende Stunden und bevorzugt bei gleichem Preis das frühere Fenster. Start, Ende, Dauer und Zeitzone können vor dem Unterbefehl als `--opening`, `--closing`, `--minutes` und `--timezone` angegeben werden.

## SENEC und Rabot in Home Assistant

1. [Rabot Energy](https://github.com/RabotEnergy/ha-rabot-energy) einrichten. Das Beispiel erwartet einen Preissensor mit dem Attribut `prices` und der Einheit EUR/kWh.
2. In [SENEC.Home](https://github.com/marq24/ha-senec-v3#wallbox-control) die Einträge **Local/LAN** und **WebAPI** einrichten. Das Beispiel verwendet die Optionen `fast` und `locked` des Home-Assistant-Modusschalters. Dafür genügen diese beiden Integrationsarten.
3. Die Entity-IDs im Beispiel durch die eigenen ersetzen. Den Home-Assistant-Zugriffstoken als Umgebungsvariable `WALLBOX_RABOT_HA_TOKEN` bereitstellen. SENEC- und Rabot-Zugangsdaten gehören in die bestehenden HA-Integrationen. Die Zeile mit der Token-Abfrage in Bash ausführen.

```bash
read -r -s -p 'Home-Assistant-Token: ' WALLBOX_RABOT_HA_TOKEN
export WALLBOX_RABOT_HA_TOKEN
wallbox-rabot preview --url https://homeassistant.example \
  --rabot sensor.beispiel_rabot_preis --senec select.beispiel_wallbox_modus
```

`preview` liest den Tarif und zeigt das Fenster. Für einen Test mit echten Befehlen ausschließlich diese Instanz dieselbe Wallbox steuern lassen. Die Wallbox für die Übergabe auf `locked` setzen und eine dauerhafte Zustandsdatei wählen. Der Live-Beispielbetrieb benötigt Linux oder macOS.

```sh
wallbox-rabot run --apply --url https://homeassistant.example \
  --rabot sensor.beispiel_rabot_preis --senec select.beispiel_wallbox_modus \
  --state /pfad/zur/state.json
```

Der Live-Beispielprozess fragt alle 30 Sekunden ab. Ein Start erfolgt nur im berechneten Fenster, bei beobachtetem `locked` und mit vollständiger Preisabdeckung des verbleibenden Nachtfensters. Eine eigene Ladung behält ihr Ende bei Preisproblemen. Der Prozess speichert die Absicht vor dem HA-Aufruf und gleicht sie anschließend mit dem gemeldeten Modus ab. Nach einem Neustart dieselbe Zustandsdatei verwenden. Das Beispiel aktualisiert seine Zustandsdatei atomar und erlaubt pro Datei eine laufende Instanz.

Ein Wechsel des beobachteten Modus außerhalb eines erwarteten Wechsels gilt als manueller Eingriff und pausiert bis zum nächsten Planungsabend. Eine Bestätigung von `fast` heißt, dass die Wallbox freigegeben ist. Ob das Auto Strom zieht, lässt sich an einem Leistungssensor prüfen. Wenn Home Assistant länger unerreichbar ist oder der Prozess beendet wird, kann er den Stopp erst bei wiederhergestellter Verbindung oder nach dem Neustart nachholen. Bei einer manuellen Übernahme den Modus direkt in Home Assistant kontrollieren.

## Bibliothek einbinden

`Tariff` übernimmt Unix-Zeitstempel und Bruttopreise in Cent/kWh. `plan_night(tariffs, now, schedule)` liefert ein `Window` oder einen Grund für die fehlende Empfehlung. `Scheduler` übernimmt einen `State` und eine Funktion zum dauerhaften Speichern. Der Aufrufer übergibt je Abfrage einen zeitzonenbewussten Zeitpunkt, Tarife und den frisch gelesenen Modus `stopped`, `allowed`, `other` oder `None`. Der Adapter setzt die ausgegebenen Aktionen `start` und `stop` um. `Scheduler.pause(now, observed)` ermöglicht die manuelle Übergabe an einen anderen Controller.

```sh
python3 -m unittest discover -s tests -v
```

## Eigenes GitHub-Repository

Ein leeres Repository in deinem GitHub-Account erstellen. Anschließend im lokalen Projektordner den eigenen Ziel-Link einsetzen.

```sh
git remote add origin https://github.com/DEIN-ACCOUNT/wallbox-rabot.git
git push -u origin main
```

Vor einer Veröffentlichung eine passende Lizenz wählen und als `LICENSE` ergänzen. Das Repository enthält eigenen Planungscode und beschreibt die Einrichtung der separat installierten HA-Integrationen.
