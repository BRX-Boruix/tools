/* tlsthreadapp.c —— 派生线程使用 .so 里的 __thread（D3 的最后一条验收）。
 *
 * 要验三件事：
 *   1. 子线程能碰 TLS（不崩）——这需要它自己有块；
 *   2. 子线程看到的是**初始值** 0，不是主线程改过的 17（块按初始镜像新建，不是拷贝）；
 *   3. 子线程写 0x77 之后，主线程仍是 17（各写各读、互不干扰）。 */
#include <stdio.h>
#include <stdlib.h>
#include <boruix_thread.h>

extern int tls_get(void);
extern int tls_set(int);

#define STACK_SIZE 65536UL

static int child_first = -1;
static int child_after = -1;

static void child(void) {
    child_first = tls_get();      /* 期望 0（初始值） */
    tls_set(0x77);
    child_after = tls_get();      /* 期望 0x77 = 119 */
}

int main(void) {
    tls_set(0x11);
    printf("M0:%d\n", tls_get());        /* 17 */

    char *st = (char *)malloc(STACK_SIZE);
    if (!st) { printf("TLSTHREAD no stack\n"); return 2; }
    unsigned long top = ((unsigned long)st + STACK_SIZE) & ~15UL;

    unsigned long tid = __boruix_thread_spawn(child, top);
    if (tid == (unsigned long)-1) { printf("TLSTHREAD spawn failed\n"); return 3; }
    long rc = __boruix_thread_join(tid);
    printf("JOIN:%ld\n", rc);

    printf("C1:%d\n", child_first);      /* 0 */
    printf("C2:%d\n", child_after);      /* 119 */
    printf("M1:%d\n", tls_get());        /* 17 —— 主线程不受影响 */

    int ok = (child_first == 0) && (child_after == 0x77) && (tls_get() == 0x11);
    printf("TLSTHREAD ok=%d\n", ok);
    return ok ? 0 : 1;
}
