#include <duckdb.hpp>
#include <dlfcn.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace duckdb {
void Appender::FlushInternal(ColumnDataCollection& collection) {
    using Flush = void (*)(Appender*, ColumnDataCollection&);
    static auto flush = reinterpret_cast<Flush>(
        dlsym(RTLD_NEXT, "_ZN6duckdb8Appender13FlushInternalERNS_20ColumnDataCollectionE"));
    if (!flush) std::abort();

    const auto rows = collection.Count();
    flush(this, collection);
    if (!rows) return;
    std::fprintf(stderr, "IW_FLUSH\t%s\t%llu\n", description->table.c_str(),
                 static_cast<unsigned long long>(rows));
    static const bool inject = [] {
        const char* flag = std::getenv("IW_CHECK_FAIL_SECOND");
        return flag && std::strcmp(flag, "1") == 0;
    }();
    static unsigned instance_flushes = 0;
    if (inject && description->table == "iInstSD" && ++instance_flushes == 2)
        throw std::runtime_error("injected after second iInstSD flush");
}
}
