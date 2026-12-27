/* ARMv9 NEON MXFP4 Shortcut-MoE kernel with persistent big-core pthread pool.
 * Zero-oversubscription worker pool (caller = worker 0, N-1 pinned helper pthreads),
 * 2-row-unrolled vqtbl1q_s8 + vdotq_s32 GEMV with fused W1->Q8 quantization,
 * atomic work-stealing across heterogeneous Cortex-A720 cores, fused top-K
 * FP16 routing, and uclamp_min / DVFS pre-wake for schedutil ramp-up.
 */
#define _GNU_SOURCE
#include <arm_neon.h>
#include <linux/sched.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#ifndef SCHED_FLAG_KEEP_ALL
#define SCHED_FLAG_KEEP_ALL 0x18
#endif
#ifndef SCHED_FLAG_UTIL_CLAMP_MIN
#define SCHED_FLAG_UTIL_CLAMP_MIN 0x20
#endif

struct my_sched_attr {
    uint32_t size;
    uint32_t sched_policy;
    uint64_t sched_flags;
    int32_t  sched_nice;
    uint32_t sched_priority;
    uint64_t sched_runtime;
    uint64_t sched_deadline;
    uint64_t sched_period;
    uint32_t sched_util_min;
    uint32_t sched_util_max;
};

static int try_set_uclamp_min(uint32_t uclamp_min) {
    struct my_sched_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.size = sizeof(attr);
    attr.sched_flags = SCHED_FLAG_KEEP_ALL | SCHED_FLAG_UTIL_CLAMP_MIN;
    attr.sched_util_min = uclamp_min;
    return (int)syscall(SYS_sched_setattr, 0, &attr, 0);
}

/* 2 * FP4_E2M1 values are exact signed integers in [-12, 12]. */
static const int8_t FP4_X2_LUT[16] = {
    0, 1, 2, 3, 4, 6, 8, 12,
    0, -1, -2, -3, -4, -6, -8, -12
};

static inline uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static inline float e8m0_to_f32(uint8_t s) {
    /* IEEE754: s==0 yields 0x00000000 == +0.0f without a branch. */
    uint32_t u = ((uint32_t)s) << 23;
    float f;
    memcpy(&f, &u, 4);
    return f;
}

static inline float clamped_relu2(float x) {
    if (x <= 0.0f) return 0.0f;
    float c = 16.0f * tanhf(x * (1.0f / 16.0f));
    return c * c;
}

/* Quantize 32 floats to Q8 and store de-interleaved: qb[0..15] = even indices,
 * qb[16..31] = odd indices, eliminating vzipq_s8 from the inner MXFP4 GEMV loop. */
static inline void quant_block32(const float *xb, int8_t *qb, float *xs_out) {
    float32x4_t amax = vdupq_n_f32(0.0f);
    for (int j = 0; j < 32; j += 4)
        amax = vmaxq_f32(amax, vabsq_f32(vld1q_f32(xb + j)));
    float m = vmaxvq_f32(amax);
    float s = m > 1e-8f ? m / 127.0f : 1e-8f;
    float inv = 1.0f / s;
    *xs_out = s * 0.5f;
    for (int j = 0; j < 32; j += 4) {
        int32x4_t qi = vcvtnq_s32_f32(vmulq_n_f32(vld1q_f32(xb + j), inv));
        int half = j >> 1;
        qb[half + 0]      = (int8_t)vgetq_lane_s32(qi, 0);
        qb[16 + half + 0] = (int8_t)vgetq_lane_s32(qi, 1);
        qb[half + 1]      = (int8_t)vgetq_lane_s32(qi, 2);
        qb[16 + half + 1] = (int8_t)vgetq_lane_s32(qi, 3);
    }
}

static void quant_x_q8(const float *x, int K, int8_t *xq, float *xs) {
    int nb = K / 32;
    for (int b = 0; b < nb; b++) {
        quant_block32(x + b * 32, xq + b * 32, xs + b);
    }
}

static void quant_x_q8_fp16(const __fp16 *x, int K, int8_t *xq, float *xs) {
    int nb = K / 32;
    float buf[32];
    for (int b = 0; b < nb; b++) {
        const __fp16 *xb = x + b * 32;
        for (int j = 0; j < 32; j += 4) {
            vst1q_f32(buf + j, vcvt_f32_f16(vld1_f16(xb + j)));
        }
        quant_block32(buf, xq + b * 32, xs + b);
    }
}

/* 2-row-unrolled MXFP4 x Q8 matvec over rows [r0, r1).
 * If fuse_q8 != 0: applies clamped_relu2 and quantizes every 32 rows directly into (hq, hs).
 */
