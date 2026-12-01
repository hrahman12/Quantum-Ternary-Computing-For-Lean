/* rds3.c: exact minimum clash weight 3-colouring (weighted max-3-cut) by Russian-doll search.
 *
 * Part of the qtl-telecom dataset build (Quantum LEAN). Compiled and run by build.py.
 *
 * Problem: given an undirected graph on n vertices with non-negative integer edge weights W,
 * find colours c[v] in {0,1,2} minimising  sum over edges {u,v} with c[u] == c[v] of W[u][v].
 *
 * Method: Russian-doll search (Verfaillie, Lemaitre & Schiex, AAAI 1996). Vertices are put in a
 * fixed static order p[0..n-1]. For k = n-1 down to 0 the sub-problem on the suffix p[k..n-1] is
 * solved exactly by depth-first branch and bound, using the optima already proven for shorter
 * suffixes. At a node where p[k..d-1] are coloured, the lower bound is
 *     g  +  sum_{v in p[d..n-1]} min_c cost(v, c)  +  opt(p[d..n-1])
 * where g is the clash weight inside the coloured part and cost(v, c) is the weight between v and
 * the coloured vertices of colour c. The three terms count disjoint edge sets, so the bound is valid.
 * Colour symmetry is broken by letting a vertex take a colour index at most one above the largest
 * colour already used (the first vertex of every sub-problem gets colour 0).
 *
 * Determinism: no clocks. The search stops after a fixed node budget; if it stops early it reports
 * the best colouring found and a valid lower bound instead of OPTIMAL.
 *
 * Mode 3 is not exact: a tabu search (single-vertex recolouring, fixed-seed linear congruential
 * generator for tenures and tie-breaks) run for `node_budget` iterations from the greedy colouring
 * in index order. It only supplies good colourings (upper bounds); it proves nothing.
 *
 * Input (stdin, whitespace separated): n node_budget order_mode (0, 1 or 2, see main), then the
 * n*n weight matrix (row major, symmetric, zero diagonal).
 * Output (stdout), four lines:
 *   status value lower_bound nodes solved_from     status is OPTIMAL or FEASIBLE (budget exhausted);
 *                                                  solved_from = first order position whose suffix
 *                                                  optimum was proven (0 when OPTIMAL)
 *   n colours in the ORIGINAL vertex order
 *   the static order p[0..n-1] (original vertex indices)
 *   opt[solved_from] .. opt[n-1]: the proven optimum of every suffix p[k..n-1], k >= solved_from
 *   (empty when no suffix was finished; empty in mode 3)
 * When FEASIBLE, lower_bound = proven optimum of the suffix p[solved_from..n-1] (a valid bound for
 * the whole graph, because the other edges have non-negative weight).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXN 128
typedef long long ll;

static int n;
static ll W[MAXN][MAXN];       /* weights in original indices */
static int p[MAXN];            /* static order: position -> original vertex */
static ll A[MAXN][MAXN];       /* weights in order positions */
static ll opt[MAXN + 1];       /* opt[k] = optimum of suffix k..n-1 (opt[n] = 0) */
static int bestcol[MAXN + 1][MAXN]; /* best colouring of suffix k (positions k..n-1) */
static ll cost[MAXN][3];       /* cost[v][c] for unassigned positions */
static int col[MAXN];
static ll ub;                  /* best value for the current sub-problem */
static int cur_best[MAXN];
static ll nodes, budget;
static int aborted;
static int K;                  /* current sub-problem start */

