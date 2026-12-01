#include "edadb.h"
#include "edadb_idb_init.h"
#include "edadb_stage_timing.h"

#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace timing = idb::edadb_adapter::stage_timing;

static bool fixedWrite(const char* database, bool small)
{
    if (std::filesystem::exists(database)) return false;
    timing::Session session("write");
    if (idb::edadb_adapter::initWriteDb(database) < 0) return false;
    if (small) {
        timing::ScopedTimer timer(timing::Phase::Data);
        if (!timing::observe("data.begin", edadb::beginTransaction)) return false;
        if (!timing::observe("data.rows", [] {
            return edadb::executeSql("INSERT INTO iNetSD (_net_name_sd, _order_sd) VALUES ('probe',0)")
                && edadb::executeSql("INSERT INTO iNetSD__wire_list_sd_iRegWireSD "
                                     "(iNetSD__net_name_sd, primary_key, _vec_idx) VALUES ('probe',1,0)");
        })) {
            edadb::rollbackTransaction();
            return false;
        }
        if (!timing::observe("data.commit", edadb::commitTransaction)) return false;
    }
    return edadb::closeDatabase();
}

static bool rawRead(const char* database, const char* descriptor)
{
    std::ifstream input(descriptor);
    std::vector<std::pair<std::string, std::string>> queries;
    std::string line;
    while (std::getline(input, line)) {
        auto split = line.find('\t');
        if (split == std::string::npos) return false;
        queries.emplace_back(line.substr(0, split), line.substr(split + 1));
    }
    if (queries.size() != 8 || idb::edadb_adapter::initReadDb(database) < 0) return false;
    uint64_t digest = 14695981039346656037ULL, rows = 0, cells = 0;
    auto mix = [&](uint64_t value) { digest = (digest ^ value) * 1099511628211ULL; };
    std::string value;
    auto start = timing::Clock::now();
    for (const auto& [types, sql] : queries) {
        edadb::DbStatement statement;
        if (!edadb::DbManager::i().initStatement(statement) || !statement.prepare(sql)) return false;
        while (true) {
            auto status = statement.fetchStep();
            if (status == edadb::DbFetchStepResult::Done) break;
            if (status != edadb::DbFetchStepResult::Row) return false;
            ++rows;
            for (size_t column = 0; column < types.size(); ++column) {
                ++cells;
                if (statement.fetchNull(column)) { mix(0); continue; }
                mix(types[column]);
                if (types[column] == 'T') {
                    if (!statement.fetchColumn(column, &value)) return false;
                    mix(value.size());
                    for (unsigned char byte : value) mix(byte);
                } else if (types[column] == 'I') {
                    int64_t number;
                    if (!statement.fetchColumn(column, &number)) return false;
                    mix(static_cast<uint64_t>(number));
                } else if (types[column] == 'D') {
                    double number;
                    uint64_t bits;
                    if (!statement.fetchColumn(column, &number)) return false;
                    static_assert(sizeof(bits) == sizeof(number));
                    std::memcpy(&bits, &number, sizeof(bits));
                    mix(bits);
                } else return false;
            }
        }
        if (!statement.finalize()) return false;
    }
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(timing::Clock::now() - start).count();
    std::cout << "RAW\t" << ns << '\t' << rows << '\t' << cells << '\t' << digest << '\n';
    return edadb::closeDatabase();
}

int main(int argc, char** argv)
{
    if (argc == 4 && std::string(argv[1]) == "raw") return !rawRead(argv[2], argv[3]);
    if (argc != 3) return 2;
    const std::string mode = argv[1];
    if (mode != "schema" && mode != "small") return 2;
    return !fixedWrite(argv[2], mode == "small");
}
