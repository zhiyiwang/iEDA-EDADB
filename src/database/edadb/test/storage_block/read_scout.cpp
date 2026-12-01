#include <duckdb.hpp>
#include <dlfcn.h>
#include <pthread.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
thread_local bool opening = false;
thread_local unsigned workers = 0;
thread_local bool setting_threads = false;
thread_local unsigned joined = 0;

template<class Function>
Function next(const char* name) {
    auto address = dlsym(RTLD_NEXT, name);
    if (!address) std::abort();
    return reinterpret_cast<Function>(address);
}
}

extern "C" int pthread_create(pthread_t* thread, const pthread_attr_t* attr, void* (*start)(void*), void* arg) {
    static auto original = next<decltype(&pthread_create)>("pthread_create");
    int result = original(thread, attr, start, arg);
    if (!result && opening) ++workers;
    return result;
}

extern "C" int pthread_join(pthread_t thread, void** result) {
    static auto original = next<decltype(&pthread_join)>("pthread_join");
    int code = original(thread, result);
    if (!code && setting_threads) ++joined;
    return code;
}

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string& sql) {
    using Query = unique_ptr<MaterializedQueryResult> (*)(Connection*, const string&);
    static auto original = next<Query>("_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE");
    if (sql != "SET threads = 1") return original(this, sql);
    const auto start = std::chrono::steady_clock::now();
    joined = 0;
    setting_threads = true;
    auto result = original(this, sql);
    setting_threads = false;
    const auto us = std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now()-start);
    std::fprintf(stderr, "SCOUT_SET\t%u\t%lld\n", joined, static_cast<long long>(us.count()));
    return result;
}
}

extern "C" void scout_open(duckdb::DuckDB*, const char*, duckdb::DBConfig*)
    asm("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");

extern "C" void scout_open(duckdb::DuckDB* database, const char* path, duckdb::DBConfig* config) {
    static auto original = next<decltype(&scout_open)>("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");
    const auto* mode = std::getenv("READ_SCOUT_EARLY_ONE");
    const auto* requested = std::getenv("EDADB_BENCH_DUCKDB_THREADS");
    const bool early = !config && mode && !std::strcmp(mode, "1") && requested && !std::strcmp(requested, "1");
    const auto start = std::chrono::steady_clock::now();
    workers = 0;
    opening = true;
    if (early) {
        duckdb::DBConfig preset;
        preset.options.maximum_threads = 1;
        original(database, path, &preset);
    } else {
        original(database, path, config);
    }
    opening = false;
    const auto us = std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now()-start);
    std::fprintf(stderr, "SCOUT_OPEN\t%d\t%u\t%lld\t%s\n", early, workers, static_cast<long long>(us.count()), path);
}
