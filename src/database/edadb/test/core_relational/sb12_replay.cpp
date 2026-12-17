#include <duckdb.hpp>
#include <fstream>
#include <iostream>
#include <string>

int main(int argc, char** argv)
{
    if (argc != 3 || std::string(duckdb::DuckDB::LibraryVersion()) != "v1.5.6") {
        std::cerr << "Usage: sb12_replay duckdb.db duckdb-read.log (requires DuckDB v1.5.6)\n";
        return 1;
    }
    duckdb::DBConfig config;
    config.options.access_mode = duckdb::AccessMode::READ_ONLY;
    duckdb::DuckDB database(argv[1], &config);
    duckdb::Connection connection(database);
    auto run = [&](const std::string& sql) {
        auto result = connection.Query(sql);
        if (result->HasError()) throw std::runtime_error(result->GetError());
    };
    run("SET threads = 1");
    run("PRAGMA enable_profiling = 'json'");
    std::ifstream input(argv[2]);
    std::string line;
    unsigned count = 0;
    while (std::getline(input, line)) {
        if (line.find("SB_TIME\tExecute\t") != 0) continue;
        auto sql = line.substr(line.find('\t', 16) + 1);
        if (sql.find("SELECT ") != 0) throw std::runtime_error("Expected SELECT");
        run("SET profiling_output = 'select-" + std::to_string(++count) + ".json'");
        auto statement = connection.Prepare(sql);
        if (statement->HasError()) throw std::runtime_error(statement->GetError());
        duckdb::vector<duckdb::Value> params;
        auto result = statement->Execute(params, false);
        if (result->HasError()) throw std::runtime_error(result->GetError());
        size_t rows = 0;
        while (auto chunk = result->Fetch()) rows += chunk->size();
        std::cout << count << '\t' << rows << '\t' << sql << '\n';
    }
    return count && input.eof() ? 0 : 1;
}