static void dfs(int d, ll g, int maxc) {
    if (aborted) return;
    nodes++;
    if (nodes > budget) { aborted = 1; return; }
    if (d == n) {
        if (g < ub) { ub = g; memcpy(cur_best, col, sizeof(int) * n); }
        return;
    }
    /* lower bound */
    ll lb = g + opt[d];
    for (int v = d; v < n; v++) {
        ll m = cost[v][0];
        if (cost[v][1] < m) m = cost[v][1];
        if (cost[v][2] < m) m = cost[v][2];
        lb += m;
        if (lb >= ub) return;
    }
    if (lb >= ub) return;
    int lim = maxc + 1; if (lim > 2) lim = 2;
    if (d == K) lim = 0;           /* first vertex of the sub-problem: colour 0 */
    /* value order: increasing cost, ties by colour index */
    int order[3], k = 0;
    for (int c = 0; c <= lim; c++) order[k++] = c;
    for (int a = 0; a < k; a++)
        for (int b = a + 1; b < k; b++)
            if (cost[d][order[b]] < cost[d][order[a]] ||
                (cost[d][order[b]] == cost[d][order[a]] && order[b] < order[a])) {
                int t = order[a]; order[a] = order[b]; order[b] = t;
            }
    for (int a = 0; a < k; a++) {
        int c = order[a];
        ll g2 = g + cost[d][c];
        if (g2 + opt[d + 1] >= ub) continue;
        col[d] = c;
        for (int v = d + 1; v < n; v++) cost[v][c] += A[d][v];
        dfs(d + 1, g2, c > maxc ? c : maxc);
        for (int v = d + 1; v < n; v++) cost[v][c] -= A[d][v];
        if (aborted) return;
    }
}

/* ------------------------------------------------------------------ mode 3: tabu search (upper bounds) */
static unsigned long long rng_state = 0x2545F4914F6CDD1DULL;
static unsigned rng(void) {
    rng_state = rng_state * 6364136223846793005ULL + 1442695040888963407ULL;
    return (unsigned)(rng_state >> 33);
}

static int tabu(void) {
    static ll C3[MAXN][3];
    static ll tabu_until[MAXN][3];
    int c[MAXN], best[MAXN];
    /* greedy start in index order: cheapest colour w.r.t. the vertices already coloured, ties -> lowest */
    for (int v = 0; v < n; v++) {
        ll cc[3] = {0, 0, 0};
        for (int u = 0; u < v; u++) cc[c[u]] += W[v][u];
        int bc = 0; for (int k = 1; k < 3; k++) if (cc[k] < cc[bc]) bc = k;
        c[v] = bc;
    }
    memset(C3, 0, sizeof(C3)); memset(tabu_until, 0, sizeof(tabu_until));
    ll f = 0;
    for (int v = 0; v < n; v++) for (int u = 0; u < n; u++) C3[v][c[u]] += W[v][u];
    for (int v = 0; v < n; v++) f += C3[v][c[v]];
    f /= 2;
    ll fbest = f; memcpy(best, c, sizeof(int) * n);
    for (ll it = 1; it <= budget; it++) {
        int bv = -1, bk = -1, nties = 0; ll bd = 0;
        for (int v = 0; v < n; v++)
            for (int k = 0; k < 3; k++) {
                if (k == c[v]) continue;
                ll d = C3[v][k] - C3[v][c[v]];
                int allowed = tabu_until[v][k] < it || f + d < fbest;
                if (!allowed) continue;
                if (bv < 0 || d < bd) { bv = v; bk = k; bd = d; nties = 1; }
                else if (d == bd) { nties++; if (rng() % (unsigned)nties == 0) { bv = v; bk = k; } }
            }
        if (bv < 0) continue;
        int old = c[bv];
        for (int u = 0; u < n; u++) { C3[u][old] -= W[u][bv]; C3[u][bk] += W[u][bv]; }
        c[bv] = bk; f += bd;
        tabu_until[bv][old] = it + 7 + (ll)(rng() % (unsigned)(n / 4 + 1));
        if (f < fbest) { fbest = f; memcpy(best, c, sizeof(int) * n); }
    }
    printf("FEASIBLE %lld 0 %lld %d\n", fbest, budget, n);
    for (int i = 0; i < n; i++) printf("%d%c", best[i], i + 1 < n ? ' ' : '\n');
    for (int i = 0; i < n; i++) printf("%d%c", i, i + 1 < n ? ' ' : '\n');
    return 0;
}

