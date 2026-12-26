#include <windows.h>
#include <stdio.h>

typedef DWORD (WINAPI *fn2)(DWORD, void *);
typedef DWORD (WINAPI *fn3)(DWORD, DWORD, void *);

int main(int argc, char **argv)
{
    const char *dll = argc > 1 ? argv[1] : "xinput1_3.dll";
    HMODULE h = LoadLibraryA(dll);
    printf("LoadLibrary(%s) = %p\n", dll, (void *)h);
    if (!h) return 1;

    fn2 gs = (fn2)(void *)GetProcAddress(h, "XInputGetState");
    fn2 sc = (fn2)(void *)GetProcAddress(h, "XInputSetState");
    fn3 gc = (fn3)(void *)GetProcAddress(h, "XInputGetCapabilities");
    fn2 ex = (fn2)(void *)GetProcAddress(h, (LPCSTR)100);
    unsigned char buf[64] = {0};
    printf("XInputGetState=%p -> %lu\n", (void *)gs, gs ? gs(0, buf) : 9999);
    printf("XInputSetState=%p -> %lu\n", (void *)sc, sc ? sc(0, buf) : 9999);
    printf("XInputGetCapabilities=%p -> %lu\n", (void *)gc, gc ? gc(0, 0, buf) : 9999);
    printf("ordinal100=%p -> %lu\n", (void *)ex, ex ? ex(0, buf) : 9999);
    Sleep(3800);
    return 0;
}
