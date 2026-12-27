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

/* Multi-token (1..4 tokens sharing one expert) 2-row-unrolled MXFP4 x Q8 GEMM.
 * Reads each weight row once from LPDDR5X and unpacks FP4 nibbles once for all M tokens.
 */
static void matvec_mxfp4_q8_batch(
    int M,
    const int8_t * const *xqs, const float * const *xss,
    const uint8_t *w, const uint8_t *sc,
    int r0, int r1, int K,
    float * const *outs, int8_t * const *hqs, float * const *hss, int fuse_q8
) {
    if (M == 1) {
        matvec_mxfp4_q8_range(xqs[0], xss[0], w, sc, r0, r1, K,
                              outs ? outs[0] : NULL, hqs ? hqs[0] : NULL, hss ? hss[0] : NULL, fuse_q8);
        return;
    }
    const int8x16_t lut = vld1q_s8(FP4_X2_LUT);
    const uint8x16_t mask_lo = vdupq_n_u8(0x0F);
    const int kb = K / 32;
    const int kh = K / 2;
    float blk[4][32];

    int r = r0;
    for (; r + 1 < r1; r += 2) {
        const uint8_t *wr0 = w + (size_t)r * kh;
        const uint8_t *sr0 = sc + (size_t)r * kb;
        const uint8_t *wr1 = wr0 + kh;
        const uint8_t *sr1 = sr0 + kb;
        __builtin_prefetch(wr0 + 2 * kh, 0, 0);
        __builtin_prefetch(wr1 + 2 * kh, 0, 0);

        float acc0[4] = {0, 0, 0, 0};
        float acc1[4] = {0, 0, 0, 0};
        for (int b = 0; b < kb; b++) {
            uint8x16_t p0 = vld1q_u8(wr0 + b * 16);
            int8x16_t lo0 = vqtbl1q_s8(lut, vandq_u8(p0, mask_lo));
            int8x16_t hi0 = vqtbl1q_s8(lut, vshrq_n_u8(p0, 4));
            float ws0 = e8m0_to_f32(sr0[b]);

            uint8x16_t p1 = vld1q_u8(wr1 + b * 16);
            int8x16_t lo1 = vqtbl1q_s8(lut, vandq_u8(p1, mask_lo));
            int8x16_t hi1 = vqtbl1q_s8(lut, vshrq_n_u8(p1, 4));
            float ws1 = e8m0_to_f32(sr1[b]);

            for (int m = 0; m < M; m++) {
                int8x16_t x_lo = vld1q_s8(xqs[m] + b * 32);
                int8x16_t x_hi = vld1q_s8(xqs[m] + b * 32 + 16);
                float xsb = xss[m][b];
                int32x4_t d0 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), lo0, x_lo), hi0, x_hi);
                int32x4_t d1 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), lo1, x_lo), hi1, x_hi);
                acc0[m] += (float)vaddvq_s32(d0) * (xsb * ws0);
                acc1[m] += (float)vaddvq_s32(d1) * (xsb * ws1);
            }
        }
        if (fuse_q8) {
            int off = r & 31;
            for (int m = 0; m < M; m++) {
                blk[m][off + 0] = clamped_relu2(acc0[m]);
                blk[m][off + 1] = clamped_relu2(acc1[m]);
            }
            if (off == 30) {
                int base = r - 30;
                for (int m = 0; m < M; m++) {
                    quant_block32(blk[m], hqs[m] + base, hss[m] + (base >> 5));
                }
            }
        } else {
            for (int m = 0; m < M; m++) {
                outs[m][r + 0] = acc0[m];
                outs[m][r + 1] = acc1[m];
            }
        }
    }
    for (; r < r1; r++) {
        const uint8_t *wr = w + (size_t)r * kh;
        const uint8_t *sr = sc + (size_t)r * kb;
        float acc[4] = {0, 0, 0, 0};
        for (int b = 0; b < kb; b++) {
            uint8x16_t p = vld1q_u8(wr + b * 16);
            int8x16_t lo = vqtbl1q_s8(lut, vandq_u8(p, mask_lo));
            int8x16_t hi = vqtbl1q_s8(lut, vshrq_n_u8(p, 4));
            float ws = e8m0_to_f32(sr[b]);
            for (int m = 0; m < M; m++) {
                int32x4_t d = vdotq_s32(
                    vdotq_s32(vdupq_n_s32(0), lo, vld1q_s8(xqs[m] + b * 32)),
                    hi, vld1q_s8(xqs[m] + b * 32 + 16)
                );
                acc[m] += (float)vaddvq_s32(d) * (xss[m][b] * ws);
            }
        }
        if (fuse_q8) {
            int off = r & 31;
            for (int m = 0; m < M; m++) blk[m][off] = clamped_relu2(acc[m]);
            if (off == 31) {
                int base = r - 31;
                for (int m = 0; m < M; m++) {
                    quant_block32(blk[m], hqs[m] + base, hss[m] + (base >> 5));
                }
            }
        } else {
            for (int m = 0; m < M; m++) outs[m][r] = acc[m];
        }
    }
}

