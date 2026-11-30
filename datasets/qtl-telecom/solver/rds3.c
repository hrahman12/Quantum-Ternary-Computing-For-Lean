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
 * Determinism: no clocks, no randomness. The search stops after a fixed node budget; if it stops
 * early it reports the best colouring found and a valid lower bound instead of OPTIMAL.
 *
 * Input (stdin, whitespace separated): n node_budget, then the n*n weight matrix (row major,
 * symmetric, zero diagonal). Output (stdout): "status value lower_bound nodes" on one line,
 * then n colours in the ORIGINAL vertex order.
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

int main(void) {
    if (scanf("%d %lld", &n, &budget) != 2 || n < 1 || n > MAXN) { fprintf(stderr, "bad header\n"); return 2; }
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n; j++)
            if (scanf("%lld", &W[i][j]) != 1) { fprintf(stderr, "bad matrix\n"); return 2; }
    /* static order: decreasing weighted degree, ties by index (deterministic) */
    ll deg[MAXN];
    for (int i = 0; i < n; i++) { deg[i] = 0; for (int j = 0; j < n; j++) deg[i] += W[i][j]; p[i] = i; }
    for (int a = 0; a < n; a++)
        for (int b = a + 1; b < n; b++)
            if (deg[p[b]] > deg[p[a]] || (deg[p[b]] == deg[p[a]] && p[b] < p[a])) { int t = p[a]; p[a] = p[b]; p[b] = t; }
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
    return 0;
}
