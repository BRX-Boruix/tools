/* 最小动态库：只含自己的 TLS 与两个函数，不链 libc。
 * 目的：把「TLS 在 .so 里能不能用」与「一个 .so 里塞进整套 libc」分开诊断。 */
__thread int tls_var = 7;
int tlsmini_get(void) { return tls_var; }
int tlsmini_set(int v) { tls_var = v; return 0; }
