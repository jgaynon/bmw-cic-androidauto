/* Bounded reader for the progressive AVC Baseline subset negotiated by AA. */
#ifndef AA_BASELINE_H
#define AA_BASELINE_H
#include <stdint.h>
typedef struct { uint8_t b[128]; unsigned n, pos, bad; } aa_bits;
typedef struct { unsigned w, h, refs, level; } aa_sps;
static void aa_rbsp(aa_bits *r, const uint8_t *p, unsigned n)
{
    unsigned i, z = 0;
    r->n = r->pos = r->bad = 0;
    for (i = 1; i < n && r->n < sizeof r->b; ++i) {
        if (z == 2 && p[i] == 3) { z = 0; continue; }
        z = p[i] ? 0 : z + 1;
        r->b[r->n++] = p[i];
    }
}
static unsigned aa_bits_get(aa_bits *r, unsigned count)
{
    unsigned v = 0;
    if (count > r->n * 8 - r->pos) { r->bad = 1; return 0; }
    while (count--) {
        unsigned i = r->pos++;
        v = (v << 1) | ((r->b[i >> 3] >> (7 - (i & 7))) & 1);
    }
    return v;
}
static unsigned aa_ue(aa_bits *r)
{
    unsigned z = 0;
    while (!aa_bits_get(r, 1)) {
        if (++z > 20 || r->bad) { r->bad = 1; return 0; }
    }
    return (1u << z) - 1 + aa_bits_get(r, z);
}
static int aa_baseline(const uint8_t *s, unsigned sn, const uint8_t *p, unsigned pn, aa_sps *v)
{
    aa_bits r;
    unsigned id, poc, cycle;
    if (sn < 5 || pn < 2 || (s[0] & 31) != 7 || (p[0] & 31) != 8 || s[1] != 66) return 0;
    aa_rbsp(&r, s, sn);
    aa_bits_get(&r, 16);
    v->level = aa_bits_get(&r, 8);
    id = aa_ue(&r);
    if (id > 3 || aa_ue(&r) > 12) return 0;
    poc = aa_ue(&r);
    if (poc == 0) aa_ue(&r);
    else if (poc == 1) {
        aa_bits_get(&r, 1); aa_ue(&r); aa_ue(&r);
        cycle = aa_ue(&r);
        if (cycle > 255) return 0;
        while (cycle--) aa_ue(&r);
    } else if (poc != 2) return 0;
    v->refs = aa_ue(&r);
    aa_bits_get(&r, 1);
    v->w = (aa_ue(&r) + 1) * 16;
    v->h = (aa_ue(&r) + 1) * 16;
    if (!aa_bits_get(&r, 1)) return 0;
    aa_bits_get(&r, 1);
    if (aa_bits_get(&r, 1) || r.bad || v->refs > 4 /* c64avc: four references plus current */) return 0;
    aa_rbsp(&r, p, pn);
    return aa_ue(&r) < 4 && aa_ue(&r) == id && !aa_bits_get(&r, 1) &&
           !aa_bits_get(&r, 1) && aa_ue(&r) == 0 && !r.bad;
}

/* General progressive 4:2:0 8-bit SPS check for the c64avc decoder's profiles
 * (Main/High as used by the CarPlay dongle), used for full-width 1280x480 streams.
 * Fills width/height (cropped) and max_num_ref_frames; validates the PPS references
 * this SPS. Returns 1 when c64avc can decode it (refs <= 4, no interlace). */
static int aa_se(aa_bits *r)
{
    unsigned v = aa_ue(r);
    return (v & 1) ? (int)((v + 1) >> 1) : -(int)(v >> 1);
}
static void aa_skip_scaling_list(aa_bits *r, int size)
{
    int last = 8, next = 8, j;
    for (j = 0; j < size && !r->bad; ++j) {
        if (next) { int d = aa_se(r); next = (last + d + 256) & 255; }
        if (next) last = next;
    }
}
static int aa_h264_sps(const uint8_t *s, unsigned sn, const uint8_t *p, unsigned pn, aa_sps *v)
{
    aa_bits r;
    unsigned id, poc, vv, i, w_mbs, h_mbs, cl = 0, cr = 0, ct = 0, cb = 0;
    unsigned prof;
    if (sn < 5 || pn < 2 || (s[0] & 31) != 7 || (p[0] & 31) != 8) return 0;
    prof = s[1];
    if (prof != 66 && prof != 77 && prof != 88 && prof != 100 && prof != 110 && prof != 122 && prof != 244) return 0;
    aa_rbsp(&r, s, sn);
    aa_bits_get(&r, 16);
    v->level = aa_bits_get(&r, 8);
    id = aa_ue(&r);
    if (id > 31 || r.bad) return 0;
    if (prof == 100 || prof == 110 || prof == 122 || prof == 244) {
        unsigned cf = aa_ue(&r), bd_l, bd_c, qp;
        if (cf == 3) aa_bits_get(&r, 1);
        bd_l = aa_ue(&r); bd_c = aa_ue(&r); qp = aa_bits_get(&r, 1);
        if (r.bad || cf != 1 || bd_l != 0 || bd_c != 0 || qp != 0) return 0;
        if (aa_bits_get(&r, 1)) {
            for (i = 0; i < 8 && !r.bad; ++i)
                if (aa_bits_get(&r, 1)) aa_skip_scaling_list(&r, i < 6 ? 16 : 64);
        }
    }
    vv = aa_ue(&r); if (r.bad || vv > 12) return 0;          /* log2_max_frame_num_minus4 */
    poc = aa_ue(&r); if (r.bad || poc > 2) return 0;
    if (poc == 0) {
        vv = aa_ue(&r); if (r.bad || vv > 12) return 0;
    } else if (poc == 1) {
        unsigned n;
        aa_bits_get(&r, 1); aa_se(&r); aa_se(&r);
        n = aa_ue(&r);
        if (r.bad || n > 16) return 0;
        while (n--) aa_se(&r);
    }
    v->refs = aa_ue(&r);
    aa_bits_get(&r, 1);                                      /* gaps_in_frame_num_allowed */
    w_mbs = aa_ue(&r) + 1;
    h_mbs = aa_ue(&r) + 1;
    if (r.bad || !w_mbs || !h_mbs || !aa_bits_get(&r, 1)) return 0;   /* frame_mbs_only (progressive) */
    aa_bits_get(&r, 1);                                      /* direct_8x8_inference */
    if (aa_bits_get(&r, 1)) {
        cl = aa_ue(&r); cr = aa_ue(&r); ct = aa_ue(&r); cb = aa_ue(&r);
        if (r.bad) return 0;
    }
    if (v->refs > 4) return 0;
    if (w_mbs > 4096u / 16u || h_mbs > 2160u / 16u) return 0;
    if (cl * 2u + cr * 2u >= w_mbs * 16u || ct * 2u + cb * 2u >= h_mbs * 16u) return 0;
    v->w = w_mbs * 16u - (cl + cr) * 2u;
    v->h = h_mbs * 16u - (ct + cb) * 2u;
    aa_rbsp(&r, p, pn);
    vv = aa_ue(&r);                                          /* pps_id */
    return !r.bad && vv < 256 && aa_ue(&r) == id;
}
#endif
