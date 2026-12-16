# Wallbox-Rabot unter Home Assistant OS

1. Rabot Energy einrichten. In SENEC.Home sowohl Local/LAN als auch WebAPI einrichten und den Modusschalter der Wallbox prüfen. Die Optionen müssen `fast` und `locked` enthalten.
2. Unter **Konfiguration** die vollständigen Entity-IDs in **rabot_entity** und **senec_entity** eintragen. Das Fenster läuft standardmäßig von 18:00 bis 07:00 Uhr bei vier Stunden Ladezeit.
3. App mit **enabled: false** starten. Das App-Protokoll zeigt das erwartete Nachtfenster im Vorschau-Modus.
4. Zum Steuern zunächst die bisherige Automatik derselben Wallbox pausieren, die Wallbox auf `locked` stellen und **enabled: true** speichern. App erneut starten. Für den Nachtbetrieb kann **Start beim Hochfahren** im App-Infofenster aktiviert werden.

Der Ladeplaner nutzt die Core-API über den Supervisor. Zur Authentifizierung stellt Home Assistant den internen App-Token bereit. Im App-Dialog werden nur Entity-IDs und Einstellungen für das Ladefenster gespeichert.

Ein laufendes Fenster endet durch einen SENEC-Stoppbefehl. Bei fehlender Modusantwort versucht die App den fälligen Stopp weiter. Mit derselben SENEC-Konfiguration holt sie einen verzögerten Stopp nach. Nach der Bestätigung beobachtet sie die Wallbox zehn Minuten lang und sperrt sie erneut, wenn eine verspätete Freigabe erscheint. Für eine manuelle Freigabe in dieser Zeit zuerst die App anhalten.

Die Zustandsdatei gehört zur konfigurierten Wallbox. Vor dem Wechsel der Modusentität ein laufendes Fenster beenden. Beim Stoppen oder Deaktivieren der App mitten im Fenster die Wallbox direkt in Home Assistant prüfen und bei Bedarf auf `locked` stellen. Die Ladeleistung lässt sich am Gerät beobachten.