static void matvec_mxfp4_q8_range(
    const int8_t *xq, const float *xs,
    const uint8_t *w, const uint8_t *sc,
    int r0, int r1, int K,
    float *out, int8_t *hq_out, float *hs_out, int fuse_q8
) {
    const int8x16_t lut = vld1q_s8(FP4_X2_LUT);
    const uint8x16_t mask_lo = vdupq_n_u8(0x0F);
    const int kb = K / 32;
    const int kh = K / 2;
    float blk[32];

    int r = r0;
    for (; r + 1 < r1; r += 2) {
        const uint8_t *wr0 = w + (size_t)r * kh;
        const uint8_t *sr0 = sc + (size_t)r * kb;
        const uint8_t *wr1 = wr0 + kh;
        const uint8_t *sr1 = sr0 + kb;
        __builtin_prefetch(wr0 + 2 * kh, 0, 0);
        __builtin_prefetch(wr1 + 2 * kh, 0, 0);

        float acc0 = 0.0f, acc1 = 0.0f;
        for (int b = 0; b < kb; b++) {
            int8x16_t x_lo = vld1q_s8(xq + b * 32);
            int8x16_t x_hi = vld1q_s8(xq + b * 32 + 16);
            float xsb = xs[b];

            uint8x16_t p0 = vld1q_u8(wr0 + b * 16);
            int8x16_t lo0 = vqtbl1q_s8(lut, vandq_u8(p0, mask_lo));
            int8x16_t hi0 = vqtbl1q_s8(lut, vshrq_n_u8(p0, 4));
            int32x4_t d0 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), lo0, x_lo), hi0, x_hi);
            acc0 += (float)vaddvq_s32(d0) * (xsb * e8m0_to_f32(sr0[b]));

            uint8x16_t p1 = vld1q_u8(wr1 + b * 16);
            int8x16_t lo1 = vqtbl1q_s8(lut, vandq_u8(p1, mask_lo));
            int8x16_t hi1 = vqtbl1q_s8(lut, vshrq_n_u8(p1, 4));
            int32x4_t d1 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), lo1, x_lo), hi1, x_hi);
            acc1 += (float)vaddvq_s32(d1) * (xsb * e8m0_to_f32(sr1[b]));
        }
        if (fuse_q8) {
            int off = r & 31;
            blk[off + 0] = clamped_relu2(acc0);
            blk[off + 1] = clamped_relu2(acc1);
            if (off == 30) {
                int base = r - 30;
                quant_block32(blk, hq_out + base, hs_out + (base >> 5));
            }
        } else {
            out[r + 0] = acc0;
            out[r + 1] = acc1;
        }
    }
    for (; r < r1; r++) {
        const uint8_t *wr = w + (size_t)r * kh;
        const uint8_t *sr = sc + (size_t)r * kb;
        float acc = 0.0f;
        for (int b = 0; b < kb; b++) {
            uint8x16_t p = vld1q_u8(wr + b * 16);
            int8x16_t lo = vqtbl1q_s8(lut, vandq_u8(p, mask_lo));
            int8x16_t hi = vqtbl1q_s8(lut, vshrq_n_u8(p, 4));
            int32x4_t d = vdotq_s32(
                vdotq_s32(vdupq_n_s32(0), lo, vld1q_s8(xq + b * 32)),
                hi,
                vld1q_s8(xq + b * 32 + 16)
            );
            acc += (float)vaddvq_s32(d) * (xs[b] * e8m0_to_f32(sr[b]));
        }
        if (fuse_q8) {
            int off = r & 31;
            blk[off] = clamped_relu2(acc);
            if (off == 31) {
                int base = r - 31;
                quant_block32(blk, hq_out + base, hs_out + (base >> 5));
            }
        } else {
            out[r] = acc;
        }
    }
}

/* ==================== Zero-Oversubscription Big-Core Pthread Pool ==================== */

#define MAX_POOL_THREADS 16
#define MAX_K_TOP 16
#define MAX_L 1024
#define MAX_H 4096

enum {
    JOB_NONE = 0,
    JOB_MOE_T1 = 1,
    JOB_MOE_MULTI = 2,
    JOB_PREWAKE = 3,
};

typedef struct {
    int type;
    int T, K_top, L, H;
    int w1_chunks, w1_step;
    int w2_chunks, w2_step;
    size_t w1_stride, s1_stride, w2_stride, s2_stride;
    const int32_t *ids;
    const uint8_t *w1, *s1, *w2, *s2;
    const int8_t *xq1;
    const float *xs1;
    int8_t (*hq1)[MAX_H];
    float (*hs1)[MAX_H / 32];
    float (*partials1)[MAX_L];
    const int8_t *xq_all;
    const float *xs_all;
    float *part_all;
    uint64_t prewake_end_ns;
    uint64_t stay_hot_ns;
} JobSpec;

