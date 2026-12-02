# Übersetzungs-Bunny

Ein kleiner Dienst für Paperless-ngx. Er erkennt Deutsch oder Italienisch, übersetzt in die jeweils andere Sprache und erzeugt eine durchsuchbare PDF-Lesefassung mit Absätzen, Tabellen und Seitenbezug. Er legt die Datei mit dem Suffix `_DE` oder `_IT` direkt im konfigurierten pCloud-Ordner ab. Nach fünf Minuten ohne weitere fertige Datei für denselben Empfänger verschickt er eine Sammelmail mit dem Ordnerlink.

## Offline ausprobieren

Für Debian oder Raspberry Pi OS (64 Bit), Python 3.11+ und systemd. Im entpackten Projektverzeichnis:

```sh
sudo apt install python3-venv tesseract-ocr tesseract-ocr-ita tesseract-ocr-deu tesseract-ocr-eng
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

Der Scan unter `demo/prova_IT.pdf` wurde für dieses Projekt aus fünf erfundenen italienischen Zeilen gerastert. Der Test liest die Pixel mit Tesseract, verwendet eine feste deutsche Referenzübersetzung und kontrolliert den Text im generierten PDF. Paperless, OpenAI, pCloud und SMTP sind im Test simuliert. Der Test benötigt nach der Installation weder Internet noch Zugangsdaten.

## Eigener Betrieb

1. Paperless für den Maileingang einrichten. Eine Regel weist autorisierten Dokumenten den Tag **Bunny-Eingang** zu. Zusätzlich **Bunny-Prüfen** anlegen. Ein API-Konto benötigt Lesezugriff auf die vorgesehenen Originale und Tags sowie die Berechtigung für Tagänderungen. Beschränke die Sichtbarkeit dieses Kontos auf diese Dokumente. Nur seit dem ersten Dienststart neu in Paperless angelegte, markierte Dokumente werden verarbeitet.
2. Einen eigenen pCloud-Ordner nur für diese Empfänger einrichten, ein eigenes Konto mit Schreibrecht darauf verwenden und den langen HTTPS-Leselink des Ordners sowie den OAuth-Zugriffstoken bereithalten. Alle Personen mit dem Link können den freigegebenen Ordner einsehen, einschließlich später hinzugefügter Dateien. Für unterschiedliche Empfängerkreise getrennte Ordner und Dienstinstanzen verwenden.
3. SMTP-Zugang mit TLS auf Port 465 und einen OpenAI-Projektschlüssel einrichten. Das Modell muss über die Responses API Bildeingaben und strukturierte JSON-Ausgaben unterstützen. Das Tageslimit zählt versuchte Modellaufrufe je UTC-Tag. Verbrauchte Eingabe- und Ausgabetokens stehen lokal in der Tabelle `calls`.
4. Die Projektdateien für den Dienst installieren. Im Projektverzeichnis ausführen:

```sh
sudo install -d -m 755 /opt/uebersetzungs-bunny
sudo install -m 644 ablage.py bildtext.py cloud.py config.py lesefassung.py mailer.py paperless.py worker.py requirements.txt /opt/uebersetzungs-bunny/
sudo python3 -m venv /opt/uebersetzungs-bunny/.venv
sudo /opt/uebersetzungs-bunny/.venv/bin/python -m pip install --only-binary=:all: -r /opt/uebersetzungs-bunny/requirements.txt
sudo install -d -m 700 /etc/uebersetzungs-bunny
sudo install -m 600 deploy/bunny.example.json /etc/uebersetzungs-bunny/bunny.json
sudoedit /etc/uebersetzungs-bunny/bunny.json
```

Den Befehl für die Beispielkonfiguration nur bei der Ersteinrichtung ausführen. Die JSON-Datei enthält die Zugangsdaten. `cloud_host` ist je nach Konto `eapi.pcloud.com` (EU) oder `api.pcloud.com`. Bei `folder_link` den vollständigen Ordnerlink mit `code=` einsetzen. `paperless_url` endet auf `/api/`; HTTPS verwenden, auf Loopback ist HTTP möglich. `storage_uuid` kann die UUID des Dateisystems für die Betriebsdaten enthalten. Bei leerem Wert entfällt die Mountprüfung.

```sh
/opt/uebersetzungs-bunny/.venv/bin/python -m unittest discover -s tests -v
sudo install -m 644 deploy/bunny.service /etc/systemd/system/bunny.service
sudo systemctl daemon-reload
sudo systemctl enable --now bunny.service
sudo journalctl -u bunny.service -n 25
```

Für den ersten echten Durchlauf den Dienst starten und anschließend den Testscan als neues Paperless-Dokument importieren und markieren. Prüfe Lesefassung, Zielsprache, Dateiname und Mail. Für einen Empfängerwechsel `recipient` und `greeting` mit `sudoedit` anpassen und `sudo systemctl restart bunny.service` ausführen. Bereits eingereihte Nachrichten behalten Empfänger und Anrede.

## Datenfluss und Fehlerfälle

Standardmäßig wird ausschließlich das sichtbare Seitenbild gelesen. Dadurch gelangen verborgene Textschichten und überdeckte Zeichen nicht als Text in Modellanfragen. Bei `use_text_layer: true` werden zusätzlich eingebettete Textblöcke ausgewertet. Aktiviere dies nur für vertrauenswürdige Dokumente mit endgültig angewandten Schwärzungen. Für beide Lesemodi werden getrennte Zwischenspeicher verwendet. Der Dienst versucht bei Scans zuerst lokale OCR. Für schwierige Seiten erhält OpenAI ein Seitenbild plus Lesehilfen. Zur Sprachwahl und Übersetzung werden Textauszüge und Absätze an OpenAI gesendet. Die PDF wird lokal aufgebaut, zu pCloud übertragen und vor dem Maileintrag über den Ordnerlink anhand des Datei-Inhalts verifiziert. SMTP erhält Titel, Dateinamen und Ordnerlink.

systemd stellt Zugangsdaten als Credential bereit. Arbeitsdaten liegen unter `/var/lib/uebersetzungs-bunny/` mit privaten Rechten. SQLite enthält erkannte und übersetzte Texte, Ausgabe-PDF, Zustellstatus, Empfänger und Links. Diese Daten bleiben bis zur administrativen Löschung erhalten. Sichere Datenträger und Sicherungskopien entsprechend. Standardlogs geben Dokument-IDs und Fehlerklassen aus. Bereits abgeschlossene Schritte werden beim nächsten Abruf wiederverwendet.

Verschlüsselte, zu große oder sprachlich uneindeutige Dokumente erhalten den Prüftag. Nach einer Korrektur als neues Dokument importieren. Bei unklarer SMTP-Annahme verbleibt die Nachricht als `pending`; vor einem manuellen Neuversand beim Mailanbieter nachsehen. Fehlende Uploadbestätigungen zuerst im Zielordner prüfen. Der Datenordner ist an die Paperless-Basisadresse und den Absender gebunden. Auch beim Austausch des Paperless-Datenbestands unter derselben Adresse eine neue Instanz mit leerem Datenordner verwenden.

Offene SMTP-Annahmen lassen sich lokal mit `sudo sqlite3 -readonly /var/lib/uebersetzungs-bunny/queue.sqlite3 "SELECT doc,msgid FROM mail WHERE state='pending';"` prüfen (optional Paket `sqlite3`). Mit der Message-ID beim Mailanbieter nachsehen. Steht sicher fest, dass die Mail nicht angenommen wurde, den Dienst stoppen, in dieser Datenbank für genau die geprüfte Dokument-ID den Zustand von `pending` auf `ready` setzen und den Dienst starten. Bei unklarer Annahme den Eintrag belassen.

Die SQLite-Datenbanken gehören zur Dienstinstanz und sollten nur bei gestopptem Dienst gesichert oder bearbeitet werden.

## Veröffentlichungsstand

Der Offline-Test lief unter Python 3.12.16 mit PyMuPDF 1.26.6 (MuPDF 1.26.11) und Tesseract 5.5.0. Dieser ältere Parser diente ausschließlich synthetischen Testdateien. Für die Neuinstallation ist PyMuPDF 2.2 festgelegt. Diese Version und das systemd-Deployment sind auf der Zielplattform noch zu testen. Vor dem Dienststart die Tests im Ziel-venv wiederholen. Die zugehörigen nativen Bibliotheken und deren Sicherheitsmeldungen separat prüfen. Der Worker prüft die geladene MuPDF-Version beim Start und stoppt bei Versionen bis einschließlich 1.28.5 (CVE-2026-112036). Ein Betrieb mit beliebigen Mailanhängen setzt regelmäßige Sicherheitsupdates voraus.

Die Python-Abhängigkeit PyMuPDF bindet den nativen PDF-Parser MuPDF ein. Für die Installation auf der Zielplattform aktuelle kompatible Räder und die Sicherheitsupdates der Distribution prüfen. Die Abhängigkeiten werden separat installiert. PyMuPDF wird vom Anbieter unter AGPL oder einer kommerziellen Lizenz angeboten (https://pymupdf.readthedocs.io/en/latest/about.html).

## Lizenz

Der Übersetzungs-Bunny einschließlich des synthetischen Testscans steht unter der GNU Affero General Public License, Version 3 (SPDX: `AGPL-3.0-only`). Der vollständige Lizenztext steht in [LICENSE](LICENSE).
