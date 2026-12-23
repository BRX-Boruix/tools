/* 不调用 printf：只做 TLS 读写，用返回值表达结果。
 * 目的：把「TLS 坏了」与「printf/libc 坏了」分开。 */
extern int tls_set(int);
extern int tls_get(void);
int main(void) {
    int a = tls_get();          /* 期望 0（未初始化） */
    tls_set(42);
    int b = tls_get();          /* 期望 42 */
    int c = (a == 0) ? 1 : 0;
    int d = (b == 42) ? 2 : 0;
    return c + d;               /* 期望 3 */
}
