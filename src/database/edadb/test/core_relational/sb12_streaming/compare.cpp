#include <duckdb.hpp>
#include <sqlite3.h>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
#ifdef SB12_DB_PROBE
#include "sb12_probe.h"
#endif

namespace {
using Clock = std::chrono::steady_clock;
using Type = duckdb::PhysicalType;
enum class Mode { Prepare, Cursor, Nulls, Borrowed, Scalar, Vector };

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

    void mix(uint64_t value) {
#ifdef SB12_DB_PERF
        asm volatile("" : : "r"(value));
#else
        hash = (hash ^ value) * 1099511628211ULL;
#endif
    }
    void missing() {
        ++nulls;
        mix(0xdeadbeef87654321ULL);
    }
    void floating(double value) {
        uint64_t bits;
        std::memcpy(&bits, &value, sizeof(bits));
        mix(bits);
    }
    void text(std::string_view value) {
        strings += value.size();
#ifdef SB12_DB_PERF
        asm volatile("" : : "r"(value.data()), "r"(value.size()) : "memory");
#else
        mix(value.size());
        for (unsigned char byte : value) mix(byte);
#endif
    }
};

template<Mode mode>
void scalar(Digest& digest, const duckdb::Value& value) {
    if constexpr (mode == Mode::Nulls) {
        digest.nulls += value.IsNull();
        return;
    }
    if (value.IsNull()) return digest.missing();
    switch (value.type().InternalType()) {
        case Type::VARCHAR:
            if constexpr (mode == Mode::Borrowed) return digest.text(duckdb::StringValue::Get(value));
            return digest.text(value.GetValue<std::string>());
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

template<typename Value>
void flatConsume(Digest& digest, const duckdb::Vector& column, size_t count) {
    const auto* values = duckdb::FlatVector::GetData<Value>(column);
    for (size_t row = 0; row < count; ++row) {
        const auto index = row;
        if (duckdb::FlatVector::IsNull(column, index)) digest.missing();
        else if constexpr (std::is_same_v<Value, duckdb::string_t>) digest.text(values[index].GetString());
        else if constexpr (std::is_floating_point_v<Value>) digest.floating(values[index]);
        else digest.mix(values[index]);
    }
}

void flatColumn(Digest& digest, duckdb::Vector& vector, size_t count) {
    auto& column = vector;
    if (vector.GetVectorType() != duckdb::VectorType::FLAT_VECTOR) throw std::runtime_error("not flat");
    switch (vector.GetType().InternalType()) {
        case Type::VARCHAR: return flatConsume<duckdb::string_t>(digest, column, count);
        case Type::BOOL: return flatConsume<bool>(digest, column, count);
        case Type::DOUBLE: return flatConsume<double>(digest, column, count);
        case Type::FLOAT: return flatConsume<float>(digest, column, count);
        case Type::INT8: return flatConsume<int8_t>(digest, column, count);
        case Type::INT16: return flatConsume<int16_t>(digest, column, count);
        case Type::INT32: return flatConsume<int32_t>(digest, column, count);
        case Type::INT64: return flatConsume<int64_t>(digest, column, count);
        case Type::UINT8: return flatConsume<uint8_t>(digest, column, count);
        case Type::UINT16: return flatConsume<uint16_t>(digest, column, count);
        case Type::UINT32: return flatConsume<uint32_t>(digest, column, count);
        case Type::UINT64: return flatConsume<uint64_t>(digest, column, count);
        default: throw std::runtime_error(vector.GetType().ToString());
    }
}


uint64_t post_execute_ns = 0;
size_t streams = 0;
template<bool flat>
void consumeChunk(duckdb::DataChunk& chunk,std::vector<Digest>& columns,size_t& count){
    count += chunk.size();
    for(size_t index=0;index<columns.size();++index) {
        if constexpr(flat) flatColumn(columns[index],chunk.data[index],chunk.size());
        else vectorColumn(columns[index],chunk.data[index],chunk.size());
    }
}
void scanDuck(duckdb::Connection& connection, const std::string& sql, Results& results, const std::string& mode) {
    auto statement = connection.Prepare(sql);
    if (statement->HasError()) throw std::runtime_error(statement->GetError());
    duckdb::vector<duckdb::Value> params;
    auto result = statement->Execute(params, mode=="stream");
    if (result->HasError()) throw std::runtime_error(result->GetError());
    const auto afterExecute = Clock::now();
    if(result->type==duckdb::QueryResultType::STREAM_RESULT) ++streams;
    std::vector<Digest> columns(result->ColumnCount());
    size_t count = 0;
    if (mode=="scan_copy" || mode=="scan_allow") {
        auto &collection = result->Cast<duckdb::MaterializedQueryResult>().Collection();
        duckdb::ColumnDataScanState state;
        duckdb::DataChunk chunk;
        collection.InitializeScan(state,mode=="scan_allow" ? duckdb::ColumnDataScanProperties::ALLOW_ZERO_COPY : duckdb::ColumnDataScanProperties::DISALLOW_ZERO_COPY);
        collection.InitializeScanChunk(chunk);
        while(collection.Scan(state,chunk)) consumeChunk<false>(chunk,columns,count);
    } else if (mode=="flat") {
        while(auto chunk=result->Fetch()) consumeChunk<true>(*chunk,columns,count);
    } else if (mode=="vector" || mode=="stream") {
        while(auto chunk=result->Fetch()) consumeChunk<false>(*chunk,columns,count);
    } else throw std::runtime_error("mode");
    if (result->HasError()) throw std::runtime_error(result->GetError());
    results.finish(columns, count);
    post_execute_ns+=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-afterExecute).count();
}
}

int main(int argc, char** argv) {
    if (argc != 5 && argc != 7) {
        std::cerr << "Usage: sb12_db_read sqlite|duckdb file|prepare|cursor|nulls|borrowed|scalar|vector database queries.sql [queries rows]\n";
        return 1;
    }
    const std::string engine = argv[1], mode = argv[2];
    if (engine != "duckdb" && engine != "sqlite") throw std::runtime_error("invalid engine");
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


    const auto ready=Clock::now();
    for(const auto &query:queries) scanDuck(*connection,query,results,mode);
    const auto stop=Clock::now();
    if (results.rows!=expectedRows || results.cells!=56551710 || results.digest.nulls!=10548966 || results.digest.strings!=116418636) throw std::runtime_error("counts");
#ifndef SB12_DB_PERF
    if (results.digest.hash!=4619646822927761380ULL) throw std::runtime_error("digest");
#endif
    std::cout << std::setprecision(12) << mode << '\t' << std::chrono::duration<double>(stop-ready).count() << '\t' << post_execute_ns*1e-9 << '\t' << streams << '\t' << results.rows << '\t' << results.cells << '\t' << results.digest.hash << '\n';
}
