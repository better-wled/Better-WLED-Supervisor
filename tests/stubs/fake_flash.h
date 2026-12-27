// The flash, for tests: files in $FILES. What runs is described by the start of the firmware: "<version>;".
std::string flash(const char* name) { return std::string(getenv("FILES") ? getenv("FILES") : ".") + name; }
String flashBegin(size_t) { std::ofstream(flash("/new.bin"), std::ios::binary | std::ios::trunc); return String(); }
String flashCheck(const uint8_t* data, size_t) { return at || data[0] != 'X' ? String() : String("This is no firmware of WLED."); }
String flashWrite(uint8_t* data, size_t size) {
  std::ofstream(flash("/new.bin"), std::ios::binary | std::ios::app).write((const char*)data, size);
  return String();
}
String flashEnd() { std::filesystem::rename(flash("/new.bin"), flash("/running.bin")); return String(); }
void flashStop() { std::filesystem::remove(flash("/new.bin")); }
void restart() { betterRestartNow = true; }
bool describe(String& answer) {
  std::ifstream file(flash("/running.bin"), std::ios::binary);
  std::string version;
  if (!std::getline(file, version, ';')) version = "1.26.0";
  answer.assign("{\"ver\":\"16.1.0\",\"arch\":\"esp32\",\"release\":\"ESP32\",\"better\":\"" + version + "\",");
  return true;
}
