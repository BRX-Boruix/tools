/* lay1.c —— 依赖 liblay2.so：`boruix-clang -shared lay1.c ./liblay2.so` 会在
 * liblay1.so 里写下 `DT_NEEDED liblay2.so`。
 * 用来验「dlopen 一个自己带依赖的插件」——依赖应当被**自动**装载。 */
extern int lay2_val(void);
int lay1_val(void) { return lay2_val() * 2; }
