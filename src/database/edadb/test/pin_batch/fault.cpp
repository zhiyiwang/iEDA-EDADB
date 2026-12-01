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
    std::fprintf(stderr, "PB_FLUSH\t%s\t%llu\n", description->table.c_str(),
                 static_cast<unsigned long long>(rows));
    static unsigned leaves = 0;
    const char* target = std::getenv("PB_FAIL_LEAF");
    if (target && description->table ==
        "iPinSD__io_term_sd_iTermSD__port_list_sd_iPortSD__layer_shape_list_sd_iLayerShapeSD__rect_list_sd_IdbRectSD") {
        ++leaves;
        if ((leaves == 1 && std::strcmp(target, "1") == 0) || (leaves == 2 && std::strcmp(target, "2") == 0))
            throw std::runtime_error("PB injected after successful Pin rect flush");
    }
}
}
