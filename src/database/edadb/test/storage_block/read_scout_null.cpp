#include <duckdb.hpp>

#include <chrono>
#include <iostream>
#include <stdexcept>
#include <vector>

using Chunks = std::vector<duckdb::unique_ptr<duckdb::DataChunk>>;

template<bool Mask>
unsigned long long scan(const Chunks& chunks) {
    unsigned long long nulls = 0;
    for (const auto& chunk : chunks) {
        for (duckdb::idx_t row = 0; row < chunk->size(); ++row) {
            for (duckdb::idx_t col = 0; col < chunk->ColumnCount(); ++col) {
                if constexpr (Mask) {
                    const auto& vec = chunk->data[col];
                    if (vec.GetVectorType() == duckdb::VectorType::FLAT_VECTOR) {
                        nulls += !duckdb::FlatVector::Validity(vec).RowIsValid(row);
                        continue;
                    }
                }
                nulls += chunk->GetValue(col, row).IsNull();
            }
        }
    }
    return nulls;
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    duckdb::DBConfig config;
    config.options.maximum_threads = 1;
    config.options.access_mode = duckdb::AccessMode::READ_ONLY;
    duckdb::DuckDB database(argv[1], &config);
    duckdb::Connection session(database);
    auto result = session.Query("SELECT * FROM iInstSD ORDER BY _name_sd");
    if (result->HasError()) throw std::runtime_error(result->GetError());
    Chunks chunks;
    size_t rows = 0;
    while (auto chunk = result->Fetch()) {
        rows += chunk->size();
        chunks.push_back(std::move(chunk));
    }
    if (result->HasError() || !rows || result->ColumnCount() != 19) return 1;
    const auto expected = scan<false>(chunks);
    if (scan<true>(chunks) != expected) return 1;
    for (bool mask : {false, true, true, false, false, true}) {
        const auto start = std::chrono::steady_clock::now();
        constexpr int repeats = 16;
        unsigned long long checksum = 0;
        for (int count = 0; count < repeats; ++count) {
            checksum += mask ? scan<true>(chunks) : scan<false>(chunks);
        }
        const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start);
        if (checksum != repeats * expected) return 1;
        std::cout << (mask ? "flat" : "value") << '\t' << rows << '\t' << expected << '\t' << ns.count()/1e6/repeats << '\n';
    }
}
