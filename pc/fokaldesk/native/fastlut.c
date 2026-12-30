/* 3D LUT with trilinear interpolation. lut is N^3 * 3 uint16 (8.7 fixed point),
 * indexed [r][g][b], values stored B,G,R. Pixels are packed BGR. */
#include <stdint.h>
#ifdef _WIN32
__declspec(dllexport)
#endif
void fk_lut3d(const uint8_t *s, uint8_t *d, long n, const uint16_t *lut, int N) {
    int pos[256], fr[256];
    for (int i = 0; i < 256; i++) {
        int v = i * (N - 1) * 256 / 255;
        pos[i] = v >> 8; fr[i] = v & 255;
        if (pos[i] >= N - 1) { pos[i] = N - 2; fr[i] = 256; }
    }
    const int sb = 3, sg = 3 * N, sr = 3 * N * N;
#pragma omp parallel for schedule(static)
    for (long i = 0; i < n; i++) {
        const uint8_t *p = s + 3 * i;
        int fb = fr[p[0]], fg = fr[p[1]], f_r = fr[p[2]];
        const uint16_t *l = lut + pos[p[0]] * sb + pos[p[1]] * sg + pos[p[2]] * sr;
        for (int c = 0; c < 3; c++, l++) {
            int a = l[0] * (256 - fb) + l[sb] * fb, b = l[sg] * (256 - fb) + l[sg + sb] * fb;
            int e = l[sr] * (256 - fb) + l[sr + sb] * fb, f = l[sr + sg] * (256 - fb) + l[sr + sg + sb] * fb;
            a = (a >> 8) * (256 - fg) + (b >> 8) * fg;
            e = (e >> 8) * (256 - fg) + (f >> 8) * fg;
            int v = ((a >> 8) * (256 - f_r) + (e >> 8) * f_r) >> 8;
            d[3 * i + c] = (uint8_t)((v + 64) >> 7);
        }
    }
}
