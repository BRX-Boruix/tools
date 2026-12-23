/* dlapp.c —— 完全不链接 libgreet，全部靠运行期 dlopen（TODO D4 的验收程序）。
 *
 * 为什么用两条路径试：本系统的 argv/CWD 语义是「整条命令行」，程序未必从自己
 * 所在目录启动；dlopen 的路径由调用方决定，故显式给出数据盘绝对路径再退回相对路径。
 * 两者都失败时如实打印 dlerror()，不假装成功。 */
typedef unsigned long usize;
extern void* dlopen(const char*, int);
extern void* dlsym(void*, const char*);
extern char* dlerror(void);
extern long write(int, const void*, usize);

static void out(const char* s) { usize n = 0; while (s[n]) n++; if (n) write(1, s, n); }
static void dec(int v) { char b[12]; int i = 0; if (v < 0) { out("-"); v = -v; } do { b[i++] = (char)(48 + v % 10); v /= 10; } while (v); while (i) { char c = b[--i]; write(1, &c, 1); } }

static const char* const PATHS[] = {
    "/volumes/BORUIX_DATA/3p/libgreet.so",
    "./libgreet.so",
    0,
};

int main(void) {
    void* h = 0;
    for (int i = 0; PATHS[i]; i++) {
        h = dlopen(PATHS[i], 1);
        if (h) { out("DL: dlopen ok <- "); out(PATHS[i]); out("\n"); break; }
        out("DL: try "); out(PATHS[i]); out(" -> ");
        { char* e = dlerror(); if (e) out(e); else out("(null)"); }
        out("\n");
    }
    if (!h) { out("DL: dlopen failed\n"); return 2; }
    const char* (*g)(void) = (const char* (*)(void))dlsym(h, "greet");
    int (*a)(int, int) = (int (*)(int, int))dlsym(h, "add");
    if (!g || !a) { out("DL: dlsym failed\n"); return 3; }
    out("DL: dlsym ok\n");
    out("DL: greet() = "); out(g()); out("\n");
    { int s = a(20, 22);
      out("DL: add(20,22) = "); dec(s); out("\n");
      out("DL-done ok="); dec((s == 42) ? 1 : 0); out("\n");
      return (s == 42) ? 0 : 1; }
}
