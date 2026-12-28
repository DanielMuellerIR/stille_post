#pragma once

#include <QFile>

// Den vom Installer nach der Desktop-Spezifikation kodierten Wert übernehmen.
inline QByteArray installedDesktopExec(const QString &path) {
  QFile entry(path);
  if (!entry.open(QIODevice::ReadOnly))
    return {};
  bool desktopEntry = false;
  while (!entry.atEnd()) {
    auto line = entry.readLine().trimmed();
    if (line.startsWith('['))
      desktopEntry = line == "[Desktop Entry]";
    if (desktopEntry && line.startsWith("Exec="))
      return line.mid(5);
  }
  return {};
}
