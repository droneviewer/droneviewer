/* droneviewer model3d helper: frugal photogrammetry front-end.
 *
 * Generic C, no dependency beyond libc/libm. Compiled optimized
 * for the target (NEON on Cortex-A7, SSE/AVX auto-vectorisation
 * elsewhere); the Python service keeps a pure-Python fallback.
 *
 *   model3d-helper features in.ppm out.bin
 *   model3d-helper matches a.bin b.bin
 *
 * Features: FAST-9 corners at two scales, orientation by intensity
 * centroid, rotated BRIEF 256-bit descriptors on a smoothed image.
 * Binary feature file: "DV3DF1", uint32 count, then records of
 * float x, float y, int32 score, uint8 r,g,b,pad, uint8 desc[32].
 * Matches are printed as "i j distance" lines, mutual best with
 * a ratio test and a bounded displacement window. XFeat feature
 * files ("DV3DX1", 64 int8 descriptors, written by the ONNX
 * detector) are matched by cosine distance in thousandths.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_FEATURES 900
#define DESC_BYTES 32

typedef struct {
    float x, y;
    int32_t score;
    uint8_t r, g, b, pad;
    uint8_t desc[DESC_BYTES];
} Feature;

static int read_ppm(const char *path, int *width, int *height,
                    uint8_t **pixels) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    char magic[3] = {0};
    int maxval = 0;
    if (fscanf(f, "%2s %d %d %d", magic, width, height, &maxval) != 4
            || strcmp(magic, "P6") != 0 || maxval != 255
            || *width < 32 || *height < 32
            || *width > 4096 || *height > 4096) {
        fclose(f);
        return -1;
    }
    fgetc(f);
    size_t bytes = (size_t)*width * *height * 3;
    *pixels = malloc(bytes);
    if (!*pixels || fread(*pixels, 1, bytes, f) != bytes) {
        fclose(f);
        free(*pixels);
        return -1;
    }
    fclose(f);
    return 0;
}

/* Deterministic BRIEF sampling pairs in a 31x31 patch. */
static int brief_pairs[256][4];
static void init_brief(void) {
    uint32_t state = 123456789u;
    for (int i = 0; i < 256; i++) {
        for (int k = 0; k < 4; k++) {
            state = state * 1664525u + 1013904223u;
            int v = (int)((state >> 16) % 31) - 15;
            brief_pairs[i][k] = v;
        }
    }
}

static int smoothed(const uint8_t *gray, int width, int x, int y) {
    int sum = 0;
    for (int dy = -2; dy <= 2; dy++)
        for (int dx = -2; dx <= 2; dx++)
            sum += gray[(y + dy) * width + x + dx];
    return sum / 25;
}

static int compare_feature(const void *a, const void *b) {
    const Feature *fa = a, *fb = b;
    return (fb->score > fa->score) - (fb->score < fa->score);
}

static int extract_scale(const uint8_t *pixels, int width, int height,
                         int scale, Feature *out, int capacity) {
    int w = width / scale, h = height / scale;
    uint8_t *gray = malloc((size_t)w * h);
    if (!gray) return 0;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            const uint8_t *p = pixels
                + ((size_t)(y * scale) * width + x * scale) * 3;
            gray[y * w + x] =
                (uint8_t)((p[0] * 3 + p[1] * 6 + p[2]) / 10);
        }
    }
    static const int circle[16][2] = {
        {0,-3},{1,-3},{2,-2},{3,-1},{3,0},{3,1},{2,2},{1,3},
        {0,3},{-1,3},{-2,2},{-3,1},{-3,0},{-3,-1},{-2,-2},{-1,-3}};
    /* One best corner per 12x12 cell: spatial coverage first. */
    int cells_x = w / 12 + 1, cells_y = h / 12 + 1;
    Feature *best = calloc((size_t)cells_x * cells_y, sizeof(Feature));
    if (!best) { free(gray); return 0; }
    const int threshold = 18;
    for (int y = 24; y < h - 24; y++) {
        for (int x = 24; x < w - 24; x++) {
            int center = gray[y * w + x];
            int brighter = 0, darker = 0, score = 0;
            for (int i = 0; i < 16; i++) {
                int v = gray[(y + circle[i][1]) * w + x + circle[i][0]];
                if (v > center + threshold) brighter++;
                else if (v < center - threshold) darker++;
                score += abs(v - center);
            }
            /* FAST-9 relaxed to a count: contiguous-arc test is
               stricter but this keeps texture in aerial views. */
            if (brighter < 7 && darker < 7) continue;
            int cell = (y / 12) * cells_x + x / 12;
            if (score <= best[cell].score) continue;
            /* Orientation: intensity centroid of the patch. */
            double m10 = 0, m01 = 0;
            for (int dy = -12; dy <= 12; dy += 3)
                for (int dx = -12; dx <= 12; dx += 3) {
                    int v = gray[(y + dy) * w + x + dx];
                    m10 += dx * v;
                    m01 += dy * v;
                }
            double angle = atan2(m01, m10);
            double ca = cos(angle), sa = sin(angle);
            Feature feature;
            memset(&feature, 0, sizeof(feature));
            feature.x = (float)(x * scale);
            feature.y = (float)(y * scale);
            feature.score = score;
            const uint8_t *p = pixels
                + ((size_t)(y * scale) * width + x * scale) * 3;
            feature.r = p[0]; feature.g = p[1]; feature.b = p[2];
            for (int i = 0; i < 256; i++) {
                int ax = brief_pairs[i][0], ay = brief_pairs[i][1];
                int bx = brief_pairs[i][2], by = brief_pairs[i][3];
                int rax = (int)lrint(ax * ca - ay * sa);
                int ray = (int)lrint(ax * sa + ay * ca);
                int rbx = (int)lrint(bx * ca - by * sa);
                int rby = (int)lrint(bx * sa + by * ca);
                int va = smoothed(gray, w, x + rax, y + ray);
                int vb = smoothed(gray, w, x + rbx, y + rby);
                if (va < vb)
                    feature.desc[i / 8] |= (uint8_t)(1u << (i % 8));
            }
            best[cell] = feature;
        }
    }
    int count = 0;
    for (int i = 0; i < cells_x * cells_y && count < capacity; i++)
        if (best[i].score > 0) out[count++] = best[i];
    free(best);
    free(gray);
    return count;
}

