#include <duckdb.hpp>
#include <iostream>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

int main(int argc, char **argv) {
    if (argc != 3) return 1;
    duckdb::DBConfig config;
    config.options.access_mode = duckdb::AccessMode::READ_ONLY;
    duckdb::DuckDB database(argv[1], &config);
    std::vector<std::string> queries;
    std::ifstream input(argv[2]);
    for (std::string sql; std::getline(input, sql);) queries.push_back(sql);
    for (std::string mode : {"materialized", "stream", "scan_allow"}) {
        duckdb::Connection connection(database);
        auto setup = connection.Query("SET threads=1");
        if (setup->HasError()) throw std::runtime_error(setup->GetError());
        auto start = [&](size_t index) {
            auto statement = connection.Prepare(queries.at(index-1));
            if (statement->HasError()) throw std::runtime_error(statement->GetError());
            duckdb::vector<duckdb::Value> params;
            auto result = statement->Execute(params, mode=="stream");
            if (result->HasError()) throw std::runtime_error(result->GetError());
            if ((mode=="stream") != (result->type==duckdb::QueryResultType::STREAM_RESULT))
                throw std::runtime_error("unexpected result type");
            return result;
        };
        auto parent = start(31);
        duckdb::ColumnDataScanState state;
        duckdb::DataChunk scratch;
        duckdb::unique_ptr<duckdb::DataChunk> owned;
        if(mode=="scan_allow"){
            auto &collection=parent->Cast<duckdb::MaterializedQueryResult>().Collection();
            collection.InitializeScan(state,duckdb::ColumnDataScanProperties::ALLOW_ZERO_COPY);
            collection.InitializeScanChunk(scratch);
        }
        auto next = [&](){
            if(mode=="scan_allow"){
                auto &collection=parent->Cast<duckdb::MaterializedQueryResult>().Collection();
                return collection.Scan(state,scratch)?scratch.size():size_t(0);
            }
            owned=parent->Fetch();
            if (parent->HasError()) throw std::runtime_error(parent->GetError());
            return owned?owned->size():size_t(0);
        };
        size_t parents=next();
        auto child=start(32);
        size_t children=0;
        while(auto chunk=child->Fetch()) children+=chunk->size();
        if(child->HasError()||children!=5908) throw std::runtime_error("unexpected child");
        std::cout << mode << " first_block=" << parents << " child_rows=" << children;
        try {
            while(auto amount=next()) parents+=amount;
        } catch(const std::exception &failure) {
            std::cout << " error=" << failure.what();
        }
        std::cout << " total_parents=" << parents << std::endl;
        if(mode!="stream"&&parents!=1293413) return 2;
    }
}
