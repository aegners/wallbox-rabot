# Release veröffentlichen

Die Versionsnummer in `pyproject.toml` und `config.yaml` gleich halten und `CHANGELOG.md` aktualisieren.

Vom sauberen Release-Commit aus prüfen und bauen.

~~~sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m wallbox_rabot.cli demo
python3 -m build
~~~

Den geprüften Commit mit `v<version>` taggen und Wheel und Quelldistribution an das GitHub-Release anhängen. Der Home-Assistant-App-Store bezieht die App aus demselben GitHub-Repository.
