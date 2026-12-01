#include <duckdb.hpp>
#include <dlfcn.h>
#include <cstdio>
#include <cstdlib>

namespace duckdb {
void Appender::FlushInternal(ColumnDataCollection& collection) {
    using Flush = void (*)(Appender*, ColumnDataCollection&);
    static const auto original = reinterpret_cast<Flush>(dlsym(RTLD_NEXT, "_ZN6duckdb8Appender13FlushInternalERNS_20ColumnDataCollectionE"));
    if (!original) std::abort();
    const auto rows = collection.Count();
    original(this, collection);
    if (!rows) return;
    std::fprintf(stderr, "PW_FLUSH\t%s\t%llu\n", description->table.c_str(), static_cast<unsigned long long>(rows));
    static unsigned count = 0;
    const auto table = std::getenv("PW_FAIL_TABLE");
    if (table && description->table == table && ++count == 2)
        throw std::runtime_error("PW failure after second successful flush");
}
}
