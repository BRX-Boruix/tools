/* dlchain.c —— dlopen 一个**自己带 DT_NEEDED** 的插件（D4 收尾的验收）。
 *
 * 三条要验的事实：
 *   1. dlopen("liblay1.so") 会自动把 liblay2.so 装进来（否则 lay1_val 无法解析）；
 *   2. 调用链 lay1_val -> lay2_val 返回 42；
 *   3. dlclose(liblay1) 会把 liblay2 的引用也递减掉，两个都消失（RTLD_NOLOAD 查不到）。 */
#include <stdio.h>
#include <dlfcn.h>

#define L1 "/volumes/BORUIX_DATA/3p/liblay1.so"
#define L2 "/volumes/BORUIX_DATA/3p/liblay2.so"

static int loaded(const char *p) {
    void *h = dlopen(p, RTLD_NOLOAD);
    (void)dlerror();
    return h != 0;
}

int main(void) {
    printf("CHAIN before: l1=%d l2=%d\n", loaded(L1), loaded(L2));

    void *h = dlopen(L1, RTLD_NOW);
    if (!h) { printf("CHAIN dlopen failed: %s\n", dlerror()); return 2; }
    printf("CHAIN after-dlopen: l1=%d l2=%d\n", loaded(L1), loaded(L2));

    int (*f)(void) = (int (*)(void))dlsym(h, "lay1_val");
    if (!f) { printf("CHAIN dlsym failed: %s\n", dlerror()); return 3; }
    int v = f();
    printf("CHAIN lay1_val=%d\n", v);

    if (dlclose(h) != 0) { printf("CHAIN dlclose failed: %s\n", dlerror()); return 4; }
    printf("CHAIN after-dlclose: l1=%d l2=%d\n", loaded(L1), loaded(L2));

    int ok = (v == 42) && !loaded(L1) && !loaded(L2);
    printf("CHAIN ok=%d\n", ok);
    return ok ? 0 : 1;
}