static int g_big_cpus[32];
static int g_num_big = 0;
static int g_all_cpus[32];
static int g_num_all = 0;

/* Caller acts as worker 0; g_helpers = g_pool_n - 1 background pthreads are workers 1..N-1. */
static pthread_t g_threads[MAX_POOL_THREADS];
static int g_pool_n = 0;
static int g_helpers = 0;
static int g_pool_ready = 0;
static int g_uclamp_ok = 0;

static pthread_mutex_t g_mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;
static _Atomic uint64_t g_job_gen = 0;
static _Atomic int g_shutdown = 0;
static _Atomic uint64_t g_hot_until_ns = 0;
static _Atomic int g_cancel_prewake = 0;

static JobSpec g_job;
static _Atomic int g_w1_cursor = 0;
static _Atomic int g_exp_w1_rem[MAX_K_TOP];
static _Atomic int g_exp_w2_cursor[MAX_K_TOP];
static _Atomic uint32_t g_exp_ready_mask = 0;
static _Atomic int g_w2_done_tasks = 0;
static _Atomic int g_multi_done_tasks = 0;
static _Atomic int g_job_active = 0;
static _Atomic int g_in_flight = 0;
static _Atomic int g_prewake_active = 0;
static _Atomic int g_sleeping_threads = 0;

static int8_t g_xq1[MAX_L] __attribute__((aligned(64)));
static float g_xs1[MAX_L / 32] __attribute__((aligned(64)));
static int8_t g_hq1[MAX_K_TOP][MAX_H] __attribute__((aligned(64)));
static float g_hs1[MAX_K_TOP][MAX_H / 32] __attribute__((aligned(64)));
static float g_partials1[MAX_K_TOP][MAX_L] __attribute__((aligned(64)));

static void detect_big_cores(void) {
    if (g_num_big > 0) return;
    long max_freq = 0;
    long freqs[32];
    int ncpu = 0;
    for (int i = 0; i < 32; i++) {
        char path[128];
        snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%d/cpufreq/cpuinfo_max_freq", i);
        FILE *f = fopen(path, "r");
        if (!f) break;
        long khz = 0;
        if (fscanf(f, "%ld", &khz) != 1) khz = 0;
        fclose(f);
        freqs[i] = khz;
        if (khz > max_freq) max_freq = khz;
        ncpu = i + 1;
    }
    /* Order big cores fastest-first with cpu0 LAST ({11, 9, 10, 5, 6, 7, 8, 0})
     * so nt=7 covers all 4 big-core cpufreq domains while keeping cpu0 (2.6 GHz)
     * 100% free for AsyncNpuWorker and Houmo PCIe driver IRQs. */
    long thresh = (max_freq * 8) / 10;
    int big[32], nb = 0, lit[32], nl = 0;
    for (int i = 0; i < ncpu; i++) {
        if (freqs[i] >= thresh) big[nb++] = i;
        else lit[nl++] = i;
    }
    for (int i = 0; i < nb; i++) {
        for (int j = i + 1; j < nb; j++) {
            int a = big[i], b = big[j];
            int swap = 0;
            if (a == 0 && b != 0) swap = 1;
            else if (b != 0 && freqs[b] > freqs[a]) swap = 1;
            if (swap) { big[i] = b; big[j] = a; }
        }
    }
    for (int i = 0; i < nb; i++) g_big_cpus[i] = big[i];
    g_num_big = nb;
    /* g_all_cpus: big cores (excluding cpu0) -> little cores -> cpu0 last. */
    int k = 0;
    for (int i = 0; i < nb; i++) if (big[i] != 0) g_all_cpus[k++] = big[i];
    for (int i = 0; i < nl; i++) g_all_cpus[k++] = lit[i];
    for (int i = 0; i < nb; i++) if (big[i] == 0) g_all_cpus[k++] = big[i];
    g_num_all = k;
}