/* ==================== Zero-Oversubscription Big-Core Pthread Pool ==================== */

#define MAX_POOL_THREADS 16
#define MAX_K_TOP 16
#define MAX_T_BATCH 16
#define MAX_L 1024
#define MAX_H 4096
#define MAX_DSA_LAYERS 16

enum {
    JOB_NONE = 0,
    JOB_MOE_T1 = 1,
    JOB_MOE_MULTI = 2,
    JOB_PREWAKE = 3,
    JOB_MOE_DEDUP = 4,
    JOB_DSA_QUANT = 5,
    JOB_TOPK_FP16 = 6,
};

#define MAX_DF_K 16
#define MAX_DF_TOPK 32

typedef struct {
    int32_t eid;
    int count;
    int toks[MAX_T_BATCH];
    int slots[MAX_T_BATCH]; /* index tk = t * K_top + k into part_all */
} DedupGroup;

typedef struct {
    int T;
    const __fp16 *packed;
    int8_t *k_q; __fp16 *k_s;
    int8_t *v_q; __fp16 *v_s;
    int8_t *ik_q; __fp16 *ik_s;
} DsaQuantItem;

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
    int n_groups;
    DedupGroup *groups;
    int n_dsa;
    DsaQuantItem dsa_items[MAX_DSA_LAYERS];
    int df_K, df_V, df_topk;
    const __fp16 *df_logits;
    float (*df_topv)[MAX_DF_TOPK];
    int32_t (*df_topi)[MAX_DF_TOPK];
    uint64_t prewake_start_ns;
    uint64_t prewake_end_ns;
    uint64_t stay_hot_ns;
} JobSpec;

static int g_big_cpus[32];
static int g_num_big = 0;
static int g_all_cpus[32];
static int g_num_all = 0;

/* Caller acts as worker 0 when g_async_mode == 0; when g_async_mode == 1,
 * caller stays pinned to cpu0 (driving NPU) while g_helpers == g_pool_n background
 * pthreads occupy all 7 non-cpu0 big cores {11, 9, 10, 5, 6, 7, 8}. */
static pthread_t g_threads[MAX_POOL_THREADS];
static int g_pool_n = 0;
static int g_helpers = 0;
static int g_async_mode = 0;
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

/* Pre-allocated aligned buffers for async & T<=16 multi-token dedup execution. */
static int32_t g_ids_batch[MAX_T_BATCH * MAX_K_TOP] __attribute__((aligned(64)));
static float g_w_batch[MAX_T_BATCH * MAX_K_TOP] __attribute__((aligned(64)));
static int8_t g_xq_batch[MAX_T_BATCH * MAX_L] __attribute__((aligned(64)));
static float g_xs_batch[MAX_T_BATCH * (MAX_L / 32)] __attribute__((aligned(64)));
static float g_part_batch[MAX_T_BATCH * MAX_K_TOP * MAX_L] __attribute__((aligned(64)));
static DedupGroup g_dedup_groups[MAX_T_BATCH * MAX_K_TOP];
static int g_async_T = 0;
static int g_async_K_top = 0;
static int g_async_L = 0;
static int g_async_pending = 0;
static float g_df_topv[MAX_DF_K][MAX_DF_TOPK] __attribute__((aligned(64)));
static int32_t g_df_topi[MAX_DF_K][MAX_DF_TOPK] __attribute__((aligned(64)));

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

