# Memolumen für Home Assistant

[![In HACS öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=rolhan95&repository=memolumen-homeassistant&category=integration)

Integration für [Home Assistant](https://www.home-assistant.io/), die einen **Memolumen-Bilderrahmen** (digitaler Bilderrahmen für Windows-Tablets) direkt einbindet – ohne MQTT-Broker. Installation über [HACS](https://hacs.xyz/).

*English summary below.*

## Bilder

Alle Bilder zeigen nachgebildete Geräte und Beispielwerte. Ein Klick vergrößert das Bild.

<a href="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/dashboard.png"><img src="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/dashboard.png" alt="Dashboard mit Bildschirm, Helligkeit, Diashow-Tasten und Sensoren des Rahmens" width="860"></a>

| Einrichtung | Gerät | Optionen |
| :---: | :---: | :---: |
| <a href="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/setup.png"><img src="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/setup.png" alt="Einrichtungsdialog mit Adresse, API-Token und Zertifikatsprüfung" width="270"></a> | <a href="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/device.png"><img src="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/device.png" alt="Geräteseite des Rahmens mit Bedienelementen und Sensoren" width="270"></a> | <a href="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/options.png"><img src="https://raw.githubusercontent.com/rolhan95/memolumen-homeassistant/main/docs/images/options.png" alt="Optionen mit Bewegungsmeldern sowie Betrieb und Zeitplan" width="270"></a> |

## Voraussetzungen

- Memolumen **3.0.0 oder neuer** auf dem Tablet
- Home Assistant **2025.8** oder neuer, HACS
- Adresse der Memolumen-Weboberfläche (z. B. `https://192.168.1.50:8443`) und der **API-Token** aus Memolumen (*Home Assistant → Steuerung per REST*)

## Installation

**Am schnellsten mit den beiden Knöpfen** (HACS muss installiert sein):

1. Repository in HACS öffnen, **Herunterladen** wählen und Home Assistant neu starten:

   [![In HACS öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=rolhan95&repository=memolumen-homeassistant&category=integration)

2. Nach dem Neustart die Einrichtung starten:

   [![Integration einrichten](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=memolumen)

Beim ersten Mal fragt die Seite von „My Home Assistant“ nach der Adresse Ihres Home Assistant.

Von Hand geht es so:

1. In Home Assistant **HACS → ⋮ → Benutzerdefinierte Repositories** öffnen.
2. `https://github.com/rolhan95/memolumen-homeassistant` eintragen, Typ **Integration**, hinzufügen.
3. **Memolumen** in HACS suchen, herunterladen und Home Assistant neu starten.
4. **Einstellungen → Geräte & Dienste → Integration hinzufügen → Memolumen**.
5. Adresse und API-Token eintragen und **Zertifikat prüfen** eingeschaltet lassen. Hat der Rahmen ein eigenes Zertifikat (Normalfall), zeigt Home Assistant dessen Fingerabdruck zum Bestätigen und merkt es sich. Mehr dazu unter [Verbindung und Zertifikat](#verbindung-und-zertifikat).

Ohne HACS: den Ordner `custom_components/memolumen` nach `config/custom_components/` in Home Assistant kopieren und Home Assistant neu starten.

> MQTT in Memolumen und diese Integration nicht gleichzeitig nutzen – sonst erscheint der Rahmen doppelt.

## Funktionen

| Art | Entitäten |
|---|---|
| Schalter | Bildschirm, Abwesenheitsmodus, Zeitplan |
| Zahl | Helligkeit (0–100 %) |
| Sensoren | Umgebungslicht, Anzahl Fotos, nächstes Einschalten, Version |
| Bewegung | Bewegungsmelder der Kamera (wenn in Memolumen aktiviert) |
| Tasten | nächstes/vorheriges Foto, Diashow anhalten/fortsetzen, Einblendung schließen, App neu starten |
| Benachrichtigung | Nachricht als Banner auf dem Rahmen (`notify.send_message`) |

**Aktionen:** `memolumen.show_camera` (Kamera einblenden), `memolumen.show_image` (Bild einblenden), `memolumen.notify` (Nachricht anzeigen), `memolumen.dismiss` (Einblendung schließen), `memolumen.display_on_for` (Bildschirm vorübergehend einschalten). Ohne Angabe eines Geräts gelten sie für alle Memolumen-Rahmen.

Löst ein Benutzer ohne Administratorrechte eine Aktion aus, muss er die Entitäten des Rahmens bedienen dürfen, bei `memolumen.show_camera` auch die Kamera sehen. Automationen sind davon nicht betroffen. Ist einer von mehreren Rahmen nicht erreichbar, führen die übrigen die Aktion trotzdem aus.

## Verbindung und Zertifikat

Memolumen stellt sich bei der Installation ein eigenes Zertifikat aus. Ab Version 2.1.0 merkt sich die Integration dessen Zertifizierungsstelle und sendet den API-Token nur noch an diesen Rahmen.

- **Schon eingerichtete Rahmen:** Das geschieht beim ersten Start nach dem Update von selbst, es ist nichts zu tun. Leitet der Rahmen eine eingetragene `http://`-Adresse auf HTTPS um, übernimmt die Integration die HTTPS-Adresse. Lässt sich die Verbindung nicht absichern (kein HTTPS oder eigenes Zertifikat in Memolumen), läuft der Rahmen wie bisher, und im Protokoll steht bei jedem Start eine Warnung.
- **Zertifikat geändert:** Nach einer Neuinstallation von Memolumen oder des Tablets fragt Home Assistant nach, bevor es den Rahmen wieder annimmt. Hast du nichts neu installiert, nicht bestätigen: Dann antwortet unter der Adresse ein anderes Gerät.
- **Adresse, Token oder Prüfung ändern:** *Einstellungen → Geräte & Dienste → Memolumen → ⋮ → Neu konfigurieren*. Geräte, Entitäten und Optionen bleiben erhalten.
- **Eigenes Zertifikat in Memolumen:** Es wird mit den Zertifizierungsstellen geprüft, die Home Assistant kennt. Die Adresse muss so eingetragen sein, wie sie im Zertifikat steht.
- **Ohne HTTPS:** Ist HTTPS im Rahmen ausgeschaltet, `http://…` eintragen und **Zertifikat prüfen** ausschalten. Der API-Token geht dann unverschlüsselt durchs Heimnetz.

**Fingerabdruck vergleichen:** Am Tablet im Browser `https://localhost:8443/memolumen-ca.crt` herunterladen und in PowerShell im Ordner *Downloads* ausführen:

```powershell
certutil -dump memolumen-ca.crt | Select-String "Zertifikathash\(sha256\)|Cert Hash\(sha256\)"
```

Die Zeichenfolge muss mit der in Home Assistant übereinstimmen (ohne Doppelpunkte, Groß- und Kleinschreibung egal).

Gerät und Entitäten behalten ihre Kennung, auch wenn das Tablet umbenannt wird.

## Betrieb & Zeitplan

Im aufklappbaren Bereich **Betrieb & Zeitplan** der Optionen legst du fest, wann der Rahmen an ist – ohne eigene Automation, Memolumen setzt es selbst um:

| Feld | Bedeutung |
|---|---|
| Betriebsart | **Zeitplan** (an in den Zeiträumen), **Immer an** oder **Nur bei Bewegung** (an bei Bewegung, aus nach der Zeit ohne Bewegung) |
| Ausschalten ohne Bewegung nach | z. B. 30 min; bei „Nur bei Bewegung“ Pflicht, bei „Zeitplan“ optional (0 = nie) |
| Art des Ausschaltens | schwarzer Bildschirm oder Display aus |
| Nachts bei Bewegung einschalten / Dauer | nur bei „Zeitplan“: Bewegung außerhalb der Zeiträume schaltet vorübergehend ein |
| Verhalten außerhalb des Zeitplans | schwarzer Bildschirm, Display aus, Energiesparmodus, Ruhezustand (in den beiden letzten ist der Rahmen nicht erreichbar, auch nicht für Türklingel und Bewegungsmelder) |
| Zeitraum 1–3 | Wochentage sowie Ein- und Ausschaltzeit; über Mitternacht möglich |

Die Werte werden beim Öffnen aus dem Rahmen gelesen und beim Speichern dorthin übertragen. Für „Nur bei Bewegung“ braucht es einen gekoppelten Bewegungsmelder (unten) oder die Kamera am Tablet. Der Bereich erscheint ab **Memolumen 3.0.0**. Der Schalter „Zeitplan“ am Gerät schaltet den Zeitplan weiterhin direkt ein und aus.

## Bewegungsmelder im Raum

Unter **Einstellungen → Geräte & Dienste → Memolumen → Konfigurieren → Bewegungsmelder im Raum** wählst du einen oder mehrere Bewegungs- oder Präsenzmelder (Binärsensoren) aus dem Raum, in dem der Rahmen steht. Meldet einer Bewegung, wendet Memolumen die Regeln aus seinem Reiter *Bewegung* an: nachts bei Bewegung einschalten, wie lange an bleiben, tagsüber ausschalten, wenn längere Zeit keine Bewegung war. Die Kamera am Tablet muss dafür nicht eingeschaltet sein. Bleibt ein Melder auf „an“ (Präsenz), wird die Bewegung jede Minute erneut gemeldet. Die eigenen Entitäten des Rahmens werden nicht angeboten (keine Rückkopplung).

Die Kopplung läuft im Hintergrund und hält den Start von Home Assistant nicht auf. Ist der Rahmen gerade nicht erreichbar, versucht es die Integration nach jeder erfolgreichen Statusabfrage (alle 10 Sekunden) und bei jeder Bewegung erneut, bis es klappt. Nach einem Ausfall des Rahmens koppelt sie von selbst neu. Steht ein Melder in diesem Moment auf „an“, wird die Bewegung sofort gemeldet. Im Protokoll erscheint pro Ausfall höchstens eine Warnung. Ist Memolumen zu alt, steht das einmal im Protokoll; nach dem Aktualisieren koppelt die Integration, sobald der Rahmen wieder erreichbar ist, spätestens nach dem Neuladen.

Benötigt **Memolumen 3.0.0** oder neuer. Feld leeren oder Integration entfernen hebt die Kopplung in Memolumen wieder auf.

## Türklingel

Unter **Einstellungen → Geräte & Dienste → Memolumen → Konfigurieren** wählst du:

| Feld | Bedeutung |
|---|---|
| Auslöser (Türklingel) | eine oder mehrere Entitäten: Binärsensor (zählt beim Wechsel auf „an“), Ereignis-Entität, Taste, `input_boolean`, Schalter |
| Kamera | diese Kamera wird beim Klingeln eingeblendet |
| Anzeigedauer | Standard 60 s |
| Titel / Untertitel | Text der Einblendung, z. B. „Es klingelt an der Haustür“ |
| Sperrzeit | weitere Auslösungen in dieser Zeit werden ignoriert (Standard 10 s) |

### Klingel per Webhook (z. B. Shelly)

Alternativ oder zusätzlich zu den Entitäten kann ein Gerät im Heimnetz die Klingel über einen Webhook auslösen:

1. In den Optionen **Klingel per Webhook** einschalten. Die **Webhook-ID** ist mit einer zufälligen ID vorbelegt und frei änderbar (Buchstaben, Ziffern, `-`, `_`).
2. Nach dem Speichern erscheint die Adresse als Benachrichtigung in Home Assistant (und beim nächsten Öffnen oben im Optionsdialog), z. B. `http://homeassistant.local:8123/api/webhook/<ID>`.
3. Im Shelly eintragen:
   - **Shelly Plus/Pro/Gen3/Gen4:** Weboberfläche → Actions → neue Aktion → Auslöser „Input toggled on“ bzw. „Button push“ → Webhook/URL aufrufen.
   - **Shelly Gen1:** Settings → I/O URL actions → „Button switched ON url“ bzw. „Button short press url“.

Der Webhook nimmt GET und POST an, nur aus dem Heimnetz, und beachtet die Sperrzeit. Die ID ist sein einziger Schutz: Wer sie kennt oder errät, kann klingeln. Am besten die vorgeschlagene zufällige ID behalten. Ist im Shelly schon eine Webhook-Adresse aus einer eigenen Automation eingetragen, kannst du deren ID übernehmen – die Automation vorher deaktivieren, sonst meldet der Dialog „Webhook-ID wird schon verwendet“.

Danach erscheint am Gerät die Taste **Türklingel testen**. Wechsel von „nicht verfügbar“ (z. B. nach einem Neustart des Klingelmoduls) lösen nicht aus. Eine eigene Automation für die Klingel ist damit nicht mehr nötig – nutzt du schon eine, eine von beiden abschalten, sonst wird die Kamera doppelt angefordert.

## Aktion im eigenen Skript

Beispiel – Türkamera beim Klingeln per Automation:

```yaml
action: memolumen.show_camera
data:
  camera: camera.haustuer
  duration: 45
  title: Es klingelt
```

Damit Memolumen das Kamerabild abrufen kann, müssen in Memolumen unter *Home Assistant → Verbindung zu Home Assistant* die Adresse von Home Assistant und ein langlebiges Zugriffstoken eingetragen sein.

Ändert sich der API-Token in Memolumen, fordert Home Assistant zur erneuten Anmeldung auf.

## Teststand

**Automatisch getestet** (mit einem nachgebildeten Rahmen, Home Assistant 2026.10 und 2026.12): Kopplung der Bewegungsmelder bei Verbindungsabbruch, Ausfall und Rückkehr des Rahmens, zu alter Memolumen-Version und falschem Token, Melden der Bewegung, Entladen, geänderte Optionen, erneute Anmeldung, Zertifikatsprüfung beim Einrichten, Absichern schon eingerichteter Rahmen, gewechseltes Zertifikat, Neu konfigurieren, Berechtigungen der Aktionen.

**Noch nicht getestet:** Version 2.1.0 an einem echten Rahmen, echtes Klingeln über Sensor und Shelly-Webhook, erneute Anmeldung bei geändertem Token am echten Rahmen, Home Assistant 2025.8 bis 2026.9.

---

## English

Home Assistant integration for the **Memolumen** picture frame app (requires Memolumen 3.0.0+ and Home Assistant 2025.8+). Install via HACS → Custom repositories → `https://github.com/rolhan95/memolumen-homeassistant` (type *Integration*), restart Home Assistant, then add the **Memolumen** integration with the frame address (e.g. `https://192.168.1.50:8443`) and the API token shown in Memolumen under *Home Assistant → Control via REST*. Operation & schedule: set mode (schedule / always on / motion only), time without motion, night behaviour and up to three periods directly in the options (requires Memolumen 3.0.0+). Motion: pair one or more motion/presence sensors of the room (requires Memolumen 3.0.0+); Memolumen then applies its motion rules without the tablet camera. Pairing runs in the background, is retried until it succeeds and is renewed after the frame was unreachable; a sensor that is on at that moment is reported immediately. Doorbell: in the integration options pick one or more trigger entities and/or a webhook (e.g. for a Shelly) and a camera – the frame then shows the camera when the doorbell rings (with a test button). Provides switches (screen, away mode, schedule), brightness, sensors, motion, buttons, a notify entity and the actions `memolumen.show_camera`, `memolumen.show_image`, `memolumen.notify`, `memolumen.dismiss`, `memolumen.display_on_for`.

Certificate: keep *Verify certificate* turned on. Memolumen normally has its own certificate; Home Assistant shows its fingerprint for confirmation, remembers it and then sends the API token only to this frame. Frames that were set up before version 2.1.0 are secured automatically at the first start after the update. If the certificate changes later (Memolumen or the tablet reinstalled), Home Assistant asks first. Change address, token or certificate check under *Settings → Devices & services → Memolumen → ⋮ → Reconfigure*.

Covered by automated tests (simulated frame, Home Assistant 2026.10 and 2026.12): pairing of motion sensors with dropped connections, outage and return of the frame, outdated Memolumen version and wrong token, motion reports, unloading, changed options, re-authentication, certificate check during setup, securing frames that were set up earlier, changed certificate, reconfiguration, permissions of the actions.

Not yet tested: version 2.1.0 with a real frame, a real doorbell ring via sensor and Shelly webhook, re-authentication after a changed token with a real frame, Home Assistant 2025.8 to 2026.9.

## Lizenz

MIT – © 2026 rolhan95
