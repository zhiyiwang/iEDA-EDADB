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

using Chunk = duckdb::DataChunk;
void directRow(Digest &digest, const duckdb::UnifiedVectorFormat& column, Type type, size_t row) {
    auto index = column.sel->get_index(row);
    if (!column.validity.RowIsValid(index)) return digest.missing();
    switch (type) {
        case Type::VARCHAR: return digest.text(column.GetData<duckdb::string_t>()[index].GetString());
        case Type::BOOL: return digest.mix(column.GetData<bool>()[index]);
        case Type::DOUBLE: return digest.floating(column.GetData<double>()[index]);
        case Type::FLOAT: return digest.floating(column.GetData<float>()[index]);
        case Type::INT8: return digest.mix(column.GetData<int8_t>()[index]);
        case Type::INT16: return digest.mix(column.GetData<int16_t>()[index]);
        case Type::INT32: return digest.mix(column.GetData<int32_t>()[index]);
        case Type::INT64: return digest.mix(column.GetData<int64_t>()[index]);
        case Type::UINT8: return digest.mix(column.GetData<uint8_t>()[index]);
        case Type::UINT16: return digest.mix(column.GetData<uint16_t>()[index]);
        case Type::UINT32: return digest.mix(column.GetData<uint32_t>()[index]);
        case Type::UINT64: return digest.mix(column.GetData<uint64_t>()[index]);
        default: throw std::runtime_error("unexpected type");
    }
}

void scan(Chunk& chunk, std::vector<Digest> &columns, int mode) {
    const size_t count=chunk.size();
    if (mode==0) {
        for (size_t row=0; row<count; row++)
            for (size_t col=0; col<columns.size(); col++)
                scalar(columns[col],chunk.GetValue(col,row));
    } else if (mode==1) {
        for (size_t col=0; col<columns.size(); col++)
            for (size_t row=0; row<count; row++)
                scalar(columns[col],chunk.GetValue(col,row));
    } else if (mode==2) {
        std::vector<duckdb::UnifiedVectorFormat> views(columns.size());
        std::vector<Type> types(columns.size());
        for (size_t col=0; col<columns.size(); col++) {
            chunk.data[col].ToUnifiedFormat(count,views[col]);
            types[col]=chunk.data[col].GetType().InternalType();
        }
        for (size_t row=0; row<count; row++)
            for (size_t col=0; col<columns.size(); col++)
                directRow(columns[col],views[col],types[col],row);
    } else {
        for (size_t col=0; col<columns.size(); col++)
            vectorColumn(columns[col],chunk.data[col],count);
    }
}
}

int main(int argc, char** argv) {
    if (argc != 3 && argc != 9) return 2;
    const auto expectedQueries = argc == 9 ? std::stoull(argv[3]) : 34;
    const auto expectedRows = argc == 9 ? std::stoull(argv[4]) : 7485660;
    const auto expectedCells = argc == 9 ? std::stoull(argv[5]) : 56551710;
    const auto expectedNulls = argc == 9 ? std::stoull(argv[6]) : 10548966;
    const auto expectedStrings = argc == 9 ? std::stoull(argv[7]) : 116418636;
    const auto expectedHash = argc == 9 ? std::stoull(argv[8]) : 4619646822927761380ULL;
    duckdb::DBConfig config;
    config.options.access_mode=duckdb::AccessMode::READ_ONLY;
    duckdb::DuckDB database(argv[1],&config);
    duckdb::Connection connection(database);
    auto setup=connection.Query("SET threads = 1");
    if (setup->HasError()) throw std::runtime_error(setup->GetError());
    std::cout<<duckdb::DuckDB::LibraryVersion()<<std::endl;
    for (int round=0; round<3; round++) {
        std::ifstream sqlfile(argv[2]);
        std::string sql;
        size_t queries=0, blocks=0, nonflat=0;
        double times[4]={};
        Results results[4];
        while (std::getline(sqlfile,sql)) {
            if (sql.rfind("SELECT ",0)!=0) return 3;
            ++queries;
            auto statement=connection.Prepare(sql);
            if (statement->HasError()) throw std::runtime_error(statement->GetError());
            duckdb::vector<duckdb::Value> params;
            auto result=statement->Execute(params,false);
            if (result->HasError()) throw std::runtime_error(result->GetError());
            std::vector<std::vector<Digest>> columns(4,std::vector<Digest>(result->ColumnCount()));
            size_t count=0;
            double queryTime[4]={};
            while (auto chunk=result->Fetch()) {
                count+=chunk->size();
                for (auto& vector:chunk->data)
                    if (vector.GetVectorType()!=duckdb::VectorType::FLAT_VECTOR) ++nonflat;
                for (int step=0; step<4; step++) {
                    const int mode=(blocks+round+(blocks%2==0?step:4-step))%4;
                    auto begin=Clock::now();
                    scan(*chunk,columns[mode],mode);
                    double seconds=std::chrono::duration<double>(Clock::now()-begin).count();
                    times[mode]+=seconds;
                    queryTime[mode]+=seconds;
                }
                ++blocks;
            }
            if (result->HasError()) throw std::runtime_error(result->GetError());
            for (int mode=0;mode<4;mode++) results[mode].finish(columns[mode],count);
            if (queries==33) {
                std::cout<<"query33 "<<count;
                for(auto duration:queryTime) std::cout<<' '<<duration;
                std::cout<<std::endl;
            }
        }
        if (!expectedQueries || queries != expectedQueries) return 4;
        std::cout<<"round "<<round+1<<" blocks "<<blocks<<" nonflat "<<nonflat<<std::endl;
        for (int mode=0; mode<4; mode++) {
            auto& result=results[mode];
            if (result.rows != expectedRows || result.cells != expectedCells || result.digest.nulls != expectedNulls ||
                result.digest.strings != expectedStrings || result.digest.hash != expectedHash)
                throw std::runtime_error("digest mismatch");
            std::cout<<mode<<" "<<times[mode]<<" s "<<times[mode]*1e9/result.cells<<" ns/value "<<result.digest.hash<<std::endl;
        }
    }
}
