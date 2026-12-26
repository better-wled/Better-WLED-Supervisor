// The network is always there; PORT says where the app is, or that it cannot be reached.
void startNetwork() {}
void networkReady() {}
void connect(size_t) {}
bool online() { return getenv("OFFLINE") == nullptr; }
size_t networks() { return 1; }
