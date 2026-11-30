#include <duckdb.hpp>
#include <iostream>

int main(int argc, char** argv)
{
    if (argc != 3) return 2;
    duckdb::DuckDB database(argv[1]);
    duckdb::Connection connection(database);
    auto result = connection.Query(argv[2]);
    if (result->HasError()) {
        std::cerr << result->GetError() << '\n';
        return 1;
    }
    for (duckdb::idx_t row = 0; row < result->RowCount(); ++row)
        std::cout << result->GetValue(0, row).ToString() << '\n';
}
