/* ARMv9 NEON MXFP4 Shortcut-MoE kernel for Cortex-A720 (8 big cores).
 * Row-chunked 2-row-unrolled vqtbl1q_s8 + vdotq_s32 GEMV for 10 active routed experts
 * (768 -> 4096 -> 768) with clamped_relu2(16.0).
 */
#define _GNU_SOURCE
#include <math.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <omp.h>
#include <arm_neon.h>

/* 2 * FP4_E2M1 values are exact signed integers in [-12, 12]. */
static const int8_t FP4_X2_LUT[16] = {
    0, 1, 2, 3, 4, 6, 8, 12,
    0, -1, -2, -3, -4, -6, -8, -12
};

static int g_big_cpus[32];
static int g_num_big = 0;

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
    /* Select cores within 20% of max frequency (excludes Cortex-A520 little cores). */
    long thresh = (max_freq * 8) / 10;
    for (int i = 0; i < ncpu; i++) {
        if (freqs[i] >= thresh) g_big_cpus[g_num_big++] = i;
    }
}

void mxfp4_pin_big_cores(int n_threads) {
    detect_big_cores();
    if (g_num_big <= 0) return;
    int nt = (n_threads > 0 && n_threads <= g_num_big) ? n_threads : g_num_big;
    omp_set_num_threads(nt);
    #pragma omp parallel
    {
        int tid = omp_get_thread_num();
        if (tid < g_num_big) {
            cpu_set_t mask;
            CPU_ZERO(&mask);
            CPU_SET(g_big_cpus[tid], &mask);
            sched_setaffinity(0, sizeof(mask), &mask);
        }
    }
}

static inline float e8m0_to_f32(uint8_t s) {
    if (s == 0) return 0.0f;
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

static void quant_x_q8(const float *x, int K, int8_t *xq, float *xs) {
    int nb = K / 32;
    for (int b = 0; b < nb; b++) {
        const float *xb = x + b * 32;
        float32x4_t amax = vdupq_n_f32(0.0f);
        for (int j = 0; j < 32; j += 4)
            amax = vmaxq_f32(amax, vabsq_f32(vld1q_f32(xb + j)));
        float m = vmaxvq_f32(amax);
        float s = m > 1e-8f ? m / 127.0f : 1e-8f;
        float inv = 1.0f / s;
        xs[b] = s * 0.5f;
        int8_t *qb = xq + b * 32;
        for (int j = 0; j < 32; j += 4) {
            int32x4_t qi = vcvtnq_s32_f32(vmulq_n_f32(vld1q_f32(xb + j), inv));
            qb[j + 0] = (int8_t)vgetq_lane_s32(qi, 0);
            qb[j + 1] = (int8_t)vgetq_lane_s32(qi, 1);
            qb[j + 2] = (int8_t)vgetq_lane_s32(qi, 2);
            qb[j + 3] = (int8_t)vgetq_lane_s32(qi, 3);
        }
    }
}

static void matvec_mxfp4_q8_range(
    const int8_t *xq, const float *xs,
    const uint8_t *w, const uint8_t *sc,
    int r0, int r1, int K, float *out, int act
) {
    const int8x16_t lut = vld1q_s8(FP4_X2_LUT);
    const uint8x16_t mask_lo = vdupq_n_u8(0x0F);
    const int kb = K / 32;
    const int kh = K / 2;

    int r = r0;
    for (; r + 1 < r1; r += 2) {
        const uint8_t *wr0 = w + (size_t)r * kh;
        const uint8_t *sr0 = sc + (size_t)r * kb;
        const uint8_t *wr1 = wr0 + kh;
        const uint8_t *sr1 = sr0 + kb;
        __builtin_prefetch(wr0 + 2 * kh, 0, 0);
        __builtin_prefetch(wr1 + 2 * kh, 0, 0);
        float acc0 = 0.0f;
        float acc1 = 0.0f;
        for (int b = 0; b < kb; b++) {
            int8x16_t x0 = vld1q_s8(xq + b * 32);
            int8x16_t x1 = vld1q_s8(xq + b * 32 + 16);
            float xsb = xs[b];

            uint8x16_t p0 = vld1q_u8(wr0 + b * 16);
            int8x16x2_t z0 = vzipq_s8(
                vqtbl1q_s8(lut, vandq_u8(p0, mask_lo)),
                vqtbl1q_s8(lut, vshrq_n_u8(p0, 4))
            );
            int32x4_t d0 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), z0.val[0], x0), z0.val[1], x1);
            acc0 += (float)vaddvq_s32(d0) * (xsb * e8m0_to_f32(sr0[b]));

            uint8x16_t p1 = vld1q_u8(wr1 + b * 16);
            int8x16x2_t z1 = vzipq_s8(
                vqtbl1q_s8(lut, vandq_u8(p1, mask_lo)),
                vqtbl1q_s8(lut, vshrq_n_u8(p1, 4))
            );
            int32x4_t d1 = vdotq_s32(vdotq_s32(vdupq_n_s32(0), z1.val[0], x0), z1.val[1], x1);
            acc1 += (float)vaddvq_s32(d1) * (xsb * e8m0_to_f32(sr1[b]));
        }
        out[r] = act ? clamped_relu2(acc0) : acc0;
        out[r + 1] = act ? clamped_relu2(acc1) : acc1;
    }
    for (; r < r1; r++) {
        const uint8_t *wr = w + (size_t)r * kh;
        const uint8_t *sr = sc + (size_t)r * kb;
        float acc = 0.0f;
        for (int b = 0; b < kb; b++) {
            uint8x16_t p = vld1q_u8(wr + b * 16);
            int8x16x2_t z = vzipq_s8(
                vqtbl1q_s8(lut, vandq_u8(p, mask_lo)),
                vqtbl1q_s8(lut, vshrq_n_u8(p, 4))
            );
            int32x4_t d = vdotq_s32(
                vdotq_s32(vdupq_n_s32(0), z.val[0], vld1q_s8(xq + b * 32)),
                z.val[1],
                vld1q_s8(xq + b * 32 + 16)
            );
            acc += (float)vaddvq_s32(d) * (xs[b] * e8m0_to_f32(sr[b]));
        }
        out[r] = act ? clamped_relu2(acc) : acc;
    }
}

