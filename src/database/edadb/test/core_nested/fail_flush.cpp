#include <duckdb.hpp>
#include <dlfcn.h>
#include <cstdlib>
#include <stdexcept>

namespace duckdb {
void Appender::FlushInternal(ColumnDataCollection& collection) {
    using Flush = void (*)(Appender*, ColumnDataCollection&);
    static auto original = reinterpret_cast<Flush>(dlsym(RTLD_NEXT, "_ZN6duckdb8Appender13FlushInternalERNS_20ColumnDataCollectionE"));
    if (!original) std::abort();
    bool net = description->table == "iNetSD" && collection.Count() != 0;
    original(this, collection);
    static unsigned net_batches = 0;
    if (net && ++net_batches == 2) throw std::runtime_error("injected failure after second iNetSD flush");
}
}
