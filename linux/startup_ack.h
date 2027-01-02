#pragma once

#include <QDeadlineTimer>
#include <QLocalServer>
#include <QLocalSocket>
#include <QLockFile>
#include <QSaveFile>
#include <QThread>
#include <QTimer>
#include <functional>
#include <memory>
#include <optional>
#include <utility>

inline constexpr int startupHandoffFailedExitCode = 75;
inline constexpr char startupReply[] = "accepted\n";
inline constexpr char startupRejected[] = "rejected\n";

inline void confirmStartup(const QByteArray &status = "ready") {
  const auto path = qEnvironmentVariable("STILLEPOST_STARTUP_ACK");
  if (path.isEmpty())
    return;
  QSaveFile ack(path);
  if (ack.open(QIODevice::WriteOnly) && ack.write(status) == status.size())
    ack.commit();
}

enum class StartupHandoff { Failed, Legacy, Confirmed };
enum class StartupResolution {
  BecomePrimary,
  HandedOff,
  HandoffFailed,
  ListenFailed,
};

inline StartupHandoff forwardStartup(QLocalSocket &peer,
                                     const QByteArray &command,
                                     int replyTimeoutMs = 1200) {
  if (peer.write(command) != command.size() ||
      (peer.bytesToWrite() && !peer.waitForBytesWritten(500)))
    return StartupHandoff::Failed;

  QDeadlineTimer deadline(replyTimeoutMs);
  QByteArray reply;
  do {
    reply += peer.readAll();
    if (reply == startupReply)
      return StartupHandoff::Confirmed;
    if (!QByteArray(startupReply).startsWith(reply))
      return StartupHandoff::Failed;
    // Ältere Instanzen schließen nach dem Lesen, ohne zu antworten.
    // Neue Instanzen antworten bei Ablehnung ausdrücklich mit startupRejected.
    if (peer.state() == QLocalSocket::UnconnectedState)
      return reply.isEmpty() ? StartupHandoff::Legacy : StartupHandoff::Failed;
  } while (!deadline.hasExpired() &&
           peer.waitForReadyRead(int(deadline.remainingTime())));
  reply += peer.readAll();
  if (reply == startupReply)
    return StartupHandoff::Confirmed;
  return reply.isEmpty() && peer.state() == QLocalSocket::UnconnectedState
             ? StartupHandoff::Legacy
             : StartupHandoff::Failed;
}

inline bool isNoActiveServerError(QLocalSocket::LocalSocketError error) {
  return error == QLocalSocket::ServerNotFoundError ||
         error == QLocalSocket::ConnectionRefusedError;
}

// Prüft nach einem stummen EOF, ob noch ein lebender Alt-Server (ohne
// Bestätigungsprotokoll) lauscht. Ein beendeter Vorgänger schließt den
// Client-Socket ebenfalls ohne Antwort; sein Listener fehlt dann. Hat
// inzwischen eine neue Instanz übernommen, antwortet sie auf "ping" mit
// startupRejected statt stumm zu schließen — dann darf "show" nicht verloren
// gehen und wird erneut zugestellt.
inline bool confirmLiveLegacyServer(const QString &socket) {
  QThread::msleep(20);
  QLocalSocket probe;
  probe.connectToServer(socket);
  if (!probe.waitForConnected(100))
    return false;
  // Harmloses Nicht-Kommando senden, damit ältere Server die Verbindung
  // über ihren readyRead-Handler ohne Antwort schließen und freigeben.
  if (probe.write("ping") != 4 ||
      (probe.bytesToWrite() && !probe.waitForBytesWritten(50)))
    return false;
  QDeadlineTimer deadline(150);
  QByteArray reply;
  do {
    reply += probe.readAll();
    if (!reply.isEmpty())
      return false;
    if (probe.state() == QLocalSocket::UnconnectedState)
      return true;
  } while (!deadline.hasExpired() &&
           probe.waitForReadyRead(int(deadline.remainingTime())));
  reply += probe.readAll();
  return reply.isEmpty() && probe.state() == QLocalSocket::UnconnectedState;
}

