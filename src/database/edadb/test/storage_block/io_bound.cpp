#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <unistd.h>

static void mark(const char *name, int entering) {
    char line[96];
    int size = std::snprintf(line, sizeof(line), "IO_EDGE %s %d\n", name, entering);
    if (size <= 0 || size >= int(sizeof(line)) || write(2, line, size) != size) std::abort();
}

extern "C" void edadb_profile_boundary(const char *op, const char *name, int entering) {
    if (std::strcmp(op, "write") != 0) return;
    if (!std::strcmp(name, "command") || !std::strcmp(name, "init") || !std::strcmp(name, "create") ||
        !std::strcmp(name, "data") || !std::strcmp(name, "schema.commit") ||
        !std::strcmp(name, "adapter.transaction.commit")) mark(name, entering);
}

using Destructor = void (*)(void *);

static void destroy(void *object, const char *name, Destructor real) {
    if (!real) std::abort();
    mark(name, 1);
    real(object);
    mark(name, 0);
}

extern "C" void _ZN6duckdb10ConnectionD1Ev(void *object) {
    static auto real = reinterpret_cast<Destructor>(dlsym(RTLD_NEXT, "_ZN6duckdb10ConnectionD1Ev"));
    destroy(object, "close.Connection", real);
}

extern "C" void _ZN6duckdb6DuckDBD1Ev(void *object) {
    static auto real = reinterpret_cast<Destructor>(dlsym(RTLD_NEXT, "_ZN6duckdb6DuckDBD1Ev"));
    destroy(object, "close.DuckDB", real);
}
