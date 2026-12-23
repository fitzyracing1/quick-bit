// Quick bit: benchmark competing software bit-write methods and expose the winning
// method as a byte-write primitive for the cache (via ctypes).
#define _GNU_SOURCE
#include <immintrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <math.h>
#include <stdint.h>
#include <cpuid.h>

static double now_s(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static uint64_t rng_state = 0x9E3779B97F4A7C15ULL;
static uint64_t rng(void) {
    uint64_t x = rng_state; x ^= x << 13; x ^= x >> 7; x ^= x << 17; rng_state = x; return x;
}

// ---------- methods ----------
// Each writes nbits = nbytes*8 bits taken from src (packed, LSB first within each byte)
// into dst. dst starts zeroed where the method depends on clearing (RMW on zeros is
// still a read-modify-write, which is the point).

// 1. one bit at a time, read-modify-write of the containing byte
static void w_bit_rmw(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    for (size_t i = 0; i < nbytes * 8; i++) {
        unsigned b = (src[i >> 3] >> (i & 7)) & 1u;
        uint8_t v = dst[i >> 3];
        v = (uint8_t)((v & ~(1u << (i & 7))) | (b << (i & 7)));
        dst[i >> 3] = v;
    }
}

// 1b. same, but byte-granular RMW with a volatile read to defeat store forwarding opts
// (kept out of the main list; 1 is plain C)

// 2. pack into 64-bit words, plain stores
static void w_word64(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    uint64_t *d = (uint64_t *)dst; const uint64_t *s = (const uint64_t *)src;
    size_t n = nbytes / 8;
#pragma GCC novector
    for (size_t i = 0; i < n; i++) d[i] = s[i];
    for (size_t i = n * 8; i < nbytes; i++) dst[i] = src[i];
}

// 2b. pack 8 unpacked bits (one bit per byte) into a word then store: the "packer" path
static void w_pack_from_unpacked(uint8_t *dst, const uint8_t *bits, size_t nbytes) {
    uint64_t *d = (uint64_t *)dst;
    for (size_t i = 0; i < nbytes / 8; i++) {
        uint64_t w = 0;
        for (int k = 0; k < 8; k++) {
            uint64_t byte = 0;
            for (int j = 0; j < 8; j++) byte |= (uint64_t)(bits[(i * 8 + k) * 8 + j] & 1u) << j;
            w |= byte << (8 * k);
        }
        d[i] = w;
    }
}

// 3. AVX2 256-bit stores
__attribute__((target("avx2")))
static void w_avx2(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    size_t i = 0;
    for (; i + 32 <= nbytes; i += 32)
        _mm256_storeu_si256((__m256i *)(dst + i), _mm256_loadu_si256((const __m256i *)(src + i)));
    for (; i < nbytes; i++) dst[i] = src[i];
}

// 4. AVX-512 512-bit stores
__attribute__((target("avx512f")))
static void w_avx512(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    size_t i = 0;
    for (; i + 64 <= nbytes; i += 64)
        _mm512_storeu_si512((__m512i *)(dst + i), _mm512_loadu_si512((const __m512i *)(src + i)));
    for (; i < nbytes; i++) dst[i] = src[i];
}

// 5. AVX-512 non-temporal (streaming) stores, bypass cache
__attribute__((target("avx512f")))
static void w_avx512_nt(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    size_t i = 0;
    size_t head = (size_t)((0 - (uintptr_t)dst) & 63);
    if (head > nbytes) head = nbytes;
    if (head) { memcpy(dst, src, head); i = head; }
    for (; i + 64 <= nbytes; i += 64)
        _mm512_stream_si512((__m512i *)(dst + i), _mm512_loadu_si512((const __m512i *)(src + i)));
    _mm_sfence();
    for (; i < nbytes; i++) dst[i] = src[i];
}

// 5b. AVX2 non-temporal stores
__attribute__((target("avx2")))
static void w_avx2_nt(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    size_t i = 0;
    size_t head = (size_t)((0 - (uintptr_t)dst) & 31);
    if (head > nbytes) head = nbytes;
    if (head) { memcpy(dst, src, head); i = head; }
    for (; i + 32 <= nbytes; i += 32)
        _mm256_stream_si256((__m256i *)(dst + i), _mm256_loadu_si256((const __m256i *)(src + i)));
    _mm_sfence();
    for (; i < nbytes; i++) dst[i] = src[i];
}

// 6. libc memcpy (compiler/libc tuned copy, which may itself use NT stores for big sizes)
static void w_memcpy(uint8_t *dst, const uint8_t *src, size_t nbytes) { memcpy(dst, src, nbytes); }

// 7. rep movsb (ERMS) via memcpy is libc; explicit rep movsb:
static void w_repmovsb(uint8_t *dst, const uint8_t *src, size_t nbytes) {
    __asm__ volatile("rep movsb" : "+D"(dst), "+S"(src), "+c"(nbytes) : : "memory");
}

typedef void (*wfn)(uint8_t *, const uint8_t *, size_t);
typedef struct { const char *name; wfn fn; int needs_avx2; int needs_avx512; int unpacked_src; } method_t;

static method_t methods[] = {
    {"bit_rmw_1bit",        w_bit_rmw,            0, 0, 0},
    {"word64_packed",       w_word64,             0, 0, 0},
    {"avx2_256bit",         w_avx2,               1, 0, 0},
    {"avx512_512bit",       w_avx512,             0, 1, 0},
    {"avx2_nontemporal",    w_avx2_nt,            1, 0, 0},
    {"avx512_nontemporal",  w_avx512_nt,          0, 1, 0},
    {"libc_memcpy",         w_memcpy,             0, 0, 0},
    {"rep_movsb",           w_repmovsb,           0, 0, 0},
    {"pack_unpacked_bits",  w_pack_from_unpacked, 0, 0, 1},
};
#define NMETHODS (sizeof(methods) / sizeof(methods[0]))

static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }

