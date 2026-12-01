#include <duckdb.hpp>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>

using namespace duckdb;
using Clock = std::chrono::steady_clock;
using Chunks = std::vector<std::unique_ptr<DataChunk>>;

static auto checked(Connection& conn, const std::string& sql)
{
    auto result = conn.Query(sql);
    if (result->HasError()) throw std::runtime_error(result->GetError());
    return result;
}

static std::unique_ptr<DataChunk> copyChunk(Connection& conn, const DataChunk& source)
{
    auto dest = std::make_unique<DataChunk>();
    dest->Initialize(*conn.context, source.GetTypes());
    source.Copy(*dest);
    return dest;
}

static void report(const char* stage, const std::string& family, Clock::time_point start)
{
    std::cout << "REF\t" << stage << '\t' << family << '\t' << std::fixed << std::setprecision(6)
              << std::chrono::duration<double, std::milli>(Clock::now() - start).count() << '\n';
}

static Chunks readColumns(Connection& conn, const std::string& table, const std::string& key)
{
    Chunks chunks;
    const auto start = Clock::now();
    auto stmt = conn.Prepare("SELECT * FROM " + table + " ORDER BY " + key + " COLLATE \"C\" ASC NULLS FIRST");
    if (stmt->HasError()) throw std::runtime_error(stmt->GetError());
    vector<Value> parameters;
    auto result = stmt->Execute(parameters, false);
    if (result->HasError()) throw std::runtime_error(result->GetError());
    while (auto chunk = result->Fetch()) chunks.emplace_back(copyChunk(conn, *chunk));
    result.reset();
    stmt.reset();
    report("columns", table == "iNetSD" ? "Net" : "Instance", start);
    return chunks;
}

static Chunks prepareBatches(Connection& conn, const std::string& table, const char* schedule)
{
    Chunks chunks;
    std::ifstream input(schedule);
    std::string name;
    idx_t count, offset = 0;
    while (input >> name >> count) {
        if (name != table) continue;
        auto result = checked(conn, "SELECT * FROM " + table + " ORDER BY _order_sd LIMIT "
                                   + std::to_string(count) + " OFFSET " + std::to_string(offset));
        auto chunk = result->Fetch();
        if (!chunk || chunk->size() != count || result->Fetch()) throw std::runtime_error("unexpected batch");
        chunks.emplace_back(copyChunk(conn, *chunk));
        offset += count;
    }
    if (!offset || offset != checked(conn, "SELECT count(*) FROM " + table)->GetValue(0,0).GetValue<uint64_t>())
        throw std::runtime_error("flush schedule does not cover " + table);
    return chunks;
}

int main(int argc, char** argv) try {
    if (argc != 5 || std::filesystem::exists(argv[3])) return 2;
    const bool reading = std::string(argv[1]) == "columns";
    if (!reading && std::string(argv[1]) != "write") return 2;
    DuckDB source(argv[2]), target(argv[3]);
    Connection src(source), dest(target);
    checked(src, "SET threads=1");
    checked(dest, "SET threads=1");
    auto definitions = checked(src, "SELECT sql FROM duckdb_tables() WHERE NOT internal UNION ALL "
                                    "SELECT sql FROM duckdb_indexes()");
    checked(dest, "BEGIN");
    for (idx_t row = 0; row < definitions->RowCount(); ++row)
        checked(dest, definitions->GetValue(0,row).GetValue<std::string>());
    for (const std::string table : {"iInstSD", "iNetSD"}) {
        const bool is_net = table == "iNetSD";
        auto chunks = reading ? readColumns(src, table, is_net ? "_net_name_sd" : "_name_sd")
                              : prepareBatches(src, table, argv[4]);
        auto start = Clock::now();
        std::unique_ptr<Appender> appender;
        for (const auto& source_chunk : chunks) {
            if (!appender) appender = std::make_unique<Appender>(dest, table);
            if (reading) appender->AppendDataChunk(*source_chunk);
            else {
                auto filled = copyChunk(dest, *source_chunk);
                appender->AppendDataChunk(*filled);
                appender->Flush();
            }
            if (!is_net) {
                appender->Close();
                appender.reset();
            }
        }
        if (appender) appender->Close();
        appender.reset();
        if (!reading) report("chunk_write", is_net ? "Net" : "Instance", start);
    }
    checked(dest, "COMMIT");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
