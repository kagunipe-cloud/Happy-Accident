/* Incremental MCI formation on stitched tape (matches mci.c + carry at EOF). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int n, *p;
static long long *cum, *pre;
static int s0, s1;
static int carry_eof = 1;
static int emit_b_lo, emit_b_hi;
static int print_floor = 0;

#define MIN_BAND 4

typedef struct {
  int a, lo, hi;
  long long done;
} Carry;

/* Packed on-disk (matches Python structural_formation / mci_runner). Legacy writes used sizeof(Carry)==24. */
#define CARRY_ON_DISK 20
#define CARRY_LEGACY 24

static Carry *carries;
static int n_carry, cap_carry;

static int carry_stride_for_file(long fsz, int nc) {
  long payload = fsz - 4;
  if (nc <= 0 || payload <= 0)
    return CARRY_ON_DISK;
  if (payload % nc != 0)
    return 0;
  int stride = (int)(payload / nc);
  return (stride == CARRY_ON_DISK || stride == CARRY_LEGACY) ? stride : 0;
}

static int load_carries(FILE *st, int nc, int stride) {
  carries = malloc((size_t)nc * sizeof(Carry));
  if (!carries)
    return 0;
  for (int i = 0; i < nc; i++) {
    if (stride == CARRY_ON_DISK) {
      int a, lo, hi;
      long long done;
      if (fread(&a, 4, 1, st) != 1)
        return 0;
      if (fread(&lo, 4, 1, st) != 1)
        return 0;
      if (fread(&hi, 4, 1, st) != 1)
        return 0;
      if (fread(&done, 8, 1, st) != 1)
        return 0;
      carries[i] = (Carry){a, lo, hi, done};
    } else {
      if (fread(&carries[i], (size_t)CARRY_LEGACY, 1, st) != 1)
        return 0;
    }
  }
  n_carry = nc;
  cap_carry = nc;
  return 1;
}

static void save_carries(FILE *so) {
  fwrite(&n_carry, 4, 1, so);
  for (int i = 0; i < n_carry; i++) {
    fwrite(&carries[i].a, 4, 1, so);
    fwrite(&carries[i].lo, 4, 1, so);
    fwrite(&carries[i].hi, 4, 1, so);
    fwrite(&carries[i].done, 8, 1, so);
  }
}

static void carry_push(int a, int lo, int hi, long long done) {
  if (n_carry >= cap_carry) {
    cap_carry = cap_carry ? cap_carry * 2 : 1024;
    carries = realloc(carries, (size_t)cap_carry * sizeof(Carry));
  }
  carries[n_carry++] = (Carry){a, lo, hi, done};
}

static int left_outside(int a, int lo, int hi) {
  if (a == 0) return 1;
  int pa = p[a - 1];
  return pa < lo || pa > hi;
}

static int reject_pass(int a, int b, int lo, int hi, int *cl, int *cu) {
  int B = hi - lo;
  *cl = *cu = 0;
  if (B < MIN_BAND) return 0;
  int l1l = 0, l2l = 0, clv = 0;
  int l1u = 0, l2u = 0, cuv = 0;
  for (int i = a; i < b; i++) {
    long dl = p[i] - lo, dh = B - dl;
    int L = (10 * dl <= B) ? 1 : ((4 * dl >= B) ? 2 : 0);
    if (L && L != l1l) {
      if (l2l == 2 && l1l == 1 && L == 2) clv++;
      l2l = l1l;
      l1l = L;
    }
    L = (10 * dh <= B) ? 1 : ((4 * dh >= B) ? 2 : 0);
    if (L && L != l1u) {
      if (l2u == 2 && l1u == 1 && L == 2) cuv++;
      l2u = l1u;
      l1u = L;
    }
  }
  *cl = clv;
  *cu = cuv;
  return clv >= 2 && cuv >= 2;
}