static void cpu_name(char *out, size_t n) {
    FILE *f = fopen("/proc/cpuinfo", "r"); out[0] = 0;
    if (!f) return;
    char line[512];
    while (fgets(line, sizeof line, f)) {
        if (!strncmp(line, "model name", 10)) {
            char *p = strchr(line, ':'); if (p) { p += 2; p[strcspn(p, "\n")] = 0; snprintf(out, n, "%s", p); }
            break;
        }
    }
    fclose(f);
}

static int bench(size_t nbytes, int reps, const char *label) {
    size_t nbits = nbytes * 8;
    uint8_t *src = aligned_alloc(64, nbytes), *dst = aligned_alloc(64, nbytes);
    uint8_t *evict = NULL;
    if (!src || !dst) { fprintf(stderr, "alloc failed\n"); return 1; }
    for (size_t i = 0; i < nbytes; i++) src[i] = (uint8_t)rng();
    unsigned a, b, c, d;
    int avx2 = __builtin_cpu_supports("avx2"), avx512 = __builtin_cpu_supports("avx512f");
    (void)a; (void)b; (void)c; (void)d; (void)evict;
    printf("{\"size_label\":\"%s\",\"bytes\":%zu,\"bits\":%zu,\"reps\":%d,\"methods\":[", label, nbytes, nbits, reps);
    int first = 1;
    double best_rate = 0; const char *best = "";
    for (size_t m = 0; m < NMETHODS; m++) {
        method_t *M = &methods[m];
        if ((M->needs_avx2 && !avx2) || (M->needs_avx512 && !avx512)) continue;
        double *ts = malloc(sizeof(double) * reps);
        // warmup
        const uint8_t *msrc = src;
        uint8_t *unpacked = NULL;
        if (M->unpacked_src) {
            unpacked = malloc(nbits);
            for (size_t i = 0; i < nbits; i++) unpacked[i] = (src[i >> 3] >> (i & 7)) & 1u;
            msrc = unpacked;
        }
        memset(dst, 0, nbytes); M->fn(dst, msrc, nbytes);
        for (int r = 0; r < reps; r++) {
            memset(dst, 0, nbytes);
            double t0 = now_s();
            M->fn(dst, msrc, nbytes);
            double t1 = now_s();
            ts[r] = t1 - t0;
        }
        int ok = memcmp(dst, src, nbytes) == 0;
        // bit-level readback verification
        size_t bad = 0;
        for (size_t i = 0; i < nbits; i++) {
            unsigned got = (dst[i >> 3] >> (i & 7)) & 1u, exp = (src[i >> 3] >> (i & 7)) & 1u;
            bad += got != exp;
        }
        double sum = 0; for (int r = 0; r < reps; r++) sum += ts[r];
        qsort(ts, reps, sizeof(double), cmp_d);
        double med = ts[reps / 2], bestt = ts[0];
        double rate_med = nbits / med, rate_best = nbits / bestt;
        printf("%s{\"method\":\"%s\",\"median_s\":%.9g,\"best_s\":%.9g,\"mean_s\":%.9g,"
               "\"bits_per_s_median\":%.6g,\"bits_per_s_best\":%.6g,\"ns_per_bit_median\":%.6g,"
               "\"verified\":%s,\"bad_bits\":%zu}",
               first ? "" : ",", M->name, med, bestt, sum / reps, rate_med, rate_best, med / nbits * 1e9,
               (ok && bad == 0) ? "true" : "false", bad);
        first = 0;
        if (ok && bad == 0 && rate_med > best_rate) { best_rate = rate_med; best = M->name; }
        free(ts); free(unpacked);
    }
    printf("],\"fastest_by_median\":\"%s\",\"fastest_bits_per_s\":%.6g}", best, best_rate);
    free(src); free(dst);
    return 0;
}

