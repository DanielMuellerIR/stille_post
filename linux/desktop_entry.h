#pragma once

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QSaveFile>

// Desktop-Escapes werden vor dem Quoting der Exec-Argumente aufgelöst.
inline QByteArray desktopExec(const QString &path, bool legacy = false) {
  QByteArray value = path.toUtf8();
  value.replace("\\", "\\\\").replace("\"", "\\\"").replace("`", "\\`").replace("$", "\\$");
  if (!legacy)
    value.replace("%", "%%").replace("\\", "\\\\").replace("\n", "\\n")
        .replace("\r", "\\r").replace("\t", "\\t");
  return '"' + value + '"';
}

inline QByteArray autostartEntry(const QString &launcher, bool legacy = false) {
  return "[Desktop Entry]\nType=Application\nName=Stille Post\nExec=" +
         desktopExec(launcher, legacy) + " --background\nTerminal=false\n";
}

inline QByteArray readAutostartEntry(const QString &path) {
  QFile entry(path);
  if (!QFileInfo(path).isFile() || !entry.open(QIODevice::ReadOnly))
    return {};
  return entry.read(65536);
}

inline bool autostartEnabled(const QString &path) {
  bool desktopEntry = false;
  bool command = false, hidden = false, disabled = false;
  for (const auto &raw : readAutostartEntry(path).split('\n')) {
    const auto line = raw.trimmed();
    if (line.isEmpty() || line.startsWith('#'))
      continue;
    if (line.startsWith('[')) {
      if (desktopEntry)
        break;
      desktopEntry = line == "[Desktop Entry]";
      continue;
    }
    if (!desktopEntry)
      continue;
    const auto separator = line.indexOf('=');
    if (separator < 0)
      continue;
    const auto key = line.left(separator).trimmed();
    const auto value = line.mid(separator + 1).trimmed();
    if (key == "Exec")
      command = !value.isEmpty();
    else if (key == "Hidden")
      hidden = value == "true";
    else if (key == "X-GNOME-Autostart-enabled")
      disabled = value == "false";
  }
  return command && !hidden && !disabled;
}

inline bool saveAutostartEntry(const QString &path, const QByteArray &content) {
  if (!QDir().mkpath(QFileInfo(path).path()))
    return false;
  QSaveFile file(path);
  return file.open(QIODevice::WriteOnly) && file.write(content) == content.size() && file.commit();
}

inline bool migrateAutostartEntry(const QString &path, const QString &launcher) {
  if (QFileInfo(path).isSymLink())
    return true;
  const auto current = autostartEntry(launcher);
  if (const auto old = autostartEntry(launcher, true);
      old != current && readAutostartEntry(path) == old)
    return saveAutostartEntry(path, current);
  return true;
}
