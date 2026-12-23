#include <stdio.h>
extern const char* greet(void);
extern int add(int, int);
int main(void) {
    printf("APP: %s\n", greet());
    printf("APP: add(20,22)=%d\n", add(20, 22));
    printf("APP-done\n");
    return 0;
}
