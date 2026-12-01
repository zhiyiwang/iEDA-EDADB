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
        const char *setting = std::getenv("PIN_CHECKPOINT_MIB");
        if (!setting || (string(setting) != "1" && string(setting) != "16")) std::abort();
        auto result = query(this, "SET checkpoint_threshold = '" + string(setting) + " MiB'");
        if (!result || result->HasError()) std::abort();
        auto check = query(this, "SELECT current_setting('checkpoint_threshold')");
        if (!check || check->HasError()) std::abort();
        std::fprintf(stderr, "PIN_THRESHOLD\t%s\n", check->GetValue(0, 0).ToString().c_str());
    }
    return query(this, sql);
}
}
