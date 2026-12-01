#include <duckdb.hpp>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>

namespace {
std::atomic<unsigned long long> preparedRows{}, batches{}, appendedRows{};

template<class Function> Function next(const char* name) {
    auto function = reinterpret_cast<Function>(dlsym(RTLD_NEXT, name));
    if (!function) std::abort();
    return function;
}

__attribute__((destructor)) void report() {
    std::fprintf(stderr, "APPEND_CALLS\t%llu\t%llu\t%llu\n",
                 preparedRows.load(), batches.load(), appendedRows.load());
}
}

namespace duckdb {
unique_ptr<QueryResult> PreparedStatement::Execute(vector<Value>& values, bool streaming) {
    using Function = unique_ptr<QueryResult>(*)(PreparedStatement*, vector<Value>&, bool);
    static auto original = next<Function>("_ZN6duckdb17PreparedStatement7ExecuteERNS_6vectorINS_5ValueELb1ESaIS2_EEEb");
    if (query.compare(0, 12, "INSERT INTO ") == 0) ++preparedRows;
    return original(this, values, streaming);
}

void Appender::FlushInternal(ColumnDataCollection& collection) {
    using Function = void(*)(Appender*, ColumnDataCollection&);
    static auto original = next<Function>("_ZN6duckdb8Appender13FlushInternalERNS_20ColumnDataCollectionE");
    const auto count = collection.Count();
    original(this, collection);
    ++batches;
    appendedRows += count;
}
}
