/* dltlsapp.c —— dlopen 一个**带 PT_TLS** 的 .so，并用它的 __thread 变量。
 *
 * 库是 libtlsmini.so：`__thread int tls_var = 7`（有初始镜像 4 字节）。
 * 期望：
 *   initial=7  —— 初始镜像确实被搬进了运行期新领的那块（不是 0、也不是脏值）
 *   after=85   —— 写 0x55 = 85 后读回
 * 主程序**不链接**这个库，全靠运行期 dlopen。 */
#include <stdio.h>
#include <dlfcn.h>

#define PATH "/volumes/BORUIX_DATA/3p/libtlsmini.so"

int main(void) {
    void *h = dlopen(PATH, RTLD_NOW);
    if (!h) { printf("DLTLS dlopen failed: %s\n", dlerror()); return 2; }

    int (*get)(void) = (int (*)(void))dlsym(h, "tlsmini_get");
    int (*set)(int) = (int (*)(int))dlsym(h, "tlsmini_set");
    if (!get || !set) { printf("DLTLS dlsym failed: %s\n", dlerror()); return 3; }

    printf("DLTLS initial=%d\n", get());
    set(0x55);
    printf("DLTLS after=%d\n", get());

    int ok = (get() == 0x55);
    printf("DLTLS ok=%d\n", ok);
    return ok ? 0 : 1;
}