static void execute_moe_work(void) {
    const int type = g_job.type;
    if (type == JOB_MOE_T1) {
        const int K_top = g_job.K_top;
        const int L = g_job.L;
        const int H = g_job.H;
        const int w1_chunks = g_job.w1_chunks;
        const int w1_step = g_job.w1_step;
        const int w1_total = K_top * w1_chunks;
        const int w2_chunks = g_job.w2_chunks;
        const int w2_step = g_job.w2_step;
        const int w2_total = K_top * w2_chunks;
        /* Barrier-free work-stealing: as soon as expert k finishes W1, its W2 chunks
         * become immediately executable, eliminating W1->W2 barrier stalls. */
        while (atomic_load_explicit(&g_w2_done_tasks, memory_order_acquire) < w2_total) {
            uint32_t mask = atomic_load_explicit(&g_exp_ready_mask, memory_order_acquire);
            int did_w2 = 0;
            while (mask) {
                int k = __builtin_ctz(mask);
                mask &= (mask - 1);
                int c = atomic_fetch_add_explicit(&g_exp_w2_cursor[k], 1, memory_order_relaxed);
                if (c < w2_chunks) {
                    int eid = g_job.ids[k];
                    int r0 = c * w2_step;
                    int r1 = (c == w2_chunks - 1) ? L : r0 + w2_step;
                    matvec_mxfp4_q8_range(
                        g_job.hq1[k], g_job.hs1[k],
                        g_job.w2 + (size_t)eid * g_job.w2_stride,
                        g_job.s2 + (size_t)eid * g_job.s2_stride,
                        r0, r1, H, g_job.partials1[k], NULL, NULL, 0
                    );
                    atomic_fetch_add_explicit(&g_w2_done_tasks, 1, memory_order_release);
                    did_w2 = 1;
                    break;
                }
            }
            if (did_w2) continue;

            int task = atomic_fetch_add_explicit(&g_w1_cursor, 1, memory_order_relaxed);
            if (task < w1_total) {
                int k = task / w1_chunks;
                int c = task % w1_chunks;
                int eid = g_job.ids[k];
                int r0 = c * w1_step;
                int r1 = (c == w1_chunks - 1) ? H : r0 + w1_step;
                matvec_mxfp4_q8_range(
                    g_job.xq1, g_job.xs1,
                    g_job.w1 + (size_t)eid * g_job.w1_stride,
                    g_job.s1 + (size_t)eid * g_job.s1_stride,
                    r0, r1, L, NULL, g_job.hq1[k], g_job.hs1[k], 1
                );
                if (atomic_fetch_sub_explicit(&g_exp_w1_rem[k], 1, memory_order_acq_rel) == 1) {
                    atomic_fetch_or_explicit(&g_exp_ready_mask, (1u << k), memory_order_release);
                }
                continue;
            }
            __asm__ volatile("yield" ::: "memory");
        }
    } else if (type == JOB_MOE_MULTI) {
        const int total = g_job.T * g_job.K_top;
        const int L = g_job.L;
        const int H = g_job.H;
        const int lb = L / 32;
        int8_t hq[MAX_H];
        float hs[MAX_H / 32];
        while (1) {
            int tk = atomic_fetch_add_explicit(&g_w1_cursor, 1, memory_order_relaxed);
            if (tk >= total) break;
            int t = tk / g_job.K_top;
            int eid = g_job.ids[tk];
            matvec_mxfp4_q8_range(
                g_job.xq_all + (size_t)t * L,
                g_job.xs_all + (size_t)t * lb,
                g_job.w1 + (size_t)eid * g_job.w1_stride,
                g_job.s1 + (size_t)eid * g_job.s1_stride,
                0, H, L, NULL, hq, hs, 1
            );
            matvec_mxfp4_q8_range(
                hq, hs,
                g_job.w2 + (size_t)eid * g_job.w2_stride,
                g_job.s2 + (size_t)eid * g_job.s2_stride,
                0, L, H, g_job.part_all + (size_t)tk * L, NULL, NULL, 0
            );
            atomic_fetch_add_explicit(&g_multi_done_tasks, 1, memory_order_release);
        }
    }
}

