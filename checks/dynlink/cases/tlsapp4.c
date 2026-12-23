/* 同一次运行里考验两份带 TLS 的动态库：
 *   libtlsmini.so —— 只有自己的 TLS，不含 libc（最小面）
 *   libtlsdemo.so —— 除 TLS 外还把整套 libc 静态装进 .so（D2 驱动的默认产物）
 * 每步都打印，用来判断崩在哪一步、以及多模块 TLS 的偏移是否互不干扰。 */
#include <stdio.h>

extern int tlsmini_get(void);
extern int tlsmini_set(int);
extern int tls_get(void);
extern int tls_set(int);

int main(void) {
    printf("T1:%d\n", tlsmini_get());   /* 期望 7（初始镜像要搬过去） */
    tlsmini_set(42);
    printf("T2:%d\n", tlsmini_get());   /* 期望 42 */
    printf("F0\n");
    printf("F1:%d\n", tls_get());       /* 期望 0 */
    tls_set(99);
    printf("F2:%d\n", tls_get());       /* 期望 99 */
    printf("T3:%d\n", tlsmini_get());   /* 期望仍是 42（两模块互不覆盖） */
    printf("done\n");
    return 0;
}
