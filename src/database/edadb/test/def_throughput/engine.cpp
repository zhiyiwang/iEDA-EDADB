#include <sqlite3.h>
#include <duckdb.hpp>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>

using Clock = std::chrono::steady_clock;
using Time = Clock::time_point;
static double ms(Time start, Time end) { return std::chrono::duration<double, std::milli>(end - start).count(); }

struct Digest {
    uint64_t rows = 0, cells = 0, sum = 0;
    static void mix(uint64_t& hash, uint64_t value) { hash = (hash ^ value) * 1099511628211ULL; }
    static void integer(uint64_t& hash, uint64_t value) { mix(hash, 'I'); mix(hash, value); }
    static void real(uint64_t& hash, double value) {
        uint64_t bits;
        std::memcpy(&bits, &value, sizeof(bits));
        mix(hash, 'D'); mix(hash, bits);
    }
    static void text(uint64_t& hash, const char* value, size_t len) {
        mix(hash, 'T'); mix(hash, len);
        for (size_t idx = 0; idx < len; ++idx) mix(hash, static_cast<unsigned char>(value[idx]));
    }
    void print(Time start) const {
        std::cout << "READ\t" << ms(start, Clock::now()) << '\t' << rows << '\t' << cells << '\t' << sum << '\n';
    }
};

struct Sqlite {
    sqlite3* db = nullptr;
    Sqlite(const char* file, bool create) {
        check(sqlite3_open_v2(file, &db, create ? SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE : SQLITE_OPEN_READONLY, nullptr));
    }
    ~Sqlite() { sqlite3_close(db); }
    void check(int rc) { if (rc != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db)); }
    void exec(const std::string& sql) { check(sqlite3_exec(db, sql.c_str(), nullptr, nullptr, nullptr)); }
    using Stmt = std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)>;
    Stmt prepare(const std::string& sql) {
        sqlite3_stmt* stmt = nullptr;
        check(sqlite3_prepare_v2(db, sql.c_str(), -1, &stmt, nullptr));
        return {stmt, sqlite3_finalize};
    }
    bool row(const Stmt& stmt) {
        int rc = sqlite3_step(stmt.get());
        if (rc == SQLITE_ROW) return true;
        if (rc != SQLITE_DONE) check(rc);
        return false;
    }
};

static auto query(duckdb::Connection& conn, const std::string& sql) {
    auto result = conn.Query(sql);
    if (result->HasError()) throw std::runtime_error(result->GetError());
    return result;
}

static void sqliteRead(const char* file, const std::vector<std::string>& sql) {
    Digest digest;
    auto start = Clock::now();
    Sqlite source(file, false);
    source.exec("PRAGMA foreign_keys=ON");
    for (const auto& statement : sql) {
        auto stmt = source.prepare(statement);
        const int cols = sqlite3_column_count(stmt.get());
        while (source.row(stmt)) {
            uint64_t hash = 14695981039346656037ULL;
            for (int col = 0; col < cols; ++col) {
                switch (sqlite3_column_type(stmt.get(), col)) {
                    case SQLITE_NULL: Digest::mix(hash, 0); break;
                    case SQLITE_INTEGER: Digest::integer(hash, sqlite3_column_int64(stmt.get(), col)); break;
                    case SQLITE_FLOAT: Digest::real(hash, sqlite3_column_double(stmt.get(), col)); break;
                    case SQLITE_TEXT: {
                        auto bytes = reinterpret_cast<const char*>(sqlite3_column_text(stmt.get(), col));
                        Digest::text(hash, bytes, sqlite3_column_bytes(stmt.get(), col)); break;
                    }
                    default: throw std::runtime_error("unhandled SQLite type");
                }
            }
            ++digest.rows; digest.cells += cols; digest.sum += hash;
        }
    }
    digest.print(start);
}

