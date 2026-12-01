#include <duckdb.hpp>
#include <dlfcn.h>
#include <pthread.h>

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
std::atomic<bool> active{false};
std::atomic<unsigned> created{0}, joined{0};
duckdb::DuckDB* target_db = nullptr;
duckdb::Connection* target_session = nullptr;

template<class Function>
Function next(const char* symbol) {
    auto address = dlsym(RTLD_NEXT, symbol);
    if (!address) std::abort();
    return reinterpret_cast<Function>(address);
}

using Query = duckdb::unique_ptr<duckdb::MaterializedQueryResult> (*)(duckdb::Connection*, const duckdb::string&);
Query original_query() {
    static auto original = next<Query>("_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE");
    return original;
}

void mark(const char* phase) {
    std::fprintf(stderr, "STARTUP_COUNT\t%s\t%u\t%u\n", phase, created.load(), joined.load());
}

void snapshot(duckdb::Connection* session, const char* phase) {
    auto rows = original_query()(session, "SELECT name, value FROM duckdb_settings() ORDER BY name");
    if (!rows || rows->HasError()) std::abort();
    for (duckdb::idx_t row = 0; row < rows->RowCount(); ++row) {
        auto name = rows->GetValue(0, row).GetValue<std::string>();
        auto value = rows->GetValue(1, row);
        std::string encoded = "-";
        if (!value.IsNull()) {
            encoded = "+";
            constexpr char digits[] = "0123456789abcdef";
            for (unsigned char byte : value.GetValue<std::string>()) {
                encoded += digits[byte >> 4];
                encoded += digits[byte & 15];
            }
        }
        std::fprintf(stderr, "STARTUP_SETTING\t%s\t%s\t%s\n", phase, name.c_str(), encoded.c_str());
    }
}
}

extern "C" int pthread_create(pthread_t* tid, const pthread_attr_t* attr, void* (*start)(void*), void* arg) {
    static auto original = next<decltype(&pthread_create)>("pthread_create");
    const int status = original(tid, attr, start, arg);
    if (!status && active.load()) ++created;
    return status;
}

extern "C" int pthread_join(pthread_t tid, void** value) {
    static auto original = next<decltype(&pthread_join)>("pthread_join");
    const int status = original(tid, value);
    if (!status && active.load()) ++joined;
    return status;
}

extern "C" void observe_open(duckdb::DuckDB*, const char*, duckdb::DBConfig*)
    asm("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");
extern "C" void observe_open(duckdb::DuckDB* database, const char* path, duckdb::DBConfig* config) {
    static auto original = next<decltype(&observe_open)>("_ZN6duckdb6DuckDBC1EPKcPNS_8DBConfigE");
    const char* expected = std::getenv("EDADB_DB_PATH");
    if (!expected || !path || std::strcmp(expected, path)) return original(database, path, config);
    if (active.exchange(true)) std::abort();
    original(database, path, config);
    target_db = database;
    mark("database_open");
}

extern "C" void observe_connection(duckdb::Connection*, duckdb::DuckDB&)
    asm("_ZN6duckdb10ConnectionC1ERNS_6DuckDBE");
extern "C" void observe_connection(duckdb::Connection* session, duckdb::DuckDB& database) {
    static auto original = next<decltype(&observe_connection)>("_ZN6duckdb10ConnectionC1ERNS_6DuckDBE");
    original(session, database);
    if (&database != target_db) return;
    target_session = session;
    mark("connection_open");
    snapshot(session, "open");
}

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string& sql) {
    auto result = original_query()(this, sql);
    if (this == target_session && sql == "SET threads = 1" && result && !result->HasError()) {
        mark("late_set");
        snapshot(this, "late_set");
    }
    return result;
}
}

__attribute__((destructor)) static void report_exit() {
    if (active.load()) mark("exit");
}
