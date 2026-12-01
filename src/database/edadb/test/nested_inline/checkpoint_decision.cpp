#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <limits>

static thread_local bool inside_decision;
static thread_local unsigned long wal_bytes;
static thread_local bool in_table_estimate;
static thread_local unsigned long index_bytes;

extern "C" unsigned long _ZN6duckdb10BoundIndex15GetInMemorySizeEv(void* index) {
    using Fn = unsigned long (*)(void*);
    static auto original = reinterpret_cast<Fn>(dlsym(RTLD_NEXT, "_ZN6duckdb10BoundIndex15GetInMemorySizeEv"));
    if (!original) std::abort();
    auto bytes = original(index);
    if (in_table_estimate) index_bytes += bytes;
    return bytes;
}

extern "C" unsigned long _ZN6duckdb17LocalTableStorage13EstimatedSizeEv(void* table) {
    using Fn = unsigned long (*)(void*);
    static auto original = reinterpret_cast<Fn>(dlsym(RTLD_NEXT, "_ZN6duckdb17LocalTableStorage13EstimatedSizeEv"));
    if (!original || in_table_estimate) std::abort();
    index_bytes = 0;
    in_table_estimate = true;
    auto bytes = original(table);
    in_table_estimate = false;
    std::fprintf(stderr, "TABLE_EST\t%lu\t%lu\n", bytes, index_bytes);
    return bytes;
}

extern "C" unsigned long _ZN6duckdb14StorageManager10GetWALSizeEv(void* manager) {
    using Fn = unsigned long (*)(void*);
    static auto original = reinterpret_cast<Fn>(dlsym(RTLD_NEXT, "_ZN6duckdb14StorageManager10GetWALSizeEv"));
    if (!original) std::abort();
    auto bytes = original(manager);
    if (inside_decision) wal_bytes = bytes;
    return bytes;
}

extern "C" bool _ZN6duckdb24SingleFileStorageManager19AutomaticCheckpointEm(void* manager, unsigned long estimate) {
    using Fn = bool (*)(void*, unsigned long);
    static auto original = reinterpret_cast<Fn>(dlsym(RTLD_NEXT, "_ZN6duckdb24SingleFileStorageManager19AutomaticCheckpointEm"));
    if (!original || inside_decision) std::abort();
    wal_bytes = std::numeric_limits<unsigned long>::max();
    inside_decision = true;
    auto result = original(manager, estimate);
    inside_decision = false;
    if (wal_bytes == std::numeric_limits<unsigned long>::max()) std::abort();
    std::fprintf(stderr, "CHECKPOINT_DECISION\t%lu\t%lu\t%d\n", estimate, wal_bytes, result);
    return result;
}