static void duckRead(const char* file, const std::vector<std::string>& sql) {
    Digest digest;
    auto start = Clock::now();
    duckdb::DuckDB database(file);
    duckdb::Connection conn(database);
    query(conn, "SET threads=1");
    for (const auto& statement : sql) {
        auto result = query(conn, statement);
        while (auto chunk = result->Fetch()) {
            std::vector<uint64_t> hashes(chunk->size(), 14695981039346656037ULL);
            for (auto& column : chunk->data) {
                duckdb::UnifiedVectorFormat format;
                column.ToUnifiedFormat(chunk->size(), format);
                using Type = duckdb::PhysicalType;
                auto consume = [&](auto convert) {
                    for (size_t row = 0; row < hashes.size(); ++row) {
                        auto idx = format.sel->get_index(row);
                        if (format.validity.RowIsValid(idx)) convert(hashes[row], idx);
                        else Digest::mix(hashes[row], 0);
                    }
                };
                auto integers = [&](auto sample) {
                    const auto* data = duckdb::UnifiedVectorFormat::GetData<decltype(sample)>(format);
                    consume([&](uint64_t& hash, size_t idx) { Digest::integer(hash, data[idx]); });
                };
                switch (format.physical_type) {
                    case Type::BOOL: integers(bool{}); break;
                    case Type::UINT8: integers(uint8_t{}); break;
                    case Type::INT8: integers(int8_t{}); break;
                    case Type::UINT32: integers(uint32_t{}); break;
                    case Type::INT32: integers(int32_t{}); break;
                    case Type::UINT64: integers(uint64_t{}); break;
                    case Type::INT64: integers(int64_t{}); break;
                    case Type::DOUBLE: {
                        const auto* data = duckdb::UnifiedVectorFormat::GetData<double>(format);
                        consume([&](uint64_t& hash, size_t idx) { Digest::real(hash, data[idx]); }); break;
                    }
                    case Type::VARCHAR: {
                        const auto* data = duckdb::UnifiedVectorFormat::GetData<duckdb::string_t>(format);
                        consume([&](uint64_t& hash, size_t idx) {
                            Digest::text(hash, data[idx].GetData(), data[idx].GetSize());
                        }); break;
                    }
                    default: throw std::runtime_error("unhandled DuckDB type");
                }
            }
            digest.rows += hashes.size(); digest.cells += hashes.size() * chunk->ColumnCount();
            for (auto hash : hashes) digest.sum += hash;
        }
    }
    digest.print(start);
}

static void writeResult(Time start, Time schema, Time done, Time close) {
    std::cout << "WRITE\t" << ms(start, done) << '\t' << ms(start, schema) << '\t' << ms(schema, done)
              << '\t' << ms(done, close) << '\n';
}

static void duckWrite(const char* file, const char* target) {
    struct Table { std::string name, ddl; std::vector<duckdb::unique_ptr<duckdb::DataChunk>> chunks; };
    std::vector<Table> tables;
    {
        duckdb::DuckDB database(file);
        duckdb::Connection source(database);
        query(source, "SET threads=1");
        auto catalog = query(source, "SELECT table_name, sql FROM duckdb_tables() WHERE NOT internal ORDER BY length(table_name), table_name");
        if (query(source, "SELECT count(*) FROM duckdb_indexes()")->GetValue(0, 0).GetValue<int64_t>() != 0)
            throw std::runtime_error("unexpected explicit indexes");
        for (size_t row = 0; row < catalog->RowCount(); ++row) {
            Table table{catalog->GetValue(0, row).ToString(), catalog->GetValue(1, row).ToString(), {}};
            auto result = query(source, "SELECT * FROM \"" + table.name + "\" ORDER BY rowid");
            while (auto chunk = result->Fetch()) table.chunks.push_back(std::move(chunk));
            tables.push_back(std::move(table));
        }
    }
    auto start = Clock::now(), schema = start, done = start;
    {
        duckdb::DuckDB database(target);
        duckdb::Connection sink(database);
        query(sink, "SET threads=1"); query(sink, "BEGIN");
        for (const auto& table : tables) query(sink, table.ddl);
        query(sink, "COMMIT"); schema = Clock::now();
        query(sink, "BEGIN");
        for (auto& table : tables) {
            if (table.chunks.empty()) continue;
            duckdb::Appender writer(sink, table.name);
            for (auto& chunk : table.chunks) writer.AppendDataChunk(*chunk);
            writer.Close();
        }
        query(sink, "COMMIT"); done = Clock::now();
    }
    writeResult(start, schema, done, Clock::now());
}

