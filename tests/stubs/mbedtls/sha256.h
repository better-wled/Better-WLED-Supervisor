#pragma once
#include <cstdint>
#include <cstring>
#include <vector>
struct mbedtls_sha256_context { std::vector<uint8_t>* data; };
inline void mbedtls_sha256_init(mbedtls_sha256_context* c) { c->data = new std::vector<uint8_t>; }
inline void mbedtls_sha256_free(mbedtls_sha256_context* c) { delete c->data; }
inline void mbedtls_sha256_starts(mbedtls_sha256_context*, int) {}
inline void mbedtls_sha256_update(mbedtls_sha256_context* c, const uint8_t* d, size_t n) { c->data->insert(c->data->end(), d, d + n); }
inline void mbedtls_sha256_finish(mbedtls_sha256_context* c, uint8_t* out) {
  auto rot = [](uint32_t x, int n) { return x >> n | x << (32 - n); };
  // The constants are the first bits of the roots of the first primes, computed exactly.
  static uint32_t k[64], h0[8];
  if (!k[0]) for (int n = 2, i = 0; i < 64; n++) {
    bool prime = true;
    for (int d = 2; d * d <= n; d++) prime &= n % d != 0;
    if (!prime) continue;
    auto root = [n](int power) {  // floor(n^(1/power) * 2^32), low 32 bits
      unsigned long long low = 0, high = 1ULL << 38;
      auto fits = [&](unsigned long long x) {  // x^power <= n * 2^(32*power)
        long double exact = 1; for (int j = 0; j < power; j++) exact *= (long double)x / 4294967296.0L;
        return exact <= n;
      };
      while (high - low > 1) { auto mid = (low + high) / 2; (fits(mid) ? low : high) = mid; }
      return (uint32_t)low;
    };
    if (i < 8) h0[i] = root(2);
    k[i++] = root(3);
  }
  uint32_t h[8]; memcpy(h, h0, 32);
  auto m = *c->data; const uint64_t bits = m.size() * 8ULL;
  m.push_back(0x80); while (m.size() % 64 != 56) m.push_back(0);
  for (int i = 7; i >= 0; i--) m.push_back(bits >> 8 * i);
  for (size_t p = 0; p < m.size(); p += 64) {
    uint32_t w[64];
    for (int i = 0; i < 16; i++) w[i] = m[p+4*i] << 24 | m[p+4*i+1] << 16 | m[p+4*i+2] << 8 | m[p+4*i+3];
    for (int i = 16; i < 64; i++) w[i] = w[i-16] + w[i-7] + (rot(w[i-15],7) ^ rot(w[i-15],18) ^ w[i-15] >> 3) + (rot(w[i-2],17) ^ rot(w[i-2],19) ^ w[i-2] >> 10);
    uint32_t v[8]; memcpy(v, h, 32);
    for (int i = 0; i < 64; i++) {
      uint32_t a = v[7] + (rot(v[4],6) ^ rot(v[4],11) ^ rot(v[4],25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) + k[i] + w[i];
      uint32_t b = (rot(v[0],2) ^ rot(v[0],13) ^ rot(v[0],22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
      memmove(v + 1, v, 28); v[4] += a; v[0] = a + b;
    }
    for (int i = 0; i < 8; i++) h[i] += v[i];
  }
  for (int i = 0; i < 32; i++) out[i] = h[i / 4] >> (24 - 8 * (i % 4));
}