static inline void quant_128_fp16(const __fp16 *src, int8_t *dst_q, __fp16 *dst_s);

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
    } else if (type == JOB_MOE_DEDUP) {
        const int n_groups = g_job.n_groups;
        const int L = g_job.L;
        const int H = g_job.H;
        const int lb = L / 32;
        const int hb = H / 32;
        int8_t hq_buf[4][MAX_H];
        float hs_buf[4][MAX_H / 32];
        while (1) {
            int gi = atomic_fetch_add_explicit(&g_w1_cursor, 1, memory_order_relaxed);
            if (gi >= n_groups) break;
            const DedupGroup *gr = &g_job.groups[gi];
            const uint8_t *w1e = g_job.w1 + (size_t)gr->eid * g_job.w1_stride;
            const uint8_t *s1e = g_job.s1 + (size_t)gr->eid * g_job.s1_stride;
            const uint8_t *w2e = g_job.w2 + (size_t)gr->eid * g_job.w2_stride;
            const uint8_t *s2e = g_job.s2 + (size_t)gr->eid * g_job.s2_stride;
            for (int off = 0; off < gr->count; off += 4) {
                int m = gr->count - off;
                if (m > 4) m = 4;
                const int8_t *xqs[4];
                const float *xss[4];
                int8_t *hqs[4];
                float *hss[4];
                float *outs[4];
                for (int j = 0; j < m; j++) {
                    int t = gr->toks[off + j];
                    xqs[j] = g_job.xq_all + (size_t)t * L;
                    xss[j] = g_job.xs_all + (size_t)t * lb;
                    hqs[j] = hq_buf[j];
                    hss[j] = hs_buf[j];
                    outs[j] = g_job.part_all + (size_t)gr->slots[off + j] * L;
                }
                matvec_mxfp4_q8_batch(m, xqs, xss, w1e, s1e, 0, H, L, NULL, hqs, hss, 1);
                const int8_t *chqs[4] = {hq_buf[0], hq_buf[1], hq_buf[2], hq_buf[3]};
                const float *chss[4] = {hs_buf[0], hs_buf[1], hs_buf[2], hs_buf[3]};
                (void)hb;
                matvec_mxfp4_q8_batch(m, chqs, chss, w2e, s2e, 0, L, H, outs, NULL, NULL, 0);
            }
            atomic_fetch_add_explicit(&g_multi_done_tasks, 1, memory_order_release);
        }
    } else if (type == JOB_DSA_QUANT) {
        const int n_dsa = g_job.n_dsa;
        while (1) {
            int idx = atomic_fetch_add_explicit(&g_w1_cursor, 1, memory_order_relaxed);
            if (idx >= n_dsa) break;
            const DsaQuantItem *it = &g_job.dsa_items[idx];
            for (int t = 0; t < it->T; t++) {
                const __fp16 *row = it->packed + (size_t)t * 640;
                quant_128_fp16(row +   0, it->k_q  + (size_t)t * 256 +   0, it->k_s  + (size_t)t * 2 + 0);
                quant_128_fp16(row + 128, it->k_q  + (size_t)t * 256 + 128, it->k_s  + (size_t)t * 2 + 1);
                quant_128_fp16(row + 256, it->v_q  + (size_t)t * 256 +   0, it->v_s  + (size_t)t * 2 + 0);
                quant_128_fp16(row + 384, it->v_q  + (size_t)t * 256 + 128, it->v_s  + (size_t)t * 2 + 1);
                quant_128_fp16(row + 512, it->ik_q + (size_t)t * 128,       it->ik_s + (size_t)t);
            }
            atomic_fetch_add_explicit(&g_multi_done_tasks, 1, memory_order_release);
        }
    } else if (type == JOB_TOPK_FP16) {
        const int K = g_job.df_K;
        const int V = g_job.df_V;
        const int topk = g_job.df_topk;
        while (1) {
            int j = atomic_fetch_add_explicit(&g_w1_cursor, 1, memory_order_relaxed);
            if (j >= K) break;
            const __fp16 *row = g_job.df_logits + (size_t)j * V;
            /* Pass 1: NEON vmaxq_f16 to find row maximum in ~15 us. */
            float16x8_t vmax_v = vdupq_n_f16((__fp16)(-65504.0f));
            int i = 0;
            for (; i + 8 <= V; i += 8) {
                vmax_v = vmaxq_f16(vmax_v, vld1q_f16(row + i));
            }
            float row_max = -65504.0f;
            __fp16 tmp8[8];
            vst1q_f16(tmp8, vmax_v);
            for (int u = 0; u < 8; u++) {
                float v = (float)tmp8[u];
                if (v > row_max) row_max = v;
            }
            for (; i < V; i++) {
                float v = (float)row[i];
                if (v > row_max) row_max = v;
            }
            /* Pass 2: fast NEON threshold filter -> exact top-K insertion. */
            float tv[MAX_DF_TOPK];
            int32_t ti[MAX_DF_TOPK];
            float thresh_list[2] = { row_max - 10.0f, -1e30f };
            for (int pass = 0; pass < 2; pass++) {
                float thr = thresh_list[pass];
                __fp16 thr16 = (__fp16)thr;
                float16x8_t vthr = vdupq_n_f16(thr16);
                for (int k = 0; k < topk; k++) { tv[k] = -1e30f; ti[k] = 0; }
                float min_v = -1e30f;
                int min_p = 0;
                int found = 0;
                int idx = 0;
                for (; idx + 8 <= V; idx += 8) {
                    float16x8_t v8 = vld1q_f16(row + idx);
                    uint16x8_t cmp = vcgeq_f16(v8, vthr);
                    if (vmaxvq_u16(cmp) == 0) continue;
                    for (int u = 0; u < 8; u++) {
                        float val = (float)row[idx + u];
                        if (val > min_v) {
                            tv[min_p] = val;
                            ti[min_p] = idx + u;
                            found++;
                            min_v = tv[0]; min_p = 0;
                            for (int k = 1; k < topk; k++) {
                                if (tv[k] < min_v) { min_v = tv[k]; min_p = k; }
                            }
                            if (min_v > thr) { thr = min_v; vthr = vdupq_n_f16((__fp16)thr); }
                        }
                    }
                }
                for (; idx < V; idx++) {
                    float val = (float)row[idx];
                    if (val > min_v) {
                        tv[min_p] = val;
                        ti[min_p] = idx;
                        found++;
                        min_v = tv[0]; min_p = 0;
                        for (int k = 1; k < topk; k++) {
                            if (tv[k] < min_v) { min_v = tv[k]; min_p = k; }
                        }
                    }
                }
                if (found >= topk) break;
            }
            /* Sort top-K descending so index 0 is highest unary logit. */
            for (int a = 0; a < topk; a++) {
                int best = a;
                for (int b = a + 1; b < topk; b++) {
                    if (tv[b] > tv[best]) best = b;
                }
                if (best != a) {
                    float fv = tv[a]; tv[a] = tv[best]; tv[best] = fv;
                    int32_t fi = ti[a]; ti[a] = ti[best]; ti[best] = fi;
                }
                g_job.df_topv[j][a] = tv[a];
                g_job.df_topi[j][a] = ti[a];
            }
            atomic_fetch_add_explicit(&g_multi_done_tasks, 1, memory_order_release);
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
    int tid = (int)(intptr_t)arg; /* 0..g_helpers-1 in async_mode, 1..g_helpers in sync mode */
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
                uint64_t start_ns = g_job.prewake_start_ns;
                while (!atomic_load_explicit(&g_cancel_prewake, memory_order_relaxed) && now_ns() < start_ns) {
                    usleep(250);
                }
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

static void ensure_pool_ex(int n_threads, int async_mode) {
    detect_big_cores();
    int max_n = g_num_all > 0 ? g_num_all : 8;
    int want = (n_threads > 0 && n_threads <= MAX_POOL_THREADS) ? n_threads : (g_num_big > 1 ? g_num_big - 1 : 7);
    if (want > max_n) want = max_n;
    if (g_pool_ready && g_pool_n == want && g_async_mode == async_mode) return;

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
    g_async_mode = async_mode;
    g_helpers = async_mode ? want : (want > 1 ? want - 1 : 0);
    atomic_store_explicit(&g_job_gen, 0, memory_order_release);
    atomic_store_explicit(&g_hot_until_ns, 0, memory_order_release);
    atomic_store_explicit(&g_sleeping_threads, 0, memory_order_release);

    if (async_mode) {
        /* Main thread drives NPU on cpu0 (2.6 GHz); all want helpers own {11,9,10,5,6,7,8}. */
        cpu_set_t mask;
        CPU_ZERO(&mask);
        CPU_SET(0, &mask);
        pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
        if (try_set_uclamp_min(1024) == 0) g_uclamp_ok = 1;
        for (int i = 0; i < g_helpers; i++) {
            pthread_create(&g_threads[i], NULL, helper_main, (void *)(intptr_t)i);
        }
    } else {
        /* Caller acts as worker 0 on cpu11; helpers take slots 1..want-1. */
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
    }
    g_pool_ready = 1;
}

static void ensure_pool(int n_threads) {
    ensure_pool_ex(n_threads, g_async_mode);
}

void mxfp4_pin_big_cores(int n_threads) {
    ensure_pool_ex(n_threads, 0);
}

/* Async pool mode: pins main thread to cpu0 (2.6 GHz) for zero-GIL NPU calls and
 * runs n_workers (default 7) dedicated big-core worker pthreads for CPU MoE & DSA quant. */
void mxfp4_init_async_pool(int n_workers) {
    ensure_pool_ex(n_workers, 1);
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

void mxfp4_prewake_delayed(int delay_us, int warmup_us, int hot_us) {
    if (!g_pool_ready || g_helpers <= 0) return;
    wait_in_flight_idle();
    uint64_t t = now_ns();
    uint64_t s = t + (uint64_t)(delay_us > 0 ? delay_us : 0) * 1000ULL;
    uint64_t e = s + (uint64_t)(warmup_us > 0 ? warmup_us : 0) * 1000ULL;
    g_job.type = JOB_PREWAKE;
    g_job.prewake_start_ns = s;
    g_job.prewake_end_ns = e;
    atomic_store_explicit(&g_cancel_prewake, 0, memory_order_release);
    atomic_store_explicit(&g_hot_until_ns, hot_us > 0 ? (e + (uint64_t)hot_us * 1000ULL) : 0, memory_order_release);
    atomic_store_explicit(&g_job_active, 1, memory_order_seq_cst);
    atomic_fetch_add_explicit(&g_job_gen, 1, memory_order_seq_cst);
    if (atomic_load_explicit(&g_sleeping_threads, memory_order_seq_cst) > 0) {
        pthread_mutex_lock(&g_mtx);
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mtx);
    }
}

void mxfp4_prewake(int warmup_us, int hot_us) {
    mxfp4_prewake_delayed(0, warmup_us, hot_us);
}

void mxfp4_cooldown(void) {
    atomic_store_explicit(&g_hot_until_ns, 0, memory_order_release);
}

static void wakeup_pool(void);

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

    if (g_helpers > 0) wakeup_pool();

    /* Caller runs directly as worker 0 in sync mode; in async mode helpers execute all tasks. */
    if (!g_async_mode) {
        execute_moe_work();
    } else {
        const int w2_total = K_top * g_job.w2_chunks;
        while (atomic_load_explicit(&g_w2_done_tasks, memory_order_acquire) < w2_total) {
            __asm__ volatile("yield" ::: "memory");
        }
    }

    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }
}