static void sqliteWrite(const char* file, const char* target, int batch) {
    using Cell = std::unique_ptr<sqlite3_value, decltype(&sqlite3_value_free)>;
    struct Table { std::string name, ddl; int cols; std::vector<Cell> data; };
    std::vector<Table> tables;
    std::vector<std::string> indexes;
    {
        Sqlite source(file, false);
        auto catalog = source.prepare("SELECT name,sql FROM sqlite_schema WHERE type='table' ORDER BY length(name),name");
        while (source.row(catalog)) {
            Table table{reinterpret_cast<const char*>(sqlite3_column_text(catalog.get(), 0)),
                        reinterpret_cast<const char*>(sqlite3_column_text(catalog.get(), 1)), 0, {}};
            auto stmt = source.prepare("SELECT * FROM \"" + table.name + "\" ORDER BY rowid");
            table.cols = sqlite3_column_count(stmt.get());
            while (source.row(stmt)) for (int col = 0; col < table.cols; ++col) {
                auto* copy = sqlite3_value_dup(sqlite3_column_value(stmt.get(), col));
                if (!copy) throw std::bad_alloc();
                table.data.emplace_back(copy, sqlite3_value_free);
            }
            tables.push_back(std::move(table));
        }
        auto ddl = source.prepare("SELECT sql FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL ORDER BY name");
        while (source.row(ddl)) indexes.emplace_back(reinterpret_cast<const char*>(sqlite3_column_text(ddl.get(), 0)));
    }
    auto start = Clock::now(), schema = start, done = start;
    {
        Sqlite sink(target, true);
        sink.exec("PRAGMA foreign_keys=ON"); sink.exec("BEGIN");
        for (const auto& table : tables) sink.exec(table.ddl);
        for (const auto& ddl : indexes) sink.exec(ddl);
        sink.exec("COMMIT"); schema = Clock::now();
        sink.exec("BEGIN");
        for (const auto& table : tables) {
            Sqlite::Stmt stmt(nullptr, sqlite3_finalize);
            size_t last = 0;
            const auto limit = std::min(batch, sqlite3_limit(sink.db, SQLITE_LIMIT_VARIABLE_NUMBER, -1) / table.cols);
            if (limit < 1) throw std::runtime_error("parameter limit");
            for (size_t offset = 0; offset < table.data.size();) {
                size_t rows = std::min<size_t>(limit, (table.data.size() - offset) / table.cols);
                if (rows != last) {
                    std::string tuple = "(?";
                    for (int col = 1; col < table.cols; ++col) tuple += ",?";
                    tuple += ")";
                    std::string sql = "INSERT INTO \"" + table.name + "\" VALUES " + tuple;
                    for (size_t row = 1; row < rows; ++row) sql += "," + tuple;
                    stmt = sink.prepare(sql); last = rows;
                }
                for (size_t slot = 0; slot < rows * table.cols; ++slot)
                    sink.check(sqlite3_bind_value(stmt.get(), slot + 1, table.data[offset++].get()));
                if (sink.row(stmt)) throw std::runtime_error("unexpected RETURNING");
                sink.check(sqlite3_reset(stmt.get()));
            }
        }
        sink.exec("COMMIT"); done = Clock::now();
    }
    writeResult(start, schema, done, Clock::now());
}

int main(int argc, char** argv) try {
    if (argc != 5 || !std::filesystem::is_regular_file(argv[3])) return 2;
    std::string engine(argv[1]), mode(argv[2]);
    if (engine != "sqlite" && engine != "duckdb") return 2;
    if (mode == "read") {
        std::ifstream input(argv[4]);
        std::vector<std::string> sql;
        std::string line;
        while (std::getline(input, line)) sql.push_back(line);
        if (sql.empty()) return 2;
        if (engine == "sqlite") sqliteRead(argv[3], sql); else duckRead(argv[3], sql);
    } else {
        if (std::filesystem::exists(argv[4])) return 2;
        if (engine == "duckdb" && mode == "append") duckWrite(argv[3], argv[4]);
        else if (engine == "sqlite" && (mode == "single" || mode == "multi"))
            sqliteWrite(argv[3], argv[4], mode == "single" ? 1 : 64);
        else return 2;
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n'; return 1;
}
