#include "duckdb.hpp"
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string &sql) {
    using QueryFn = unique_ptr<MaterializedQueryResult> (*)(Connection *, const string &);
    static auto query = reinterpret_cast<QueryFn>(dlsym(RTLD_NEXT,
            "_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE"));
    if (!query) std::abort();
    if (sql == "SET threads = 1") {
        if (const char *codec = std::getenv("BENCH_FORCE_COMPRESSION")) {
            const bool no_fsst = string(codec) == "no_fsst";
            if (!no_fsst && string(codec) != "auto" && string(codec) != "uncompressed") std::abort();
            auto set = query(this, no_fsst ? "SET disabled_compression_methods = 'fsst'"
                                           : "SET force_compression = '" + string(codec) + "'");
            if (!set || set->HasError()) std::abort();
            auto get = query(this, no_fsst ? "SELECT current_setting('force_compression') || '/' || current_setting('disabled_compression_methods')"
                                           : "SELECT current_setting('force_compression')");
            if (!get || get->HasError() || get->GetValue(0, 0).ToString() != (no_fsst ? "auto/FSST" : codec)) std::abort();
            std::fprintf(stderr, "BENCH_CODEC\t%s\n", codec);
        }
        const char *threshold = std::getenv("BENCH_CHECKPOINT_MIB");
        if (!threshold || (string(threshold) != "1" && string(threshold) != "16")) std::abort();
        auto setting = query(this, "SET checkpoint_threshold = '" + string(threshold) + " MiB'");
        if (!setting || setting->HasError()) std::abort();
        auto check = query(this, "SELECT current_setting('checkpoint_threshold')");
        if (!check || check->HasError()) std::abort();
        std::fprintf(stderr, "BENCH_CHECKPOINT\t%s\n", check->GetValue(0, 0).ToString().c_str());
    }
    auto result = query(this, sql);
    if (sql == "BEGIN TRANSACTION;" || sql == "COMMIT;" || sql == "ROLLBACK;") {
        if (!result || result->HasError()) std::abort();
        std::fprintf(stderr, "BENCH_TXN\t%s\n", sql.c_str());
    }
    return result;
}
}
