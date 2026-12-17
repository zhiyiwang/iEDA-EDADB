#include <duckdb.hpp>
#include <sqlite3.h>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Clock = std::chrono::steady_clock;
using Type = duckdb::PhysicalType;

uint64_t readBytes() {
    std::ifstream input("/proc/self/io");
    std::string field;
    uint64_t bytes;
    while (input >> field >> bytes) {
        if (field == "read_bytes:") return bytes;
    }
    throw std::runtime_error("missing Linux process I/O accounting");
}

struct Digest {
    uint64_t hash = 14695981039346656037ULL;
    uint64_t strings = 0;
    uint64_t nulls = 0;

    void mix(uint64_t value) { hash = (hash ^ value) * 1099511628211ULL; }
    void missing() {
        ++nulls;
        mix(0xdeadbeef87654321ULL);
    }
    void floating(double value) {
        uint64_t bits;
        std::memcpy(&bits, &value, sizeof(bits));
        mix(bits);
    }
    void text(const std::string& value) {
        strings += value.size();
        mix(value.size());
        for (unsigned char byte : value) mix(byte);
    }
};

void scalar(Digest& digest, const duckdb::Value& value) {
    if (value.IsNull()) return digest.missing();
    switch (value.type().InternalType()) {
        case Type::VARCHAR: return digest.text(value.GetValue<std::string>());
        case Type::BOOL: return digest.mix(value.GetValue<bool>());
        case Type::DOUBLE:
        case Type::FLOAT: return digest.floating(value.GetValue<double>());
        case Type::INT8:
        case Type::INT16:
        case Type::INT32:
        case Type::INT64: return digest.mix(value.GetValue<int64_t>());
        case Type::UINT8:
        case Type::UINT16:
        case Type::UINT32:
        case Type::UINT64: return digest.mix(value.GetValue<uint64_t>());
        default: throw std::runtime_error(value.type().ToString());
    }
}

template<typename Value>
void consume(Digest& digest, const duckdb::UnifiedVectorFormat& column, size_t count) {
    const auto* values = column.GetData<Value>();
    for (size_t row = 0; row < count; ++row) {
        const auto index = column.sel->get_index(row);
        if (!column.validity.RowIsValid(index)) digest.missing();
        else if constexpr (std::is_same_v<Value, duckdb::string_t>) digest.text(values[index].GetString());
        else if constexpr (std::is_floating_point_v<Value>) digest.floating(values[index]);
        else digest.mix(values[index]);
    }
}

void vectorColumn(Digest& digest, duckdb::Vector& vector, size_t count) {
    duckdb::UnifiedVectorFormat column;
    vector.ToUnifiedFormat(count, column);
    switch (vector.GetType().InternalType()) {
        case Type::VARCHAR: return consume<duckdb::string_t>(digest, column, count);
        case Type::BOOL: return consume<bool>(digest, column, count);
        case Type::DOUBLE: return consume<double>(digest, column, count);
        case Type::FLOAT: return consume<float>(digest, column, count);
        case Type::INT8: return consume<int8_t>(digest, column, count);
        case Type::INT16: return consume<int16_t>(digest, column, count);
        case Type::INT32: return consume<int32_t>(digest, column, count);
        case Type::INT64: return consume<int64_t>(digest, column, count);
        case Type::UINT8: return consume<uint8_t>(digest, column, count);
        case Type::UINT16: return consume<uint16_t>(digest, column, count);
        case Type::UINT32: return consume<uint32_t>(digest, column, count);
        case Type::UINT64: return consume<uint64_t>(digest, column, count);
        default: throw std::runtime_error(vector.GetType().ToString());
    }
}

struct Results {
    Digest digest;
    uint64_t rows = 0;
    uint64_t cells = 0;
    void finish(const std::vector<Digest>& columns, size_t count) {
        rows += count;
        cells += count * columns.size();
        digest.mix(count);
        for (auto& column : columns) {
            digest.mix(column.hash);
            digest.nulls += column.nulls;
            digest.strings += column.strings;
        }
    }
};

void readDuck(duckdb::Connection& connection, const std::string& sql, const std::string& mode, Results& results) {
    auto statement = connection.Prepare(sql);
    if (statement->HasError()) throw std::runtime_error(statement->GetError());
    duckdb::vector<duckdb::Value> params;
    auto result = statement->Execute(params, false);
    if (result->HasError()) throw std::runtime_error(result->GetError());
    std::vector<Digest> columns(result->ColumnCount());
    size_t count = 0;
    while (auto chunk = result->Fetch()) {
        count += chunk->size();
        if (mode == "vector") {
            for (size_t index = 0; index < columns.size(); ++index)
                vectorColumn(columns[index], chunk->data[index], chunk->size());
        } else if (mode == "scalar") {
            for (size_t row = 0; row < chunk->size(); ++row)
                for (size_t index = 0; index < columns.size(); ++index)
                    scalar(columns[index], chunk->GetValue(index, row));
        }
    }
    if (result->HasError()) throw std::runtime_error(result->GetError());
    results.finish(columns, count);
}

