#pragma once
#include <arpa/inet.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
// Arduino's client, over a real connection.
class WiFiClient {
  int fd = -1;
public:
  ~WiFiClient() { stop(); }
  void stop() { if (fd >= 0) close(fd); fd = -1; }
  void setTimeout(int) {}
  bool connect(const char* host, int port) {
    stop();
    fd = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in to{}; to.sin_family = AF_INET; to.sin_port = htons(port); inet_pton(AF_INET, host, &to.sin_addr);
    if (::connect(fd, (sockaddr*)&to, sizeof(to)) == 0) return true;
    stop(); return false;
  }
  void print(const char* text) { if (send(fd, text, strlen(text), MSG_NOSIGNAL) < 0) stop(); }
  int available() {
    char c; pollfd p{fd, POLLIN, 0};
    return fd >= 0 && poll(&p, 1, 0) > 0 && recv(fd, &c, 1, MSG_PEEK) == 1;
  }
  bool connected() {
    char c; pollfd p{fd, POLLIN, 0};
    return fd >= 0 && !(poll(&p, 1, 0) > 0 && recv(fd, &c, 1, MSG_PEEK) <= 0);
  }
  int read() { unsigned char c; return recv(fd, &c, 1, 0) == 1 ? c : -1; }
};