int main(void) {
    int mode = 0;
    if (scanf("%d %lld %d", &n, &budget, &mode) != 3 || n < 1 || n > MAXN || mode < 0 || mode > 3) {
        fprintf(stderr, "bad header\n"); return 2;
    }
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n; j++)
            if (scanf("%lld", &W[i][j]) != 1) { fprintf(stderr, "bad matrix\n"); return 2; }
    if (mode == 3) return tabu();
    ll deg[MAXN];
    for (int i = 0; i < n; i++) { deg[i] = 0; for (int j = 0; j < n; j++) deg[i] += W[i][j]; p[i] = i; }
    if (mode == 0) {
        /* mode 0: decreasing weighted degree, ties by smaller index */
        for (int a = 0; a < n; a++)
            for (int b = a + 1; b < n; b++)
                if (deg[p[b]] > deg[p[a]] || (deg[p[b]] == deg[p[a]] && p[b] < p[a])) { int t = p[a]; p[a] = p[b]; p[b] = t; }
    } else {
        /* mode 1: grow the order from the FRONT, each time taking the vertex with the largest weight
           to the vertices already placed; mode 2: grow it from the BACK the same way (so every suffix,
           i.e. every Russian-doll sub-problem, is as dense as possible). Ties: larger weighted degree,
           then smaller index. */
        int used[MAXN] = {0};
        for (int step = 0; step < n; step++) {
            int best = -1; ll bw = -1;
            for (int v = 0; v < n; v++) if (!used[v]) {
                ll w = 0;
                for (int u = 0; u < n; u++) if (used[u]) w += W[v][u];
                if (best < 0 || w > bw || (w == bw && deg[v] > deg[best])) { best = v; bw = w; }
            }
            used[best] = 1;
            if (mode == 1) p[step] = best; else p[n - 1 - step] = best;
        }
    }
    for (int i = 0; i < n; i++) for (int j = 0; j < n; j++) A[i][j] = W[p[i]][p[j]];
    opt[n] = 0;
    nodes = 0; aborted = 0;
    int solved_from = n;           /* smallest k with opt[k] proven */
    for (K = n - 1; K >= 0; K--) {
        /* initial incumbent: best colouring of suffix K+1 extended by the cheapest colour for K */
        memset(cost, 0, sizeof(cost));
        ll base = opt[K + 1];
        int ext[MAXN];
        if (K + 1 < n) memcpy(ext + K + 1, bestcol[K + 1] + K + 1, sizeof(int) * (n - K - 1));
        ll cc[3] = {0, 0, 0};
        for (int v = K + 1; v < n; v++) cc[ext[v]] += A[K][v];
        int bc = 0; for (int c = 1; c < 3; c++) if (cc[c] < cc[bc]) bc = c;
        ext[K] = bc;
        ub = base + cc[bc];        /* incumbent: the extension; the search looks for strictly better */
        memcpy(cur_best + K, ext + K, sizeof(int) * (n - K));
        dfs(K, 0, -1);
        if (aborted) break;
        opt[K] = ub;
        memcpy(bestcol[K] + K, cur_best + K, sizeof(int) * (n - K));
        solved_from = K;
    }
    int out[MAXN];
    ll value, lb;
    const char *status;
    if (solved_from == 0) {
        status = "OPTIMAL";
        value = opt[0]; lb = opt[0];
        for (int i = 0; i < n; i++) out[p[i]] = bestcol[0][i];
    } else {
        /* not finished: greedy completion of the best suffix colouring, positions solved_from-1 .. 0 */
        status = "FEASIBLE";
        int c2[MAXN];
        memcpy(c2 + solved_from, bestcol[solved_from] + solved_from, sizeof(int) * (n - solved_from));
        for (int k = solved_from - 1; k >= 0; k--) {
            ll cc[3] = {0, 0, 0};
            for (int v = k + 1; v < n; v++) cc[c2[v]] += A[k][v];
            int bc = 0; for (int c = 1; c < 3; c++) if (cc[c] < cc[bc]) bc = c;
            c2[k] = bc;
        }
        value = 0;
        for (int i = 0; i < n; i++) for (int j = i + 1; j < n; j++) if (c2[i] == c2[j]) value += A[i][j];
        lb = opt[solved_from];     /* valid: clash weight inside the suffix alone is at least this */
        for (int i = 0; i < n; i++) out[p[i]] = c2[i];
    }
    printf("%s %lld %lld %lld %d\n", status, value, lb, nodes, solved_from);
    for (int i = 0; i < n; i++) printf("%d%c", out[i], i + 1 < n ? ' ' : '\n');
    for (int i = 0; i < n; i++) printf("%d%c", p[i], i + 1 < n ? ' ' : '\n');
    for (int k = solved_from; k < n; k++) printf("%lld%s", opt[k], k + 1 < n ? " " : "");
    printf("\n");
    return 0;
}
