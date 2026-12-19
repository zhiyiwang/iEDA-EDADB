#include <duckdb.hpp>
#include <filesystem>
#include <iostream>
#include <stdexcept>

int main(int argc, char **argv) {
    if (argc != 3 || !std::filesystem::is_regular_file(argv[1]) || std::filesystem::exists(argv[2])) {
        std::cerr << "usage: sample_ordered_nets INPUT_DB NEW_SAMPLE_DB\n";
        return 2;
    }
    duckdb::DuckDB database(argv[2]);
    duckdb::Connection connection(database);
    auto run = [&](const std::string &sql) {
        auto result = connection.Query(sql);
        if (result->HasError()) throw std::runtime_error(result->GetError());
        return result;
    };
    run("SET threads=4");
    run("ATTACH " + duckdb::KeywordHelper::WriteQuoted(argv[1], '\'') + " AS source_db (READ_ONLY)");
    auto tables = run("SELECT table_name FROM duckdb_tables() WHERE database_name='source_db' "
                      "AND (table_name='iNetSD' OR starts_with(table_name, 'iNetSD__')) ORDER BY table_name");
    if (tables->RowCount() != 8) throw std::runtime_error("expected the eight regular Net tables");
    run("BEGIN");
    for (size_t index = 0; index < tables->RowCount(); ++index) {
        const auto name = tables->GetValue(0, index).GetValue<std::string>();
        const auto table = duckdb::KeywordHelper::WriteQuoted(name, '"');
        const std::string key = name == "iNetSD" ? "_net_name_sd" : "iNetSD__net_name_sd";
        auto copied = run("CREATE TABLE " + table + " AS SELECT * FROM source_db.main." + table +
                          " WHERE hash(" + key + ") % 64 = 0");
        std::cout << name << '\t' << copied->GetValue(0, 0).GetValue<int64_t>() << '\n';
    }
    run("COMMIT");
}
