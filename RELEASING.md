# Release veröffentlichen

Die Versionsnummer in `pyproject.toml` und `config.yaml` gleich halten. Tests und Demo ausführen, Git-Tag `v<version>` und GitHub-Release veröffentlichen.

## PyPI

Beim ersten Release einen [Pending Publisher](https://pypi.org/manage/account/publishing/) auf PyPI einrichten.

| Feld | Wert |
| --- | --- |
| PyPI project name | `wallbox-rabot` |
| Owner | `aegners` |
| Repository name | `wallbox-rabot` |
| Workflow name | `publish-pypi.yml` |
| Environment name | `pypi` |

Danach unter **GitHub → Actions → Publish to PyPI → Run workflow** den veröffentlichten Tag auswählen oder eintragen. Der Workflow baut und prüft das Paket, bevor der getrennte Publish-Job per Trusted Publishing hochlädt. GitHub-Secrets mit dauerhaftem PyPI-Token werden dafür nicht benötigt.

Für einen manuellen Upload lassen sich Wheel und Quelldistribution mit `python3 -m build` erzeugen und mit `python3 -m twine check --strict dist/*` prüfen. Einen berechtigten PyPI-Token ausschließlich in der lokalen Twine-Passwortabfrage eingeben.
