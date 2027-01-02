#include "desktop_entry.h"
#include "startup_ack.h"
#include <QCoreApplication>
#include <QEventLoop>
#include <QFile>
#include <QLocalServer>
#include <QProcess>
#include <QTemporaryDir>
#include <stdexcept>

namespace {
void require(bool condition, const char *description) {
  if (!condition)
    throw std::runtime_error(description);
}

void testAutostart(const QString &path) {
  // Unabhängige historische Alt-Fixture inkl. Leerzeichen, %, Backslash und
  // Anführungs-/Shell-Sonderzeichen (Stand vor doppeltem Desktop-Escaping).
  const QString launcher =
      "/home/Name %f\\test$\"`/.local/bin/stillepost";
  const QByteArray historicalLegacy =
      "[Desktop Entry]\n"
      "Type=Application\n"
      "Name=Stille Post\n"
      "Exec=\"/home/Name %f\\\\test\\$\\\"\\`/.local/bin/stillepost\" --background\n"
      "Terminal=false\n";
  const QByteArray expectedCurrent =
      "[Desktop Entry]\n"
      "Type=Application\n"
      "Name=Stille Post\n"
      "Exec=\"/home/Name %%f\\\\\\\\test\\\\$\\\\\"\\\\`/.local/bin/stillepost\" --background\n"
      "Terminal=false\n";

  require(autostartEntry(launcher) == expectedCurrent,
          "Aktueller Autostart-Generator weicht von der unabhängigen Soll-Fixture ab.");
  require(!autostartEnabled(path), "Fehlender Autostart gilt als aktiv.");

  // Historische Datei wird auf das aktuelle Format migriert.
  require(saveAutostartEntry(path, historicalLegacy),
          "Historische Alt-Fixture konnte nicht geschrieben werden.");
  require(migrateAutostartEntry(path, launcher) &&
              readAutostartEntry(path) == expectedCurrent,
          "Unveränderter historischer Autostart wurde nicht übernommen.");
  require(autostartEnabled(path), "Migrierter Autostart gilt als deaktiviert.");

  // Bereits korrekt maskierte Datei bleibt unverändert.
  require(migrateAutostartEntry(path, launcher) &&
              readAutostartEntry(path) == expectedCurrent,
          "Bereits migrierter Autostart wurde unerwartet verändert.");

  // Manuell geänderte historische Datei wird nicht überschrieben.
  const QByteArray customized = historicalLegacy + "Hidden = true\n";
  require(saveAutostartEntry(path, customized),
          "Manuell geänderte Fixture konnte nicht geschrieben werden.");
  require(migrateAutostartEntry(path, launcher) &&
              readAutostartEntry(path) == customized,
          "Manuell deaktivierter Autostart wurde überschrieben.");
  require(!autostartEnabled(path),
          "Autostart mit 'Hidden = true' gilt fälschlich als aktiv.");

  // Freedesktop-Schreibweisen mit Leerzeichen um '=' und Kommentaren prüfen.
  const QByteArray spacedEnabled =
      "[Desktop Entry]\n"
      "# Hidden = true\n"
      "Type = Application\n"
      "Exec = \"/usr/bin/stillepost\" --background\n"
      "Hidden = false\n"
      "X-GNOME-Autostart-enabled = true\n";
  require(saveAutostartEntry(path, spacedEnabled) && autostartEnabled(path),
          "Gültiger Eintrag mit Leerzeichen um '=' wurde nicht als aktiv erkannt.");

  const QByteArray spacedGnomeDisabled =
      "[Desktop Entry]\n"
      "Exec = \"/usr/bin/stillepost\" --background\n"
      "X-GNOME-Autostart-enabled = false\n";
  require(saveAutostartEntry(path, spacedGnomeDisabled) && !autostartEnabled(path),
          "Deaktivierter GNOME-Schalter mit Leerzeichen wurde nicht erkannt.");

  const QByteArray emptyExec =
      "[Desktop Entry]\n"
      "Exec =   \n";
  require(saveAutostartEntry(path, emptyExec) && !autostartEnabled(path),
          "Leeres Exec-Feld gilt fälschlich als aktiv.");
}

QProcess *startHelper(const QString &program, const QStringList &arguments,
                      const QString &ackPath) {
  auto *client = new QProcess;
  auto environment = QProcessEnvironment::systemEnvironment();
  if (!ackPath.isEmpty())
    environment.insert("STILLEPOST_STARTUP_ACK", ackPath);
  client->setProcessEnvironment(environment);
  client->start(program, arguments);
  return client;
}

int waitForHelper(QProcess &client, int timeoutMs = 5000) {
  QEventLoop loop;
  QTimer::singleShot(timeoutMs, &loop, &QEventLoop::quit);
  QObject::connect(&client, &QProcess::finished, &loop, &QEventLoop::quit);
  if (client.state() != QProcess::NotRunning)
    loop.exec();
  require(client.state() == QProcess::NotRunning,
          "Hilfsprozess hat innerhalb des Zeitlimits nicht beendet.");
  return client.exitCode();
}

QByteArray readAll(const QString &path) {
  QFile file(path);
  if (!file.open(QIODevice::ReadOnly))
    return {};
  return file.readAll();
}

void testConfirmedHandoffWritesHandoffAck(const QTemporaryDir &temp,
                                          const QString &program) {
  QLocalServer server;
  require(server.listen(temp.filePath("confirmed")), "Test-Socket fehlt.");
  QByteArray dispatched;
  QObject::connect(&server, &QLocalServer::newConnection, &server, [&] {
    while (auto *peer = server.nextPendingConnection()) {
      acceptStartup(peer, [&](QByteArray command) {
        dispatched = command;
        return true;
      });
    }
  });
  const auto ack = temp.filePath("confirmed.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", server.fullServerName(), "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == 0, "Lokale Übergabe hat keine ausdrückliche Bestätigung erhalten.");
  require(dispatched == "show" && readAll(ack) == "handoff",
          "Übergabe hat nicht ausdrücklich 'handoff' quittiert.");
}

void testLiveLegacyServerHandsOff(const QTemporaryDir &temp,
                                  const QString &program) {
  QLocalServer server;
  require(server.listen(temp.filePath("legacy")), "Legacy-Test-Socket fehlt.");
  QByteArray dispatched;
  QObject::connect(&server, &QLocalServer::newConnection, &server, [&] {
    while (auto *peer = server.nextPendingConnection()) {
      QObject::connect(peer, &QLocalSocket::readyRead, &server, [&, peer] {
        const auto command = peer->read(16);
        if (command == "show" || command == "toggle")
          dispatched = command;
        // Altversion schließt ohne Antwort, bleibt aber weiter aktiv.
        peer->disconnectFromServer();
        peer->deleteLater();
      });
    }
  });
  const auto ack = temp.filePath("legacy.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", server.fullServerName(), "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == 0 && dispatched == "show",
          "Übergabe an lebende Altversion ist fehlgeschlagen.");
  require(!QFileInfo::exists(ack),
          "Unbestätigte Alt-Übergabe darf kein 'handoff' schreiben.");
}

void testReplacementServerAfterSilentEofReceivesShow(const QTemporaryDir &temp,
                                                     const QString &program) {
  const auto socketPath = temp.filePath("replaced");
  QLocalServer oldServer;
  require(oldServer.listen(socketPath), "Austausch-Altsocket fehlt.");
  QLocalServer newServer;
  QByteArray dispatched;
  QObject::connect(&oldServer, &QLocalServer::newConnection, &oldServer, [&] {
    while (auto *peer = oldServer.nextPendingConnection()) {
      // Simuliert: Altinstanz bricht stumm ab und eine neue Instanz übernimmt
      // sofort denselben Socket, bevor die Legacy-Probe eintrifft.
      peer->disconnectFromServer();
      peer->deleteLater();
      oldServer.close();
      QLocalServer::removeServer(socketPath);
      if (newServer.listen(socketPath)) {
        QObject::connect(&newServer, &QLocalServer::newConnection, &newServer, [&] {
          while (auto *nextPeer = newServer.nextPendingConnection()) {
            acceptStartup(nextPeer, [&](QByteArray command) {
              dispatched = command;
              return true;
            });
          }
        });
      }
    }
  });
  const auto ack = temp.filePath("replaced.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", socketPath, "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == 0,
          "Nach Socket-Übernahme durch neue Instanz scheiterte die Übergabe.");
  require(dispatched == "show" && readAll(ack) == "handoff",
          "show-Aufruf ging beim Wechsel auf neue Instanz verloren.");
}

void testRejectedStartupNotTreatedAsLegacy(const QTemporaryDir &temp,
                                           const QString &program) {
  QLocalServer server;
  require(server.listen(temp.filePath("rejected")), "Test-Socket fehlt.");
  QObject::connect(&server, &QLocalServer::newConnection, &server, [&] {
    while (auto *peer = server.nextPendingConnection()) {
      acceptStartup(peer, [&](QByteArray) { return false; });
    }
  });
  const auto ack = temp.filePath("rejected.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", server.fullServerName(), "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == startupHandoffFailedExitCode,
          "Abgelehnte Übergabe wurde nicht als Übergabefehler gemeldet.");
  require(!QFileInfo::exists(ack),
          "Abgelehnte Übergabe darf keine Startbestätigung schreiben.");
}

void testDrainingServerAllowsPrimaryTakeover(const QTemporaryDir &temp,
                                             const QString &program) {
  QLocalServer server;
  const auto socketPath = temp.filePath("draining");
  require(server.listen(socketPath), "Draining-Test-Socket fehlt.");
  // Simuliert eine auslaufende Altinstanz: Verbindung wird angenommen, aber
  // nicht beantwortet, bis der alte Prozess nach kurzer Zeit schließt.
  QList<QLocalSocket *> silentPeers;
  QObject::connect(&server, &QLocalServer::newConnection, &server, [&] {
    while (auto *peer = server.nextPendingConnection())
      silentPeers.append(peer);
  });
  QTimer::singleShot(350, &server, [&] {
    server.close();
    for (auto *peer : silentPeers)
      peer->deleteLater();
    silentPeers.clear();
  });

  const auto ack = temp.filePath("draining.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", socketPath, "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == 42,
          "Neustart übernahm nach auslaufender Altinstanz nicht als Primärinstanz.");
  require(readAll(ack) == "ready",
          "Übernommene Primärinstanz schrieb keine 'ready'-Bestätigung.");
}

void testUnresponsiveServerReturnsHandoffFailed(const QTemporaryDir &temp,
                                                const QString &program) {
  QLocalServer server;
  const auto socketPath = temp.filePath("hung");
  require(server.listen(socketPath), "Hung-Test-Socket fehlt.");
  QList<QLocalSocket *> silentPeers;
  QObject::connect(&server, &QLocalServer::newConnection, &server, [&] {
    while (auto *peer = server.nextPendingConnection())
      silentPeers.append(peer);
  });

  const auto ack = temp.filePath("hung.ack");
  std::unique_ptr<QProcess> client(
      startHelper(program, {"resolve", socketPath, "show"}, ack));
  const int code = waitForHelper(*client);
  require(code == startupHandoffFailedExitCode,
          "Hängende Altinstanz lieferte keinen Übergabefehler (Exit 75).");
  require(!QFileInfo::exists(ack),
          "Hängende Übergabe schrieb fälschlich eine Startbestätigung.");

  // Auch --toggle darf bei ausbleibender Antwort nicht still erfolgreich sein.
  std::unique_ptr<QProcess> toggleClient(
      startHelper(program, {"resolve", socketPath, "toggle"}, ack));
  const int toggleCode = waitForHelper(*toggleClient);
  require(toggleCode == startupHandoffFailedExitCode,
          "--toggle lieferte bei hängender Instanz keinen Übergabefehler.");

  for (auto *peer : silentPeers)
    peer->deleteLater();
}
} // namespace

int main(int argc, char **argv) {
  QCoreApplication app(argc, argv);
  if (app.arguments().size() == 4 && app.arguments()[1] == "resolve") {
    QLocalServer server;
    const auto socket = app.arguments()[2];
    const auto command = app.arguments()[3].toUtf8();
    switch (resolveStartupInstance(server, socket, command, 700, 180, 150, 50)) {
    case StartupResolution::HandedOff:
      return 0;
    case StartupResolution::HandoffFailed:
      return startupHandoffFailedExitCode;
    case StartupResolution::ListenFailed:
      return 1;
    case StartupResolution::BecomePrimary:
      confirmStartup("ready");
      return 42;
    }
  }
  try {
    QTemporaryDir temp(QDir::tempPath() + "/s-XXXXXX");
    require(temp.isValid(), "Temporärer Testordner fehlt.");
    testAutostart(temp.filePath("autostart/stillepost.desktop"));
    testConfirmedHandoffWritesHandoffAck(temp, app.applicationFilePath());
    testLiveLegacyServerHandsOff(temp, app.applicationFilePath());
    testReplacementServerAfterSilentEofReceivesShow(temp, app.applicationFilePath());
    testRejectedStartupNotTreatedAsLegacy(temp, app.applicationFilePath());
    testDrainingServerAllowsPrimaryTakeover(temp, app.applicationFilePath());
    testUnresponsiveServerReturnsHandoffFailed(temp, app.applicationFilePath());
  } catch (const std::exception &error) {
    qCritical().noquote() << error.what();
    return 1;
  }
}