static int cmd_features(const char *input, const char *output) {
    int width, height;
    uint8_t *pixels = NULL;
    if (read_ppm(input, &width, &height, &pixels) != 0) return 1;
    init_brief();
    Feature *features = malloc(sizeof(Feature) * MAX_FEATURES * 2);
    if (!features) { free(pixels); return 1; }
    int count = extract_scale(pixels, width, height, 1,
                              features, MAX_FEATURES);
    int coarse = extract_scale(pixels, width, height, 2,
                               features + count,
                               MAX_FEATURES - count / 2);
    count += coarse;
    free(pixels);
    qsort(features, count, sizeof(Feature), compare_feature);
    if (count > MAX_FEATURES) count = MAX_FEATURES;
    FILE *f = fopen(output, "wb");
    if (!f) { free(features); return 1; }
    fwrite("DV3DF1", 1, 6, f);
    uint32_t n = (uint32_t)count;
    fwrite(&n, sizeof(n), 1, f);
    fwrite(features, sizeof(Feature), count, f);
    fclose(f);
    free(features);
    printf("%d\n", count);
    return 0;
}

static int read_features(const char *path, Feature **out) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    char magic[6];
    uint32_t count = 0;
    if (fread(magic, 1, 6, f) != 6
            || memcmp(magic, "DV3DF1", 6) != 0
            || fread(&count, sizeof(count), 1, f) != 1
            || count > 100000) {
        fclose(f);
        return -1;
    }
    *out = malloc(sizeof(Feature) * (count ? count : 1));
    if (!*out || fread(*out, sizeof(Feature), count, f) != count) {
        fclose(f);
        free(*out);
        return -1;
    }
    fclose(f);
    return (int)count;
}

static int hamming(const uint8_t *a, const uint8_t *b) {
    int dist = 0;
    for (int i = 0; i < DESC_BYTES; i++)
        dist += __builtin_popcount((unsigned)(a[i] ^ b[i]));
    return dist;
}

static void best_matches(const Feature *source, int ns,
                         const Feature *target, int nt,
                         int *best, int *best_dist) {
    for (int i = 0; i < ns; i++) {
        int first = 100000, second = 100000, arg = -1;
        for (int j = 0; j < nt; j++) {
            if (fabsf(source[i].x - target[j].x) > 240
                    || fabsf(source[i].y - target[j].y) > 150)
                continue;
            int dist = hamming(source[i].desc, target[j].desc);
            if (dist < first) {
                second = first; first = dist; arg = j;
            } else if (dist < second) {
                second = dist;
            }
        }
        best[i] = (arg >= 0 && first < 72
                   && first < 0.82 * second) ? arg : -1;
        best_dist[i] = first;
    }
}