static void walk(int a, int lo, int hi, long long done, int b_lo, FILE *out) {
  for (int b = b_lo > a + 1 ? b_lo : a + 1; b <= s1; b++) {
    int outside = (b < s1) && (p[b] < lo || p[b] > hi);
    if (outside) {
      if (left_outside(a, lo, hi)) {
        int cl, cu;
        if (reject_pass(a, b, lo, hi, &cl, &cu)) {
          long long d = cum[b - 1] - pre[a];
          if (b >= emit_b_lo && b < emit_b_hi)
            fprintf(out, "%d,%d,%d,%d,%lld,%d,%d\n", a, b, lo, hi, d, cl, cu);
        }
      }
    }
    if (b < s1) {
      int px = p[b];
      long long szb = cum[b] - pre[b];
      if (px < lo) lo = px;
      else if (px > hi) hi = px;
      done += szb;
    }
  }
  carry_push(a, lo, hi, done);
}

static void *slurp(const char *f, long *sz) {
  FILE *g = fopen(f, "rb");
  fseek(g, 0, SEEK_END);
  *sz = ftell(g);
  rewind(g);
  void *b = malloc(*sz);
  if (fread(b, 1, *sz, g) != (size_t)*sz) exit(1);
  fclose(g);
  return b;
}

int main(int argc, char **av) {
  const char *outpath = "zones.csv";
  const char *state_in = "state.bin";
  const char *state_out = "state.bin";
  for (int i = 1; i < argc; i++) {
    if (!strncmp(av[i], "--s0=", 5)) s0 = atoi(av[i] + 5);
    else if (!strncmp(av[i], "--s1=", 5)) s1 = atoi(av[i] + 5);
    else if (!strcmp(av[i], "--no-carry-eof")) carry_eof = 0;
    else if (!strncmp(av[i], "--b-min=", 8)) emit_b_lo = atoi(av[i] + 8);
    else if (!strncmp(av[i], "--b-max=", 8)) emit_b_hi = atoi(av[i] + 8);
    else if (!strncmp(av[i], "--out=", 6)) outpath = av[i] + 6;
    else if (!strncmp(av[i], "--state-in=", 11)) state_in = av[i] + 11;
    else if (!strncmp(av[i], "--state-out=", 12)) state_out = av[i] + 12;
    else if (!strncmp(av[i], "--print-floor=", 14)) print_floor = atoi(av[i] + 14);
  }
  long sz;
  p = slurp("p.bin", &sz);
  n = (int)(sz / 4);
  cum = slurp("cum.bin", &sz);
  pre = malloc(8L * n);
  for (int i = 0; i < n; i++) pre[i] = i ? cum[i - 1] : 0;
  if (emit_b_hi <= 0) emit_b_hi = s1;

  FILE *st = fopen(state_in, "rb");
  if (st) {
    fseek(st, 0, SEEK_END);
    long fsz = ftell(st);
    rewind(st);
    int nc;
    if (fread(&nc, 4, 1, st) == 1 && nc > 0) {
      int stride = carry_stride_for_file(fsz, nc);
      if (stride <= 0 || !load_carries(st, nc, stride))
        exit(1);
    }
    fclose(st);
  }

  FILE *out = fopen(outpath, "w");
  if (!out) exit(1);
  fprintf(out, "a,b,lo,hi,done,cl,cu\n");

  Carry *old = carries;
  int old_n = n_carry;
  carries = NULL;
  n_carry = cap_carry = 0;

  int walk_lo = s0 > print_floor ? s0 : print_floor;
  for (int i = 0; i < old_n; i++) {
    if (old[i].a < print_floor)
      continue;
    walk(old[i].a, old[i].lo, old[i].hi, old[i].done, walk_lo, out);
  }
  free(old);

  int a0 = s0 > print_floor ? s0 : print_floor;
  for (int a = a0; a < s1; a++) {
    int lo = p[a], hi = p[a];
    long long done = cum[a] - (a ? cum[a - 1] : 0);
    walk(a, lo, hi, done, a + 1, out);
  }

  fclose(out);

  FILE *so = fopen(state_out, "wb");
  if (!so) exit(1);
  save_carries(so);
  fclose(so);
  return 0;
}