static int build_dedup_groups(int T, int K_top, const int32_t *ids, DedupGroup *groups) {
    int n_groups = 0;
    int total = T * K_top;
    for (int tk = 0; tk < total; tk++) {
        int32_t eid = ids[tk];
        int t = tk / K_top;
        int found = -1;
        for (int g = 0; g < n_groups; g++) {
            if (groups[g].eid == eid) { found = g; break; }
        }
        if (found >= 0) {
            int c = groups[found].count++;
            groups[found].toks[c] = t;
            groups[found].slots[c] = tk;
        } else {
            groups[n_groups].eid = eid;
            groups[n_groups].count = 1;
            groups[n_groups].toks[0] = t;
            groups[n_groups].slots[0] = tk;
            n_groups++;
        }
    }
    /* Sort largest-count groups first so multi-token experts start earliest for load balance. */
    for (int i = 1; i < n_groups; i++) {
        DedupGroup tmp = groups[i];
        int j = i - 1;
        while (j >= 0 && groups[j].count < tmp.count) {
            groups[j + 1] = groups[j];
            j--;
        }
        groups[j + 1] = tmp;
    }
    return n_groups;
}

static void wakeup_pool(void) {
    atomic_store_explicit(&g_job_active, 1, memory_order_seq_cst);
    atomic_fetch_add_explicit(&g_job_gen, 1, memory_order_seq_cst);
    if (atomic_load_explicit(&g_sleeping_threads, memory_order_seq_cst) > 0) {
        pthread_mutex_lock(&g_mtx);
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mtx);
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

    int target_tasks;
    if (T <= MAX_T_BATCH && K_top <= MAX_K_TOP) {
        g_job.n_groups = build_dedup_groups(T, K_top, ids, g_dedup_groups);
        g_job.groups = g_dedup_groups;
        g_job.type = JOB_MOE_DEDUP;
        target_tasks = g_job.n_groups;
    } else {
        g_job.type = JOB_MOE_MULTI;
        target_tasks = T * K_top;
    }

    atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
    atomic_store_explicit(&g_multi_done_tasks, 0, memory_order_relaxed);

    if (g_helpers > 0) wakeup_pool();
    if (!g_async_mode) execute_moe_work();

    while (atomic_load_explicit(&g_multi_done_tasks, memory_order_acquire) < target_tasks) {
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

/* Zero-GIL async MoE submission: routes + quantizes in ~8 us, wakes the 7 big-core
 * pthreads, and returns immediately so the main thread on cpu0 can invoke NPU model.run(). */
void mxfp4_moe_submit_fp16(
    int T, int E, int K_top, int L, int H, float routed_scale,
    const __fp16 *scores_fp16,
    const float *router_biases,
    const __fp16 *latent_fp16,
    const uint8_t *w1, const uint8_t *s1,
    const uint8_t *w2, const uint8_t *s2,
    int stay_hot_us
) {
    ensure_pool_ex(g_pool_n > 0 ? g_pool_n : 7, 1);
    wait_in_flight_idle();
    g_async_T = T;
    g_async_K_top = K_top;
    g_async_L = L;
    g_async_pending = 1;

    g_job.T = T;
    g_job.K_top = K_top;
    g_job.L = L;
    g_job.H = H;
    g_job.w1_stride = (size_t)H * (L / 2);
    g_job.s1_stride = (size_t)H * (L / 32);
    g_job.w2_stride = (size_t)L * (H / 2);
    g_job.s2_stride = (size_t)L * (H / 32);
    g_job.w1 = w1;
    g_job.s1 = s1;
    g_job.w2 = w2;
    g_job.s2 = s2;
    g_job.stay_hot_ns = stay_hot_us > 0 ? (uint64_t)stay_hot_us * 1000ULL : 0;

    if (T == 1) {
        route_topk_fp16(E, K_top, routed_scale, scores_fp16, router_biases, g_ids_batch, g_w_batch);
        quant_x_q8_fp16(latent_fp16, L, g_xq1, g_xs1);
        g_job.type = JOB_MOE_T1;
        g_job.w1_chunks = 8;
        g_job.w1_step = H / 8;
        g_job.w2_chunks = 4;
        g_job.w2_step = L / 4;
        g_job.ids = g_ids_batch;
        g_job.xq1 = g_xq1;
        g_job.xs1 = g_xs1;
        g_job.hq1 = g_hq1;
        g_job.hs1 = g_hs1;
        g_job.partials1 = g_partials1;

        atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
        atomic_store_explicit(&g_exp_ready_mask, 0, memory_order_relaxed);
        atomic_store_explicit(&g_w2_done_tasks, 0, memory_order_relaxed);
        for (int k = 0; k < K_top; k++) {
            atomic_store_explicit(&g_exp_w1_rem[k], g_job.w1_chunks, memory_order_relaxed);
            atomic_store_explicit(&g_exp_w2_cursor[k], 0, memory_order_relaxed);
        }
    } else {
        for (int t = 0; t < T; t++) {
            route_topk_fp16(E, K_top, routed_scale, scores_fp16 + (size_t)t * E, router_biases,
                            g_ids_batch + (size_t)t * K_top, g_w_batch + (size_t)t * K_top);
            quant_x_q8_fp16(latent_fp16 + (size_t)t * L, L,
                            g_xq_batch + (size_t)t * L, g_xs_batch + (size_t)t * (L / 32));
        }
        g_job.ids = g_ids_batch;
        g_job.xq_all = g_xq_batch;
        g_job.xs_all = g_xs_batch;
        g_job.part_all = g_part_batch;
        g_job.n_groups = build_dedup_groups(T, K_top, g_ids_batch, g_dedup_groups);
        g_job.groups = g_dedup_groups;
        g_job.type = JOB_MOE_DEDUP;
        atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
        atomic_store_explicit(&g_multi_done_tasks, 0, memory_order_relaxed);
    }

    wakeup_pool();
}

void mxfp4_moe_wait_fp16(__fp16 *out_fp16) {
    if (!g_async_pending) return;
    /* NPU call already returned: cpu0 (2.6 GHz) joins the 7 big-core workers as worker #8! */
    execute_moe_work();
    const int T = g_async_T;
    const int K_top = g_async_K_top;
    const int L = g_async_L;
    if (T == 1) {
        const int w2_total = K_top * g_job.w2_chunks;
        while (atomic_load_explicit(&g_w2_done_tasks, memory_order_acquire) < w2_total) {
            __asm__ volatile("yield" ::: "memory");
        }
        atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
        float acc[MAX_L];
        memset(acc, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(g_w_batch[k]);
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(acc + i, vfmaq_f32(vld1q_f32(acc + i), vld1q_f32(g_partials1[k] + i), wv));
            }
        }
        for (int i = 0; i < L; i += 4) {
            vst1_f16(out_fp16 + i, vcvt_f16_f32(vld1q_f32(acc + i)));
        }
    } else {
        const int target = g_job.n_groups;
        while (atomic_load_explicit(&g_multi_done_tasks, memory_order_acquire) < target) {
            __asm__ volatile("yield" ::: "memory");
        }
        atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
        float acc[MAX_L];
        for (int t = 0; t < T; t++) {
            memset(acc, 0, (size_t)L * sizeof(float));
            for (int k = 0; k < K_top; k++) {
                float32x4_t wv = vdupq_n_f32(g_w_batch[t * K_top + k]);
                const float *pk = g_part_batch + (size_t)(t * K_top + k) * L;
                for (int i = 0; i < L; i += 4) {
                    vst1q_f32(acc + i, vfmaq_f32(vld1q_f32(acc + i), vld1q_f32(pk + i), wv));
                }
            }
            __fp16 *ot = out_fp16 + (size_t)t * L;
            for (int i = 0; i < L; i += 4) {
                vst1_f16(ot + i, vcvt_f16_f32(vld1q_f32(acc + i)));
            }
        }
    }
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }
    g_async_pending = 0;
}

