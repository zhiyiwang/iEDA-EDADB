#include <duckdb.hpp>
#include <dlfcn.h>
#include <link.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace {
std::uintptr_t begin_pc, end_pc;
unsigned long long calls, flat_calls, nulls, mismatches;
int locate(dl_phdr_info* info, size_t, void*) {
    if (*info->dlpi_name) return 0;
    begin_pc += info->dlpi_addr;
    end_pc += info->dlpi_addr;
    return 1;
}
__attribute__((constructor)) void setup() {
    const auto* begin = std::getenv("READ_SCOUT_NULL_START");
    const auto* length = std::getenv("READ_SCOUT_NULL_SIZE");
    if (!begin || !length) std::abort();
    begin_pc = std::strtoull(begin, nullptr, 16);
    end_pc = begin_pc + std::strtoull(length, nullptr, 16);
    if (dl_iterate_phdr(locate, nullptr) != 1 || end_pc <= begin_pc) std::abort();
}
__attribute__((destructor)) void report() {
    std::fprintf(stderr, "SCOUT_CELLS\t%llu\t%llu\t%llu\t%llu\n", calls, flat_calls, nulls, mismatches);
}
}

namespace duckdb {
Value DataChunk::GetValue(idx_t col, idx_t row) const {
    using Get = Value (*)(const DataChunk*, idx_t, idx_t);
    static auto original = reinterpret_cast<Get>(dlsym(RTLD_NEXT, "_ZNK6duckdb9DataChunk8GetValueEmm"));
    if (!original) std::abort();
    auto cell = original(this, col, row);
    auto caller = reinterpret_cast<std::uintptr_t>(__builtin_return_address(0));
    if (begin_pc <= caller && caller < end_pc) {
        ++calls;
        const auto& vector = data[col];
        if (vector.GetVectorType() == VectorType::FLAT_VECTOR) {
            ++flat_calls;
            nulls += cell.IsNull();
            mismatches += (cell.IsNull() == FlatVector::Validity(vector).RowIsValid(row));
        }
    }
    return cell;
}
}