static void *helper_main(void *arg) {
    int tid = (int)(intptr_t)arg; /* 1..g_helpers */
    const int *tbl = (g_pool_n > g_num_big) ? g_all_cpus : g_big_cpus;
    int lim = (g_pool_n > g_num_big) ? g_num_all : g_num_big;
    if (tid < lim) {
        cpu_set_t mask;
        CPU_ZERO(&mask);
        CPU_SET(tbl[tid], &mask);
        pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
    }
    if (try_set_uclamp_min(1024) == 0) g_uclamp_ok = 1;

    uint64_t my_gen = 0;
    while (1) {
        uint64_t cur = atomic_load_explicit(&g_job_gen, memory_order_acquire);
        if (cur == my_gen) {
            uint64_t hot = atomic_load_explicit(&g_hot_until_ns, memory_order_relaxed);
            if (hot > 0) {
                while (cur == my_gen && !atomic_load_explicit(&g_shutdown, memory_order_relaxed)) {
                    for (int s = 0; s < 64; s++) __asm__ volatile("yield" ::: "memory");
                    cur = atomic_load_explicit(&g_job_gen, memory_order_acquire);
                    if (cur != my_gen) break;
                    if (now_ns() >= atomic_load_explicit(&g_hot_until_ns, memory_order_relaxed)) break;
                }
            }
        }
        if (cur == my_gen) {
            pthread_mutex_lock(&g_mtx);
            atomic_fetch_add_explicit(&g_sleeping_threads, 1, memory_order_seq_cst);
            while ((cur = atomic_load_explicit(&g_job_gen, memory_order_seq_cst)) == my_gen &&
                   !atomic_load_explicit(&g_shutdown, memory_order_relaxed)) {
                pthread_cond_wait(&g_cv, &g_mtx);
            }
            atomic_fetch_sub_explicit(&g_sleeping_threads, 1, memory_order_relaxed);
            pthread_mutex_unlock(&g_mtx);
        }
        if (atomic_load_explicit(&g_shutdown, memory_order_relaxed)) return NULL;
        my_gen = cur;
        atomic_fetch_add_explicit(&g_in_flight, 1, memory_order_seq_cst);
        if (atomic_load_explicit(&g_job_active, memory_order_seq_cst) &&
            atomic_load_explicit(&g_job_gen, memory_order_seq_cst) == cur) {
            if (g_job.type == JOB_PREWAKE) {
                uint64_t end_ns = g_job.prewake_end_ns;
                volatile uint64_t acc = 1;
                while (!atomic_load_explicit(&g_cancel_prewake, memory_order_relaxed)) {
                    for (int i = 0; i < 2048; i++) acc = acc * 6364136223846793005ULL + 1ULL;
                    if (now_ns() >= end_ns) break;
                }
                (void)acc;
            } else {
                execute_moe_work();
                if (g_job.stay_hot_ns > 0) {
                    atomic_store_explicit(&g_hot_until_ns, now_ns() + g_job.stay_hot_ns, memory_order_relaxed);
                } else {
                    atomic_store_explicit(&g_hot_until_ns, 0, memory_order_relaxed);
                }
            }
        }
        atomic_fetch_sub_explicit(&g_in_flight, 1, memory_order_release);
    }
}

static void wait_in_flight_idle(void) {
    atomic_store_explicit(&g_cancel_prewake, 1, memory_order_release);
    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }
}

static void ensure_pool(int n_threads) {
    detect_big_cores();
    int max_n = g_num_all > 0 ? g_num_all : 8;
    int want = (n_threads > 0 && n_threads <= MAX_POOL_THREADS) ? n_threads : (g_num_big > 1 ? g_num_big - 1 : 7);
    if (want > max_n) want = max_n;
    if (g_pool_ready && g_pool_n == want) return;

    if (g_pool_ready) {
        wait_in_flight_idle();
        pthread_mutex_lock(&g_mtx);
        atomic_store_explicit(&g_shutdown, 1, memory_order_release);
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mtx);
        for (int i = 0; i < g_helpers; i++) pthread_join(g_threads[i], NULL);
        atomic_store_explicit(&g_shutdown, 0, memory_order_release);
        g_pool_ready = 0;
    }

    g_pool_n = want;
    g_helpers = want > 1 ? want - 1 : 0;
    atomic_store_explicit(&g_job_gen, 0, memory_order_release);
    atomic_store_explicit(&g_hot_until_ns, 0, memory_order_release);
    atomic_store_explicit(&g_sleeping_threads, 0, memory_order_release);
    /* Pin caller thread (worker 0) to top big core (cpu11) + set uclamp_min. */
    if (g_num_big > 0) {
        cpu_set_t mask;
        CPU_ZERO(&mask);
        CPU_SET(g_big_cpus[0], &mask);
        pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
    }
    if (try_set_uclamp_min(1024) == 0) g_uclamp_ok = 1;

    for (int i = 0; i < g_helpers; i++) {
        pthread_create(&g_threads[i], NULL, helper_main, (void *)(intptr_t)(i + 1));
    }
    g_pool_ready = 1;
}

void mxfp4_pin_big_cores(int n_threads) {
    ensure_pool(n_threads);
}

/* Pin current thread to cpu0 (2.6 GHz) with uclamp_min=1024 for AsyncNpuWorker. */
void mxfp4_pin_npu_thread(void) {
    cpu_set_t mask;
    CPU_ZERO(&mask);
    CPU_SET(0, &mask);
    pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
    try_set_uclamp_min(1024);
}