void dsa_quant_batch_submit(
    int n_layers, int T,
    const uint64_t *packed_ptrs,
    const uint64_t *kq_ptrs, const uint64_t *ks_ptrs,
    const uint64_t *vq_ptrs, const uint64_t *vs_ptrs,
    const uint64_t *ikq_ptrs, const uint64_t *iks_ptrs
) {
    if (n_layers <= 0) return;
    if (n_layers > MAX_DSA_LAYERS) n_layers = MAX_DSA_LAYERS;
    ensure_pool_ex(g_pool_n > 0 ? g_pool_n : 7, 1);
    wait_in_flight_idle();
    g_job.type = JOB_DSA_QUANT;
    g_job.n_dsa = n_layers;
    g_job.stay_hot_ns = 0;
    for (int i = 0; i < n_layers; i++) {
        g_job.dsa_items[i].T = T;
        g_job.dsa_items[i].packed = (const __fp16 *)(uintptr_t)packed_ptrs[i];
        g_job.dsa_items[i].k_q    = (int8_t *)(uintptr_t)kq_ptrs[i];
        g_job.dsa_items[i].k_s    = (__fp16 *)(uintptr_t)ks_ptrs[i];
        g_job.dsa_items[i].v_q    = (int8_t *)(uintptr_t)vq_ptrs[i];
        g_job.dsa_items[i].v_s    = (__fp16 *)(uintptr_t)vs_ptrs[i];
        g_job.dsa_items[i].ik_q   = (int8_t *)(uintptr_t)ikq_ptrs[i];
        g_job.dsa_items[i].ik_s   = (__fp16 *)(uintptr_t)iks_ptrs[i];
    }
    atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
    atomic_store_explicit(&g_multi_done_tasks, 0, memory_order_relaxed);
    wakeup_pool();
}

