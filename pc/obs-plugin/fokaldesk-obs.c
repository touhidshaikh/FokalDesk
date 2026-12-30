/* FokalDesk source for OBS Studio: reads the picture and sound from shared memory (layout: fokaldesk/obs_feed.py).
   SPDX-License-Identifier: GPL-3.0-or-later */
#include <fcntl.h>
#include <obs-module.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

OBS_DECLARE_MODULE()
MODULE_EXPORT const char *obs_module_description(void) { return "FokalDesk camera, scenes and microphone"; }

#define HEAD 4096
#define MAX_SIDE 7680u

struct feed {
    obs_source_t *src;
    pthread_t th;
    atomic_bool stop;
    int fd;
    uint8_t *m;
    size_t len;
    ino_t ino;
    uint32_t w, h, slots, ring;
    uint64_t pics, sound, clock;
    uint8_t *copy;
    size_t copy_len;
};

static uint64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}

static uint64_t counter(const struct feed *f, size_t at) {
    return atomic_load_explicit((_Atomic uint64_t *)(void *)(f->m + at), memory_order_acquire);
}

static void feed_path(char *out, size_t n) {
    const char *run = getenv("XDG_RUNTIME_DIR"), *conf = getenv("XDG_CONFIG_HOME"), *home = getenv("HOME");
    if (run && *run) snprintf(out, n, "%s/fokaldesk-obs", run);
    else if (conf && *conf) snprintf(out, n, "%s/fokaldesk/fokaldesk-obs", conf);
    else snprintf(out, n, "%s/.config/fokaldesk/fokaldesk-obs", home ? home : "");
}

static void feed_close(struct feed *f) {
    if (f->m) munmap(f->m, f->len);
    if (f->fd >= 0) close(f->fd);
    f->m = NULL;
    f->fd = -1;
}

/* Everything in the header is checked before use: a wrong size must never make OBS read outside the file. */
static bool feed_open(struct feed *f, const char *path) {
    struct stat st;
    f->fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (f->fd < 0) return false;
    if (fstat(f->fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid() || st.st_size < HEAD) goto bad;
    f->len = (size_t)st.st_size;
    f->ino = st.st_ino;
    f->m = mmap(NULL, f->len, PROT_READ, MAP_SHARED, f->fd, 0);
    if (f->m == MAP_FAILED) {
        f->m = NULL;
        goto bad;
    }
    if (memcmp(f->m, "FKDOBS01", 8)) goto bad;
    memcpy(&f->w, f->m + 8, 4);
    memcpy(&f->h, f->m + 12, 4);
    memcpy(&f->slots, f->m + 16, 4);
    memcpy(&f->ring, f->m + 20, 4);
    if (!f->w || !f->h || f->w > MAX_SIDE || f->h > MAX_SIDE || f->slots < 2 || f->slots > 8 || f->ring < 4800 || f->ring > 480000)
        goto bad;
    if (f->len != HEAD + (size_t)f->slots * f->w * f->h * 3 + (size_t)f->ring * 4) goto bad;
    size_t need = (size_t)f->w * f->h * 3;
    if (need > f->copy_len) {
        uint8_t *c = realloc(f->copy, need);
        if (!c) goto bad;
        f->copy = c;
        f->copy_len = need;
    }
    f->pics = counter(f, 24);
    f->sound = counter(f, 32);
    return true;
bad:
    feed_close(f);
    return false;
}

static void picture(struct feed *f) {
    uint64_t n = counter(f, 24);
    if (n == f->pics || !n) return;
    f->pics = n;
    uint32_t k = (uint32_t)((n - 1) % f->slots);
    size_t size = (size_t)f->w * f->h * 3;
    uint64_t ts;
    memcpy(&ts, f->m + 64 + 8 * k, 8);
    memcpy(f->copy, f->m + HEAD + k * size, size);
    if (counter(f, 24) - n >= f->slots - 1) return; /* overwritten while copying */
    struct obs_source_frame o = {.width = f->w, .height = f->h, .format = VIDEO_FORMAT_BGR3, .timestamp = ts, .full_range = true};
    o.data[0] = f->copy;
    o.linesize[0] = f->w * 3;
    obs_source_output_video(f->src, &o);
}

static void audio(struct feed *f) {
    uint64_t end = counter(f, 32);
    if (end < f->sound || end - f->sound > f->ring / 2) f->sound = end; /* restarted, or OBS was paused */
    while (f->sound < end) {
        const float *ring = (const float *)(const void *)(f->m + HEAD + (size_t)f->slots * f->w * f->h * 3);
        uint32_t at = (uint32_t)(f->sound % f->ring), n = f->ring - at;
        if (n > end - f->sound) n = (uint32_t)(end - f->sound);
        if (n > 1024) n = 1024;
        struct obs_source_audio a = {.frames = n, .speakers = SPEAKERS_MONO, .format = AUDIO_FORMAT_FLOAT, .samples_per_sec = 48000};
        uint64_t due = now_ns() - (end - f->sound) * 1000000000ull / 48000ull;
        if (!f->clock || (due > f->clock ? due - f->clock : f->clock - due) > 100000000ull) f->clock = due; /* a steady clock, set again after a gap */
        a.timestamp = f->clock;
        f->clock += n * 1000000000ull / 48000ull;
        a.data[0] = (const uint8_t *)(ring + at);
        obs_source_output_audio(f->src, &a);
        f->sound += n;
    }
}

static void *work(void *p) {
    struct feed *f = p;
    char path[512];
    feed_path(path, sizeof path);
    unsigned turn = 0;
    while (!atomic_load(&f->stop)) {
        if (f->m && ++turn % 64 == 0) { /* FokalDesk closed, or changed its picture size? */
            struct stat st;
            if (stat(path, &st) || st.st_ino != f->ino) {
                feed_close(f);
                obs_source_output_video(f->src, NULL);
            }
        }
        if (!f->m && !feed_open(f, path)) {
            usleep(300000);
            continue;
        }
        picture(f);
        audio(f);
        usleep(4000);
    }
    feed_close(f);
    return NULL;
}

static const char *get_name(void *unused) {
    (void)unused;
    return "FokalDesk";
}

static void *create(obs_data_t *settings, obs_source_t *source) {
    (void)settings;
    struct feed *f = bzalloc(sizeof *f);
    f->src = source;
    f->fd = -1;
    if (pthread_create(&f->th, NULL, work, f)) {
        bfree(f);
        return NULL;
    }
    return f;
}

static void destroy(void *p) {
    struct feed *f = p;
    atomic_store(&f->stop, true);
    pthread_join(f->th, NULL);
    free(f->copy);
    bfree(f);
}

static struct obs_source_info info = {
    .id = "fokaldesk_source",
    .type = OBS_SOURCE_TYPE_INPUT,
    .output_flags = OBS_SOURCE_ASYNC_VIDEO | OBS_SOURCE_AUDIO | OBS_SOURCE_DO_NOT_DUPLICATE,
    .get_name = get_name,
    .create = create,
    .destroy = destroy,
    .icon_type = OBS_ICON_TYPE_CAMERA,
};

bool obs_module_load(void) {
    obs_register_source(&info);
    return true;
}