/* Fast NEON quantizer for DSACache.append_packed: [T, 640] fp16 -> INT8 k/v (g128) + ik (g128). */
static inline void quant_128_fp16(const __fp16 *src, int8_t *dst_q, __fp16 *dst_s) {
    float buf[128];
    float32x4_t amax = vdupq_n_f32(0.0f);
    for (int i = 0; i < 128; i += 4) {
        float32x4_t v = vcvt_f32_f16(vld1_f16(src + i));
        vst1q_f32(buf + i, v);
        amax = vmaxq_f32(amax, vabsq_f32(v));
    }
    float m = vmaxvq_f32(amax);
    float s = m > 1e-8f ? m / 127.0f : 1e-8f;
    float inv = 1.0f / s;
    *dst_s = (__fp16)s;
    for (int i = 0; i < 128; i += 4) {
        int32x4_t qi = vcvtnq_s32_f32(vmulq_n_f32(vld1q_f32(buf + i), inv));
        int32x4_t cl = vmaxq_s32(vdupq_n_s32(-127), vminq_s32(vdupq_n_s32(127), qi));
        dst_q[i + 0] = (int8_t)vgetq_lane_s32(cl, 0);
        dst_q[i + 1] = (int8_t)vgetq_lane_s32(cl, 1);
        dst_q[i + 2] = (int8_t)vgetq_lane_s32(cl, 2);
        dst_q[i + 3] = (int8_t)vgetq_lane_s32(cl, 3);
    }
}

void dsa_quant_packed_fp16(
    int T,
    const __fp16 *packed,
    int8_t *k_q, __fp16 *k_s,
    int8_t *v_q, __fp16 *v_s,
    int8_t *ik_q, __fp16 *ik_s
) {
    for (int t = 0; t < T; t++) {
        const __fp16 *row = packed + (size_t)t * 640;
        quant_128_fp16(row +   0, k_q + (size_t)t * 256 +   0, k_s + (size_t)t * 2 + 0);
        quant_128_fp16(row + 128, k_q + (size_t)t * 256 + 128, k_s + (size_t)t * 2 + 1);
        quant_128_fp16(row + 256, v_q + (size_t)t * 256 +   0, v_s + (size_t)t * 2 + 0);
        quant_128_fp16(row + 384, v_q + (size_t)t * 256 + 128, v_s + (size_t)t * 2 + 1);
        quant_128_fp16(row + 512, ik_q + (size_t)t * 128,      ik_s + (size_t)t);
    }
}

int mxfp4_uclamp_enabled(void) {
    return g_uclamp_ok;
}

void mxfp4_prewake(int warmup_us, int hot_us) {
    if (!g_pool_ready || g_helpers <= 0) return;
    wait_in_flight_idle();
    uint64_t t = now_ns();
    g_job.type = JOB_PREWAKE;
    g_job.prewake_end_ns = t + (uint64_t)(warmup_us > 0 ? warmup_us : 0) * 1000ULL;
    atomic_store_explicit(&g_cancel_prewake, 0, memory_order_release);
    atomic_store_explicit(&g_hot_until_ns, t + (uint64_t)(hot_us > 0 ? hot_us : 0) * 1000ULL, memory_order_release);
    atomic_store_explicit(&g_job_active, 1, memory_order_seq_cst);
    atomic_fetch_add_explicit(&g_job_gen, 1, memory_order_seq_cst);
    if (atomic_load_explicit(&g_sleeping_threads, memory_order_seq_cst) > 0) {
        pthread_mutex_lock(&g_mtx);
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mtx);
    }
}

void mxfp4_cooldown(void) {
    atomic_store_explicit(&g_hot_until_ns, 0, memory_order_release);
}

static void dispatch_moe_t1(
    int K_top, int L, int H,
    const int32_t *ids,
    const uint8_t *w1, const uint8_t *s1,
    const uint8_t *w2, const uint8_t *s2,
    int stay_hot_us
) {
    wait_in_flight_idle();
    g_job.type = JOB_MOE_T1;
    g_job.T = 1;
    g_job.K_top = K_top;
    g_job.L = L;
    g_job.H = H;
    g_job.w1_chunks = 8; /* 512 rows/task (16 Q8 blocks) * 10 = 80 tasks */
    g_job.w1_step = H / 8;
    g_job.w2_chunks = 4; /* 192 rows/task * 10 = 40 tasks */
    g_job.w2_step = L / 4;
    g_job.w1_stride = (size_t)H * (L / 2);
    g_job.s1_stride = (size_t)H * (L / 32);
    g_job.w2_stride = (size_t)L * (H / 2);
    g_job.s2_stride = (size_t)L * (H / 32);
    g_job.ids = ids;
    g_job.w1 = w1;
    g_job.s1 = s1;
    g_job.w2 = w2;
    g_job.s2 = s2;
    g_job.xq1 = g_xq1;
    g_job.xs1 = g_xs1;
    g_job.hq1 = g_hq1;
    g_job.hs1 = g_hs1;
    g_job.partials1 = g_partials1;
    g_job.stay_hot_ns = stay_hot_us > 0 ? (uint64_t)stay_hot_us * 1000ULL : 0;

    atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
    atomic_store_explicit(&g_exp_ready_mask, 0, memory_order_relaxed);
    atomic_store_explicit(&g_w2_done_tasks, 0, memory_order_relaxed);
    for (int k = 0; k < K_top; k++) {
        atomic_store_explicit(&g_exp_w1_rem[k], g_job.w1_chunks, memory_order_relaxed);
        atomic_store_explicit(&g_exp_w2_cursor[k], 0, memory_order_relaxed);
    }

    if (g_helpers > 0) {
        atomic_store_explicit(&g_job_active, 1, memory_order_seq_cst);
        atomic_fetch_add_explicit(&g_job_gen, 1, memory_order_seq_cst);
        if (atomic_load_explicit(&g_sleeping_threads, memory_order_seq_cst) > 0) {
            pthread_mutex_lock(&g_mtx);
            pthread_cond_broadcast(&g_cv);
            pthread_mutex_unlock(&g_mtx);
        }
    }

    /* Caller runs directly as worker 0; returns as soon as all tasks complete without waiting for sleeping/preempted helpers. */
    execute_moe_work();

    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }
}