void dsa_quant_batch_wait(void) {
    execute_moe_work();
    while (atomic_load_explicit(&g_multi_done_tasks, memory_order_acquire) < g_job.n_dsa) {
        __asm__ volatile("yield" ::: "memory");
    }
    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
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

    int32_t *ids_all = (T <= MAX_T_BATCH && K_top <= MAX_K_TOP) ? g_ids_batch : (int32_t *)malloc((size_t)T * K_top * sizeof(int32_t));
    float *w_all = (T <= MAX_T_BATCH && K_top <= MAX_K_TOP) ? g_w_batch : (float *)malloc((size_t)T * K_top * sizeof(float));
    int8_t *xq_all = (T <= MAX_T_BATCH && L <= MAX_L) ? g_xq_batch : (int8_t *)malloc((size_t)T * L);
    float *xs_all = (T <= MAX_T_BATCH && L <= MAX_L) ? g_xs_batch : (float *)malloc((size_t)T * (L / 32) * sizeof(float));
    float *part_all = (T <= MAX_T_BATCH && K_top <= MAX_K_TOP && L <= MAX_L) ? g_part_batch : (float *)malloc((size_t)T * K_top * L * sizeof(float));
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

    if (ids_all != g_ids_batch) free(ids_all);
    if (w_all != g_w_batch) free(w_all);
    if (xq_all != g_xq_batch) free(xq_all);
    if (xs_all != g_xs_batch) free(xs_all);
    if (part_all != g_part_batch) free(part_all);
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

/* Parallel 7-big-core NEON TopK(32) over [K, V] FP16 logits + exact DFlash2
 * CandidateSelector Viterbi DP: S_t(a, b) = U_t(b) + <pred[a] * gate_t, succ[b]>.
 */
static inline float dot_f32_fp16(const float *a, const __fp16 *b, int R) {
    float32x4_t acc0 = vdupq_n_f32(0.0f);
    float32x4_t acc1 = vdupq_n_f32(0.0f);
    int i = 0;
    for (; i + 8 <= R; i += 8) {
        acc0 = vfmaq_f32(acc0, vld1q_f32(a + i),     vcvt_f32_f16(vld1_f16(b + i)));
        acc1 = vfmaq_f32(acc1, vld1q_f32(a + i + 4), vcvt_f32_f16(vld1_f16(b + i + 4)));
    }
    float s = vaddvq_f32(vaddq_f32(acc0, acc1));
    for (; i < R; i++) s += a[i] * (float)b[i];
    return s;
}

void dflash2_select_viterbi_fp16(
    int K, int V, int R, int topk,
    int anchor_tok,
    const __fp16 *logits_fp16,
    const __fp16 *gates_fp16,
    const __fp16 *pred_fp16,
    const __fp16 *succ_fp16,
    int32_t *out_tokens,
    float *out_probs,
    float *out_expected_accept
) {
    if (K > MAX_DF_K) K = MAX_DF_K;
    if (topk > MAX_DF_TOPK) topk = MAX_DF_TOPK;
    ensure_pool_ex(g_pool_n > 0 ? g_pool_n : 7, 1);
    wait_in_flight_idle();

    g_job.type = JOB_TOPK_FP16;
    g_job.df_K = K;
    g_job.df_V = V;
    g_job.df_topk = topk;
    g_job.df_logits = logits_fp16;
    g_job.df_topv = g_df_topv;
    g_job.df_topi = g_df_topi;
    g_job.stay_hot_ns = 0;
    atomic_store_explicit(&g_w1_cursor, 0, memory_order_relaxed);
    atomic_store_explicit(&g_multi_done_tasks, 0, memory_order_relaxed);

    if (g_helpers > 0) wakeup_pool();
    execute_moe_work();
    while (atomic_load_explicit(&g_multi_done_tasks, memory_order_acquire) < K) {
        __asm__ volatile("yield" ::: "memory");
    }
    atomic_store_explicit(&g_job_active, 0, memory_order_seq_cst);
    while (atomic_load_explicit(&g_in_flight, memory_order_acquire) > 0) {
        __asm__ volatile("yield" ::: "memory");
    }

    /* Fast path if codebooks not provided: return pure unary argmax + softmax confidence. */
    if (!gates_fp16 || !pred_fp16 || !succ_fp16) {
        float cum = 1.0f, exp_acc = 1.0f;
        for (int j = 0; j < K; j++) {
            out_tokens[j] = g_df_topi[j][0];
            float mx = g_df_topv[j][0];
            float denom = 0.0f;
            for (int c = 0; c < topk; c++) denom += expf(g_df_topv[j][c] - mx);
            float p = 1.0f / (denom > 1e-8f ? denom : 1.0f);
            if (out_probs) out_probs[j] = p;
            cum *= p;
            exp_acc += cum;
        }
        if (out_expected_accept) *out_expected_accept = exp_acc;
        return;
    }

    float gate_f[256];
    float pg[MAX_DF_TOPK][256];
    float dp[MAX_DF_TOPK], next_dp[MAX_DF_TOPK];
    int bp[MAX_DF_K][MAX_DF_TOPK];
    float step_scores[MAX_DF_K][MAX_DF_TOPK];

    /* Step j = 0: predecessor is known anchor_tok. */
    const __fp16 *g0 = gates_fp16;
    int p0 = (anchor_tok >= 0 && anchor_tok < V) ? anchor_tok : 0;
    const __fp16 *pr0 = pred_fp16 + (size_t)p0 * R;
    for (int r = 0; r < R; r += 4) {
        vst1q_f32(gate_f + r, vmulq_f32(vcvt_f32_f16(vld1_f16(g0 + r)), vcvt_f32_f16(vld1_f16(pr0 + r))));
    }
    for (int c = 0; c < topk; c++) {
        int cid = g_df_topi[0][c];
        float sc = g_df_topv[0][c] + dot_f32_fp16(gate_f, succ_fp16 + (size_t)cid * R, R);
        dp[c] = sc;
        step_scores[0][c] = sc;
    }

    /* Steps j = 1..K-1: full exact topk x topk Viterbi DP. */
    for (int j = 1; j < K; j++) {
        const __fp16 *gj = gates_fp16 + (size_t)j * R;
        for (int r = 0; r < R; r += 4) {
            vst1q_f32(gate_f + r, vcvt_f32_f16(vld1_f16(gj + r)));
        }
        for (int a = 0; a < topk; a++) {
            const __fp16 *pa = pred_fp16 + (size_t)g_df_topi[j - 1][a] * R;
            for (int r = 0; r < R; r += 4) {
                vst1q_f32(pg[a] + r, vmulq_f32(vld1q_f32(gate_f + r), vcvt_f32_f16(vld1_f16(pa + r))));
            }
        }
        for (int b = 0; b < topk; b++) {
            const __fp16 *sb = succ_fp16 + (size_t)g_df_topi[j][b] * R;
            float ub = g_df_topv[j][b];
            float best_val = -1e30f;
            int best_a = 0;
            for (int a = 0; a < topk; a++) {
                float val = dp[a] + ub + dot_f32_fp16(pg[a], sb, R);
                if (val > best_val) { best_val = val; best_a = a; }
            }
            next_dp[b] = best_val;
            bp[j][b] = best_a;
        }
        for (int b = 0; b < topk; b++) dp[b] = next_dp[b];
    }

    /* Backtrack globally optimal path. */
    int path[MAX_DF_K];
    int best_end = 0;
    for (int b = 1; b < topk; b++) {
        if (dp[b] > dp[best_end]) best_end = b;
    }
    path[K - 1] = best_end;
    for (int j = K - 1; j >= 1; j--) {
        path[j - 1] = bp[j][path[j]];
    }
    for (int j = 0; j < K; j++) {
        out_tokens[j] = g_df_topi[j][path[j]];
    }

    /* Compute per-step calibrated softmax probability along chosen path for adaptive T routing. */
    float cum = 1.0f, exp_acc = 1.0f;
    for (int j = 0; j < K; j++) {
        if (j > 0) {
            const __fp16 *gj = gates_fp16 + (size_t)j * R;
            const __fp16 *pr = pred_fp16 + (size_t)out_tokens[j - 1] * R;
            for (int r = 0; r < R; r += 4) {
                vst1q_f32(gate_f + r, vmulq_f32(vcvt_f32_f16(vld1_f16(gj + r)), vcvt_f32_f16(vld1_f16(pr + r))));
            }
            for (int c = 0; c < topk; c++) {
                step_scores[j][c] = g_df_topv[j][c] + dot_f32_fp16(gate_f, succ_fp16 + (size_t)g_df_topi[j][c] * R, R);
            }
        }
        float mx = step_scores[j][0];
        for (int c = 1; c < topk; c++) if (step_scores[j][c] > mx) mx = step_scores[j][c];
        float denom = 0.0f;
        for (int c = 0; c < topk; c++) denom += expf(step_scores[j][c] - mx);
        float p = expf(step_scores[j][path[j]] - mx) / (denom > 1e-8f ? denom : 1.0f);
        if (out_probs) out_probs[j] = p;
        cum *= p;
        exp_acc += cum;
    }
    if (out_expected_accept) *out_expected_accept = exp_acc;
}
