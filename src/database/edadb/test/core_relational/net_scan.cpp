#include <duckdb.hpp>
#include <sqlite3.h>

#include <chrono>
#include <cstdint>
#include <ctime>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

using Clock = std::chrono::steady_clock;

namespace {
uint64_t textHash(const char* data, size_t length) {
    uint64_t result = length;
    for (size_t index = 0; index < length; ++index)
        result = (result ^ static_cast<unsigned char>(data[index])) * 1099511628211ULL;
    return result;
}

uint64_t combine(uint64_t hash, uint64_t value) {
    return (hash ^ (value + 0x9e3779b97f4a7c15ULL + (hash << 6) + (hash >> 2))) * 1099511628211ULL;
}

constexpr uint64_t nullValue = 0xdeadbeef87654321ULL;

struct Measurement {
    int local;
    int total;
    bool cursor;
    int skip;
    int stop;
    uint64_t rows = 0, payload = 0, bag = 0, sequence = 0;
    int sorts = -1;

    Measurement(int fields, int columns, std::string_view mode)
        : local(fields), total(columns), cursor(mode == "cursor"),
          skip(mode == "skip_name" ? fields : -1), stop(mode == "skip_fk" ? fields : columns) {
    }

    void finish(uint64_t hash) {
        bag += hash ^ (hash >> 31);
        sequence = combine(sequence, hash);
    }
};

void sqliteRead(sqlite3* db, const std::string& sql, Measurement& result) {
    sqlite3_stmt* raw = nullptr;
    if (sqlite3_prepare_v2(db, sql.c_str(), -1, &raw, nullptr) != SQLITE_OK)
        throw std::runtime_error(sqlite3_errmsg(db));
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> statement(raw, sqlite3_finalize);
    if (sqlite3_column_count(raw) != result.total || !sqlite3_stmt_readonly(raw))
        throw std::runtime_error("unexpected SQLite statement");
    int status;
    while ((status = sqlite3_step(raw)) == SQLITE_ROW) {
        ++result.rows;
        if (result.cursor) continue;
        uint64_t hash = 0;
        for (int index = 0; index < result.stop; ++index) {
            if (index == result.skip) continue;
            uint64_t value;
            switch (sqlite3_column_type(raw, index)) {
                case SQLITE_INTEGER: value = sqlite3_column_int64(raw, index); break;
                case SQLITE_NULL: value = nullValue; break;
                case SQLITE_TEXT: {
                    auto* text = reinterpret_cast<const char*>(sqlite3_column_text(raw, index));
                    if (!text) throw std::runtime_error("invalid SQLite text");
                    value = textHash(text, sqlite3_column_bytes(raw, index));
                    break;
                }
                default: throw std::runtime_error("unexpected SQLite type");
            }
            hash = combine(hash, value);
            if (index + 1 == result.local) result.payload += hash;
        }
        result.finish(hash);
    }
    if (status != SQLITE_DONE) throw std::runtime_error(sqlite3_errmsg(db));
    result.sorts = sqlite3_stmt_status(raw, SQLITE_STMTSTATUS_SORT, 0);
}

template<class Value>
void columnHash(const duckdb::UnifiedVectorFormat& column, std::vector<uint64_t>& hashes) {
    const auto* values = column.GetData<Value>();
    for (size_t row = 0; row < hashes.size(); ++row) {
        const auto index = column.sel->get_index(row);
        uint64_t value = nullValue;
        if (column.validity.RowIsValid(index)) {
            if constexpr (std::is_same_v<Value, duckdb::string_t>)
                value = textHash(values[index].GetData(), values[index].GetSize());
            else
                value = values[index];
        }
        hashes[row] = combine(hashes[row], value);
    }
}

void duckRead(duckdb::Connection& connection, const std::string& sql, Measurement& result) {
    auto statement = connection.Prepare(sql);
    if (statement->HasError()) throw std::runtime_error(statement->GetError());
    duckdb::vector<duckdb::Value> parameters;
    auto stream = statement->Execute(parameters, false);
    if (stream->HasError()) throw std::runtime_error(stream->GetError());
    if (stream->ColumnCount() != static_cast<size_t>(result.total))
        throw std::runtime_error("unexpected DuckDB projection");
    std::vector<uint64_t> hashes;
    while (auto chunk = stream->Fetch()) {
        result.rows += chunk->size();
        if (result.cursor) continue;
        hashes.assign(chunk->size(), 0);
        for (int index = 0; index < result.stop; ++index) {
            if (index == result.skip) continue;
            auto& vector = chunk->data[index];
            duckdb::UnifiedVectorFormat column;
            vector.ToUnifiedFormat(chunk->size(), column);
            using Type = duckdb::PhysicalType;
            switch (vector.GetType().InternalType()) {
                case Type::VARCHAR: columnHash<duckdb::string_t>(column, hashes); break;
                case Type::BOOL: columnHash<bool>(column, hashes); break;
                case Type::INT32: columnHash<int32_t>(column, hashes); break;
                case Type::INT64: columnHash<int64_t>(column, hashes); break;
                case Type::UINT32: columnHash<uint32_t>(column, hashes); break;
                case Type::UINT64: columnHash<uint64_t>(column, hashes); break;
                default: throw std::runtime_error(vector.GetType().ToString());
            }
            if (index + 1 == result.local)
                for (auto hash : hashes) result.payload += hash;
        }
        for (auto hash : hashes) result.finish(hash);
    }
    if (stream->HasError()) throw std::runtime_error(stream->GetError());
}

template<class Function>
void measure(Measurement& result, Function execute) {
    auto cpu = std::clock();
    auto start = Clock::now();
    execute();
    double seconds = std::chrono::duration<double>(Clock::now() - start).count();
    double cpuSeconds = double(std::clock() - cpu) / CLOCKS_PER_SEC;
    std::cout.precision(9);
    std::cout << seconds << '\t' << cpuSeconds << '\t' << result.rows << '\t' << result.payload << '\t'
              << result.bag << '\t' << result.sequence << '\t' << result.sorts << '\n';
}
}