static void dispatch_moe_multi(
    int T, int K_top, int L, int H,
    const int8_t *xq_all, const float *xs_all,
    const int32_t *ids,
    const uint8_t *w1, const uint8_t *s1,
    const uint8_t *w2, const uint8_t *s2,
    float *part_all,
    int stay_hot_us
) {
    wait_in_flight_idle();
    g_job.type = JOB_MOE_MULTI;
    g_job.T = T;
    g_job.K_top = K_top;
    g_job.L = L;
    g_job.H = H;
    g_job.w1_stride = (size_t)H * (L / 2);
    g_job.s1_stride = (size_t)H * (L / 32);
    g_job.w2_stride = (size_t)L * (H / 2);
    g_job.s2_stride = (size_t)L * (H / 32);
    g_job.ids = ids;
    g_job.w1 = w1;
    g_job.s1 = s1;
    g_job.w2 = w2;
    g_job.s2 = s2;
    g_job.xq_all = xq_all;
    g_job.xs_all = xs_all;
    g_job.part_all = part_all;
    g_job.stay_hot_ns = stay_hot_us > 0 ? (uint64_t)stay_hot_us * 1000ULL : 0;

    atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
    atomic_store_explicit(&g_multi_done_tasks, 0, memory_order_relaxed);

    if (g_helpers > 0) {
        atomic_store_explicit(&g_job_active, 1, memory_order_seq_cst);
        atomic_fetch_add_explicit(&g_job_gen, 1, memory_order_seq_cst);
        if (atomic_load_explicit(&g_sleeping_threads, memory_order_seq_cst) > 0) {
            pthread_mutex_lock(&g_mtx);
            pthread_cond_broadcast(&g_cv);
            pthread_mutex_unlock(&g_mtx);
        }
    }

    execute_moe_work();

    const int total = T * K_top;
    while (atomic_load_explicit(&g_multi_done_tasks, memory_order_acquire) < total) {
        __asm__ volatile("yield" ::: "memory");
    }
    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }
}

static void route_topk_fp16(
    int E, int K_top, float routed_scale,
    const __fp16 *scores_row, const float *biases,
    int32_t *ids_out, float *weights_out
) {
    float top_key[MAX_K_TOP];
    float top_sc[MAX_K_TOP];
    int32_t top_id[MAX_K_TOP];
    for (int k = 0; k < K_top; k++) {
        top_key[k] = -1e30f;
        top_sc[k] = 0.0f;
        top_id[k] = 0;
    }
    float min_val = -1e30f;
    int min_pos = 0;
    for (int e = 0; e < E; e++) {
        float sc = (float)scores_row[e];
        float key = sc + biases[e];
        if (key > min_val) {
            top_key[min_pos] = key;
            top_sc[min_pos] = sc;
            top_id[min_pos] = e;
            min_val = top_key[0];
            min_pos = 0;
            for (int k = 1; k < K_top; k++) {
                if (top_key[k] < min_val) {
                    min_val = top_key[k];
                    min_pos = k;
                }
            }
        }
    }
    float sum = 0.0f;
    for (int k = 0; k < K_top; k++) {
        ids_out[k] = top_id[k];
        sum += top_sc[k];
    }
    float scale = routed_scale / (sum > 1e-8f ? sum : 1e-8f);
    for (int k = 0; k < K_top; k++) {
        weights_out[k] = top_sc[k] * scale;
    }
}

