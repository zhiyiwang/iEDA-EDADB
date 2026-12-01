#include <duckdb.hpp>
#include <dlfcn.h>

#include <cstdio>
#include <cstdlib>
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
    std::fprintf(stderr, "NI_FLUSH\t%s\t%llu\n", description->table.c_str(), static_cast<unsigned long long>(rows));
    static unsigned pin_flushes = 0;
    const auto target = std::getenv("NI_FAIL_PIN_FLUSH");
    if (description->table == "iPinSD" && target && ++pin_flushes == std::strtoul(target, nullptr, 10))
        throw std::runtime_error("NI injected after successful nested Pin root flush");
}
}