// Koordiniert Übergabe an eine laufende Instanz und den sicheren Primärstart.
// Bei einer auslaufenden Altinstanz wiederholt "show" begrenzt, statt sofort
// mit Fehler zu beenden und damit eine Update-Rücknahme auszulösen.
inline StartupResolution resolveStartupInstance(
    QLocalServer &server, const QString &socket, const QByteArray &command,
    int retryBudgetMs = 8500, int replyTimeoutMs = 1200,
    int connectTimeoutMs = 200, int retryPauseMs = 150) {
  const bool allowRetry = command == "show";
  QDeadlineTimer budget(retryBudgetMs);

  auto boundedTimeout = [&](int limitMs) -> int {
    if (!allowRetry)
      return limitMs;
    return qMin(limitMs, int(qMax<qint64>(1, budget.remainingTime())));
  };

  auto waitBeforeRetry = [&]() -> bool {
    if (!allowRetry || budget.hasExpired())
      return false;
    const auto pause =
        qMin<qint64>(retryPauseMs, qMax<qint64>(1, budget.remainingTime()));
    QThread::msleep(static_cast<unsigned long>(pause));
    return true;
  };

  auto handleHandoffResult = [&](StartupHandoff handoff)
      -> std::optional<StartupResolution> {
    if (handoff == StartupHandoff::Confirmed) {
      confirmStartup("handoff");
      return StartupResolution::HandedOff;
    }
    if (handoff == StartupHandoff::Legacy && confirmLiveLegacyServer(socket))
      return StartupResolution::HandedOff;
    if (!waitBeforeRetry())
      return StartupResolution::HandoffFailed;
    return std::nullopt;
  };

  for (;;) {
    QLocalSocket client;
    client.connectToServer(socket);
    if (client.waitForConnected(boundedTimeout(connectTimeoutMs))) {
      if (const auto result = handleHandoffResult(
              forwardStartup(client, command, boundedTimeout(replyTimeoutMs))))
        return *result;
      continue;
    }

    if (!isNoActiveServerError(client.error())) {
      // Ein Connect-Timeout allein beweist keinen verwaisten Socket.
      if (!waitBeforeRetry())
        return StartupResolution::HandoffFailed;
      continue;
    }

    // Übernahme und Entfernen eines verwaisten Sockets gegen parallele Starter
    // absichern.
    QLockFile lock(socket + ".lock");
    lock.setStaleLockTime(5000);
    const int lockTimeout =
        qMin(500, int(qMax<qint64>(50, budget.remainingTime())));
    if (!lock.tryLock(lockTimeout)) {
      if (!allowRetry || budget.hasExpired())
        return StartupResolution::HandoffFailed;
      continue;
    }

    QLocalSocket verify;
    verify.connectToServer(socket);
    if (verify.waitForConnected(50)) {
      lock.unlock();
      if (const auto result = handleHandoffResult(
              forwardStartup(verify, command, boundedTimeout(replyTimeoutMs))))
        return *result;
      continue;
    }

    if (!isNoActiveServerError(verify.error())) {
      lock.unlock();
      if (!waitBeforeRetry())
        return StartupResolution::HandoffFailed;
      continue;
    }

    server.setSocketOptions(QLocalServer::UserAccessOption);
    QLocalServer::removeServer(socket);
    const bool listening = server.listen(socket);
    lock.unlock();
    return listening ? StartupResolution::BecomePrimary
                     : StartupResolution::ListenFailed;
  }
}

// QLocalSocket ist ein Bytestrom. Erst das vollständige Kommando nach
// verbindlicher Übernahme bestätigen; Ablehnungen ausdrücklich senden, damit
// Clients sie nicht mit dem stummen Schließen älterer Versionen verwechseln.
inline void acceptStartup(QLocalSocket *peer,
                          std::function<bool(QByteArray)> dispatch) {
  if (!peer)
    return;
  auto pending = std::make_shared<QByteArray>();
  auto finished = std::make_shared<bool>(false);
  QObject::connect(peer, &QLocalSocket::disconnected, peer,
                   &QObject::deleteLater);
  auto replyAndClose = [peer, finished](const char *response) {
    if (*finished)
      return;
    *finished = true;
    peer->write(response);
    peer->flush();
    peer->disconnectFromServer();
  };
  auto receive = [peer, dispatch = std::move(dispatch), pending, finished,
                  replyAndClose] {
    if (*finished)
      return;
    *pending += peer->read(7 - pending->size());
    if (*pending == "toggle" || *pending == "show") {
      const auto command = *pending;
      const bool accepted = dispatch(command);
      replyAndClose(accepted ? startupReply : startupRejected);
    } else if (!QByteArray("toggle").startsWith(*pending) &&
               !QByteArray("show").startsWith(*pending)) {
      replyAndClose(startupRejected);
    }
  };
  QObject::connect(peer, &QLocalSocket::readyRead, peer, receive);
  if (peer->bytesAvailable())
    receive();
  QTimer::singleShot(1500, peer, [replyAndClose] {
    replyAndClose(startupRejected);
  });
}
