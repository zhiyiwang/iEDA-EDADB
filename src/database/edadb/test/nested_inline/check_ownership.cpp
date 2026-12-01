#include "builder.h"
#include "def_builder/def_write_edadb.h"
#include "edadb/backend/duckdb/DbManager4Duckdb.h"

#include <filesystem>
#include <iostream>
#include <stdexcept>

namespace {
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

std::string checkDesign(const std::string& name) {
    return "SELECT CASE WHEN count(*) = 1 AND min(_design_name) = '" + name +
           "' THEN 1 ELSE error('unexpected saved design') END FROM iDesign";
}

void reopen(const char* path, const std::string& name) {
    require(std::filesystem::is_regular_file(path), std::string("missing database: ") + path);
    require(!std::filesystem::exists(std::string(path) + ".wal"), std::string("WAL after close: ") + path);
    duckdb::DBConfig config;
    config.options.access_mode = duckdb::AccessMode::READ_ONLY;
    config.SetOptionByName("threads", duckdb::Value::BIGINT(1));
    duckdb::DuckDB database(path, &config);
    duckdb::Connection reader(database);
    auto result = reader.Query(checkDesign(name));
    if (result->HasError()) throw std::runtime_error(std::string(path) + ": " + result->GetError());
}

void borrowed(idb::IdbDefService* service, const char* path, const char* name) {
    auto& manager = edadb::DbManager::i();
    require(!manager.isConnected() && manager.connect(path), "caller could not open database");
    auto sql = [&](const std::string& statement) {
        if (!manager.exec(statement)) throw std::runtime_error(manager.error);
    };
    sql("CREATE TEMP TABLE owner_cookie AS SELECT 879 AS marker");
    service->get_design()->set_design_name(name);
    require(idb::DefWriteEdadb(service).writeDb2Edadb(path), "direct borrowed save failed");
    require(manager.isConnected(), "writer disconnected caller");
    sql("SELECT CASE WHEN count(*)=1 AND min(marker)=879 THEN 1 ELSE error('lost cookie') END FROM owner_cookie");
    sql(checkDesign(name));
    require(manager.close() && !manager.isConnected(), "caller close failed");
}
}

int main(int argc, char** argv) {
    if (argc < 4) return 2;
    auto& manager = edadb::DbManager::i();
    try {
        idb::IdbBuilder builder;
        std::vector<std::string> tech{argv[2]}, cells(argv + 3, argv + argc);
        require(builder.buildLef(tech, true) && builder.buildLef(cells), "LEF load failed");
        auto* service = builder.buildDef(argv[1]);
        require(service && service->get_design(), "DEF load failed");
        require(!manager.isConnected(), "unexpected initial connection");
        auto save = [&](const char* path, const char* name) {
            service->get_design()->set_design_name(name);
            require(builder.saveDefToEdadb(path), std::string("builder save failed: ") + path);
            require(!manager.isConnected(), std::string("writer kept ownership: ") + path);
        };
        save("first.db", "owned_first");
        save("second.db", "owned_second");
        reopen("first.db", "owned_first");
        reopen("second.db", "owned_second");
        std::cout << "PASS owned successive files" << std::endl;
        borrowed(service, "caller.db", "borrowed_file");
        reopen("caller.db", "borrowed_file");
        std::cout << "PASS borrowed same file" << std::endl;
        borrowed(service, ":memory:", "borrowed_memory");
        std::cout << "PASS borrowed memory" << std::endl;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "ownership: " << error.what() << std::endl;
        manager.close();
        return 1;
    }
}
