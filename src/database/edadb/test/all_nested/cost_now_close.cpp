#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <dlfcn.h>

using Destructor = void (*)(void *);

static long long now_ns() {
    timespec stamp;
    if (clock_gettime(CLOCK_MONOTONIC, &stamp)) std::abort();
    return stamp.tv_sec * 1000000000LL + stamp.tv_nsec;
}

static void measure(void *object, const char *symbol, Destructor destroy) {
    if (!destroy) std::abort();
    const auto start = now_ns();
    destroy(object);
    const auto end = now_ns();
    std::fprintf(stderr, "COST_CLOSE\t%s\t%lld\t%lld\n", symbol, start, end);
}

extern "C" void _ZN6duckdb10ConnectionD1Ev(void *object) {
    static auto real = reinterpret_cast<Destructor>(dlsym(RTLD_NEXT, "_ZN6duckdb10ConnectionD1Ev"));
    measure(object, "Connection", real);
}

extern "C" void _ZN6duckdb6DuckDBD1Ev(void *object) {
    static auto real = reinterpret_cast<Destructor>(dlsym(RTLD_NEXT, "_ZN6duckdb6DuckDBD1Ev"));
    measure(object, "DuckDB", real);
}