/* Execute top-K MXFP4 routed experts for T tokens:
 *   latent:  [T, L] float32 (L=768)
 *   ids:     [T, K] int32   (K=10)
 *   weights: [T, K] float32 (already normalized * routed_scale)
 *   w1:      [E, H, L/2] uint8, s1: [E, H, L/32] uint8
 *   w2:      [E, L, H/2] uint8, s2: [E, L, H/32] uint8
 *   out:     [T, L] float32 (accumulated weighted sum across K experts)
 */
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
    const size_t w1_stride = (size_t)H * (L / 2);
    const size_t s1_stride = (size_t)H * (L / 32);
    const size_t w2_stride = (size_t)L * (H / 2);
    const size_t s2_stride = (size_t)L * (H / 32);

    if (n_threads > 0) omp_set_num_threads(n_threads);

    if (T == 1 && K_top <= 16 && L <= 1024 && H <= 4096) {
        int8_t xq[1024];
        float xs[32];
        quant_x_q8(latent, L, xq, xs);

        float h_buf[16][4096];
        int8_t hq[16][4096];
        float hs[16][128];
        float partials[16][1024];

        /* Row-chunked across all K_top experts so all 8 big cores get balanced 1/8 shares. */
        const int w1_chunks = 8; /* 512 rows/chunk * 10 experts = 80 tasks -> 10/core */
        const int w1_step = H / w1_chunks;
        const int w2_chunks = 4; /* 192 rows/chunk * 10 experts = 40 tasks -> 5/core */
        const int w2_step = L / w2_chunks;

        #pragma omp parallel
        {
            #pragma omp for schedule(static)
            for (int task = 0; task < K_top * w1_chunks; task++) {
                int k = task / w1_chunks;
                int c = task % w1_chunks;
                int eid = ids[k];
                int r0 = c * w1_step;
                int r1 = (c == w1_chunks - 1) ? H : r0 + w1_step;
                matvec_mxfp4_q8_range(
                    xq, xs,
                    w1 + (size_t)eid * w1_stride, s1 + (size_t)eid * s1_stride,
                    r0, r1, L, h_buf[k], 1
                );
            }

            #pragma omp for schedule(static)
            for (int k = 0; k < K_top; k++) {
                quant_x_q8(h_buf[k], H, hq[k], hs[k]);
            }

            #pragma omp for schedule(static)
            for (int task = 0; task < K_top * w2_chunks; task++) {
                int k = task / w2_chunks;
                int c = task % w2_chunks;
                int eid = ids[k];
                int r0 = c * w2_step;
                int r1 = (c == w2_chunks - 1) ? L : r0 + w2_step;
                matvec_mxfp4_q8_range(
                    hq[k], hs[k],
                    w2 + (size_t)eid * w2_stride, s2 + (size_t)eid * s2_stride,
                    r0, r1, H, partials[k], 0
                );
            }
        }

        memset(out, 0, (size_t)L * sizeof(float));
        for (int k = 0; k < K_top; k++) {
            float32x4_t wv = vdupq_n_f32(weights[k]);
            for (int i = 0; i < L; i += 4) {
                vst1q_f32(out + i, vfmaq_f32(vld1q_f32(out + i), vld1q_f32(partials[k] + i), wv));
            }
        }
        return;
    }

    /* Multi-token path (e.g. T=8 verify): parallelize across T * K_top expert invocations. */
    int8_t *xq_all = (int8_t *)malloc((size_t)T * L);
    float *xs_all = (float *)malloc((size_t)T * (L / 32) * sizeof(float));
    float *part_all = (float *)malloc((size_t)T * K_top * L * sizeof(float));
    for (int t = 0; t < T; t++) {
        quant_x_q8(latent + (size_t)t * L, L, xq_all + (size_t)t * L, xs_all + (size_t)t * (L / 32));
    }

    #pragma omp parallel for schedule(dynamic, 1)
    for (int tk = 0; tk < T * K_top; tk++) {
        int t = tk / K_top;
        int k = tk % K_top;
        int eid = ids[tk];
        float h_buf[4096];
        int8_t hq[4096];
        float hs[128];
        matvec_mxfp4_q8_range(
            xq_all + (size_t)t * L, xs_all + (size_t)t * (L / 32),
            w1 + (size_t)eid * w1_stride, s1 + (size_t)eid * s1_stride,
            0, H, L, h_buf, 1
        );
        quant_x_q8(h_buf, H, hq, hs);
        matvec_mxfp4_q8_range(
            hq, hs,
            w2 + (size_t)eid * w2_stride, s2 + (size_t)eid * s2_stride,
            0, L, H, part_all + (size_t)tk * L, 0
        );
    }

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
