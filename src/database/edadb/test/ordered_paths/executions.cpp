#include <cstdio>
#include <cstring>
#include <dlfcn.h>

static void trace(const char* sql) {
    if (sql && !std::strncmp(sql, "SELECT ", 7)) std::fprintf(stderr, "PATH_SQL\t%s\n", sql);
}
#ifdef TRACE_DUCK
#include <duckdb.hpp>
namespace duckdb {
unique_ptr<QueryResult> PreparedStatement::Execute(vector<Value>& values, bool stream) {
    using ExecuteFn = unique_ptr<QueryResult> (*)(PreparedStatement*, vector<Value>&, bool);
    static auto execute = reinterpret_cast<ExecuteFn>(dlsym(RTLD_NEXT,
        "_ZN6duckdb17PreparedStatement7ExecuteERNS_6vectorINS_5ValueELb1ESaIS2_EEEb"));
    trace(query.c_str());
    return execute(this, values, stream);
}
}
#else
#include <sqlite3.h>
extern "C" int sqlite3_step(sqlite3_stmt* stmt) {
    static auto step = reinterpret_cast<decltype(&sqlite3_step)>(dlsym(RTLD_NEXT, "sqlite3_step"));
    if (!sqlite3_stmt_busy(stmt)) trace(sqlite3_sql(stmt));
    return step(stmt);
}
#endif
