/* 库里的 thread_local：用 initial-exec 模型，产生 R_X86_64_TPOFF64 */
__thread int tls_var = 0;
int tls_set(int v) { tls_var = v; return 0; }
int tls_get(void) { return tls_var; }
int tls_set_and_scale(int v) { tls_var = v; return tls_var * 10; }
