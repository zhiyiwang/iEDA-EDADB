#include <duckdb.hpp>
#include <time.h>
#include <cstdio>
#include <cstdlib>
#include <memory>

static long long stamp() {
    timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) std::abort();
    return value.tv_sec * 1000000000LL + value.tv_nsec;
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const std::string mode(argv[2]);
    if (mode == "create") {
        duckdb::DuckDB database(argv[1]);
        return 0;
    }
    if (mode != "default" && mode != "early") return 2;
    long long start = stamp();
    std::unique_ptr<duckdb::DBConfig> config;
    if (mode == "early") {
        config = std::make_unique<duckdb::DBConfig>();
        config->options.maximum_threads = 1;
    }
    long long open = stamp();
    duckdb::DuckDB database(argv[1], config.get());
    long long connected = stamp();
    duckdb::Connection session(database);
    long long ready = stamp();
    auto threads = database.NumberOfThreads();
    long long set = stamp();
    {
        auto result = session.Query("SET threads = 1");
        if (!result || result->HasError()) return 3;
    }
    long long verify = stamp();
    {
        auto result = session.Query("SELECT CASE WHEN current_setting('threads') = 1 THEN 1 ELSE error('DuckDB expected threads=1') END");
        if (!result || result->HasError()) return 4;
    }
    long long end = stamp();
    auto tables = session.Query("SELECT count(*) FROM duckdb_tables() WHERE database_name = current_database() AND schema_name = current_schema()");
    if (!tables || tables->HasError() || database.NumberOfThreads() != 1) return 5;
    std::printf("%s\t%s\t%s\t%llu\t%lld\t%lld\t%lld\t%lld\t%lld\t%lld\t%lld\n",
                duckdb::DuckDB::LibraryVersion(), argv[1], argv[2], static_cast<unsigned long long>(threads),
                static_cast<long long>(tables->GetValue(0, 0).GetValue<int64_t>()),
                open-start, connected-open, ready-connected, set-ready, verify-set, end-verify);
}
