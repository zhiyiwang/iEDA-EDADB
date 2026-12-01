#include <duckdb.hpp>
#include <sqlite3.h>
#include <fcntl.h>
#include <unistd.h>

#include <cerrno>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <system_error>

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

static int checked(int result, const char* operation) {
    if (result < 0) throw std::system_error(errno, std::generic_category(), operation);
    return result;
}

static void plain(const fs::path& dest, const fs::path& parent, const std::string& bytes, bool sync) {
    int file = checked(open(dest.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600), "create");
    for (size_t done = 0; done < bytes.size();) {
        ssize_t written = write(file, bytes.data() + done, bytes.size() - done);
        if (written < 0 && errno == EINTR) continue;
        if (written < 0) throw std::system_error(errno, std::generic_category(), "write");
        if (!written) throw std::runtime_error("write made no progress");
        done += static_cast<size_t>(written);
    }
    if (sync) checked(fsync(file), "fsync file");
    checked(close(file), "close file");
    if (sync) {
        int dir = checked(open(parent.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC), "open directory");
        checked(fsync(dir), "fsync directory");
        checked(close(dir), "close directory");
    }
}

constexpr char ddl[] = "CREATE TABLE snapshot(payload BLOB NOT NULL)";
constexpr char insert[] = "INSERT INTO snapshot VALUES (?)";

static void sqliteSave(const fs::path& dest, const std::string& bytes) {
    sqlite3* db = nullptr;
    auto check = [&](int code, int expected = SQLITE_OK) {
        if (code != expected) throw std::runtime_error(db ? sqlite3_errmsg(db) : sqlite3_errstr(code));
    };
    check(sqlite3_open(dest.c_str(), &db));
    auto exec = [&](const char* sql) { check(sqlite3_exec(db, sql, nullptr, nullptr, nullptr)); };
    exec("PRAGMA foreign_keys=ON; PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL");
    exec("BEGIN");
    exec(ddl);
    sqlite3_stmt* stmt = nullptr;
    check(sqlite3_prepare_v2(db, insert, -1, &stmt, nullptr));
    check(sqlite3_bind_blob64(stmt, 1, bytes.data(), bytes.size(), SQLITE_STATIC));
    check(sqlite3_step(stmt), SQLITE_DONE);
    check(sqlite3_finalize(stmt));
    exec("COMMIT");
    check(sqlite3_close(db));
}

static void duckSave(const fs::path& dest, const std::string& bytes) {
    duckdb::DuckDB db(dest.string());
    duckdb::Connection conn(db);
    auto exec = [&](const char* sql) {
        auto result = conn.Query(sql);
        if (result->HasError()) throw std::runtime_error(result->GetError());
    };
    exec("SET threads=1");
    exec("BEGIN");
    exec(ddl);
    {
        auto stmt = conn.Prepare(insert);
        if (stmt->HasError()) throw std::runtime_error(stmt->GetError());
        auto result = stmt->Execute(duckdb::Value::BLOB_RAW(bytes));
        if (result->HasError()) throw std::runtime_error(result->GetError());
    }
    exec("COMMIT");
}

int main(int argc, char** argv) try {
    if (argc != 4) throw std::runtime_error("usage: save close|fsync|sqlite|duckdb INPUT NEW_PATH");
    std::string route(argv[1]);
    fs::path dest(argv[3]), parent = dest.parent_path();
    if (fs::symlink_status(dest).type() != fs::file_type::not_found)
        throw std::runtime_error("destination is not new");
    std::string bytes(fs::file_size(argv[2]), '\0');
    {
        std::ifstream input(argv[2], std::ios::binary);
        if (!input.read(bytes.data(), bytes.size()) || input.peek() != std::char_traits<char>::eof())
            throw std::runtime_error("input read failed or length changed");
    }
    auto start = Clock::now();
    if (route == "close" || route == "fsync") plain(dest, parent, bytes, route == "fsync");
    else if (route == "sqlite") sqliteSave(dest, bytes);
    else if (route == "duckdb") duckSave(dest, bytes);
    else throw std::runtime_error("unknown route");
    auto end = Clock::now();
    std::cout << std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count() << '\n';
    return 0;
} catch (const std::exception& err) {
    std::cerr << err.what() << '\n';
    return 1;
}
