#include <duckdb.hpp>
#include <dlfcn.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace duckdb {
void Appender::FlushInternal(ColumnDataCollection& collection) {
    using Flush = void (*)(Appender*, ColumnDataCollection&);
    static const auto original = reinterpret_cast<Flush>(
        dlsym(RTLD_NEXT, "_ZN6duckdb8Appender13FlushInternalERNS_20ColumnDataCollectionE"));
    if (!original) std::abort();

    const auto rows = collection.Count();
    original(this, collection);
    if (!rows) return;
    std::fprintf(stderr, "NW_FLUSH\t%s\t%llu\n", description->table.c_str(),
                 static_cast<unsigned long long>(rows));
    static const bool inject = [] {
        const auto* flag = std::getenv("NW_CHECK_FAIL_SECOND_NET");
        return flag && std::strcmp(flag, "1") == 0;
    }();
    static unsigned net_flushes = 0;
    if (inject && description->table == "iNetSD" && ++net_flushes == 2)
        throw std::runtime_error("injected after second nonempty iNetSD flush");
}
}
