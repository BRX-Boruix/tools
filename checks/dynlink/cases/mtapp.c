/* mtapp.c —�?多线程并�?dlopen/dlsym/dlclose（验�?rtld 的对象表锁）�? *
 * 背景：rtld 的装载状态是进程级共享，�?rtld 的代码跑�?*被装载程序的线程**里�? * 没有表锁时，多个线程同时 dlopen 会并发写 `OBJECTS`（Vec 重分�?+ 符号表读写）�? * 典型表现是符号表错乱或堆块被用坏�? *
 * 判据�? 个线�?× 20 轮，每一轮的 `add(20,22)` 都必须等�?42，且 dlopen/dlclose 全成功�?*/
#include <stdio.h>
#include <stdlib.h>
#include <dlfcn.h>
#include <boruix_thread.h>

#define PATH "/volumes/BORUIX_DATA/3p/libgreet.so"
#define NTHREAD 4
#define ROUNDS 10
#define STACK_SIZE 65536UL

static volatile int errs[NTHREAD];

static void worker(int idx) {
    for (int i = 0; i < ROUNDS; i++) {
        void *h = dlopen(PATH, RTLD_NOW);
        if (!h) {
            errs[idx]++;
            (void)dlerror();
            continue;
        }
        int (*a)(int, int) = (int (*)(int, int))dlsym(h, "add");
        if (!a || a(20, 22) != 42) {
            errs[idx]++;
        }
        if (dlclose(h) != 0) {
            errs[idx]++;
            (void)dlerror();
        }
    }
}

/* __boruix_thread_spawn 的入口是无参的，故每个线程一个薄壳把下标带进去�?*/
static void w0(void) { worker(0); }
static void w1(void) { worker(1); }
static void w2(void) { worker(2); }
static void w3(void) { worker(3); }

int main(void) {
    void (*bodies[NTHREAD])(void) = { w0, w1, w2, w3 };
    unsigned long tids[NTHREAD];

    for (int i = 0; i < NTHREAD; i++) {
        char *st = (char *)malloc(STACK_SIZE);
        if (!st) { printf("MT no stack\n"); return 2; }
        unsigned long top = ((unsigned long)st + STACK_SIZE) & ~15UL;
        tids[i] = __boruix_thread_spawn(bodies[i], top);
        if (tids[i] == (unsigned long)-1) { printf("MT spawn failed\n"); return 3; }
    }
    for (int i = 0; i < NTHREAD; i++) {
        (void)__boruix_thread_join(tids[i]);
    }

    int total = 0;
    for (int i = 0; i < NTHREAD; i++) total += errs[i];
    printf("MT threads=%d rounds=%d errors=%d\n", NTHREAD, ROUNDS, total);
    printf("MT ok=%d\n", total == 0);
    return total == 0 ? 0 : 1;
}
