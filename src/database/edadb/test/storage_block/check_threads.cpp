#include <duckdb.hpp>
#include <dlfcn.h>

#include <cstdio>
#include <cstdlib>

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string& query) {
    using QueryFn = unique_ptr<MaterializedQueryResult> (*)(Connection*, const string&);
    static const auto original = reinterpret_cast<QueryFn>(
        dlsym(RTLD_NEXT, "_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE"));
    if (!original) std::abort();
    if (query == "SET threads = 1") {
        auto result = original(this, "SELECT current_setting('threads')");
        if (!result || result->HasError() || result->RowCount() != 1) std::abort();
        std::fprintf(stderr, "BLOCK_CHECK_BEFORE_SET\t%s\n", result->GetValue(0, 0).ToString().c_str());
    }
    return original(this, query);
}
}