void readSqlite(sqlite3* database, const std::string& sql, const std::string& mode, Results& results) {
    sqlite3_stmt* raw = nullptr;
    if (sqlite3_prepare_v2(database, sql.c_str(), -1, &raw, nullptr) != SQLITE_OK)
        throw std::runtime_error(sqlite3_errmsg(database));
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> statement(raw, sqlite3_finalize);
    std::vector<Digest> columns(sqlite3_column_count(raw));
    size_t count = 0;
    int status;
    while ((status = sqlite3_step(raw)) == SQLITE_ROW) {
        ++count;
        if (mode == "cursor") continue;
        for (int index = 0; index < static_cast<int>(columns.size()); ++index) {
            auto& digest = columns[index];
            switch (sqlite3_column_type(raw, index)) {
                case SQLITE_INTEGER: digest.mix(sqlite3_column_int64(raw, index)); break;
                case SQLITE_FLOAT: digest.floating(sqlite3_column_double(raw, index)); break;
                case SQLITE_NULL: digest.missing(); break;
                case SQLITE_TEXT: {
                    auto* bytes = reinterpret_cast<const char*>(sqlite3_column_text(raw, index));
                    if (!bytes) throw std::runtime_error("SQLite string conversion failed");
                    digest.text(std::string(bytes, sqlite3_column_bytes(raw, index)));
                    break;
                }
                default: throw std::runtime_error("unexpected SQLite column");
            }
        }
    }
    if (status != SQLITE_DONE) throw std::runtime_error(sqlite3_errmsg(database));
    results.finish(columns, count);
}
}

int main(int argc, char** argv) {
    if (argc != 5 && argc != 7) {
        std::cerr << "Usage: sb12_db_read sqlite|duckdb file|cursor|scalar|vector database queries.sql [queries rows]\n";
        return 1;
    }
    const std::string engine = argv[1], mode = argv[2];
    if ((engine != "duckdb" && engine != "sqlite") ||
        (mode != "file" && mode != "scalar" && mode != "cursor" && !(mode == "vector" && engine == "duckdb")))
        throw std::runtime_error("invalid engine or mode");
    std::ifstream input(argv[4]);
    std::vector<std::string> queries;
    std::string sql;
    while (std::getline(input, sql)) {
        if (sql.rfind("SELECT ", 0) != 0) throw std::runtime_error("expected SELECT");
        queries.push_back(sql);
    }
    const auto expectedQueries = argc == 7 ? std::stoull(argv[5]) : 34;
    const auto expectedRows = argc == 7 ? std::stoull(argv[6]) : 7485660;
    if (!expectedQueries || queries.size() != expectedQueries) throw std::runtime_error("unexpected query count");
    Results results;
    std::unique_ptr<duckdb::DuckDB> duck;
    std::unique_ptr<duckdb::Connection> connection;
    std::unique_ptr<sqlite3, decltype(&sqlite3_close)> sqlite(nullptr, sqlite3_close);
    std::vector<char> buffer(1024 * 1024);
    uint64_t fileBytes = 0;
    const auto initialBytes = readBytes();
    const auto start = Clock::now();
    if (mode != "file" && engine == "duckdb") {
        if (std::string(duckdb::DuckDB::LibraryVersion()) != "v1.5.6") throw std::runtime_error("unexpected DuckDB version");
        duckdb::DBConfig config;
        config.options.access_mode = duckdb::AccessMode::READ_ONLY;
        duck = std::make_unique<duckdb::DuckDB>(argv[3], &config);
        connection = std::make_unique<duckdb::Connection>(*duck);
        auto setup = connection->Query("SET threads = 1");
        if (setup->HasError()) throw std::runtime_error(setup->GetError());
    } else if (mode != "file") {
        sqlite3* raw = nullptr;
        const auto status = sqlite3_open_v2(argv[3], &raw, SQLITE_OPEN_READONLY, nullptr);
        sqlite.reset(raw);
        if (status != SQLITE_OK) throw std::runtime_error("SQLite open failed");
    }

    const auto cpu = std::clock();
    const auto ready = Clock::now();
    if (mode == "file") {
        std::ifstream file(argv[3], std::ios::binary);
        while (file.read(buffer.data(), buffer.size()) || file.gcount()) fileBytes += file.gcount();
        if (!file.eof() || !fileBytes) throw std::runtime_error("sequential read failed");
    } else {
        for (const auto& query : queries) {
            if (connection) readDuck(*connection, query, mode, results);
            else readSqlite(sqlite.get(), query, mode, results);
        }
        if (results.rows != expectedRows) throw std::runtime_error("unexpected result row count");
    }
    const auto stop = Clock::now();
    const double cpuSeconds = double(std::clock() - cpu) / CLOCKS_PER_SEC;
    std::cout << engine << '\t' << mode << '\t' << std::chrono::duration<double>(ready - start).count()
              << '\t' << std::chrono::duration<double>(stop - ready).count() << '\t' << cpuSeconds
              << '\t' << readBytes() - initialBytes << '\t' << fileBytes << '\t' << results.rows
              << '\t' << results.cells << '\t' << results.digest.nulls << '\t' << results.digest.strings
              << '\t' << results.digest.hash << '\n';
}
