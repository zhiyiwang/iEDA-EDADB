#include <duckdb.hpp>
#include <dlfcn.h>
#include <time.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
long long stamp() {
    timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) std::abort();
    return value.tv_sec * 1000000000LL + value.tv_nsec;
}
template<class Function> Function resolve(const char* symbol) {
    auto ptr = dlsym(RTLD_NEXT, symbol);
    if (!ptr) std::abort();
    return reinterpret_cast<Function>(ptr);
}
struct Event { long long start, end; };
Event events[4]{};
duckdb::DuckDB* target = nullptr;
duckdb::Connection* session = nullptr;
const char* file = nullptr;
bool null_config = false;
const char* library = nullptr;
}

extern "C" void cost_open(duckdb::DuckDB*, const char*, duckdb::DBConfig*)
    asm("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");
extern "C" void cost_open(duckdb::DuckDB* database, const char* path, duckdb::DBConfig* config) {
    static auto real = resolve<decltype(&cost_open)>("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");
    auto expected = std::getenv("EDADB_DB_PATH");
    if (!expected || !path || std::strcmp(path, expected)) return real(database, path, config);
    if (events[0].start) std::abort();
    Dl_info info{};
    if (!dladdr(reinterpret_cast<void*>(real), &info)) std::abort();
    library = info.dli_fname;
    file = expected;
    null_config = config == nullptr;
    events[0].start = stamp();
    real(database, path, config);
    events[0].end = stamp();
    target = database;
}

extern "C" void cost_connect(duckdb::Connection*, duckdb::DuckDB&)
    asm("_ZN6duckdb10ConnectionC1ERNS_6DuckDBE");
extern "C" void cost_connect(duckdb::Connection* connection, duckdb::DuckDB& database) {
    static auto real = resolve<decltype(&cost_connect)>("_ZN6duckdb10ConnectionC1ERNS_6DuckDBE");
    if (&database != target) return real(connection, database);
    if (events[1].start) std::abort();
    events[1].start = stamp();
    real(connection, database);
    events[1].end = stamp();
    session = connection;
}

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string& sql) {
    using Query = unique_ptr<MaterializedQueryResult> (*)(Connection*, const string&);
    static auto real = resolve<Query>("_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE");
    if (this != session) return real(this, sql);
    unsigned index;
    if (sql == "SET threads = 1") index = 2;
    else if (sql == "SELECT CASE WHEN current_setting('threads') = 1 THEN 1 ELSE error('DuckDB expected threads=1') END") index = 3;
    else return real(this, sql);
    if (events[index].start) std::abort();
    events[index].start = stamp();
    auto result = real(this, sql);
    events[index].end = stamp();
    return result;
}
}

__attribute__((destructor)) static void report() {
    if (!file) return;
    std::fprintf(stderr, "INIT_SOURCE\t%s\t%s\t%d\n", file, library, null_config);
    const char* names[] = {"open", "connection", "set", "verify"};
    for (unsigned index = 0; index < 4; ++index)
        std::fprintf(stderr, "INIT_CALL\t%s\t%lld\t%lld\n", names[index], events[index].start, events[index].end);
}