void mxfp4_moe_route_and_forward_fp16(
    int T, int E, int K_top, int L, int H, float routed_scale,
    const __fp16 *scores_fp16,
    const float *router_biases,
    const __fp16 *latent_fp16,
    const uint8_t *w1, const uint8_t *s1,
    const uint8_t *w2, const uint8_t *s2,
    __fp16 *out_fp16,
    int n_threads,
    int stay_hot_us
) {
    ensure_pool(n_threads);

    if (T == 1 && K_top <= MAX_K_TOP && L <= MAX_L && H <= MAX_H) {
        int32_t ids[MAX_K_TOP];
        float weights[MAX_K_TOP];
        route_topk_fp16(E, K_top, routed_scale, scores_fp16, router_biases, ids, weights);
        quant_x_q8_fp16(latent_fp16, L, g_xq1, g_xs1);
        dispatch_moe_t1(K_top, L, H, ids, w1, s1, w2, s2, stay_hot_us);

        float acc[MAX_L];
        memset(acc, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(weights[k]);
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(acc + i, vfmaq_f32(vld1q_f32(acc + i), vld1q_f32(g_partials1[k] + i), wv));
            }
        }
        for (int i = 0; i < L; i += 4) {
            vst1_f16(out_fp16 + i, vcvt_f16_f32(vld1q_f32(acc + i)));
        }
        return;
    }

    int32_t *ids_all = (int32_t *)malloc((size_t)T * K_top * sizeof(int32_t));
    float *w_all = (float *)malloc((size_t)T * K_top * sizeof(float));
    int8_t *xq_all = (int8_t *)malloc((size_t)T * L);
    float *xs_all = (float *)malloc((size_t)T * (L / 32) * sizeof(float));
    float *part_all = (float *)malloc((size_t)T * K_top * L * sizeof(float));
    for (int t = 0; t < T; t++) {
        route_topk_fp16(E, K_top, routed_scale, scores_fp16 + (size_t)t * E, router_biases,
                        ids_all + (size_t)t * K_top, w_all + (size_t)t * K_top);
        quant_x_q8_fp16(latent_fp16 + (size_t)t * L, L, xq_all + (size_t)t * L, xs_all + (size_t)t * (L / 32));
    }

    dispatch_moe_multi(T, K_top, L, H, xq_all, xs_all, ids_all, w1, s1, w2, s2, part_all, stay_hot_us);

    float acc[MAX_L];
    for (int t = 0; t < T; t++) {
        memset(acc, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(w_all[t * K_top + k]);
            const float *pk = part_all + (size_t)(t * K_top + k) * L;
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(acc + i, vfmaq_f32(vld1q_f32(acc + i), vld1q_f32(pk + i), wv));
            }
        }
        __fp16 *ot = out_fp16 + (size_t)t * L;
        for (int i = 0; i < L; i += 4) {
            vst1_f16(ot + i, vcvt_f16_f32(vld1q_f32(acc + i)));
        }
    }

    free(ids_all);
    free(w_all);
    free(xq_all);
    free(xs_all);
    free(part_all);
}

void mxfp4_moe_forward(
    int T, int K_top, int L, int H,
    const float *latent,
    const int32_t *ids,
    const float *weights,
    const uint8_t *w1, const uint8_t *s1,
    const uint8_t *w2, const uint8_t *s2,
    float *out,
    int n_threads
) {
    ensure_pool(n_threads);

    if (T == 1 && K_top <= MAX_K_TOP && L <= MAX_L && H <= MAX_H) {
        quant_x_q8(latent, L, g_xq1, g_xs1);
        dispatch_moe_t1(K_top, L, H, ids, w1, s1, w2, s2, 0);
        memset(out, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(weights[k]);
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(out + i, vfmaq_f32(vld1q_f32(out + i), vld1q_f32(g_partials1[k] + i), wv));
            }
        }
        return;
    }

    int8_t *xq_all = (int8_t *)malloc((size_t)T * L);
    float *xs_all = (float *)malloc((size_t)T * (L / 32) * sizeof(float));
    float *part_all = (float *)malloc((size_t)T * K_top * L * sizeof(float));
    for (int t = 0; t < T; t++) {
        quant_x_q8(latent + (size_t)t * L, L, xq_all + (size_t)t * L, xs_all + (size_t)t * (L / 32));
    }

    dispatch_moe_multi(T, K_top, L, H, xq_all, xs_all, ids, w1, s1, w2, s2, part_all, 0);

    for (int t = 0; t < T; t++) {
        float *ot = out + (size_t)t * L;
        memset(ot, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(weights[t * K_top + k]);
            const float *pk = part_all + (size_t)(t * K_top + k) * L;
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(ot + i, vfmaq_f32(vld1q_f32(ot + i), vld1q_f32(pk + i), wv));
            }
        }
    }

    free(xq_all);
    free(xs_all);
    free(part_all);
}