int main(int argc, char** argv) try {
    if (argc != 5) return 2;
    const std::string_view engine = argv[1], table = argv[3], mode = argv[4];
    std::string sql;
    if (!std::getline(std::cin, sql) || sql.rfind("SELECT ", 0) != 0 || sql.find(';') != std::string::npos)
        return 2;
    if (mode != "all" && mode != "skip_name" && mode != "skip_fk" && mode != "cursor" && mode != "plan")
        return 2;
    if (table != "segment" && table != "point") return 2;
    Measurement result{table == "segment" ? 10 : 3, table == "segment" ? 12 : 6, mode};
    if (engine == "sqlite") {
        sqlite3* raw = nullptr;
        const int status = sqlite3_open_v2(argv[2], &raw, SQLITE_OPEN_READONLY, nullptr);
        std::unique_ptr<sqlite3, decltype(&sqlite3_close)> db(raw, sqlite3_close);
        if (status != SQLITE_OK || mode == "plan") return 2;
        measure(result, [&] { sqliteRead(raw, sql, result); });
    } else if (engine == "duckdb") {
        duckdb::DBConfig config;
        config.options.access_mode = duckdb::AccessMode::READ_ONLY;
        duckdb::DuckDB db(argv[2], &config);
        duckdb::Connection connection(db);
        auto setup = connection.Query("SET threads = 1");
        if (setup->HasError()) throw std::runtime_error(setup->GetError());
        if (mode == "plan") {
            auto plan = connection.Query("EXPLAIN (FORMAT JSON) " + sql);
            if (plan->HasError()) throw std::runtime_error(plan->GetError());
            std::cout << plan->GetValue(1, 0).GetValue<std::string>() << '\n';
        } else {
            measure(result, [&] { duckRead(connection, sql, result); });
        }
    } else return 2;
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