static int cmd_matches(const char *path_a, const char *path_b) {
    Feature *a = NULL, *b = NULL;
    int na = read_features(path_a, &a);
    int nb = read_features(path_b, &b);
    if (na < 0 || nb < 0) { free(a); free(b); return 1; }
    int *forward = malloc(sizeof(int) * (na ? na : 1));
    int *backward = malloc(sizeof(int) * (nb ? nb : 1));
    int *dist = malloc(sizeof(int) * (na ? na : 1));
    int *dist_b = malloc(sizeof(int) * (nb ? nb : 1));
    if (!forward || !backward || !dist || !dist_b) return 1;
    best_matches(a, na, b, nb, forward, dist);
    best_matches(b, nb, a, na, backward, dist_b);
    for (int i = 0; i < na; i++) {
        int j = forward[i];
        if (j >= 0 && backward[j] == i)
            printf("%d %d %d\n", i, j, dist[i]);
    }
    free(a); free(b); free(forward); free(backward);
    free(dist); free(dist_b);
    return 0;
}


/* --- XFeat records and cosine matching --- */
typedef struct {
    float x, y;
    int32_t score;
    uint8_t r, g, b, pad;
    int8_t desc[64];
} XFeature;

static int read_xfeatures(const char *path, XFeature **out) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    char magic[6];
    uint32_t count = 0;
    if (fread(magic, 1, 6, f) != 6
            || memcmp(magic, "DV3DX1", 6) != 0
            || fread(&count, sizeof(count), 1, f) != 1
            || count > 100000) {
        fclose(f);
        return -1;
    }
    *out = malloc(sizeof(XFeature) * (count ? count : 1));
    if (!*out || fread(*out, sizeof(XFeature), count, f) != count) {
        fclose(f);
        free(*out);
        return -1;
    }
    fclose(f);
    return (int)count;
}

static int is_xfeat_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    char magic[6] = {0};
    size_t got = fread(magic, 1, 6, f);
    fclose(f);
    return got == 6 && memcmp(magic, "DV3DX1", 6) == 0;
}

static int cosine_distance(const int8_t *a, const int8_t *b) {
    /* Descriptors are L2-normalised then quantised by 127, so
       the dot product over 127*127 is the cosine similarity. */
    int dot = 0;
    for (int i = 0; i < 64; i++) dot += (int)a[i] * (int)b[i];
    int dist = 1000 - dot * 1000 / (127 * 127);
    return dist < 0 ? 0 : dist;
}

static void best_xmatches(const XFeature *source, int ns,
                          const XFeature *target, int nt,
                          int *best, int *best_dist) {
    for (int i = 0; i < ns; i++) {
        int first = 100000, second = 100000, arg = -1;
        for (int j = 0; j < nt; j++) {
            if (fabsf(source[i].x - target[j].x) > 240
                    || fabsf(source[i].y - target[j].y) > 150)
                continue;
            int dist = cosine_distance(source[i].desc,
                                       target[j].desc);
            if (dist < first) {
                second = first; first = dist; arg = j;
            } else if (dist < second) {
                second = dist;
            }
        }
        /* Cosine above 0.78 and a clear winner. */
        best[i] = (arg >= 0 && first < 220
                   && first < 0.90 * second) ? arg : -1;
        best_dist[i] = first;
    }
}

static int cmd_xmatches(const char *path_a, const char *path_b) {
    XFeature *a = NULL, *b = NULL;
    int na = read_xfeatures(path_a, &a);
    int nb = read_xfeatures(path_b, &b);
    if (na < 0 || nb < 0) { free(a); free(b); return 1; }
    int *forward = malloc(sizeof(int) * (na ? na : 1));
    int *backward = malloc(sizeof(int) * (nb ? nb : 1));
    int *dist = malloc(sizeof(int) * (na ? na : 1));
    int *dist_b = malloc(sizeof(int) * (nb ? nb : 1));
    if (!forward || !backward || !dist || !dist_b) return 1;
    best_xmatches(a, na, b, nb, forward, dist);
    best_xmatches(b, nb, a, na, backward, dist_b);
    for (int i = 0; i < na; i++) {
        int j = forward[i];
        if (j >= 0 && backward[j] == i)
            printf("%d %d %d\n", i, j, dist[i]);
    }
    free(a); free(b); free(forward); free(backward);
    free(dist); free(dist_b);
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 4 && strcmp(argv[1], "features") == 0)
        return cmd_features(argv[2], argv[3]);
    if (argc == 4 && strcmp(argv[1], "matches") == 0) {
        if (is_xfeat_file(argv[2]) && is_xfeat_file(argv[3]))
            return cmd_xmatches(argv[2], argv[3]);
        return cmd_matches(argv[2], argv[3]);
    }
    fprintf(stderr,
            "usage: %s features in.ppm out.bin | matches a.bin b.bin\n",
            argv[0]);
    return 2;
}