// single-bit write latency: write one bit with RMW, many times, dependent chain-free
static void single_bit_latency(void) {
    size_t nbytes = 4096;
    uint8_t *dst = aligned_alloc(64, nbytes);
    memset(dst, 0, nbytes);
    long iters = 20000000;
    volatile uint8_t sink = 0;
    double t0 = now_s();
    for (long i = 0; i < iters; i++) {
        size_t p = (size_t)(i * 2654435761u) & (nbytes * 8 - 1);
        uint8_t v = dst[p >> 3];
        v = (uint8_t)((v & ~(1u << (p & 7))) | (((i & 1)) << (p & 7)));
        dst[p >> 3] = v;
    }
    double t1 = now_s();
    sink = dst[0]; (void)sink;
    printf("{\"single_bit_rmw_ns_per_write\":%.6g,\"iters\":%ld}", (t1 - t0) / iters * 1e9, iters);
    // word store latency amortized: store 64 bits
    uint64_t *d64 = (uint64_t *)dst; size_t nw = nbytes / 8;
    t0 = now_s();
    for (long i = 0; i < iters; i++) d64[(size_t)(i * 2654435761u) & (nw - 1)] = (uint64_t)i;
    t1 = now_s();
    sink = dst[1];
    printf(",{\"word64_store_ns_per_store\":%.6g,\"word64_store_ns_per_bit\":%.6g}", (t1 - t0) / iters * 1e9, (t1 - t0) / iters * 1e9 / 64);
    free(dst);
}

// exported for the cache: copy bytes with a chosen method
void qb_write(uint8_t *dst, const uint8_t *src, size_t n, int method) {
    switch (method) {
        case 0: w_bit_rmw(dst, src, n); break;
        case 1: w_word64(dst, src, n); break;
        case 2: w_avx2(dst, src, n); break;
        case 3: w_avx512(dst, src, n); break;
        case 4: w_avx2_nt(dst, src, n); break;
        case 5: w_avx512_nt(dst, src, n); break;
        case 7: w_repmovsb(dst, src, n); break;
        default: w_memcpy(dst, src, n); break;
    }
}


#include <stdio.h>
// Write data to a file using the chosen bit-write method: copy into an aligned
// staging buffer with that method, then hand it to the OS. Returns bytes written or -1.
long qb_write_file(const char *path, const uint8_t *data, size_t n, int method) {
    size_t cap = n ? n : 1;
    uint8_t *buf = aligned_alloc(64, (cap + 63) & ~(size_t)63);
    if (!buf) return -1;
    qb_write(buf, data, n, method);
    FILE *f = fopen(path, "wb");
    if (!f) { free(buf); return -1; }
    size_t w = fwrite(buf, 1, n, f);
    int rc = fclose(f);
    int same = memcmp(buf, data, n) == 0;
    free(buf);
    if (w != n || rc != 0 || !same) return -1;
    return (long)w;
}

const char *qb_method_name(int method) {
    if (method >= 0 && method < (int)NMETHODS && !methods[method].unpacked_src) return methods[method].name;
    if (method >= 0 && method < (int)NMETHODS) return methods[method].name;
    return "unknown";
}

#ifndef QB_LIB
int main(int argc, char **argv) {
    char cpu[256]; cpu_name(cpu, sizeof cpu);
    size_t big = 512ULL << 20;   // beyond L3 (320 MiB), measures DRAM
    size_t mid = 64ULL << 20;    // beyond L2, inside L3
    size_t small = 256ULL << 10; // inside L2
    int reps_big = 7, reps_small = 15;
    if (argc > 1) big = strtoull(argv[1], NULL, 10) << 20;
    printf("{\"cpu\":\"%s\",\"avx2\":%s,\"avx512f\":%s,\"sizes\":[", cpu,
           __builtin_cpu_supports("avx2") ? "true" : "false",
           __builtin_cpu_supports("avx512f") ? "true" : "false");
    bench(4ULL << 10, 31, "cache_record_4KiB"); printf(",");
    bench(64ULL << 10, 31, "L1_64KiB"); printf(",");
    bench(small, reps_small, "L2_256KiB"); printf(",");
    bench(mid, reps_big, "L3_64MiB"); printf(",");
    bench(big, reps_big, "DRAM_512MiB");
    printf("],\"latency\":["); single_bit_latency(); printf("]}\n");
    return 0;
}

#endif
