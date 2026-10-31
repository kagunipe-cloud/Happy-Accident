/* "the volume knob just moves the zones from largest to smallest" -- so volume must FILTER
 * one fixed set of zones, not generate a different window set per rung.
 *
 * The set that is direction-free by construction: a stretch of tape is a candidate zone iff
 * it cannot be extended either way without widening its own range. Formally [a,b) with
 * lo=min, hi=max over it, and BOTH neighbours outside:
 *      a==0 or p[a-1] outside [lo,hi]      b==n or p[b] outside [lo,hi]
 * Reverse the tape and [a,b) maps to [n-b,n-a); the condition is symmetric, so the set maps
 * exactly. No ladder, no rung ratio, no anchoring convention, no union.
 *
 * Volume is then a pure filter: every candidate holds a fixed number of contracts.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int n,*p; static long long *cum,*pre;
static void *slurp(const char*f,long*sz){FILE*g=fopen(f,"rb");fseek(g,0,SEEK_END);*sz=ftell(g);
  rewind(g);void*b=malloc(*sz);if(fread(b,1,*sz,g)!=(size_t)*sz)exit(1);fclose(g);return b;}

int main(int argc,char**av){
    long sz; p=slurp("p.bin",&sz); n=sz/4; cum=slurp("cum.bin",&sz);
    pre=malloc(8L*n); for(int i=0;i<n;i++) pre[i]=i?cum[i-1]:0;
    long long floorv = argc>1?atoll(av[1]):0;
    int emit = argc>2;
    FILE*out = emit?fopen(av[2],"w"):NULL;
    if(out) fprintf(out,"a,b,lo,hi,band,done,rl,ru\n");

    long long total=0, kept=0, pass=0; long long hist[12]; memset(hist,0,sizeof hist);
    for(int a=0;a<n;a++){
        int lo=p[a],hi=p[a];
        int pa = a?p[a-1]:-1;
        for(int b=a+1;b<=n;b++){
            int outside = (b==n) || (p[b]<lo) || (p[b]>hi);
            if(outside){
                int lm = (a==0) || (pa<lo) || (pa>hi);
                if(lm){
                    total++;
                    long long done = cum[b-1]-pre[a];
                    int d=0; for(long long v=done;v>=10;v/=10) d++;
                    hist[d<11?d:11]++;
                    if(done>=floorv && hi-lo>=4){
                        kept++;
                        /* the test, single streaming pass */
                        int B=hi-lo,l1l=0,l2l=0,cl=0,l1u=0,l2u=0,cu=0;
                        for(int i=a;i<b;i++){
                            long dl=p[i]-lo, dh=B-dl; int L;
                            L=(10*dl<=B)?1:((4*dl>=B)?2:0);
                            if(L&&L!=l1l){ if(l2l==2&&l1l==1&&L==2) cl++; l2l=l1l; l1l=L; }
                            L=(10*dh<=B)?1:((4*dh>=B)?2:0);
                            if(L&&L!=l1u){ if(l2u==2&&l1u==1&&L==2) cu++; l2u=l1u; l1u=L; }
                        }
                        if(cl>=2&&cu>=2){ pass++;
                            if(out) fprintf(out,"%d,%d,%d,%d,%d,%lld,%d,%d\n",a,b,lo,hi,B,done,cl,cu); }
                    }
                }
            }
            if(b<n){ if(p[b]<lo) lo=p[b]; else if(p[b]>hi) hi=p[b]; }
        }
    }
    printf("maximal confined stretches: %lld\n",total);
    printf("  by business done: ");
    for(int d=0;d<11;d++) if(hist[d]) printf("1e%d:%lld  ",d,hist[d]);
    printf("\n  holding >= %lld contracts and >= 4 ticks wide: %lld\n",floorv,kept);
    printf("  of those, both bounds twice rejected: %lld\n",pass);
    if(out) fclose(out);
    return 0;
}
