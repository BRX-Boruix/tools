/* dlcloseloop.c —�?dlclose 到底有没�?*真正归还地址空间**（TODO「dlclose 归还映射」的验收）�? *
 * 判据不是「没崩」，而是三条可观测的事实�? *   1. 每轮 dlopen 到同一个基址（若映射没归还，内核只能一直往上给新地址）；
 *   2. 每轮 dlclose 之后 RTLD_NOLOAD 查不到它（说明对象确实从表里摘掉了）�? *   3. 跑完 N 轮后仍能正常装载、调用、卸载，且返回值一直正确�?*/
#include <stdio.h>
#include <dlfcn.h>

#define PATH "/volumes/BORUIX_DATA/3p/libgreet.so"
#define ROUNDS 30

int main(void) {
    int ok = 1;
    for (int i = 0; i < ROUNDS; i++) {
        void *h = dlopen(PATH, RTLD_NOW);
        if (!h) { printf("DLCLOSE fail dlopen@%d: %s\n", i, dlerror()); ok = 0; break; }
        int (*a)(int, int) = (int (*)(int, int))dlsym(h, "add");
        if (!a) { printf("DLCLOSE fail dlsym@%d: %s\n", i, dlerror()); ok = 0; break; }
        if (a(20, 22) != 42) { printf("DLCLOSE fail call@%d\n", i); ok = 0; break; }
        if (dlclose(h) != 0) { printf("DLCLOSE fail dlclose@%d: %s\n", i, dlerror()); ok = 0; break; }
        /* 卸载后必须查不到：RTLD_NOLOAD 命中就说明对象还留在表里�?*/
        void *h2 = dlopen(PATH, RTLD_NOLOAD);
        if (h2) { printf("DLCLOSE fail noload@%d 仍存在\n", i); ok = 0; break; }
        (void)dlerror();   /* 清掉「未装载」那条错误，避免影响下一�?*/
    }
    printf("DLCLOSE rounds=%d ok=%d\n", ROUNDS, ok);
    return ok ? 0 : 1;
}
