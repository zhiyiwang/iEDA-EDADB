#include "duckdb.hpp"
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <dlfcn.h>

namespace duckdb {
class ColumnData;
struct RowGroupWriteInfo;
struct RowGroupWriteData;
}

namespace {
long long thread_ns() {
    timespec stamp;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &stamp)) std::abort();
    return stamp.tv_sec * 1000000000LL + stamp.tv_nsec;
}
constexpr char symbol[] = "_ZN6duckdb8RowGroup16CheckpointColumnERKS0_mRNS_17RowGroupWriteInfoERNS_17RowGroupWriteDataE";
thread_local long long fsst_ns = 0;
thread_local unsigned fsst_calls = 0;
}

extern "C" duckdb::idx_t fsst_final(duckdb::AnalyzeState &)
    asm("_ZN6duckdb11FSSTStorage18StringFinalAnalyzeERNS_12AnalyzeStateE");
extern "C" duckdb::idx_t fsst_final(duckdb::AnalyzeState &state) {
    static auto real = reinterpret_cast<decltype(&fsst_final)>(dlsym(RTLD_NEXT,
        "_ZN6duckdb11FSSTStorage18StringFinalAnalyzeERNS_12AnalyzeStateE"));
    if (!real) std::abort();
    auto start = thread_ns();
    auto result = real(state);
    fsst_ns += thread_ns() - start;
    ++fsst_calls;
    return result;
}

using Field = duckdb::shared_ptr<duckdb::ColumnData>;
extern "C" Field checkpoint_field(const duckdb::RowGroup &, duckdb::idx_t, duckdb::RowGroupWriteInfo &,
                                  duckdb::RowGroupWriteData &)
    asm("_ZN6duckdb8RowGroup16CheckpointColumnERKS0_mRNS_17RowGroupWriteInfoERNS_17RowGroupWriteDataE");

extern "C" Field checkpoint_field(const duckdb::RowGroup &group, duckdb::idx_t index,
                                  duckdb::RowGroupWriteInfo &info, duckdb::RowGroupWriteData &data) {
    static auto real = reinterpret_cast<decltype(&checkpoint_field)>(dlsym(RTLD_NEXT, symbol));
    if (!real) std::abort();
    fsst_ns = 0;
    fsst_calls = 0;
    auto start = thread_ns();
    auto result = real(group, index, info, data);
    std::fprintf(stderr, "CR_FIELD\t%llu\t%lld\t%u\t%lld\n", static_cast<unsigned long long>(index),
                 thread_ns() - start, fsst_calls, fsst_ns);
    return result;
}
